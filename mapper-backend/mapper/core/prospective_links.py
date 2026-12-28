# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""ONE decision, shared: which database does a BOM link resolve against when
the run targets a prospective (premise-generated) database?

Two code paths translate links to a prospective database and they had drifted
apart, which is how a crash reached the fleet:

  * ``api/lca.py:_translate_demand_to_database`` (single product) probed the
    target for the code and fell back to the source with a warning.
  * ``core/dsm_lca_engine.py:_rewrite_db`` (fleet) rewrote EVERY link's
    database unconditionally, with no existence check and no fallback.

The fleet version worked only because every BOM row pointed at base ecoinvent,
and premise preserves codes. The moment a row linked ``mapper-tailpipe`` --
whose codes exist in no premise database, because premise never generated a
variant of it -- the fleet path raised ``ActivityDataset ... does not exist``
and took the whole run down. Measured on MAp-test: 61/61 ecoinvent codes carry
over, 0/2 mapper-tailpipe codes do.

So the DECISION lives here, once. The two callers keep their own iteration --
one walks a demand dict, the other a flattened material list -- because the
shapes genuinely differ; the rule does not.

THE RULE, and why each branch is what it is:

1. No target database, or the link already lives there -> keep it. Nothing to do.

2. ``base_db`` is known and the link's source is NOT it -> keep it, SILENTLY.
   The database was not generated from that base, so premise never produced a
   variant and there is nothing to translate to. For ``mapper-tailpipe`` this
   is not a fallback but the correct model: the activity holds only biosphere
   exchanges, no technosphere inputs, so there is nothing in it premise could
   have changed. Tailpipe CO2 per kg of fuel is combustion stoichiometry --
   invariant to the background electricity mix. A warning here would fire on
   every such row in every year and train people to ignore warnings.

3. Otherwise -- the link IS from the base, or the base is unknown -- probe the
   target. We fall back ONLY when we positively KNOW the code is absent from a
   target database that exists; then we keep the source AND WARN, because a
   base-db code that failed to carry over is a real gap (premise dropped or
   renamed it) and the reader must be told the result is partially translated.

   "Cannot tell" is NOT "absent". ``exists`` returns ``None`` when the target
   database is not present at all, and then we translate as before rather than
   silently pinning every row -- pinning on an unverifiable probe would change
   the numbers of any run whose target database is merely unavailable to the
   prober, and would have silently rewritten the meaning of every synthetic
   fixture in the interpolation tests.

``base_db=None`` deliberately degrades to the probe, so a caller that cannot
say which base it is targeting still gets the guarded behaviour rather than
the crash.

4. premise 2.5.2 gives EVERY dataset a new random code on every generation
   (measured: 0 of 25,412 ecoinvent 3.11 codes kept, and 0 of 41,359 codes
   equal between two generations of the same scenario and year). With a
   code-only lookup every base link fell back and a "prospective" result was
   the static one. So when the code is absent, the link is matched by the base
   activity's (name, reference product, location), and the unit must agree.
   Measured on the same pair: name + product + location is unique in both
   databases and matches 25,411 of 25,412 base activities one to one. Still
   absent, more than one match, or a different unit: fall back, and say which.

The attributes come from the BASE activity (authoritative); only when it
cannot be read, from the attributes stored on the BOM link. The index is built
once per prospective database per run, never persisted: codes change at every
regeneration.

5. A run whose links mostly fall back is refused (``MAX_FALLBACK_SHARE``): the
   prospective database does not match the base, and its result would be the
   static one under a prospective label.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Iterable

logger = logging.getLogger(__name__)

#: A run is refused when MORE than this share of its links to the base fall back.
MAX_FALLBACK_SHARE = 0.5

#: How a link was resolved.
UNCHANGED = "unchanged"      # no target, or the link already lives there
PINNED = "pinned"            # not from the base: stays on its own database, silently
BY_CODE = "code"
BY_ATTRIBUTES = "attributes"
FELL_BACK = "fallback"
UNVERIFIED = "unverified"    # target database absent: translated as before, not counted

#: Why a link fell back.
MISSING = "missing"
AMBIGUOUS = "ambiguous"
UNIT_MISMATCH = "unit_mismatch"

REASON_TEXT = {
    MISSING: "no activity with the same name, reference product and location",
    AMBIGUOUS: "several activities with the same name, reference product and location",
    UNIT_MISMATCH: "the matching activity has a different unit",
}


@dataclass(frozen=True)
class LinkResolution:
    database: str
    code: str
    how: str
    reason: str | None = None

    def __iter__(self):
        """``database, message = resolve_link_db(...)``: the shape before
        attribute matching, kept for the frozen reference engines in
        tests/_main_reference (never edited)."""
        return iter((self.database, self.message))

    @property
    def message(self) -> str | None:
        """For a fallback: one sentence naming the link and the reason."""
        if self.how != FELL_BACK:
            return None
        return (f"Activity {self.database}/{self.code} not found in the prospective database "
                f"({REASON_TEXT.get(self.reason or MISSING)}); its result is static.")


# find(target_db, src_db, code) -> (reason_or_None, new_code_or_None)
FindByAttributes = Callable[[str, str, str], "tuple[str | None, str | None]"]


def resolve_link_db(
    src_db: str,
    code: str,
    target_db: str | None,
    base_db: str | None,
    exists: Callable[[str, str], bool | None],
    find_by_attributes: FindByAttributes | None = None,
) -> LinkResolution:
    """How one link ``(src_db, code)`` resolves against ``target_db``.

    ``exists(db, code)`` returns True, False, or None for "cannot tell" (the
    target database is absent): None translates as before and is never a
    fallback. ``find_by_attributes`` is consulted only when the code is known
    to be absent; without it, an absent code falls back as ``missing``.
    """
    if not target_db or src_db == target_db:
        return LinkResolution(src_db, code, UNCHANGED)

    # (2) Not derived from this base: pin, silently. Correct, not a fallback.
    if base_db is not None and src_db != base_db:
        return LinkResolution(src_db, code, PINNED)

    found = exists(target_db, code)
    if found is None:
        return LinkResolution(target_db, code, UNVERIFIED)
    if found:
        return LinkResolution(target_db, code, BY_CODE)

    # (4) premise re-coded it: match by the base activity's attributes.
    if find_by_attributes is not None:
        reason, new_code = find_by_attributes(target_db, src_db, code)
        if reason is None and new_code:
            return LinkResolution(target_db, new_code, BY_ATTRIBUTES)
    else:
        reason = MISSING
    return LinkResolution(src_db, code, FELL_BACK, reason or MISSING)


class ProspectiveLinkMismatch(ValueError):
    """Most links to the base fell back: the prospective database does not match it."""

    code = "prospective_db_mismatch"

    def __init__(self, summary: dict) -> None:
        self.summary = summary
        fell_back, linked = summary["fell_back"], summary["linked"]
        if summary["base_database"] is None:
            # Not a generated database MApper knows (a static one picked by
            # hand, say): there is no base to regenerate it from.
            super().__init__(
                f"The database {summary['database']} does not hold {fell_back} of {linked} linked "
                "activities, so the result would mostly come from other databases. Choose the "
                "database the activities are linked to, or a scenario generated from it."
            )
            return
        super().__init__(
            f"The prospective database {summary['database']} does not match "
            f"{summary['base_database']}: "
            f"{fell_back} of {linked} linked activities were not found in it, "
            "so the result would be the static one. Regenerate the prospective database from "
            "this base in pLCA Developer, then run again."
        )


@dataclass
class _TargetTally:
    base_database: str | None
    seen: dict = field(default_factory=dict)  # (src_db, code) -> LinkResolution


class LinkTranslator:
    """Resolves links for ONE run. Owns the caches (existence probes, the
    attribute index per prospective database, the base activities read) and
    the per-database tally that becomes the run's summary. Never cached across
    runs: Brightway state is mutable and premise codes change at every
    regeneration.
    """

    def __init__(self, base_db: str | None = None, base_db_for_target: Callable[[str], str | None] | None = None):
        self._base_db = base_db
        self._base_for = base_db_for_target
        self._bases: dict[str, str | None] = {}
        self._exists: dict[tuple[str, str], bool | None] = {}
        self._index: dict[str, dict | None] = {}
        self._base_rows: dict[tuple[str, str], tuple | None] = {}
        self._links: dict[tuple[str, str], dict] = {}
        self._tally: dict[str, _TargetTally] = {}

    # ── inputs ────────────────────────────────────────────────────────────
    def remember_links(self, links: Iterable) -> None:
        """BOM links (objects or dicts with database, code, name,
        reference_product, location, unit): the fallback source of attributes
        when the base activity itself cannot be read."""
        for link in links:
            get = link.get if isinstance(link, dict) else (lambda k, _l=link: getattr(_l, k, None))
            db, code = get("database"), get("code")
            if db and code:
                self._links[(db, code)] = {
                    "name": get("name") or "", "product": get("reference_product") or "",
                    "location": get("location") or "", "unit": get("unit") or "",
                }

    def base_for(self, target_db: str) -> str | None:
        if self._base_db is not None:
            return self._base_db
        if target_db not in self._bases:
            try:
                self._bases[target_db] = self._base_for(target_db) if self._base_for else None
            except Exception:
                self._bases[target_db] = None
        return self._bases[target_db]

    # ── probes (Brightway, read only) ─────────────────────────────────────
    def exists(self, db: str, code: str) -> bool | None:
        key = (db, code)
        if key not in self._exists:
            try:
                import bw2data

                if db not in bw2data.databases:
                    self._exists[key] = None
                else:
                    try:
                        bw2data.get_activity((db, code))
                        self._exists[key] = True
                    except Exception:
                        self._exists[key] = False
            except Exception:
                self._exists[key] = None
        return self._exists[key]

    def _target_index(self, target_db: str) -> dict | None:
        """(name, product, location) -> [codes] over ``target_db``: one pass,
        columns only (no pickled data is read)."""
        if target_db not in self._index:
            self._index[target_db] = self._build_index(target_db)
        return self._index[target_db]

    def _build_index(self, target_db: str) -> dict | None:
        try:
            import bw2data
            from bw2data.backends.peewee import ActivityDataset

            if target_db not in bw2data.databases:
                return None
            idx: dict[tuple, list[str]] = {}
            rows = (ActivityDataset
                    .select(ActivityDataset.code, ActivityDataset.name,
                            ActivityDataset.product, ActivityDataset.location)
                    .where(ActivityDataset.database == target_db).tuples())
            for c, n, p, l in rows:
                idx.setdefault((n or "", p or "", l or ""), []).append(c)
            return idx
        except Exception:
            logger.exception("pLCA links: could not index %s", target_db)
            return None

    def _row(self, db: str, code: str) -> tuple | None:
        """(name, product, location, unit) of one activity, or None."""
        key = (db, code)
        if key not in self._base_rows:
            try:
                from bw2data.backends.peewee import ActivityDataset

                row = (ActivityDataset
                       .select(ActivityDataset.name, ActivityDataset.product,
                               ActivityDataset.location, ActivityDataset.data)
                       .where((ActivityDataset.database == db) & (ActivityDataset.code == code))
                       .first())
                self._base_rows[key] = None if row is None else (
                    row.name or "", row.product or "", row.location or "",
                    (row.data or {}).get("unit", "") or "",
                )
            except Exception:
                self._base_rows[key] = None
        return self._base_rows[key]

    def find_by_attributes(self, target_db: str, src_db: str, code: str) -> tuple[str | None, str | None]:
        index = self._target_index(target_db)
        if index is None:
            return MISSING, None
        attrs = self._row(src_db, code)
        if attrs is None:
            link = self._links.get((src_db, code))
            if not link or not link["name"]:
                return MISSING, None
            attrs = (link["name"], link["product"], link["location"], link["unit"])
        candidates = index.get(attrs[:3], [])
        if not candidates:
            return MISSING, None
        if len(candidates) > 1:
            return AMBIGUOUS, None
        target_row = self._row(target_db, candidates[0])
        if attrs[3] and target_row is not None and target_row[3] and target_row[3] != attrs[3]:
            return UNIT_MISMATCH, None
        return None, candidates[0]

    # ── the decision, recorded ────────────────────────────────────────────
    def resolve(
        self, src_db: str, code: str, target_db: str | None,
        exists: Callable[[str, str], bool | None] | None = None,
    ) -> LinkResolution:
        """``exists`` overrides the probe (the fleet pipeline keeps its own,
        which its tests replace)."""
        base = self.base_for(target_db) if target_db else None
        res = resolve_link_db(src_db, code, target_db, base, exists or self.exists, self.find_by_attributes)
        if res.how in (BY_CODE, BY_ATTRIBUTES, FELL_BACK):
            tally = self._tally.setdefault(target_db, _TargetTally(base))
            tally.seen.setdefault((src_db, code), res)
        return res

    # ── reporting ─────────────────────────────────────────────────────────
    def summary(self, target_db: str, keys: Iterable[tuple[str, str]] | None = None) -> dict | None:
        """Counts for ``target_db`` over the links resolved so far (or only
        ``keys``). None when no link to the base was resolved against it."""
        tally = self._tally.get(target_db)
        if tally is None:
            return None
        items = tally.seen.items() if keys is None else (
            (k, tally.seen[k]) for k in dict.fromkeys(keys) if k in tally.seen)
        items = list(items)
        if not items:
            return None
        fallbacks = []
        # Links now taken from target_db, by the database they were linked to.
        moved_from: dict[str, int] = {}
        counts = {BY_CODE: 0, BY_ATTRIBUTES: 0, FELL_BACK: 0}
        for (src_db, code), res in items:
            counts[res.how] += 1
            if res.how != FELL_BACK:
                moved_from[src_db] = moved_from.get(src_db, 0) + 1
            if res.how == FELL_BACK:
                row = self._row(src_db, code) or ()
                link = self._links.get((src_db, code), {})
                fallbacks.append({
                    "database": src_db, "code": code,
                    "name": (row[0] if row else link.get("name", "")),
                    "location": (row[2] if row else link.get("location", "")),
                    "reason": res.reason or MISSING,
                })
        fallbacks.sort(key=lambda f: (f["name"], f["location"], f["code"]))
        return {
            "database": target_db,
            "base_database": tally.base_database,
            "linked": len(items),
            "by_code": counts[BY_CODE],
            "by_attributes": counts[BY_ATTRIBUTES],
            "fell_back": counts[FELL_BACK],
            "fallbacks": fallbacks,
            "moved_from": dict(sorted(moved_from.items())),
        }

    def summaries(self) -> list[dict]:
        out = [self.summary(t) for t in sorted(self._tally)]
        return [s for s in out if s]

    def check(self, target_db: str, keys: Iterable[tuple[str, str]] | None = None) -> dict | None:
        """Summary for ``target_db``; raises :class:`ProspectiveLinkMismatch`
        when more than ``MAX_FALLBACK_SHARE`` of the links fell back."""
        s = self.summary(target_db, keys)
        if s and s["fell_back"] > MAX_FALLBACK_SHARE * s["linked"]:
            raise ProspectiveLinkMismatch(s)
        return s


def summary_line(s: dict) -> str:
    """One mapper.log line, counts only."""
    return (
        f"pLCA links to {s['database']}: {s['linked']} linked activities from "
        f"{s['base_database'] or 'the base'}, {s['by_code']} by code, {s['by_attributes']} by "
        f"name, product and location, {s['fell_back']} fell back"
    )


def base_db_for(project: str, target_db: str | None) -> str | None:
    """The base database a prospective DB was generated from, per the pLCA
    registry -- the same registry ``resolve_prospective_dbs`` reads, so the two
    cannot disagree about what a database's base is.

    ``None`` when the target is not a registered prospective database (then the
    probe branch applies, which is the safe reading).
    """
    if not target_db:
        return None
    try:
        from mapper.core import plca_storage

        meta = plca_storage.get_metadata(project, target_db)
    except Exception:
        return None
    return (meta or {}).get("base_db") or None
