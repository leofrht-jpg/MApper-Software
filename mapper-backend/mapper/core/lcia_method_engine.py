# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""LCIA Method Library — installation engine for downloadable LCIA methods.

Four install paths, one install contract:

  - ``bundled_ef``   EF v3.1, ReCiPe 2016, CML v4.8 — the families an entry names,
                     taken from the characterisation factors that ship inside the
                     installed bw2io, linked to the project's existing biosphere3
                     (see ``lcia_ef_install``). Works offline.
  - ``bw2package``   IMPACT World+ — download a versioned ``.bw2package`` from
                     Zenodo and import it via ``bw2io.BW2Package.import_file``.
                     Per-ecoinvent-version variants are published; the active
                     project's ecoinvent version is auto-detected.
  - ``pip``          LC-IMPACT — pip-install ``bw2_lcimpact`` at runtime, then
                     call its ``import_global_lcimpact(biosphere=...)`` entry
                     point. Keeps MApper's base install lean.
  - ``excel``        Custom user-supplied xlsx in the single-sheet
                     ``bw2io.ExcelLCIAImporter`` format.

All three produce a stream of ``(stage, pct)`` progress updates via an
optional callback, matching the pattern used by
:class:`~mapper.core.premise_engine.ProspectiveDBGenerator`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

import bw2data

from mapper.core.brightway_lock import brightway_write, holds_brightway_write
import platformdirs

from mapper.core import lcia_ef_install


logger = logging.getLogger(__name__)


# ── Registry loading ─────────────────────────────────────────────────────────

REGISTRY_PATH = Path(__file__).parent.parent / "data" / "lcia_methods.json"

# Cache + download dir — one subfolder per method id.
CACHE_ROOT = Path(platformdirs.user_data_dir("mapper")) / "lcia_methods"


def _load_registry() -> list[dict]:
    if not REGISTRY_PATH.is_file():
        return []
    with REGISTRY_PATH.open(encoding="utf-8") as fh:
        data = json.load(fh)
    return list(data.get("methods", []))


def _registry_entry(method_id: str) -> dict | None:
    for entry in _load_registry():
        if entry.get("id") == method_id:
            return entry
    return None


# ── Ecoinvent version detection ──────────────────────────────────────────────

_EI_VERSION_PATTERNS = [
    # Matches ``ecoinvent-3.10-cutoff``, ``ecoinvent_3_10_cutoff``,
    # ``ecoinvent 3.11 apos``, etc.
    re.compile(r"ecoinvent[\s_-]*(\d+)[._-](\d+)", re.IGNORECASE),
]

SUPPORTED_EI_VERSIONS = ("3.10", "3.11", "3.12")


def detect_ecoinvent_version() -> str | None:
    """Inspect the active bw2 project for an installed ecoinvent DB.

    Returns the MAJOR.MINOR string (e.g. ``"3.10"``) if exactly one canonical
    variant is detected. If none or multiple different versions coexist,
    returns ``None`` — callers should prompt the user.
    """
    versions: set[str] = set()
    for name in bw2data.databases:
        for pat in _EI_VERSION_PATTERNS:
            m = pat.search(name)
            if m:
                versions.add(f"{m.group(1)}.{m.group(2)}")
                break
    if len(versions) == 1:
        v = next(iter(versions))
        return v if v in SUPPORTED_EI_VERSIONS else v
    return None


# ── Installed-state introspection ────────────────────────────────────────────

# We track *which* method tuples a given method_id installed so we can report
# accurate counts + uninstall cleanly. Stored under the cache dir.

def _manifest_path(method_id: str) -> Path:
    return CACHE_ROOT / method_id / "manifest.json"


def _read_manifest(method_id: str) -> dict | None:
    path = _manifest_path(method_id)
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _write_manifest(method_id: str, payload: dict) -> None:
    path = _manifest_path(method_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


def _manifest_tuples(manifest: dict) -> list:
    """The tuples a manifest says were installed, for the CURRENT project.

    The manifest lives in the user's data dir, not in the project. A manifest
    with a ``projects`` map (bundled families) keeps one entry per project, so
    an install in one project never makes another project's identical methods
    (the demo's, from ``bw2setup``) look removable.
    """
    if "projects" in manifest:
        return (manifest["projects"].get(str(bw2data.projects.current)) or {}).get("method_tuples", [])
    return manifest.get("method_tuples", [])


def _method_tuples_for(method_id: str) -> list[tuple]:
    """Return the currently-registered bw2 method tuples that belong to this id."""
    manifest = _read_manifest(method_id) or {}
    tuples = [tuple(t) for t in _manifest_tuples(manifest)]
    return [t for t in tuples if t in bw2data.methods]


def _entry_families(entry: dict) -> list[str]:
    """The bw2io families a ``bundled_ef`` entry installs: ``bundled_families``
    (a list) or the single ``bundled_family``."""
    return list(entry.get("bundled_families") or [entry["bundled_family"]])


def _bundled_ef_entry(method_id: str) -> dict | None:
    entry = _registry_entry(method_id)
    return entry if entry and entry.get("installer") == "bundled_ef" else None


def _live_tuples(entry: dict) -> list[tuple]:
    """The method tuples of a registry entry that are in the current project.

    A bundled-family entry (EF v3.1) is judged by the project's methods, not by a
    manifest: a project made by ``bw2setup`` (the demo) has the same tuples and
    must read as installed, not offer a reinstall.
    """
    if entry.get("installer") == "bundled_ef":
        return lcia_ef_install.installed_tuples(_entry_families(entry))
    return _method_tuples_for(entry["id"])


def is_installed(method_id: str) -> bool:
    entry = _bundled_ef_entry(method_id)
    if entry is not None:
        return lcia_ef_install.is_complete(_entry_families(entry))
    return len(_method_tuples_for(method_id)) > 0


# ── Progress callback type ───────────────────────────────────────────────────

ProgressCallback = Callable[[str, float], None]


def _emit(cb: ProgressCallback | None, stage: str, pct: float) -> None:
    if cb is None:
        return
    try:
        cb(stage, max(0.0, min(1.0, pct)))
    except BaseException as exc:  # noqa: BLE001
        # CancelledOperation must propagate so the worker thread can
        # unwind cleanly. Other callback errors stay swallowed (a UI-side
        # progress hiccup should never break a 30-second LCIA install).
        if type(exc).__name__ == "CancelledOperation":
            raise


# ── Result type ──────────────────────────────────────────────────────────────

@dataclass
class InstallResult:
    method_id: str
    method_tuples: list[tuple]  # newly registered tuples
    warnings: list[str] = field(default_factory=list)
    report: dict | None = None  # counts for installers that link factors (bundled_ef)


class InstallError(RuntimeError):
    """Raised by installers on unrecoverable failure."""


# ── Shared helpers ───────────────────────────────────────────────────────────


def _snapshot_method_tuples() -> set[tuple]:
    return set(tuple(t) for t in bw2data.methods)


def _download_file(url: str, dest: Path, on_progress: ProgressCallback | None = None) -> None:
    """Download ``url`` to ``dest`` with progress callbacks.

    Uses ``urllib.request`` so we don't add a new dependency. Progress is
    reported against ``Content-Length`` when the server sends it.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "MApper/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        read = 0
        chunk = 64 * 1024
        with tmp.open("wb") as fh:
            while True:
                buf = resp.read(chunk)
                if not buf:
                    break
                fh.write(buf)
                read += len(buf)
                if total > 0:
                    _emit(on_progress, f"downloading ({read // 1024} KB)", read / total)
    tmp.replace(dest)


# ── Installer 1: .bw2package (IMPACT World+) ─────────────────────────────────


def install_bw2package(
    entry: dict,
    ecoinvent_version: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> InstallResult:
    """Install a method shipped as a Brightway2 package from an HTTP URL.

    The entry must carry a ``variants`` map keyed by ecoinvent major.minor.
    If ``ecoinvent_version`` is None, we auto-detect it — raising on ambiguity.
    """
    variants = entry.get("variants") or {}
    if not variants:
        raise InstallError(f"Method {entry.get('id')!r} has no variants defined")

    version = ecoinvent_version or detect_ecoinvent_version()
    if version is None:
        raise InstallError(
            "Could not auto-detect the active project's ecoinvent version. "
            f"Pick one of: {', '.join(sorted(variants.keys()))}."
        )
    variant = variants.get(version)
    if variant is None:
        raise InstallError(
            f"No {entry.get('name')} variant for ecoinvent {version}. "
            f"Available: {', '.join(sorted(variants.keys()))}."
        )

    cache_dir = CACHE_ROOT / entry["id"]
    cache_dir.mkdir(parents=True, exist_ok=True)
    file_path = cache_dir / variant["filename"]

    if not file_path.is_file():
        _emit(on_progress, "downloading characterisation factors", 0.02)
        try:
            _download_file(variant["url"], file_path, on_progress)
        except Exception as exc:
            raise InstallError(f"Download failed: {exc}") from exc
    else:
        _emit(on_progress, "using cached download", 0.5)

    # Import via bw2io's BW2Package. The package registers methods directly.
    _emit(on_progress, "importing into Brightway2 project", 0.85)
    with brightway_write("LCIA method install"):
        before = _snapshot_method_tuples()
        try:
            from bw2io import BW2Package  # type: ignore
            BW2Package.import_file(str(file_path))
        except Exception as exc:
            raise InstallError(f"bw2 import failed: {exc}") from exc
        after = _snapshot_method_tuples()

        new_tuples = sorted(after - before)
        if not new_tuples:
            # Already-registered case: no new tuples appeared. This means the
            # package matches something already in the project, but we still
            # want to record what *belongs* to this id. Claim every tuple whose
            # first segment matches the package name heuristic.
            claim_prefix = entry.get("claim_prefix", "")
            if claim_prefix:
                new_tuples = sorted(t for t in after if t and t[0].startswith(claim_prefix))
            if not new_tuples:
                raise InstallError(
                    "Import completed but no new LCIA methods were registered. "
                    "The package may already be installed."
                )

        _write_manifest(entry["id"], {
            "method_id": entry["id"],
            "installer": "bw2package",
            "ecoinvent_version": version,
            "file_path": str(file_path),
            "method_tuples": [list(t) for t in new_tuples],
        })
    _emit(on_progress, "done", 1.0)
    return InstallResult(method_id=entry["id"], method_tuples=new_tuples)


# ── Installer 2: pip (LC-IMPACT) ─────────────────────────────────────────────


def install_pip(
    entry: dict,
    on_progress: ProgressCallback | None = None,
) -> InstallResult:
    """Install a method distributed as a pip package with an entry function."""
    spec = entry.get("pip_spec")
    module_name = entry.get("pip_entry_module")
    func_name = entry.get("pip_entry_function")
    if not (spec and module_name and func_name):
        raise InstallError(f"Method {entry.get('id')!r} is missing pip_* fields")

    # 1. pip install (idempotent — no-op if already satisfied).
    _emit(on_progress, f"pip install {spec}", 0.05)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", spec],
            capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise InstallError(
            "pip install timed out after 3 minutes. "
            "Check your internet connection."
        ) from exc
    if proc.returncode != 0:
        raise InstallError(
            "pip install failed. "
            "Check network access and pip permissions.\n\n"
            + (proc.stderr or proc.stdout or "")[-800:]
        )

    # 2. Import and call the entry function.
    _emit(on_progress, "importing method into project", 0.55)
    try:
        # Invalidate import caches so freshly-installed packages resolve.
        import importlib
        importlib.invalidate_caches()
        mod = importlib.import_module(module_name)
        func = getattr(mod, func_name)
    except Exception as exc:
        raise InstallError(f"Could not import {module_name}.{func_name}: {exc}") from exc

    with brightway_write("LCIA method install"):
        before = _snapshot_method_tuples()
        kwargs = dict(entry.get("pip_entry_kwargs") or {})
        try:
            func(**kwargs)
        except Exception as exc:
            raise InstallError(f"{module_name}.{func_name} failed: {exc}") from exc
        after = _snapshot_method_tuples()

        new_tuples = sorted(after - before)
        if not new_tuples:
            raise InstallError(
                "Entry function ran but registered no methods. "
                "The method may already be installed, or the biosphere version "
                "is incompatible."
            )

        _write_manifest(entry["id"], {
            "method_id": entry["id"],
            "installer": "pip",
            "pip_spec": spec,
            "method_tuples": [list(t) for t in new_tuples],
        })
    _emit(on_progress, "done", 1.0)
    return InstallResult(method_id=entry["id"], method_tuples=new_tuples)


# ── Installer 3: custom xlsx upload ──────────────────────────────────────────

UNMATCHED_WARN_THRESHOLD = 0.05  # >= 5 % unmatched → fail

#: The columns bw2io's single-sheet LCIA template needs (``ExcelLCIAImporter``).
CUSTOM_XLSX_COLUMNS = ("name", "categories", "amount")
ECOINVENT_FILE_HINT = (
    "This looks like an ecoinvent LCIA implementation file (sheets 'CFs' and 'Indicators'). "
    "It is not a custom upload: install it with the ecoinvent LCIA file installer, which also needs the "
    "release's ElementaryExchanges.xml."
)


def check_custom_workbook(file_path: Path) -> None:
    """Refuse a workbook the custom importer cannot read, saying why.

    bw2io's importer meets a multi-sheet workbook with a bare ``assert``, whose
    message is empty, so the user saw "Could not parse xlsx:" and nothing else.
    """
    import openpyxl

    try:
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise InstallError(f"Could not open the workbook: {str(exc) or type(exc).__name__}.") from exc
    try:
        sheets = list(wb.sheetnames)
        if {"CFs", "Indicators"}.issubset(sheets):
            raise InstallError(ECOINVENT_FILE_HINT)
        if len(sheets) != 1:
            raise InstallError(
                f"The custom upload expects one sheet; this workbook has {len(sheets)} "
                f"({', '.join(repr(s) for s in sheets)})."
            )
        first = next(wb[sheets[0]].iter_rows(min_row=1, max_row=1, values_only=True), ())
        header = {str(c).strip() for c in first if c is not None}
        missing = [c for c in CUSTOM_XLSX_COLUMNS if c not in header]
        if missing:
            raise InstallError(
                f"The sheet '{sheets[0]}' has no column {', '.join(repr(c) for c in missing)}. "
                f"The custom upload expects the columns {', '.join(CUSTOM_XLSX_COLUMNS)} in the first row."
            )
    finally:
        wb.close()


def install_excel(
    file_path: Path,
    method_name_tuple: tuple[str, ...],
    description: str,
    unit: str,
    on_progress: ProgressCallback | None = None,
) -> InstallResult:
    """Import a custom LCIA method from a single-sheet xlsx.

    Uses ``bw2io.ExcelLCIAImporter`` directly. The caller provides the method
    name tuple, description, and unit (these are NOT read from the file — the
    importer's constructor requires them).
    """
    try:
        from bw2io.importers.excel_lcia import ExcelLCIAImporter  # type: ignore
    except ImportError as exc:
        raise InstallError(
            "bw2io.ExcelLCIAImporter is not available. "
            "Install bw2io >= 0.9."
        ) from exc

    _emit(on_progress, "reading workbook", 0.05)
    check_custom_workbook(file_path)
    try:
        importer = ExcelLCIAImporter(
            str(file_path),
            name=tuple(method_name_tuple),
            description=description,
            unit=unit,
        )
    except Exception as exc:
        raise InstallError(f"Could not parse xlsx: {str(exc) or type(exc).__name__}") from exc

    _emit(on_progress, "applying strategies", 0.3)
    try:
        importer.apply_strategies()
    except Exception as exc:
        raise InstallError(f"Strategy application failed: {exc}") from exc

    _emit(on_progress, "matching biosphere flows", 0.55)
    # The importer's own strategies already link to biosphere3 by name + categories;
    # bw2io 0.8's LCIAImporter has no ``match_database``, and calling it failed every upload.
    if hasattr(importer, "match_database"):
        try:
            importer.match_database("biosphere3", fields=("name", "categories"))
        except Exception as exc:
            raise InstallError(f"Biosphere matching failed: {str(exc) or type(exc).__name__}") from exc

    # Strict unmatched-flow policy per spec section 5.
    stats = importer.statistics(print_stats=False) if hasattr(importer, "statistics") else None
    total = unmatched = 0
    try:
        # bw2io statistics() returns a tuple (num_datasets, num_exchanges, num_unlinked).
        if isinstance(stats, tuple) and len(stats) >= 3:
            total = int(stats[1] or 0)
            unmatched = int(stats[2] or 0)
    except Exception:
        pass
    if total > 0 and unmatched / total >= UNMATCHED_WARN_THRESHOLD:
        raise InstallError(
            f"{unmatched} of {total} biosphere flows could not be matched "
            f"(≥ {UNMATCHED_WARN_THRESHOLD:.0%}). Install refused: "
            "the method would produce incomplete results."
        )
    warnings: list[str] = []
    if unmatched > 0:
        warnings.append(
            f"{unmatched} of {total} biosphere flows unmatched. "
            "Results for affected categories may be incomplete."
        )
        importer.drop_unlinked(verbose=False)  # bw2io refuses to write a method with unlinked factors

    _emit(on_progress, "writing methods", 0.85)
    with brightway_write("LCIA method install"):
        before = _snapshot_method_tuples()
        try:
            importer.write_methods()
        except Exception as exc:
            raise InstallError(f"Failed to write methods to project: {exc}") from exc
        after = _snapshot_method_tuples()
        new_tuples = sorted(after - before)

        if not new_tuples:
            raise InstallError("No methods were registered. The workbook may be empty.")

        # Persist the file in the cache so re-install works.
        method_id = f"custom_{_hash(str(method_name_tuple))}"
        cache_dir = CACHE_ROOT / method_id
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached = cache_dir / file_path.name
        if file_path.resolve() != cached.resolve():
            shutil.copy2(file_path, cached)
        # Per project, like the bundled families: the manifest lives in the user's data
        # dir, so a flat tuple list made the same name in ANOTHER project removable here.
        manifest = _read_manifest(method_id) or {}
        projects = dict(manifest.get("projects") or {})
        projects[str(bw2data.projects.current)] = {"method_tuples": [list(t) for t in new_tuples]}
        _write_manifest(method_id, {
            "method_id": method_id,
            "installer": "excel",
            "name": list(method_name_tuple),
            "description": description,
            "unit": unit,
            "file_path": str(cached),
            "projects": projects,
        })
    _emit(on_progress, "done", 1.0)
    return InstallResult(method_id=method_id, method_tuples=new_tuples, warnings=warnings)


@holds_brightway_write("LCIA method install")
def install_bundled_ef(entry: dict, on_progress: ProgressCallback | None = None) -> InstallResult:
    """Install the families of a ``bundled_ef`` entry from bw2io's own data."""
    families = _entry_families(entry)
    try:
        tuples, warnings, report = lcia_ef_install.install_family(families, on_progress=on_progress)
    except lcia_ef_install.EFInstallError as exc:
        raise InstallError(str(exc)) from exc
    if not tuples:
        raise InstallError(f"{entry['name']} is already installed in this project.")
    manifest = _read_manifest(entry["id"]) or {}
    projects = dict(manifest.get("projects") or {})
    projects[str(bw2data.projects.current)] = {
        "method_tuples": [list(t) for t in tuples],
        "report": report,
    }
    _write_manifest(entry["id"], {
        "method_id": entry["id"], "installer": "bundled_ef", "families": families, "projects": projects,
    })
    return InstallResult(method_id=entry["id"], method_tuples=tuples, warnings=warnings, report=report)


def _hash(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]


# ── Uninstall ────────────────────────────────────────────────────────────────


#: The family suffix an ecoinvent LCIA file install carries (``lcia_ecoinvent_file.tag``).
ECOINVENT_TAG = re.compile(r" \[ecoinvent (\d+(?:\.\d+)+) LCIA\]$")


def _ecoinvent_method_id(version: str) -> str:
    return f"ecoinvent_lcia_{version.replace('.', '_')}"


def tagged_ecoinvent_tuples(version: str | None = None) -> dict[str, list[tuple]]:
    """``{version: [method tuples]}`` registered in the current project under an
    ``[ecoinvent <version> LCIA]`` family, whatever the manifest says."""
    out: dict[str, list[tuple]] = {}
    for t in bw2data.methods:
        m = ECOINVENT_TAG.search(t[0]) if t else None
        if m and (version is None or m.group(1) == version):
            out.setdefault(m.group(1), []).append(tuple(t))
    return {v: sorted(ts) for v, ts in out.items()}


def tuples_found_by_tag(method_id: str) -> list[tuple]:
    """The tagged methods an ecoinvent-file entry can offer to remove when the
    manifest has no entry for this project (a project made with
    ``projects.copy_project`` keeps the methods but not the manifest key)."""
    for version, ts in tagged_ecoinvent_tuples().items():
        if _ecoinvent_method_id(version) == method_id:
            return ts
    return []


@holds_brightway_write("LCIA method install")
def uninstall(method_id: str, by_tag: bool = False) -> int:
    """Remove all bw2 method tuples claimed by *method_id*. Returns the count.

    ``by_tag``: for an ecoinvent LCIA file whose manifest has no entry for this
    project, remove the methods found by their ``[ecoinvent <version> LCIA]``
    tag instead (the UI lists them and asks first). Ignored when the manifest
    has an entry, so it can never remove more than the install recorded."""
    tuples = _method_tuples_for(method_id)
    if by_tag and not tuples:
        tuples = tuples_found_by_tag(method_id)
    removed = 0
    for t in tuples:
        if t in bw2data.methods:
            try:
                del bw2data.methods[t]
                removed += 1
            except Exception:
                logger.warning("Could not remove method %s", t)
    # Clear the manifest's tuple list but keep the cached file for quick re-install.
    manifest = _read_manifest(method_id) or {}
    if "projects" in manifest:
        manifest["projects"].pop(str(bw2data.projects.current), None)
    else:
        manifest["method_tuples"] = []
    _write_manifest(method_id, manifest)
    return removed


# ── Listing ──────────────────────────────────────────────────────────────────


#: The one-sentence factor source every ``bundled_ef`` entry shows. True for each
#: of them: the data is bw2io's ``lcia_39_ecoinvent.zip``.
BUNDLED_FACTOR_SOURCE = (
    "The characterisation factors come from the ecoinvent 3.9 LCIA implementation bundled with the installed "
    "software; flows that ecoinvent added after 3.9 have no factors, factors on flows removed or renamed since "
    "are skipped, and the install report shows how many factors were linked and skipped for this project."
)
#: Rows for methods that were already in the project (not installed by this app).
PRESENT_FACTOR_SOURCE = (
    "Already in this project and not installed by this app; the demo project gets them from the ecoinvent 3.9 "
    "LCIA implementation bundled with the installed software."
)
CUSTOM_FACTOR_SOURCE = "The characterisation factors come from the Excel file you uploaded; flows it names that biosphere3 lacks are reported as unmatched."


BUNDLED_FAMILY_HINTS: dict[str, dict[str, Any]] = {
    "EF v3.1": {"description": "Environmental Footprint (EU JRC)"},
    "ReCiPe 2016 v1.03, midpoint (H)": {"description": "Midpoint (H), Huijbregts et al. (2017)"},
    "ReCiPe 2016 v1.03, endpoint (H)": {"description": "Endpoint (H), Huijbregts et al. (2017)"},
    "CML v4.8 2016": {"description": "Leiden University CML"},
    "CML v4.8 2016 no LT": {"description": "Leiden University CML (no long-term)"},
    "TRACI v2.1": {"description": "US EPA TRACI"},
}


def _bundled_families() -> list[dict]:
    """Group the currently-registered bw2 method tuples by their family.

    A family is "bundled" (i.e. installed via ecoinvent's LCIA pack) if its
    tuples are not claimed by any downloadable or custom entry.
    """
    claimed: set[tuple] = set()
    for entry in _load_registry():
        claimed.update(_live_tuples(entry))
    # Also exclude custom uploads and ecoinvent LCIA files: they have their own entries.
    for m in _manifests(("excel", "ecoinvent_lcia")):
        claimed.update(tuple(t) for t in _manifest_tuples(m))
    # An ecoinvent LCIA file install has its own entry even when this project's
    # manifest key is missing (a copied project): see _ecoinvent_file_entries.
    for ts in tagged_ecoinvent_tuples().values():
        claimed.update(ts)

    families: dict[str, list[tuple]] = {}
    for t in bw2data.methods:
        if t in claimed or len(t) == 0:
            continue
        families.setdefault(t[0], []).append(tuple(t))
    return [
        {
            "id": f"bundled::{fam}",
            "name": fam,
            "source": "bundled",
            "installed": True,
            "category_count": len(tuples),
            "description": BUNDLED_FAMILY_HINTS.get(fam, {}).get("description", ""),
            "factor_source": PRESENT_FACTOR_SOURCE,
        }
        for fam, tuples in sorted(families.items())
    ]


def _manifests(installers: tuple[str, ...]) -> list[dict]:
    """Every readable manifest whose installer is one of ``installers``."""
    out: list[dict] = []
    if not CACHE_ROOT.is_dir():
        return out
    for manifest_path in sorted(CACHE_ROOT.glob("*/manifest.json")):
        try:
            with manifest_path.open(encoding="utf-8") as fh:
                m = json.load(fh)
        except Exception:
            continue
        if m.get("installer") in installers:
            m.setdefault("method_id", manifest_path.parent.name)
            out.append(m)
    return out


ECOINVENT_FILE_FACTOR_SOURCE = (
    "The characterisation factors come from the ecoinvent LCIA implementation file you supplied, linked to this "
    "project's biosphere3 by flow UUID through the release's ElementaryExchanges.xml; the methods sit next to "
    "any others under a family name tagged with the release."
)


def _ecoinvent_file_entries() -> list[dict]:
    """One entry per ecoinvent LCIA file installed in the CURRENT project.

    A release whose tagged methods are present but which the manifest does not
    record for this project (a project made with ``projects.copy_project``) gets
    an entry too, with ``found_by_tag`` and the methods listed, so Uninstall can
    offer to remove exactly those."""
    out: list[dict] = []
    here = str(bw2data.projects.current)
    recorded: set[str] = set()
    for m in _manifests(("ecoinvent_lcia",)):
        info = (m.get("projects") or {}).get(here)
        live = _method_tuples_for(m["method_id"])
        if not info or not live:
            continue
        recorded.add(m["method_id"])
        out.append({
            "id": m["method_id"],
            "name": f"ecoinvent {m.get('ecoinvent_version', '')} LCIA implementation".strip(),
            "description": info.get("file_name", ""),
            "source": "ecoinvent_file",
            "installed": True,
            "category_count": len(live),
            "removable": True,
            "installer": "ecoinvent_lcia",
            "factor_source": ECOINVENT_FILE_FACTOR_SOURCE,
        })
    for version, ts in sorted(tagged_ecoinvent_tuples().items()):
        mid = _ecoinvent_method_id(version)
        if mid in recorded:
            continue
        out.append({
            "id": mid,
            "name": f"ecoinvent {version} LCIA implementation",
            "description": "Found by its tag: this project has no install record for it (it was probably copied).",
            "source": "ecoinvent_file",
            "installed": True,
            "category_count": len(ts),
            "removable": True,
            "found_by_tag": True,
            "tagged_methods": [list(t) for t in ts],
            "installer": "ecoinvent_lcia",
            "factor_source": ECOINVENT_FILE_FACTOR_SOURCE,
        })
    return out


def _custom_entries() -> list[dict]:
    """Enumerate xlsx-imported custom methods from their manifests."""
    out: list[dict] = []
    for m in _manifests(("excel",)):
        mid = m["method_id"]
        live_tuples = _method_tuples_for(mid)
        out.append({
            "id": mid,
            "name": " → ".join(m.get("name", [])) or "Custom method",
            "description": m.get("description", ""),
            "source": "custom",
            "installed": len(live_tuples) > 0,
            "category_count": len(live_tuples),
            "unit": m.get("unit", ""),
            "factor_source": CUSTOM_FACTOR_SOURCE,
        })
    return out


def list_library() -> list[dict]:
    """Return the combined library: bundled + downloadable + custom entries."""
    ei_version = detect_ecoinvent_version()
    downloadable = []
    for entry in _load_registry():
        installed = is_installed(entry["id"])
        size_mb = entry.get("file_size_mb")
        resolved_variant = None
        if entry.get("installer") == "bw2package" and ei_version:
            variant = (entry.get("variants") or {}).get(ei_version)
            if variant:
                size_mb = variant.get("file_size_mb")
                resolved_variant = ei_version
        downloadable.append({
            "id": entry["id"],
            "name": entry["name"],
            "description": entry.get("description", ""),
            "long_description": entry.get("long_description", ""),
            "source": "downloadable",
            "installed": installed,
            "category_count": len(_live_tuples(entry)) if installed else None,
            # False for tuples this app did not install (a bw2setup project): no Uninstall.
            "removable": len(_method_tuples_for(entry["id"])) > 0 if installed else None,
            "size_mb": size_mb,
            "source_url": entry.get("source_url"),
            "citation": entry.get("citation"),
            "installer": entry.get("installer"),
            "notes": entry.get("notes"),
            "detected_ei_version": resolved_variant,
            "available_variants": sorted((entry.get("variants") or {}).keys())
                if entry.get("installer") == "bw2package" else None,
            "offline": entry.get("installer") == "bundled_ef",
            "factor_source": BUNDLED_FACTOR_SOURCE if entry.get("installer") == "bundled_ef"
                else entry.get("factor_source"),
        })
    return _bundled_families() + downloadable + _custom_entries() + _ecoinvent_file_entries()


# ── High-level entry used by the API router ──────────────────────────────────


def install_method(
    method_id: str,
    ecoinvent_version: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> InstallResult:
    entry = _registry_entry(method_id)
    if entry is None:
        raise InstallError(f"Unknown method id: {method_id!r}")
    if is_installed(method_id):
        raise InstallError(f"{entry['name']} is already installed in this project.")
    installer = entry.get("installer")
    if installer == "bw2package":
        return install_bw2package(entry, ecoinvent_version=ecoinvent_version, on_progress=on_progress)
    if installer == "pip":
        return install_pip(entry, on_progress=on_progress)
    if installer == "bundled_ef":
        return install_bundled_ef(entry, on_progress=on_progress)
    raise InstallError(f"Unsupported installer: {installer!r}")
