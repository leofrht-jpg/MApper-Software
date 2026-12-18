# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""The ONE file-name rule for everything MApper exports.

    [DEMO_]<Kind>_<param>_<param>..._<Subject>_<YYYYMMDD-HHMM>.<ext>

- ``_`` separates fields; ``-`` joins words inside a field.
- Several subjects: ``First+N``; subsystems: ``First+Nsub``. Never a list.
- ASCII only. User text goes through :func:`slug`: transliterate what can be
  (``–`` and curly quotes become ``-``, ``ł`` -> ``l``, ``č`` -> ``c``), drop
  letters that cannot be (CJK), collapse ``-`` runs, trim ``-`` at the ends.
- A field is at most 40 characters, the whole name at most 120 with the
  extension. Only the subject is shortened to fit.
- Timestamp in LOCAL time on every export; blank templates have none
  (:func:`template_name`).

The frontend mirror is ``mapper-frontend/src/utils/exportName.ts``. Both are
checked against one fixture, ``mapper-backend/tests/fixtures/export_names.json``,
so the two can never drift apart.

Why ASCII: Starlette encodes response headers as Latin-1, so a
``Content-Disposition`` name holding an en dash raised ``UnicodeEncodeError``
and the export returned HTTP 500. :func:`content_disposition` also sends the
RFC 5987 ``filename*`` form, so the header cannot fail even if a caller passes
a raw name.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Iterable
from urllib.parse import quote

MAX_FIELD = 40
MAX_NAME = 120

#: Kind codes. Charts use ``FIG-<chart>`` and templates ``TPL-<artifact>``.
KINDS: dict[str, str] = {
    "LCA": "Static LCA result (LCA Calculator, single product Static, fleet Static)",
    "pLCA": "Prospective LCA result (single product Prospective, fleet Projected)",
    "LCA-vs-pLCA": "Static vs prospective in one file",
    "Items": "Multi-item comparison",
    "Contrib": "Contribution analysis, one year",
    "Trajectory": "Contribution analysis, multi-year",
    "MC": "Monte Carlo, single item or paired items",
    "DSM": "DSM simulation results, including subsystem results",
    "Cohorts": "DSM cohorts table",
    "MFA": "Material flows",
    "AESA": "AESA results",
    "AESA-config": "AESA configuration (round trip)",
    "BOM": "Archetype BOMs, one or many (round trip)",
    "Params": "Parameter table (round trip)",
    "Activities": "Database Explorer selection",
    "Authored": "Authored database (round trip)",
    "Bio-renamed": "Renamed biosphere flows after an import",
    "Slot": "DSM scenario slot data",
    "Project": "Project archive",
    "Logs": "Settings > Logs",
}

_PREFIXED_KIND = re.compile(r"^(FIG|TPL)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$")

# Letters NFKD leaves alone. Everything else with a base letter (é, å, č, ő)
# loses its combining mark in NFKD.
_EXTRA = {
    "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "ł": "l", "Ł": "L",
    "đ": "d", "Đ": "D", "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th", "ð": "d",
    "Ð": "D", "ı": "i",
}


def _is_kind(kind: str) -> bool:
    return kind in KINDS or bool(_PREFIXED_KIND.match(kind))


def _fold(text: str) -> str:
    out: list[str] = []
    for ch in unicodedata.normalize("NFKD", text or ""):
        if unicodedata.category(ch).startswith("M"):
            continue
        for c in _EXTRA.get(ch, ch):
            if c.isascii():
                out.append(c if (c.isalnum() or c == ".") else "-")
            elif unicodedata.category(c)[0] in "LN":
                continue  # a letter with no ASCII form (CJK, Cyrillic): dropped
            else:
                out.append("-")  # dashes, quotes, spaces: a word break
    return re.sub(r"-+", "-", "".join(out)).strip("-.")


def _cut(s: str, n: int) -> str:
    """At most ``n`` characters, cut on a ``-`` in the second half if any."""
    if len(s) <= n:
        return s
    head = s[:n]
    i = head.rfind("-")
    if i >= n // 2:
        head = head[:i]
    return head.strip("-.")


def slug(text: object, fallback: str = "unnamed", max_len: int = MAX_FIELD) -> str:
    """User text as one ASCII file-name field: ``[A-Za-z0-9.-]`` only."""
    s = _cut(_fold("" if text is None else str(text)), max_len)
    return s or fallback


def stamp(now: datetime | None = None) -> str:
    """``YYYYMMDD-HHMM`` in local time (when the user clicked)."""
    return (now or datetime.now()).strftime("%Y%m%d-%H%M")


def span(start: object, end: object) -> str | None:
    """``2025-2050``; one year alone when start == end; None when unknown."""
    if start in (None, "") and end in (None, ""):
        return None
    if start in (None, "") or end in (None, "") or str(start) == str(end):
        return str(start if start not in (None, "") else end)
    return f"{start}-{end}"


def method_count(n: int | None) -> str | None:
    return f"{n}m" if n else None


def scenario_tag(pairs: Iterable[tuple[object, object]]) -> str | None:
    """``REMIND-SSP2-NPi`` for one IAM/SSP pair, ``3lci`` for several."""
    seen = sorted({f"{str(iam or '').upper()} {ssp or ''}".strip() for iam, ssp in pairs} - {""})
    if not seen:
        return None
    return seen[0] if len(seen) == 1 else f"{len(seen)}lci"


def method_short(method: Iterable[str] | None) -> str | None:
    """A method's category (``climate change``), the field a reader looks for."""
    m = [str(x) for x in (method or [])]
    if not m:
        return None
    return m[1] if len(m) >= 2 else m[0]


def lci_pairs(project: str, databases: Iterable[str | None]) -> list[tuple[str, str]]:
    """(IAM, SSP) of each prospective database, read from the pLCA registry."""
    from mapper.core import plca_storage

    wanted = {d for d in databases if d}
    if not wanted:
        return []
    out = []
    for e in plca_storage.load_registry(project):
        if e.get("name") in wanted:
            out.append((e.get("iam") or "", e.get("ssp") or ""))
    return out


def year_span(years: Iterable[object]) -> str | None:
    ys = sorted({int(y) for y in years if y not in (None, "")})
    return span(ys[0], ys[-1]) if ys else None


def export_name(
    kind: str,
    subject: object,
    *,
    params: Iterable[object] = (),
    extra: int = 0,
    extra_subs: int = 0,
    ext: str,
    demo: bool = False,
    now: datetime | None = None,
    timestamp: bool = True,
    suffix: str = "",
    fallback: str = "unnamed",
) -> str:
    """Build an export file name. See the module docstring for the rule.

    ``params`` are written in order; ``None`` and empty ones are skipped.
    ``extra`` counts the other subjects (``+N``), ``extra_subs`` the
    subsystems (``+Nsub``). ``suffix`` goes after the timestamp, before the
    extension (``@2x`` for raster charts).
    """
    if not _is_kind(kind):
        raise ValueError(f"unknown export kind {kind!r}")
    ps = [slug(p, "") for p in params if p is not None and str(p) != ""]
    ps = [p for p in ps if p]
    subj = slug(subject, slug(fallback))
    tail = (f"+{extra}" if extra > 0 else "") + (f"+{extra_subs}sub" if extra_subs > 0 else "")
    ts = stamp(now) if timestamp else None
    ext = ext.lstrip(".")

    def build() -> str:
        fields = [kind, *ps, subj + tail] + ([ts] if ts else [])
        return ("DEMO_" if demo else "") + "_".join(fields) + suffix + "." + ext

    name = build()
    if len(name) > MAX_NAME:
        keep = max(1, len(subj) - (len(name) - MAX_NAME))
        subj = _cut(subj, keep) or subj[:keep]
        name = build()
    while len(name) > MAX_NAME and ps:
        i = max(range(len(ps)), key=lambda k: len(ps[k]))
        keep = max(1, len(ps[i]) - (len(name) - MAX_NAME))
        ps[i] = _cut(ps[i], keep) or ps[i][:keep]
        if len(ps[i]) <= 1 and len(build()) > MAX_NAME:
            ps.pop(i)
        name = build()
    return name


def template_name(artifact: str, subject: object, ext: str, *, demo: bool = False) -> str:
    """``[DEMO_]TPL-<artifact>_<Subject>.<ext>``: blank templates, no timestamp."""
    return export_name(
        f"TPL-{slug(artifact, 'template')}", subject, ext=ext, demo=demo,
        timestamp=False, fallback="MApper",
    )


def with_demo(name: str, demo: bool) -> str:
    """Add the ``DEMO_`` field once."""
    return f"DEMO_{name}" if demo and not name.startswith("DEMO_") else name


def content_disposition(name: str) -> str:
    """``attachment`` header with an ASCII ``filename`` and RFC 5987 ``filename*``.

    Every name built here is ASCII already; the ASCII fallback only guards a
    caller that passes a raw name, so the header can never raise again.
    """
    ascii_name = "".join(c if (c.isascii() and c.isprintable() and c not in '"\\') else "_" for c in name)
    encoded = quote(name, safe="!#$&+-.^_`|~")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"
