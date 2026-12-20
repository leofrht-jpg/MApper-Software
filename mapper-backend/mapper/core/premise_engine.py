# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Wrapper around the ``premise`` library for generating prospective LCI databases.

A single :class:`ProspectiveDBGenerator` instance targets one base ecoinvent
database and one IAM/SSP combo, generating a set of year slices in a single
``NewDatabase`` batch call — premise shares its technosphere work across years.

The premise encryption key (Fernet) is required by ``NewDatabase`` but is not
distributed with the package. It is loaded from, in order of precedence:

  1. ``PREMISE_KEY`` environment variable
  2. ``~/.premise/premise_key`` file (single line of text)

If neither is present, :class:`PremiseKeyMissingError` is raised with
instructions for the user.

premise is imported at module import, as before, but inside a guard: a
premise or wurst import that fails inside the frozen app must not stop the
backend from starting, and it must reach the user as its real error
(:func:`load_premise`). wurst turns a failed import of its Brightway extractor
into ``extract_brightway2_databases = None``, which premise 2.1.3 then called
and reported only as "'NoneType' object is not callable" (Windows, 0.5.1).

The import stays EARLY on purpose: premise configures logging when it loads
(``disable_existing_loggers=True`` and a root ``unlinked.log`` handler), and
``log_config.configure_logging`` undoes that for MApper, which only works if
premise was imported first. premise configures logging again during a run, so
:meth:`ProspectiveDBGenerator.generate` re-enables MApper's loggers when it ends.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import logging
import os
import re
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Literal, Mapping

import platformdirs
import yaml


logger = logging.getLogger(__name__)


# ── Premise key resolution ────────────────────────────────────────────────────


class PremiseKeyMissingError(RuntimeError):
    """Raised when neither env var nor config file provides the premise key."""


PREMISE_KEY_ENV = "PREMISE_KEY"
PREMISE_KEY_FILE = Path.home() / ".premise" / "premise_key"
PREMISE_KEY_HELP = (
    "Premise key not configured. Get one from romain.sacchi@psi.ch, then either "
    f"set the {PREMISE_KEY_ENV} environment variable or write the key to "
    f"{PREMISE_KEY_FILE}."
)


def load_premise_key() -> bytes:
    """Return the premise Fernet key, or raise :class:`PremiseKeyMissingError`."""
    env = os.environ.get(PREMISE_KEY_ENV, "").strip()
    if env:
        return env.encode("utf-8")
    if PREMISE_KEY_FILE.is_file():
        try:
            text = PREMISE_KEY_FILE.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise PremiseKeyMissingError(
                f"Could not read {PREMISE_KEY_FILE}: {exc}. {PREMISE_KEY_HELP}"
            ) from exc
        if text:
            return text.encode("utf-8")
    raise PremiseKeyMissingError(PREMISE_KEY_HELP)


def premise_key_available() -> bool:
    """Cheap probe for the UI — doesn't raise."""
    try:
        load_premise_key()
        return True
    except PremiseKeyMissingError:
        return False


# ── Loading premise ──────────────────────────────────────────────────────────


class PremiseUnavailableError(RuntimeError):
    """premise, or the wurst Brightway extractor it relies on, cannot be imported."""


#: Set by tests to a stand-in for premise's ``NewDatabase``. ``None`` means
#: "load the real one through :func:`load_premise`".
NewDatabase: Any = None


def premise_version() -> str:
    """Installed premise version, read from package metadata (no import)."""
    try:
        return importlib.metadata.version("premise")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def load_premise() -> Any:
    """Import premise and return ``NewDatabase``, or raise with the real cause.

    Checks the wurst extractor premise reads the base database with. If wurst
    left it as ``None`` (its own ``except ImportError`` fallback), the module is
    imported again so the ImportError that caused it is reported verbatim.
    """
    try:
        new_database = importlib.import_module("premise.new_database")
        importlib.import_module("premise.clean_datasets")
    except Exception as exc:  # noqa: BLE001 (any import failure is reported as is)
        raise PremiseUnavailableError(
            f"premise {premise_version()} could not be loaded: {type(exc).__name__}: {exc}"
        ) from exc

    import wurst

    if getattr(wurst, "extract_brightway2_databases", None) is None:
        try:
            importlib.import_module("wurst.brightway.extract_database")
        except Exception as exc:  # noqa: BLE001
            raise PremiseUnavailableError(
                "premise cannot read Brightway databases: wurst's Brightway extractor "
                f"failed to import ({type(exc).__name__}: {exc})"
            ) from exc
        raise PremiseUnavailableError(
            "premise cannot read Brightway databases: wurst.extract_brightway2_databases "
            "is None although wurst.brightway.extract_database imports"
        )
    return new_database.NewDatabase


def _import_premise_early() -> None:
    """Import premise now (see the module docstring); a failure is not raised
    here but again, with its cause, by :func:`load_premise` when a run starts."""
    try:
        importlib.import_module("premise.new_database")
        importlib.import_module("premise.clean_datasets")
    except Exception:  # noqa: BLE001 (reported by load_premise)
        pass


_import_premise_early()


def premise_import_report() -> tuple[bool, str]:
    """Import premise and the chain it needs; ``(ok, text)`` for the self-check.

    Used by ``desktop_entry.py --self-check-premise`` in the release workflow,
    so a frozen build that cannot run pLCA fails the build instead of a user.
    """
    lines = []
    for mod in (
        "wurst",
        "wurst.brightway.extract_database",
        "wurst.brightway.write_database",
        "bw2data",
        "bw2io",
        "premise",
        "premise.new_database",
        "premise.clean_datasets",
        "premise.data_collection",
        "premise.scenario_downloader",
    ):
        try:
            importlib.import_module(mod)
            lines.append(f"ok   {mod}")
        except Exception:  # noqa: BLE001
            lines.append(f"FAIL {mod}\n{traceback.format_exc()}")
            return False, "\n".join(lines)
    try:
        load_premise()
        versions = supported_ecoinvent_versions()
    except Exception:  # noqa: BLE001
        lines.append(f"FAIL load_premise\n{traceback.format_exc()}")
        return False, "\n".join(lines)
    lines.append(
        f"ok   premise {premise_version()}, ecoinvent {', '.join(versions)}"
    )
    return True, "\n".join(lines)


# ── ecoinvent version of the base database ───────────────────────────────────


@lru_cache(maxsize=1)
def _premise_constants() -> dict:
    """premise's ``iam_variables_mapping/constants.yaml``, read WITHOUT importing
    premise, so the version check works even when the import would fail."""
    spec = importlib.util.find_spec("premise")
    if spec is None or not spec.submodule_search_locations:
        raise PremiseUnavailableError("premise is not installed")
    for root in spec.submodule_search_locations:
        path = Path(root) / "iam_variables_mapping" / "constants.yaml"
        if path.is_file():
            with path.open(encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
    raise PremiseUnavailableError(
        "premise's constants.yaml (iam_variables_mapping) is missing from this installation"
    )


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("."))


def supported_ecoinvent_versions() -> list[str]:
    """ecoinvent versions the installed premise accepts, oldest first."""
    raw = _premise_constants().get("SUPPORTED_EI_VERSIONS") or []
    return sorted((str(v) for v in raw), key=_version_key)


def supported_range_text() -> str:
    versions = supported_ecoinvent_versions()
    return f"{versions[0]} to {versions[-1]}" if versions else "no ecoinvent version"


# ``ecoinvent-3.12-cutoff``, ``ecoinvent_3_11_cutoff``, ``ecoinvent 3.10.1 apos``.
_EI_NAME_VERSION = re.compile(
    r"ecoinvent[\s_-]*(\d+)[._-](\d+)(?:[._-](\d+))?(?![\d])", re.IGNORECASE
)
# Keys premise (2.4.9.2+) writes on the databases it exports.
_EI_METADATA_KEYS = ("ecoinvent_version", "ecoinvent version")


def detect_ecoinvent_version(
    base_db: str, metadata: Mapping[str, Any] | None = None
) -> tuple[str | None, str | None]:
    """Return ``(version, source)``; source is ``"metadata"`` or ``"name"``.

    Stored metadata wins. MApper's own ecoinvent import stores none, so for an
    imported release the version comes from its name
    (``ecoinvent-<version>-<system model>``). ``(None, None)`` when neither
    says; the caller must then refuse rather than guess.
    """
    for key in _EI_METADATA_KEYS:
        value = (metadata or {}).get(key)
        if value is not None and re.fullmatch(r"\d+\.\d+(?:\.\d+)?", str(value).strip()):
            return str(value).strip(), "metadata"
    m = _EI_NAME_VERSION.search(base_db)
    if m:
        major, minor, patch = m.groups()
        return (f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"), "name"
    return None, None


def check_ecoinvent_version(base_db: str, version: str | None) -> str:
    """Return ``version`` if premise supports it, else raise ``ValueError``."""
    pv = premise_version()
    if version is None:
        raise ValueError(
            f"Cannot tell which ecoinvent version '{base_db}' is: its name does not "
            "contain one (for example ecoinvent-3.12-cutoff) and it carries no "
            f"version metadata. premise {pv} supports ecoinvent {supported_range_text()}."
        )
    if version not in supported_ecoinvent_versions():
        raise ValueError(
            f"premise {pv} does not support ecoinvent {version} (base database "
            f"'{base_db}'). It supports ecoinvent {supported_range_text()}."
        )
    return version


# ── Scenario catalogue ────────────────────────────────────────────────────────

# IAM -> pathways premise can generate. premise 2.5 no longer ships IAM files:
# it downloads them, decrypted with the premise key, from one Zenodo record
# (premise.scenario_downloader.ZENODO_IAM_SCENARIO_RECORD_ID). This list is
# the intersection of that record's files and premise's SUPPORTED_PATHWAYS.
# Measured for premise 2.5.2, record 22227290 (35 files). The REMIND Base,
# PkBudg500 and PkBudg1150 pathways are no longer in it: REMIND's nearest
# baseline is NPi (current policies). GCAM and WITCH have no files there.
# tests/test_premise_engine.py fails when premise moves to another record, so
# an upgrade forces this list to be checked again.
IAM_SCENARIO_RECORD_ID = "22227290"

SSPS_BY_IAM: dict[str, list[str]] = {
    "remind": [
        "SSP1-NPi", "SSP1-PkBudg1000", "SSP1-PkBudg650",
        "SSP2-NDC", "SSP2-NPi", "SSP2-PkBudg1000", "SSP2-PkBudg650",
        "SSP3-rollBack",
    ],
    "remind-eu": [
        "SSP2-NDC", "SSP2-NPi", "SSP2-PkBudg1000", "SSP2-PkBudg650",
    ],
    "image": [
        "SSP1-L", "SSP1-M", "SSP1-VLLO",
        "SSP2-L", "SSP2-M", "SSP2-VLHO",
        "SSP3-H", "SSP5-H",
    ],
    "message": [
        "SSP1-L", "SSP2-L", "SSP2-LO", "SSP2-M", "SSP2-ML",
        "SSP3-H", "SSP4-LO", "SSP5-H", "SSP5-LO",
    ],
    "tiam-ucl": [
        "SSP2-RCP19", "SSP2-RCP26", "SSP2-RCP45",
    ],
}

# Canonical IAM identifiers as expected by premise's ``model`` parameter.
AVAILABLE_IAMS: list[str] = list(SSPS_BY_IAM)

# Flattened union, stable-ordered for backwards compatibility.
AVAILABLE_SSPS: list[str] = sorted({s for lst in SSPS_BY_IAM.values() for s in lst})

AVAILABLE_YEARS: list[int] = list(range(2025, 2101, 5))

ProgressCallback = Callable[[str, float], None]

ProspectiveMode = Literal["separate", "superstructure"]

# SDF files are stored per-project under the mapper user-data dir.
SDF_ROOT = Path(platformdirs.user_data_dir("mapper")) / "plca" / "sdf"

# premise downloads IAM files into the scenario "filepath" folder. Its default
# is inside the installed package, which is read-only or signed in the
# packaged app, so MApper gives it a per-user folder. Not project data.
IAM_FILES_DIR = Path(platformdirs.user_data_dir("mapper")) / "premise_iam"


def prospective_db_name(base_db: str, iam: str, ssp: str, year: int) -> str:
    """Canonical naming for a single-year prospective database."""
    return f"{base_db}_premise_{iam.lower()}_{ssp.lower()}_{year}"


def superstructure_db_name(base_db: str, iam: str, ssp: str, years: list[int]) -> str:
    """Canonical naming for a superstructure database spanning multiple years."""
    ys = sorted(set(years))
    span = f"{ys[0]}-{ys[-1]}" if len(ys) > 1 else str(ys[0])
    return f"{base_db}_premise_{iam.lower()}_{ssp.lower()}_superstructure_{span}"


@dataclass
class GenerationResult:
    """Outcome of a :meth:`ProspectiveDBGenerator.generate` call."""

    mode: ProspectiveMode
    names: list[str]            # separate: one per year; superstructure: single name
    scenarios: list[dict] = field(default_factory=list)  # [{iam, ssp, year}, ...]
    sdf_path: str | None = None  # superstructure only — absolute path to the SDF file
    # Populated when the caller requested ``superstructure`` but premise failed
    # to write the superstructure workbook and we fell back to separate mode.
    fallback_warning: str | None = None


class ProspectiveDBGenerator:
    """Generate prospective ecoinvent databases via premise.

    ``on_progress`` receives ``(stage: str, pct: float 0..1)``.
    """

    def __init__(
        self,
        base_db: str,
        iam: str,
        ssp: str,
        years: list[int],
        source_version: str | None = None,
        system_model: str = "cutoff",
        mode: ProspectiveMode = "separate",
        sdf_dir: Path | None = None,
        on_progress: ProgressCallback | None = None,
        iam_dir: Path | None = None,
    ) -> None:
        iam_l = iam.lower()
        if iam_l not in AVAILABLE_IAMS:
            raise ValueError(f"IAM {iam!r} not supported; choose from {AVAILABLE_IAMS}")
        valid_ssps = SSPS_BY_IAM.get(iam_l, AVAILABLE_SSPS)
        if ssp not in valid_ssps:
            raise ValueError(f"SSP {ssp!r} not supported for IAM {iam!r}; choose from {valid_ssps}")
        if not years:
            raise ValueError("At least one target year is required")
        for y in years:
            if y not in AVAILABLE_YEARS:
                raise ValueError(f"Year {y} not in supported set {AVAILABLE_YEARS}")
        if mode not in ("separate", "superstructure"):
            raise ValueError(f"mode must be 'separate' or 'superstructure', got {mode!r}")
        if mode == "superstructure" and len(set(years)) < 2:
            raise ValueError("Superstructure mode requires at least two target years")

        # Never default the version: premise transforms by version-specific
        # mappings, and 0.5.1 handed every base database to premise as 3.10.
        if source_version is None:
            source_version, _ = detect_ecoinvent_version(base_db)
        check_ecoinvent_version(base_db, source_version)

        self.base_db = base_db
        self.iam = iam_l
        self.ssp = ssp
        self.years = sorted(set(years))
        self.source_version = source_version
        self.system_model = system_model
        self.mode: ProspectiveMode = mode
        self.sdf_dir = sdf_dir or SDF_ROOT
        self.iam_dir = iam_dir or IAM_FILES_DIR
        self._cb = on_progress

    def _emit(self, stage: str, pct: float) -> None:
        if self._cb is not None:
            try:
                self._cb(stage, max(0.0, min(1.0, pct)))
            except BaseException as exc:  # noqa: BLE001
                # Callback exceptions are normally swallowed (UI-side
                # bookkeeping shouldn't crash a 30-minute premise run), but
                # cancellation is a deliberate signal — re-raise so the
                # worker thread can unwind cleanly. Detected by class name
                # to avoid coupling this module to mapper.api.tasks.
                if type(exc).__name__ == "CancelledOperation":
                    raise
                # other callback errors stay swallowed

    def generate(self) -> GenerationResult:
        """Run premise for every configured year and write the result(s) to Brightway.

        Raises :class:`PremiseKeyMissingError` if the key is not configured.
        """
        import contextlib
        import sys

        from mapper.core.prospective_writes import LogLines

        out = LogLines(_log_premise, original=sys.__stdout__)
        err = LogLines(_log_premise, original=sys.__stderr__)
        try:
            # premise's and bw2data's own progress lines go to mapper.log with
            # timestamps, so a slow run can be read stage by stage afterwards.
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return self._generate()
        finally:
            out.close_devnull()
            err.close_devnull()
            # premise reconfigures logging during a run and disables every
            # existing logger, MApper's too; the caller logs a failure next.
            from mapper.core.log_config import reenable_mapper_loggers

            reenable_mapper_loggers()

    def _write_progress(self, names: list[str]) -> dict:
        """Progress hooks for the write of ``names``: one stage per database
        ("Writing 2035"), the preparation of the next one in between, and a
        stage while the write waits for another Brightway write to finish."""
        n = len(names)

        def pct(i: int, part: float) -> float:
            return 0.8 + 0.19 * (i + part) / n

        def on_start(name: str) -> None:
            from mapper.core.brightway_lock import set_detail

            label = _writing(name)
            set_detail(label.lower())
            self._emit(label, pct(names.index(name), 0.5))

        def on_end(name: str) -> None:
            i = names.index(name)
            if i + 1 < n:
                self._emit(_preparing(names[i + 1]), pct(i + 1, 0.0))

        def on_wait(holder: dict | None) -> None:
            from mapper.core.brightway_lock import SEARCH_INDEX

            # The background search index gives way within a moment: not a wait
            # worth a stage (it showed as "Waiting ... 0 s" in the real app).
            if (holder or {}).get("what") == SEARCH_INDEX:
                return
            self._emit(waiting_stage(holder), 0.8)

        def on_acquired() -> None:  # after a wait, preparation starts now
            self._emit(_preparing(names[0]), 0.8)

        return {"on_start": on_start, "on_end": on_end, "on_wait": on_wait, "on_acquired": on_acquired}

    def _generate(self) -> GenerationResult:
        key = load_premise_key()

        self._emit(STAGE_SETUP, 0.02)
        new_database = NewDatabase if NewDatabase is not None else load_premise()
        self.iam_dir.mkdir(parents=True, exist_ok=True)
        scenarios = [
            {
                "model": self.iam,
                "pathway": self.ssp,
                "year": year,
                "filepath": str(self.iam_dir),
            }
            for year in self.years
        ]
        t0 = time.time()
        logger.info(
            "premise %s: %s (ecoinvent %s, %s) %s %s %s, %s mode",
            premise_version(), self.base_db, self.source_version, self.system_model,
            self.iam, self.ssp, self.years, self.mode,
        )
        _log_stage(_start_line())
        ndb = new_database(
            scenarios=scenarios,
            source_db=self.base_db,
            source_version=self.source_version,
            key=key,
            system_model=self.system_model,
            quiet=True,
            # premise 2.5 defaults: reports go to <cwd>/export (unwanted, and
            # slow), and imported inventories now keep their uncertainty.
            # Keep 0.5.1's behaviour on both.
            generate_reports=False,
            keep_imports_uncertainty=False,
        )
        _log_stage(f"pLCA stage: setup done at {time.time() - t0:.1f} s")
        self._emit(STAGE_CALCULATIONS, 0.2)
        ndb.update()
        t_update = time.time()
        _log_stage(f"pLCA stage: update done at {t_update - t0:.1f} s ({len(self.years)} year(s))")

        scenarios_meta = [
            {"iam": self.iam, "ssp": self.ssp, "year": y} for y in self.years
        ]

        if self.mode == "superstructure":
            db_name = superstructure_db_name(self.base_db, self.iam, self.ssp, self.years)
            self.sdf_dir.mkdir(parents=True, exist_ok=True)
            self._emit("Preparing the superstructure database", 0.8)
            try:
                with _timed_writes([db_name], t_update, self._write_progress([db_name])):
                    ndb.write_superstructure_db_to_brightway(
                        name=db_name,
                        filepath=str(self.sdf_dir),
                        file_format="excel",
                    )
            except Exception as exc:
                # Known edge cases in premise's superstructure export path
                # (e.g. missing biosphere flow lookups on ecoinvent 3.10)
                # shouldn't block the user — the per-year databases produced
                # by ``ndb.update()`` are still valid. Fall back to writing
                # them as separate databases and surface a warning.
                tb = traceback.format_exc()
                logger.warning(
                    "premise write_superstructure_db_to_brightway failed; "
                    "falling back to separate databases.\n%s",
                    tb,
                )
                self._emit("Superstructure failed, writing separate databases", 0.8)
                fallback_warning = (
                    "Superstructure generation failed. Falling back to separate "
                    f"databases. Error: {exc}"
                )
                names = [
                    prospective_db_name(self.base_db, self.iam, self.ssp, year)
                    for year in self.years
                ]
                with _timed_writes(names, time.time(), self._write_progress(names)):
                    ndb.write_db_to_brightway(name=names)
                _log_stage(f"pLCA stage: done (fallback) at {time.time() - t0:.1f} s")
                self._emit(STAGE_DONE, 1.0)
                return GenerationResult(
                    mode="separate",
                    names=names,
                    scenarios=scenarios_meta,
                    fallback_warning=fallback_warning,
                )
            sdf_path = self.sdf_dir / f"scenario_diff_{db_name}.xlsx"
            _log_stage(f"pLCA stage: done at {time.time() - t0:.1f} s")
            self._emit(STAGE_DONE, 1.0)
            return GenerationResult(
                mode="superstructure",
                names=[db_name],
                scenarios=scenarios_meta,
                sdf_path=str(sdf_path),
            )

        names = [
            prospective_db_name(self.base_db, self.iam, self.ssp, year)
            for year in self.years
        ]
        self._emit(_preparing(names[0]), 0.8)
        with _timed_writes(names, t_update, self._write_progress(names)):
            ndb.write_db_to_brightway(name=names)
        _log_stage(f"pLCA stage: done at {time.time() - t0:.1f} s")
        self._emit(STAGE_DONE, 1.0)
        return GenerationResult(mode="separate", names=names, scenarios=scenarios_meta)


#: Stage labels sent on the pLCA progress socket. premise transforms every year
#: in one pass, so the calculations are one stage, not one per year.
STAGE_SETUP = "Setup"
STAGE_CALCULATIONS = "Calculations (all years)"
STAGE_DONE = "Done"


def _year_of(name: str) -> str:
    tail = name.rsplit("_", 1)[-1]
    return tail if tail.isdigit() else "the superstructure database"


def _writing(name: str) -> str:
    return f"Writing {_year_of(name)}"


def _preparing(name: str) -> str:
    return f"Preparing {_year_of(name)}"


def waiting_stage(holder: dict | None) -> str:
    """The stage shown while a pLCA write waits for another Brightway write."""
    from mapper.core.brightway_lock import describe

    return f"Waiting for {describe(holder)} to finish"


def _log_stage(message: str) -> None:
    """INFO line in mapper.log. premise disables MApper's loggers mid-run
    (log_config.reenable_mapper_loggers), so re-enable them first."""
    from mapper.core.log_config import reenable_mapper_loggers

    reenable_mapper_loggers()
    logger.info(message)


_premise_log = logging.getLogger("mapper.premise_output")


def _log_premise(line: str) -> None:
    from mapper.core.log_config import reenable_mapper_loggers

    reenable_mapper_loggers()
    _premise_log.info(line)


def _start_line() -> str:
    try:
        import bw2data

        from mapper.core.prospective_writes import project_size

        n, size = project_size(bw2data.projects.dir)
        size_txt = f"{size / 1e9:.2f} GB" if size is not None else "unknown"
        return f"pLCA stage: start, {n} databases in the project, lci SQLite file {size_txt}"
    except Exception:  # noqa: BLE001
        return "pLCA stage: start (project size unknown)"


@contextmanager
def _timed_writes(names: list[str], since: float, hooks: dict | None = None):
    """premise's Brightway write of ``names`` made lean (prospective_writes),
    with one mapper.log line per database: export preparation (from ``since``
    or the end of the previous database's write to the start of this one),
    SQLite write, index rebuild, process, search index, total."""
    from mapper.core.brightway_lock import brightway_write
    from mapper.core.prospective_writes import lean_writes

    hooks = hooks or {}
    with brightway_write("pLCA generation", on_wait=hooks.get("on_wait")), \
            lean_writes(names, hooks.get("on_start"), hooks.get("on_end")) as stages:
        if hooks.get("on_acquired"):
            hooks["on_acquired"]()
        try:
            yield stages
        finally:
            prev_end = since
            for name in names:
                st = stages[name]
                if st.started_at is None:
                    _log_stage(f"pLCA write {name}: not written")
                    continue
                _log_stage(st.line(st.started_at - prev_end))
                prev_end = st.started_at + st.total


def clear_premise_cache() -> None:
    try:
        importlib.import_module("premise.utils").clear_cache()
    except Exception:
        pass
