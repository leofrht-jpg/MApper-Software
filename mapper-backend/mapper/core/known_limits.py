# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Known limits of the bundled LCIA methods and of ecoinvent 3.10.

Three notices, decided here and nowhere else (picker, runs and exports all ask
``limits_for``), from the project's data:

* **Older factors.** The method carries bw2io's ecoinvent 3.9 file in its
  metadata and the database is ecoinvent 3.10 or later. Shown for the indicators
  whose scores were measured to differ from ecoinvent's own file by more than 1%
  for more than a tenth of the activities (EF), and for the toxicity indicators
  of ReCiPe and CML.
* **Biogenic CO2.** The method has a positive factor for "Carbon dioxide,
  non-fossil" to air and no negative one for "Carbon dioxide, in air". A method
  that counts both on purpose (EF v3.1 EN15804) gets no notice.
* **Coke error.** ecoinvent 3.10 reports the Cobalt II and Anthracene that coke
  production emits to air about a million and 200,000 times too high (fixed in
  3.10.1). The wrong amounts are at least 4.5e-4 kg per unit of product and the
  right ones at most 2.7e-6, so one threshold separates them. premise databases
  carry the same error, without the Anthracene. Affected are the methods with a
  factor for a flow that is wrong in that database.

Notices only: nothing here changes a factor, a database or a score, and nothing
here may fail a run or an export, so ``limits_for`` never raises.

The project is read once (processed arrays, not pickled rows) and kept until its
databases or methods change.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from mapper.models.limit_schemas import KnownLimit

log = logging.getLogger(__name__)

Method = tuple[str, ...]

OLDER_FACTORS = "older_lcia_factors"
BIOGENIC = "biogenic_co2_not_credited"
COKE = "coke_error_ecoinvent_310"
COKE_CARCINOGENIC = "coke_error_carcinogenic"

MESSAGES = {
    OLDER_FACTORS: (
        "These indicators use factors made for ecoinvent 3.9. ecoinvent's own file for your "
        "version can give different results, higher or lower. You can install it in the Method Library."),
    BIOGENIC: (
        "This method counts biogenic CO2 as an emission without crediting its uptake from air, "
        "so scores can be too high."),
    COKE: (
        "ecoinvent 3.10 has a known error in coke production that makes toxicity and ecotoxicity "
        "scores too high. ecoinvent fixed it in 3.10.1."),
    COKE_CARCINOGENIC: (
        "ecoinvent 3.10 has a known error in coke production. With ecoinvent's own LCIA file, "
        "carcinogenic toxicity can be many times too high. ecoinvent fixed the error in 3.10.1."),
}

# ── Rules ───────────────────────────────────────────────────────────────────

_EF_DIFFERENT = re.compile(
    r"(human toxicity: carcinogenic(, (inorganics|organics|metals))?"
    r"|ecotoxicity: freshwater(, (inorganics|organics))?"
    r"|eutrophication: marine)( no LT)?")


def differs_from_ecoinvent_file(method: Sequence[str]) -> bool:
    """Whether a BUNDLED method's indicator is one the older factors notice is for."""
    family, rest = method[0], method[1:]
    if family.startswith("EF v3."):
        return bool(rest) and _EF_DIFFERENT.fullmatch(rest[0]) is not None
    if family.startswith(("ReCiPe", "CML")):
        return any("toxicity" in part for part in rest)
    return False


_COKE = "coke production"
#: kg to air per unit of coke product: far above every right amount, far below every wrong one.
_COKE_WRONG = 1e-4
_COKE_FLOWS = ("Cobalt II", "Anthracene")
_RELEASE, _UPTAKE = "Carbon dioxide, non-fossil", "Carbon dioxide, in air"
#: MApper's tag on the methods it installs from ecoinvent's own file.
_ECOINVENT_FILE = re.compile(r"\[ecoinvent [\d.]+ LCIA\]")
#: Flows a database must use that 3.9 did not have, to be read as newer.
_MIN_NEW_FLOWS = 10


@lru_cache(maxsize=1)
def _ecoinvent_39_flows() -> frozenset[str]:
    import bw2io

    for path in Path(bw2io.__file__).parent.glob("data/**/ecoinvent elementary flows 3.9.xml"):
        text = path.read_text(encoding="utf-8")
        return frozenset(re.findall(r'elementaryExchange id="([0-9a-f-]{36})"', text))
    return frozenset()


#: Indirection for the tests, whose flows have made-up codes.
flows_of_ecoinvent_39 = _ecoinvent_39_flows


# ── Reading the project ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class ProjectLimits:
    older: frozenset[Method] = frozenset()
    biogenic: frozenset[Method] = frozenset()
    #: Databases that are ecoinvent 3.10 or later, or generated from it.
    newer: frozenset[str] = frozenset()
    #: Database with the coke error -> methods with a factor for a wrong flow.
    coke: dict[str, frozenset[Method]] = field(default_factory=dict)
    #: The same, for the carcinogenic indicators of ecoinvent's own file and Anthracene.
    coke_carcinogenic: dict[str, frozenset[Method]] = field(default_factory=dict)
    depends: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _biosphere_flows(bd) -> tuple[dict[str, dict[int, str]], set[str]]:
    """``{flow name: {id: code}}`` for the flows to air (and the uptake) the rules read."""
    from bw2data.backends.peewee import ActivityDataset as AD

    from mapper.core.flow_characterisation import biosphere_databases

    dbs = biosphere_databases(bd)
    wanted: dict[str, dict[int, str]] = {n: {} for n in (*_COKE_FLOWS, _RELEASE, _UPTAKE)}
    for row in AD.select(AD.database, AD.code, AD.name, AD.data).where(
            AD.database.in_(dbs), AD.name.in_(list(wanted))):
        categories = tuple((row.data or {}).get("categories") or ())
        if row.name != _UPTAKE and categories[:1] != ("air",):
            continue
        key = (row.database, row.code)
        if key in bd.mapping:
            wanted[row.name][bd.mapping[key]] = row.code
    return wanted, set(dbs)


def _factors(bd, method: Method, ids: set[int]) -> dict[int, float]:
    """The method's factors for ``ids``, from its processed array."""
    path = Path(bd.Method(method).filepath_processed())
    if path.is_file():
        arr = np.load(path)
        hit = arr[np.isin(arr["flow"], list(ids))]
        return {int(f): float(a) for f, a in zip(hit["flow"], hit["amount"])}
    # Not processed yet: the rows as written, ``((database, code), factor)``.
    out = {}
    for key, factor, *_ in bd.Method(method).load():
        key = tuple(key) if isinstance(key, list) else key
        flow = bd.mapping[key] if key in bd.mapping else key
        if flow in ids:
            out[int(flow)] = float(factor["amount"] if isinstance(factor, dict) else factor)
    return out


def _biosphere_rows(bd, name: str):
    """``(flow ids, activity ids, amounts)`` of a database's biosphere exchanges.

    From the processed array. A database edited since it was processed is read
    row by row instead: processing it here would write to the project."""
    from bw2data.backends.peewee import ExchangeDataset as ED
    from bw2data.utils import TYPE_DICTIONARY

    path = Path(bd.Database(name).filepath_processed())
    if path.is_file() and not bd.databases[name].get("dirty"):
        arr = np.load(path)
        arr = arr[arr["type"] == TYPE_DICTIONARY["biosphere"]]
        return arr["input"], arr["output"], arr["amount"]
    rows = [
        (bd.mapping[(r.input_database, r.input_code)], bd.mapping[(name, r.output_code)],
         float(r.data.get("amount") or 0.0))
        for r in ED.select(ED.input_database, ED.input_code, ED.output_code, ED.data).where(
            ED.output_database == name, ED.type == "biosphere")
        if (r.input_database, r.input_code) in bd.mapping and (name, r.output_code) in bd.mapping]
    flow, activity, amount = zip(*rows) if rows else ((), (), ())
    return np.array(flow, dtype=int), np.array(activity, dtype=int), np.array(amount, dtype=float)


def _names_310_or_later(bd, project: str, name: str) -> bool:
    """Last resort: the version in the metadata or in the name, of the database
    or of the one it was generated from."""
    from mapper.core.premise_engine import detect_ecoinvent_version
    from mapper.core.prospective_links import base_db_for

    for candidate in (name, base_db_for(project, name)):
        if not candidate:
            continue
        meta = dict(bd.databases[candidate]) if candidate in bd.databases else None
        version, _source = detect_ecoinvent_version(candidate, meta)
        if version:
            return tuple(int(p) for p in version.split(".")[:2]) >= (3, 10)
    return False


def _compute(bd) -> ProjectLimits:
    from bw2data.backends.peewee import ActivityDataset as AD

    from mapper.core.method_provenance import BW2IO_BUNDLED_FILENAME

    project = str(bd.projects.current)
    flows, biosphere = _biosphere_flows(bd)
    release, uptake = set(flows[_RELEASE]), set(flows[_UPTAKE])
    coke_ids = {n: set(flows[n]) for n in _COKE_FLOWS}
    every = set().union(release, uptake, *coke_ids.values())

    older, biogenic = set(), set()
    coke_factors: dict[Method, set[int]] = {}
    for m in list(bd.methods):
        method = tuple(m)
        if (str(bd.methods[m].get("filename") or "") == BW2IO_BUNDLED_FILENAME
                and differs_from_ecoinvent_file(method)):
            older.add(method)
        cf = _factors(bd, m, every)
        if (any(cf.get(i, 0) > 0 for i in release)
                and not any(cf.get(i, 0) < 0 for i in uptake)):
            biogenic.add(method)
        coke_factors[method] = {i for ids in coke_ids.values() for i in ids if cf.get(i)}

    # Large emissions first (arrays only), then the names of the few datasets behind them.
    known = flows_of_ecoinvent_39()
    codes = {bd.mapping[k]: k[1] for k in _keys_of(bd, biosphere)}
    suspects: dict[str, list[tuple[int, int]]] = {}
    newer, unsure = set(), []
    for name in list(bd.databases):
        if name in biosphere:
            continue
        flow, activity, amount = _biosphere_rows(bd, name)
        big = np.isin(flow, list(set().union(*coke_ids.values()))) & (amount > _COKE_WRONG)
        suspects[name] = [(int(f), int(a)) for f, a in zip(flow[big], activity[big])]
        new = sum(1 for i in np.unique(flow).tolist() if i in codes and codes[i] not in known)
        if known and new >= _MIN_NEW_FLOWS:
            newer.add(name)
        else:
            unsure.append(name)

    ids = {a for rows in suspects.values() for _f, a in rows}
    keys = {v: k for k, v in bd.mapping.items() if v in ids} if ids else {}
    coke, carcinogenic = {}, {}
    for name, rows in suspects.items():
        wanted = {keys[a][1] for _f, a in rows if a in keys}
        is_coke = {r.code for r in AD.select(AD.code, AD.name).where(
            AD.database == name, AD.code.in_(list(wanted))) if r.name.startswith(_COKE)} if wanted else set()
        wrong = {f for f, a in rows if a in keys and keys[a][1] in is_coke}
        if not wrong:
            continue
        newer.add(name)
        anthracene = wrong & coke_ids["Anthracene"]
        strong = {m for m, has in coke_factors.items() if has & anthracene
                  and _ECOINVENT_FILE.match(m[0]) and _is_carcinogenic(m)}
        coke[name] = frozenset(m for m, has in coke_factors.items() if has & wrong) - strong
        carcinogenic[name] = frozenset(strong)
    newer |= {n for n in unsure if n not in newer and _names_310_or_later(bd, project, n)}

    return ProjectLimits(
        older=frozenset(older), biogenic=frozenset(biogenic), newer=frozenset(newer),
        coke=coke, coke_carcinogenic=carcinogenic,
        depends={n: tuple(bd.databases[n].get("depends") or ()) for n in bd.databases})


def _is_carcinogenic(method: Method) -> bool:
    text = " ".join(method[1:])
    return "carcinogenic" in text and "non-carcinogenic" not in text


def _keys_of(bd, databases: set[str]):
    return [k for k in bd.mapping if isinstance(k, tuple) and k[0] in databases]


# ── Cache ───────────────────────────────────────────────────────────────────

_lock = threading.Lock()
_cached: tuple[tuple, ProjectLimits] | None = None


def clear_cache() -> None:
    global _cached
    _cached = None


def _state(bd) -> tuple:
    """Changes when a database or a method of the project does."""
    from mapper.core.flow_characterisation import _methods_fingerprint

    dbs = tuple(sorted(
        (n, str(m.get("modified")), str(m.get("number"))) for n, m in bd.databases.items()))
    return (str(bd.projects.dir), _methods_fingerprint(bd), dbs)


def _project_limits() -> ProjectLimits:
    import bw2data as bd

    global _cached
    with _lock:
        state = _state(bd)
        if _cached is None or _cached[0] != state:
            limits = _compute(bd)
            if _state(bd) != state:  # the project moved while it was read
                return limits
            _cached = (state, limits)
        return _cached[1]


# ── The one question every surface asks ─────────────────────────────────────

def limits_for(
    methods: Iterable[Sequence[str]] | None = None, databases: Iterable[str] | None = None,
) -> list[KnownLimit]:
    """The notices for ``methods`` on ``databases`` (each None: all of the project's).

    A database brings the ones it links to. Never raises."""
    try:
        limits = _project_limits()
        used = _with_dependencies(limits, databases)
        chosen = None if methods is None else list(dict.fromkeys(tuple(m) for m in methods))

        def affected(found: Iterable[Method]) -> list[list[str]]:
            found = set(found)
            return [list(m) for m in (sorted(found) if chosen is None else chosen) if m in found]

        out: list[KnownLimit] = []
        if used & limits.newer and (hit := affected(limits.older)):
            out.append(KnownLimit(code="older_lcia_factors", message=MESSAGES[OLDER_FACTORS], methods=hit))
        if hit := affected(limits.biogenic):
            out.append(KnownLimit(code="biogenic_co2_not_credited", message=MESSAGES[BIOGENIC], methods=hit))
        names = sorted(used & set(limits.coke))
        if hit := affected(m for n in names for m in limits.coke[n]):
            out.append(KnownLimit(code="coke_error_ecoinvent_310", message=MESSAGES[COKE],
                                  methods=hit, databases=names))
        names = [n for n in names if limits.coke_carcinogenic[n]]
        if hit := affected(m for n in names for m in limits.coke_carcinogenic[n]):
            out.append(KnownLimit(code="coke_error_carcinogenic", message=MESSAGES[COKE_CARCINOGENIC],
                                  methods=hit, databases=names))
        return out
    except Exception:  # noqa: BLE001 - a notice never fails a run or an export
        log.warning("Known limits could not be checked", exc_info=True)
        return []


def _with_dependencies(limits: ProjectLimits, databases: Iterable[str] | None) -> set[str]:
    if databases is None:
        return set(limits.depends)
    seen, todo = set(), [d for d in databases if d]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(limits.depends.get(name, ()))
    return seen


def merge(groups: Iterable[Iterable[KnownLimit]]) -> list[KnownLimit]:
    """One notice per code, with the union of its methods and databases."""
    out: dict[str, KnownLimit] = {}
    for limit in (item for group in groups for item in group):
        have = out.setdefault(limit.code, KnownLimit(code=limit.code, message=limit.message))
        have.methods += [m for m in limit.methods if m not in have.methods]
        have.databases += [d for d in limit.databases if d not in have.databases]
    return list(out.values())


def recorded(results: Iterable) -> list[KnownLimit] | None:
    """The notices stored with ``results``; None when one of them has none on record."""
    groups = [getattr(r, "known_limits", None) for r in results]
    return None if not groups or any(g is None for g in groups) else merge(groups)
