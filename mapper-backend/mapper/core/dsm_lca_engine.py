# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Combined DSM × LCA pipeline with multi-method support.

For each year of an DSM simulation:
  1. For every cohort with non-zero count, look up the linked archetype
     AND its per-cohort scaling factor.
  2. Flatten the archetype BOM and multiply every quantity by
     count × scaling_factor → demand vector.
  3. Aggregate across cohorts into one big demand for the year.
  4. Run LCA once per year across all requested methods (shared technosphere
     solve via bw2calc.LCA.switch_method when available).
  5. Attribute each method's score back to cohorts and materials proportionally
     to their demand share.

Cost: O(years) technosphere solves + O(years × methods) characterisation steps,
instead of O(years × methods) full solves. For 5 methods × 76 years that's 76
matrix solves vs 380.
"""
from __future__ import annotations

import logging
from typing import Callable, NamedTuple

_log = logging.getLogger(__name__)

from mapper.models.bom_schemas import (
    Archetype,
    DSMLCAResult,
    DSMLCASummary,
    DSMLCAYearResult,
)
from mapper.models.dsm_schemas import SimulationResult, YearResult
from mapper.models.subsystem_schemas import Subsystem

from mapper.core.bom_validator import refuse_on_unit_mismatch
from mapper.core.method_labels import display_method
from mapper.core.bom_engine import (
    compute_demand_vector,
    flatten_roots_for_scope,
    flatten_roots_for_year_and_scope,
    has_evolution,
    has_global_levers,
    material_key,
    resolve_archetype_with_engine,
    stages_in_scope,
)
from mapper.core.parameter_engine import ParameterEngine
from mapper.core.prospective_links import FELL_BACK, PINNED, LinkTranslator, summary_line
from mapper.core.time_basis import (
    TimeBasisResolver,
    split_by_vintage,
    subsystem_vintage_warnings,
)
from mapper.models.parameter_schemas import ParameterTable


# scope="all" runs three scope-correct passes and sums them (Manufacturing ×
# inflows + Use/Maintenance × stock + EoL × outflows). The individual scopes
# are the only ones with a unique (count, stages) pairing.
_ATOMIC_SCOPES = ("inflows", "stock", "outflows")


# Multi-method runner: demand + list[method_tuple] → {method_tuple: (score, unit)}.
MultiMethodRunner = Callable[
    [dict[tuple[str, str], float], list[tuple]],
    dict[tuple, tuple[float, str]],
]


class DanglingArchetypeError(ValueError):
    """A cohort mapping (or archetype include) points at an id that is gone.

    Raised rather than skipped. A dangling id that silently shrinks a result is
    indistinguishable from a genuinely smaller fleet, which is what made the
    WP5 orphaning invisible for weeks.
    """


class UnmappedCohortError(ValueError):
    """A cohort carrying stock has no cohort-mapping entry at all.

    The same defect as :class:`DanglingArchetypeError`, one step earlier in the
    same lookup -- ``mappings.get(key)`` returning ``None`` rather than an id
    that no longer resolves -- and it shrinks a fleet total just as quietly.
    That the second raised while the first did not was an accident of which was
    found first.

    Kept a SEPARATE type because the fixes differ: a dangling id means re-link
    an existing row, a missing mapping means add one.
    """


class DSMLCAPipeline:
    def __init__(
        self,
        simulation_result: SimulationResult,
        archetypes: dict[str, Archetype],
        cohort_mappings: dict[str, tuple[str, float]],
        methods: list[tuple],
        lca_runner: MultiMethodRunner,
        year_start: int | None = None,
        year_end: int | None = None,
        parameter_engine: ParameterEngine | None = None,
        parameter_table: ParameterTable | None = None,
        parameter_scenario: str | None = None,
        age_tracked: bool = True,
        subsystem_name: str | None = None,
    ) -> None:
        """``cohort_mappings`` maps ``cohort_key`` → ``(archetype_id, scaling_factor)``.
        Scaling factor defaults to 1.0 and multiplies every material quantity
        in the flattened BOM for that cohort.

        ``methods`` is a list of method tuples (each 3-tuple of strings).
        ``lca_runner`` takes a demand dict and list of method tuples, returns
        ``{method_tuple: (score, unit)}``.

        ``year_start`` / ``year_end`` (inclusive) filter the simulation years.

        Parameter resolution — every node's ``quantity_expression`` is resolved
        to a numeric ``quantity`` before flattening. Two mutually-exclusive
        paths:

        * ``parameter_table`` (+ optional ``parameter_scenario``) — the preferred
          path. When the table has **time-varying** (keyframe) parameters
          (``has_time_varying()``), resolution is deferred to the per-year
          ``_flatten`` and the parameter values differ per simulation year.
          When the table is scalar-only, archetypes are resolved **once** here
          (byte-identical to a pre-built engine — the year axis is irrelevant to
          scalar parameters, so no per-year re-resolution happens).
        * ``parameter_engine`` — legacy pre-built engine; resolves once, never
          year-varying. Kept for back-compat callers.

        When neither is set, archetypes are used as-is (BOMs without
        expressions). Archetypes are deep-copied when resolved; originals are
        never mutated.

        Time basis (``mapper.core.time_basis``): a stock or outflow row whose
        vintage resolution can differ from its calendar one is built from the
        DSM's by-age counts, each age flattened at its birth year. Everything
        else keeps the totals path. ``age_tracked=False`` is for a dependent
        subsystem, whose simulation carries no ages: such rows resolve at the
        calendar year and ``self.warnings`` names each one, with
        ``subsystem_name`` in the message.
        """
        self.sim = simulation_result
        self._param_table = parameter_table
        self._param_scenario = parameter_scenario
        # Year-varying gate: ONLY a table with keyframe parameters defers to the
        # per-year path. Scalar-only tables (and the legacy engine) keep the
        # resolve-once fast path → byte-identical to pre-feature behaviour.
        self._year_varying = parameter_table is not None and parameter_table.has_time_varying()
        # Per-(archetype, year) resolved-archetype cache for the year-varying
        # path — one resolution per archetype per year, reused across cohorts.
        self._resolved_arc_cache: dict[tuple[str, int | None], Archetype] = {}
        # Archetype composition, spliced EAGERLY and upstream of the resolve
        # step and of _flat_cache / _flat_cache_year / _resolved_arc_cache, so
        # a child's content is baked into the parent tree before any cache key
        # is computed and no cache has to learn about references.
        if any(getattr(a, "includes", None) for a in archetypes.values()):
            from mapper.core.bom_engine import splice_includes
            archetypes = {
                k: splice_includes(a, archetypes) for k, a in archetypes.items()
            }
        # The RAW (spliced, unresolved) archetypes: the vintage path resolves
        # each expression at its own year pair, so it needs the expressions.
        self._raw_archetypes = archetypes
        self._age_tracked = age_tracked
        self._subsystem_name = subsystem_name
        self.warnings: list[str] = []
        self._legacy_values = (
            dict(parameter_engine.params)
            if parameter_engine is not None and parameter_table is None else None
        )
        self._resolver_obj: TimeBasisResolver | None = None
        self._vintage_flat_cache: dict[tuple[str, str, int, int, str | None], list] = {}

        if not self._year_varying:
            eng = parameter_engine
            if eng is None and parameter_table is not None:
                # Scalar-only table → resolve once (year=None; keyframes absent).
                eng = ParameterEngine(parameter_table, scenario=parameter_scenario)
            if eng is not None:
                archetypes = {
                    k: resolve_archetype_with_engine(arc, eng)
                    for k, arc in archetypes.items()
                }
        # Year-varying: keep the RAW archetypes; _resolved_archetype resolves
        # them per year on demand.
        self.archetypes = archetypes
        self.mappings = cohort_mappings
        self.methods = [tuple(m) for m in methods]
        if not self.methods:
            raise ValueError("At least one method is required")
        self.run_lca = lca_runner
        self.year_start = year_start
        self.year_end = year_end
        # Cache keyed by (archetype_id, scope, year). Year is None (irrelevant)
        # for the base class unless the parameter table is year-varying — the
        # projected subclass adds a separate year-aware cache.
        self._flat_cache: dict[tuple[str, str, int | None], list] = {}
        # (db, code) -> (activity unit, activity name), for the compute-path
        # unit check. PER-RUN and never module-level: bw2's project state is
        # mutable -- a database import or a premise generation changes what a
        # key resolves to -- so a cache that outlived the run would answer from
        # a different project. Same rule the row validator's `code_cache`
        # follows. It is a cache because the fleet flattens per cohort per
        # year, which is far too hot for a bw2 lookup per row.
        self._unit_cache: dict[tuple[str, str], tuple[str, str] | None] = {}

    def _resolved_archetype(self, archetype_id: str, year: int | None) -> Archetype:
        """Return the archetype with ``quantity_expression``s resolved for ``year``.

        Non-year-varying: returns the resolve-once archetype (``self.archetypes``
        is already resolved, or raw when no parameters) — ``year`` is ignored.
        Year-varying: resolves the raw archetype against
        ``resolve_all(scenario, year)`` and caches per (archetype, year)."""
        if not self._year_varying:
            return self.archetypes[archetype_id]
        y = int(year) if year is not None else None
        key = (archetype_id, y)
        cached = self._resolved_arc_cache.get(key)
        if cached is None:
            eng = ParameterEngine(self._param_table, scenario=self._param_scenario, year=y)
            cached = resolve_archetype_with_engine(self.archetypes[archetype_id], eng)
            self._resolved_arc_cache[key] = cached
        return cached

    # ── Time basis ──────────────────────────────────────────────────────────

    def _applies_evolution(self, arc: Archetype) -> bool:
        """Whether this pipeline applies MaterialEvolution to ``arc`` at all.

        The static pipeline flattens the BOM as authored and reaches the
        year-aware flatten (which also applies evolution) only when the
        archetype carries a global lever -- see ``_flatten``. The vintage path
        must follow the same rule or it would introduce evolution into static
        runs that never had it."""
        return has_global_levers(arc.bom)

    @property
    def _resolver(self) -> TimeBasisResolver:
        if self._resolver_obj is None:
            self._resolver_obj = TimeBasisResolver(
                self._raw_archetypes,
                parameter_table=self._param_table,
                parameter_scenario=self._param_scenario,
                fixed_values=self._legacy_values,
                apply_evolution=self._applies_evolution,
                levers_in_play=self._param_table is not None,
            )
        return self._resolver_obj

    def _vintage_flat(
        self, archetype_id: str, scope: str, year: int, vintage: int, db: str | None,
    ) -> list:
        """Flat at (calendar ``year``, ``vintage``). The projected subclass
        rewrites the background at the CALENDAR year: only foreground
        quantities move to the vintage."""
        return self._resolver.flatten(archetype_id, scope, year, vintage)

    def _cohort_parts(
        self, yr, scope: str, cohort_key: str, archetype_id: str, count: float,
        db: str | None,
    ) -> list[tuple[float, list]]:
        """``[(count, flat)]`` for one cohort in one year.

        One part, the totals path, unless a vintage basis is in play for this
        archetype and scope; then one part per age at its birth year. The
        totals path is the code that ran before the time basis existed, so a
        project without vintage-relevant content takes it unchanged."""
        if not (self._age_tracked and self._resolver.in_play(archetype_id, scope)):
            return [(count, self._flatten(archetype_id, yr.year, scope, db=db))]
        split = split_by_vintage(yr, scope, cohort_key, count)
        parts = [
            (c, self._vintage_flat(archetype_id, scope, yr.year, v, db))
            for c, v in split.parts
        ]
        if split.residual:
            msg = (
                f"Cohort {cohort_key!r}, {yr.year} ({scope}): "
                f"{split.residual:g} unit(s) of the cohort total have no age in "
                f"the simulation result, so they are resolved at the calendar "
                f"year rather than their vintage. Re-run the DSM simulation to "
                f"record ages for every unit."
            )
            if msg not in self.warnings:
                self.warnings.append(msg)
            parts.append((split.residual, self._flatten(archetype_id, yr.year, scope, db=db)))
        return parts

    def _subsystem_warnings(self, scope: str) -> None:
        if self._age_tracked:
            return
        scopes = ("stock", "outflows") if scope == "all" else (scope,)
        for msg in subsystem_vintage_warnings(
            self._resolver, self._subsystem_name or "(unnamed)",
            [aid for aid, _ in self.mappings.values()], scopes,
        ):
            if msg not in self.warnings:
                self.warnings.append(msg)

    def _lever_values(self, year: int | None) -> dict[str, float] | None:
        """Resolved parameter dict for ``year`` — the source of global-lever
        (e.g. ``p_bp``) multipliers. ``None`` when no parameter table is set
        (levers then default to 1.0 in ``resolve_quantity``). Uses the year only
        when the table is year-varying; scalar tables give a year-invariant dict
        (a scalar ``p_bp`` still applies, just constant across years)."""
        if self._param_table is None:
            return None
        y = year if self._year_varying else None
        return self._param_table.resolve_all(self._param_scenario, y)

    def _flatten(
        self, archetype_id: str, year: int | None = None, scope: str = "all",
        db: str | None = None,
    ) -> list:
        # ``db`` ignored here; the projected subclass overrides to honor
        # MaterialEvolution per year and an explicit background db. ``year`` is
        # ignored for the flatten itself (base = BOM static) UNLESS the table is
        # year-varying (enters the cache key + resolution) or a node opts into a
        # global lever (then the year-aware flatten applies the lever per year).
        arc = self._resolved_archetype(archetype_id, year)
        levers = has_global_levers(arc.bom)
        y = int(year) if (year is not None and (self._year_varying or levers)) else None
        key = (archetype_id, scope, y)
        if key not in self._flat_cache:
            if year is not None and levers:
                # Lever-aware year flatten (also honours any MaterialEvolution).
                # `levers_in_play` is True exactly when a parameter table was
                # threaded in, which is what makes an undefined lever an error
                # rather than an identity. Stated, never inferred from the dict.
                flat = flatten_roots_for_year_and_scope(
                    arc.bom, int(year), scope, self._lever_values(year),
                    levers_in_play=self._param_table is not None,
                )
            else:
                flat = flatten_roots_for_scope(arc.bom, scope)
            self._flat_cache[key] = flat
        return self._flat_cache[key]

    def _counts_for_year(self, year_result: YearResult, scope: str) -> dict[str, float]:
        if scope == "inflows":
            return year_result.inflow
        if scope == "outflows":
            return year_result.outflow
        if scope == "stock":
            return year_result.stock
        raise ValueError(f"Unknown scope: {scope!r}")

    def _collect_stages_included(self, scope: str) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for arc in self.archetypes.values():
            for name in stages_in_scope(arc.bom, scope):
                if name not in seen:
                    seen.add(name)
                    out.append(name)
        return out

    def _year_in_range(self, year: int) -> bool:
        if self.year_start is not None and year < self.year_start:
            return False
        if self.year_end is not None and year > self.year_end:
            return False
        return True

    def calculate(self, scope: str) -> list[DSMLCAResult]:
        self._subsystem_warnings(scope)
        if scope == "all":
            return self._calculate_full_lifecycle()
        if scope not in _ATOMIC_SCOPES:
            raise ValueError(f"Unknown scope: {scope!r}")
        return self._calculate_single_scope(scope)

    def _calculate_full_lifecycle(self) -> list[DSMLCAResult]:
        """Sum three correctly-paired sub-calculations (Manufacturing×inflows
        + Use+Maintenance×stock + EoL×outflows) year-by-year per method."""
        parts = [self._calculate_single_scope(s) for s in _ATOMIC_SCOPES]
        merged: dict[tuple, DSMLCAResult] = {}
        for part_results in parts:
            for r in part_results:
                mkey = tuple(r.method)
                existing = merged.get(mkey)
                if existing is None:
                    # Deep-copy the first part; subsequent parts accumulate into it.
                    merged[mkey] = r.model_copy(
                        update={
                            "scope": "all",
                            "years": [y.model_copy() for y in r.years],
                            "summary": r.summary.model_copy(),
                            "stages_included": list(r.stages_included),
                        }
                    )
                    continue
                # Align year entries by year (sim loops are identical, so
                # this is a straight zip, but guard against length drift).
                by_year = {y.year: y for y in existing.years}
                for yr in r.years:
                    target = by_year.get(yr.year)
                    if target is None:
                        existing.years.append(yr.model_copy())
                        continue
                    target.total_impact += yr.total_impact
                    for k, v in yr.impact_by_cohort.items():
                        target.impact_by_cohort[k] = target.impact_by_cohort.get(k, 0.0) + v
                    for k, v in yr.impact_by_material.items():
                        target.impact_by_material[k] = target.impact_by_material.get(k, 0.0) + v
                    if not target.unit:
                        target.unit = yr.unit
                if not existing.unit:
                    existing.unit = r.unit
                existing.summary.total_impact += r.summary.total_impact
                # Peak tracked after merging (below).
                for name in r.stages_included:
                    if name not in existing.stages_included:
                        existing.stages_included.append(name)
        # Recompute per-method peak from the merged year list.
        out: list[DSMLCAResult] = []
        for r in merged.values():
            r.years.sort(key=lambda y: y.year)
            peak_year = r.years[0].year if r.years else 0
            peak_impact = 0.0
            for y in r.years:
                if abs(y.total_impact) > abs(peak_impact):
                    peak_impact = y.total_impact
                    peak_year = y.year
            r.summary.peak_year = peak_year
            r.summary.peak_impact = peak_impact
            out.append(r)

        # For scope="all", use stock counts (index 1 in _ATOMIC_SCOPES).
        stock_results = parts[1]
        for r in out:
            stock_r = next(
                (sr for sr in stock_results if tuple(sr.method) == tuple(r.method)),
                None,
            )
            if stock_r:
                stock_by_year = {y.year: y.count_by_cohort for y in stock_r.years}
                for y in r.years:
                    y.count_by_cohort = stock_by_year.get(y.year, {})

        return out

    def _build_aggregated(self, yr, scope: str, counts, db: str | None = None):
        """Build the count-weighted aggregated demand + share/material bundle
        for one (year, scope), optionally rewriting every material to an
        explicit background ``db`` (else the year-resolved db via ``_flatten``).
        Returns a :class:`_YearAgg`, or ``None`` for an empty year."""
        per_cohort_demand: dict[str, dict[tuple[str, str], dict]] = {}
        per_cohort_material_qty: dict[str, dict[str, float]] = {}
        for cohort_key, count in counts.items():
            if count <= 0:
                continue
            mapping = self.mappings.get(cohort_key)
            if not mapping:
                # LOUD, like the dangling case below. Reached only when
                # `count > 0` -- the guard above skips empty cohorts, so a
                # declared-but-empty cartesian cohort never raises. A cohort
                # that carries stock and maps to nothing is a hole in the
                # result, and the number comes back smaller with no warning.
                raise UnmappedCohortError(
                    f"Cohort {cohort_key!r} carries stock ({count:g} unit(s) in "
                    f"{yr.year}) but has NO cohort-mapping entry, so its impact "
                    f"would be dropped and the fleet total would come back "
                    f"smaller with no warning. Add a mapping for it in the "
                    f"Cohort mapping editor. (Distinct from a DANGLING mapping, "
                    f"which points at an archetype id that no longer exists and "
                    f"needs re-linking instead.)"
                )
            archetype_id, scaling_factor = mapping
            if archetype_id not in self.archetypes:
                # LOUD, not `continue`. A cohort mapping pointing at an
                # archetype that no longer exists used to be skipped in
                # silence, so the run produced a smaller number with no
                # warning -- that is exactly how the WP5 mapping lost its
                # PHEV rows after a re-import minted new ids. The API layer
                # already raises 404 for the same condition; the engine now
                # agrees with it. Composition adds a second class of dangling
                # id, which is why this had to close before that landed.
                raise DanglingArchetypeError(
                    f"Cohort '{cohort_key}' maps to archetype id "
                    f"'{archetype_id}', which does not exist in this project. "
                    f"Re-open the cohort mapping and re-link it; a re-import in "
                    f"Replace mode mints new archetype ids and orphans the "
                    f"mapping."
                )
            parts = self._cohort_parts(yr, scope, cohort_key, archetype_id, count, db)
            demand: dict[tuple[str, str], dict] = {}
            mat_qty: dict[str, float] = {}
            for part_count, flat in parts:
                # THE FLEET SITE. The two single-product builders guard their
                # own paths, and neither is on this one -- a fleet run reaches
                # `compute_demand_vector` without passing either, which is the
                # path with the most at stake. Cached per (db, code) for the run.
                refuse_on_unit_mismatch(
                    f"Cohort {cohort_key!r} (archetype "
                    f"{self.archetypes[archetype_id].name!r}, year {yr.year})",
                    flat, self._unit_cache,
                )
                part_demand = compute_demand_vector(flat, part_count, scaling_factor)
                if len(parts) == 1:
                    demand = part_demand
                else:
                    for key, entry in part_demand.items():
                        if key in demand:
                            demand[key]["amount"] += entry["amount"]
                            demand[key]["material_names"].extend(entry["material_names"])
                        else:
                            demand[key] = {**entry, "material_names": list(entry["material_names"])}
                effective = part_count * scaling_factor
                for mat in flat:
                    if mat.ecoinvent_activity is None:
                        continue
                    mk = material_key(mat)
                    mat_qty[mk] = mat_qty.get(mk, 0.0) + mat.quantity * effective
            if not demand:
                continue
            per_cohort_demand[cohort_key] = demand
            per_cohort_material_qty[cohort_key] = mat_qty

        if not per_cohort_demand:
            return None

        aggregated: dict[tuple[str, str], float] = {}
        for cohort_demand in per_cohort_demand.values():
            for key, entry in cohort_demand.items():
                aggregated[key] = aggregated.get(key, 0.0) + entry["amount"]

        cohort_share: dict[str, float] = {}
        total_mass = 0.0
        for ck, demand in per_cohort_demand.items():
            m_mass = sum(e["amount"] for e in demand.values())
            cohort_share[ck] = m_mass
            total_mass += m_mass
        material_totals: dict[str, float] = {}
        for mq in per_cohort_material_qty.values():
            for name, qty in mq.items():
                material_totals[name] = material_totals.get(name, 0.0) + qty
        grand_mat_total = sum(material_totals.values())
        return _YearAgg(aggregated, cohort_share, total_mass, material_totals, grand_mat_total)

    def _compute_year_scores(self, yr, scope: str, counts):
        """Per-year LCA: one technosphere solve on the year-resolved background.
        Returns ``(scores_by_method, _YearAgg)`` or ``None`` for an empty year.
        The projected subclass overrides this for temporal interpolation."""
        agg = self._build_aggregated(yr, scope, counts, db=None)
        if agg is None:
            return None
        scores_by_method = self.run_lca(agg.aggregated, self.methods)
        return scores_by_method, agg

    def _calculate_single_scope(self, scope: str) -> list[DSMLCAResult]:
        # Accumulators — one entry per method.
        per_method_years: dict[tuple, list[DSMLCAYearResult]] = {m: [] for m in self.methods}
        per_method_total: dict[tuple, float] = {m: 0.0 for m in self.methods}
        per_method_peak_year: dict[tuple, int] = {m: 0 for m in self.methods}
        per_method_peak_impact: dict[tuple, float] = {m: 0.0 for m in self.methods}
        per_method_unit: dict[tuple, str] = {m: "" for m in self.methods}

        for yr in self.sim.years:
            if not self._year_in_range(yr.year):
                continue
            counts = self._counts_for_year(yr, scope)

            # 1-4. Build the count-weighted demand + solve. The projected
            # subclass overrides _compute_year_scores for temporal
            # interpolation (block mode → identical single solve as before).
            year_scores = self._compute_year_scores(yr, scope, counts)

            # Empty year — append zeros for every method.
            if year_scores is None:
                for m in self.methods:
                    per_method_years[m].append(
                        DSMLCAYearResult(
                            year=yr.year,
                            total_impact=0.0,
                            impact_by_cohort={},
                            impact_by_material={},
                            unit=per_method_unit[m],
                        )
                    )
                continue

            scores_by_method, _agg = year_scores
            cohort_share = _agg.cohort_share
            total_mass = _agg.total_mass
            material_totals = _agg.material_totals
            grand_mat_total = _agg.grand_mat_total

            # 5. Attribute per method.
            for m in self.methods:
                score, unit = scores_by_method.get(m, (0.0, ""))
                per_method_unit[m] = unit or per_method_unit[m]

                impact_by_cohort = {
                    ck: (score * (mass / total_mass) if total_mass > 0 else 0.0)
                    for ck, mass in cohort_share.items()
                }
                impact_by_material = {
                    name: (score * (qty / grand_mat_total) if grand_mat_total > 0 else 0.0)
                    for name, qty in material_totals.items()
                }
                count_by_cohort = {
                    ck: counts.get(ck, 0.0)
                    for ck in cohort_share
                }

                per_method_years[m].append(
                    DSMLCAYearResult(
                        year=yr.year,
                        total_impact=score,
                        impact_by_cohort=impact_by_cohort,
                        impact_by_material=impact_by_material,
                        count_by_cohort=count_by_cohort,
                        unit=unit,
                    )
                )
                per_method_total[m] += score
                if abs(score) > abs(per_method_peak_impact[m]):
                    per_method_peak_impact[m] = score
                    per_method_peak_year[m] = yr.year

        # Assemble one DSMLCAResult per method.
        stages = self._collect_stages_included(scope)
        results: list[DSMLCAResult] = []
        for m in self.methods:
            results.append(
                DSMLCAResult(
                    mfa_system_id=self.sim.system_id,
                    method=list(m),
                    method_label=" › ".join(display_method(m)),
                    scope=scope,
                    unit=per_method_unit[m],
                    years=per_method_years[m],
                    summary=DSMLCASummary(
                        total_impact=per_method_total[m],
                        peak_year=per_method_peak_year[m],
                        peak_impact=per_method_peak_impact[m],
                    ),
                    stages_included=stages,
                )
            )
        return results


# ── Projected pipeline (BOM evolution + year-matched prospective DB) ─────────


def resolve_database_for_year(
    year: int, prospective_dbs: list[tuple[str, int]]
) -> tuple[str, int] | None:
    """Pick the prospective database closest to ``year``.

    ``prospective_dbs`` is a list of ``(name, year)`` tuples. Returns the exact
    match when present, otherwise the nearest earlier year, otherwise the
    earliest available (so 2025 data isn't lost for a 2024 query). Returns
    ``None`` only when the list is empty.
    """
    if not prospective_dbs:
        return None
    exact = [p for p in prospective_dbs if p[1] == year]
    if exact:
        return exact[0]
    earlier = [p for p in prospective_dbs if p[1] < year]
    if earlier:
        return max(earlier, key=lambda p: p[1])
    # All later — fall back to the earliest one.
    return min(prospective_dbs, key=lambda p: p[1])


class TemporalBracket(NamedTuple):
    """Result of bracketing a fleet year against the premise anchor years.

    ``upper_db is None`` → SINGLE db (no blend): exact-anchor year, or clamped
    before the first / after the last anchor (no extrapolation). Otherwise a
    proper bracket ``a < year < b`` with ``frac = (year − a) / (b − a)`` for the
    linear blend ``(1−frac)·score_a + frac·score_b``.
    """
    lower_db: str
    lower_year: int
    upper_db: str | None
    upper_year: int | None
    frac: float


def resolve_bracket(
    year: int, prospective_dbs: list[tuple[str, int]]
) -> TemporalBracket | None:
    """Bracket ``year`` between premise anchors for temporal interpolation.

    - EXACT (``year`` is an anchor) → single db, ``frac=0``.
    - CLAMP (before first / after last anchor) → endpoint anchor, single db
      (matches ``resolve_database_for_year``'s fallback — no extrapolation).
    - BRACKET (``a < year < b``) → ``(db_a, a, db_b, b, frac)``. Handles missing
      interior anchors by bracketing across the wider gap (e.g. anchors 2030,
      2040 → year 2035 brackets 2030↔2040, frac 0.5).

    Returns ``None`` only when the anchor list is empty.
    """
    if not prospective_dbs:
        return None
    dbs = sorted(prospective_dbs, key=lambda p: p[1])
    years = [y for _, y in dbs]
    for name, y in dbs:
        if y == year:
            return TemporalBracket(name, y, None, None, 0.0)
    if year < years[0]:
        name, y = dbs[0]
        return TemporalBracket(name, y, None, None, 0.0)
    if year > years[-1]:
        name, y = dbs[-1]
        return TemporalBracket(name, y, None, None, 0.0)
    lower = max((p for p in dbs if p[1] < year), key=lambda p: p[1])
    upper = min((p for p in dbs if p[1] > year), key=lambda p: p[1])
    frac = (year - lower[1]) / (upper[1] - lower[1])
    return TemporalBracket(lower[0], lower[1], upper[0], upper[1], frac)


def blend_method_scores(
    scores_a: dict[tuple, tuple[float, str]],
    scores_b: dict[tuple, tuple[float, str]],
    frac: float,
    methods: list[tuple],
) -> dict[tuple, tuple[float, str]]:
    """Linear per-method blend of two ``{method: (score, unit)}`` solves:
    ``(1−frac)·a + frac·b`` per method. The single source of truth for
    prospective temporal interpolation between two bracketing-anchor solves
    (year-invariant LCIA CFs → scalar-score interpolation is rigorous). Reused
    by the system-level pipeline (``_compute_year_scores``) and the
    single-product continuous-horizon path."""
    out: dict[tuple, tuple[float, str]] = {}
    for m in methods:
        sa, unit = scores_a.get(m, (0.0, ""))
        sb, _ = scores_b.get(m, (sa, unit))
        out[m] = ((1.0 - frac) * sa + frac * sb, unit)
    return out


class _YearAgg(NamedTuple):
    """Aggregated demand + share/material bundle for one (year, scope). The
    share/material fields depend only on per-cohort AMOUNTS (not the background
    db), so they're identical across two bracketing-db solves — built once and
    reused for attribution under temporal interpolation."""
    aggregated: dict
    cohort_share: dict
    total_mass: float
    material_totals: dict
    grand_mat_total: float


class ProjectedDSMLCAPipeline(DSMLCAPipeline):
    """Year-aware pipeline.

    Differences from the base pipeline:
    - BOMs are re-flattened for each simulation year so that
      ``MaterialEvolution`` drives the per-year per-unit quantities.
    - Optionally swaps every material's ecoinvent link to a prospective
      database matched to the year (exact → nearest earlier): by code, else by
      the base activity's name, reference product and location (premise 2.5.2
      gives every dataset a new code). See core/prospective_links.py.
    """

    def __init__(
        self,
        *args,
        prospective_dbs: list[tuple[str, int]] | None = None,
        fallback_base_db: str | None = None,
        temporal_mode: str = "block",
        link_translator: LinkTranslator | None = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.prospective_dbs = list(prospective_dbs or [])
        self.fallback_base_db = fallback_base_db
        # Per-run caches for the link-translation decision. Never
        # module-level: bw2 project state is mutable.
        self._exists_cache: dict[tuple[str, str], bool | None] = {}
        self._link_warnings: list[str] = []
        # Same decision, caches and tally as the single-product path; its
        # summaries reach the result (meta.link_translation) and mapper.log.
        # A caller running several pipelines in one run (a system and its
        # subsystems) passes one translator so the counts and the guard cover
        # the whole run.
        self._translator = link_translator or LinkTranslator(
            base_db_for_target=lambda _t: self._prospective_base_db())
        # Links from a non-base database (mapper-tailpipe, an authored
        # database) that stay on their source in every prospective year: the
        # correct model, not a gap, so they are summarised ONCE per run at INFO
        # rather than warned per year.
        self._pinned_links: set[tuple[str, str]] = set()
        self._pinned_logged = False
        # Patch — "block" (default, per-year nearest-earlier anchor, step) vs
        # "interpolate" (blend the two bracketing-anchor solves, smooth).
        self.temporal_mode = temporal_mode
        # Cache keyed by (archetype_id, year, scope, db) since BOMs vary by year,
        # the stage filter depends on the sub-scope, AND interpolation rewrites
        # the same year's flat to two different bracketing dbs.
        self._flat_cache_year: dict[tuple[str, int, str, str | None], list] = {}

    def calculate(self, scope: str) -> list[DSMLCAResult]:
        out = super().calculate(scope)
        self._log_pinned_links()
        self._report_links()
        return out

    def _report_links(self) -> None:
        """One mapper.log line per prospective database (counts only), then
        the guard: a database where more than MAX_FALLBACK_SHARE of the base
        links fell back does not match its base, and the run is refused
        (``ProspectiveLinkMismatch``) rather than reported as prospective."""
        summaries = self._translator.summaries()
        for s in summaries:
            (_log.warning if s["fell_back"] else _log.info)(summary_line(s))
        for s in summaries:
            self._translator.check(s["database"])

    def _applies_evolution(self, arc: Archetype) -> bool:
        # The projected pipeline re-flattens per year and always honours
        # MaterialEvolution (see ``_flatten``).
        return True

    def _vintage_flat(
        self, archetype_id: str, scope: str, year: int, vintage: int, db: str | None,
    ) -> list:
        key = (archetype_id, scope, int(year), int(vintage), db)
        cached = self._vintage_flat_cache.get(key)
        if cached is None:
            flat = self._resolver.flatten(archetype_id, scope, year, vintage)
            # Rule 3: the background follows the CALENDAR year (or the explicit
            # bracketing anchor under interpolation), never the vintage.
            cached = self._rewrite_db(flat, int(year), db=db)
            self._vintage_flat_cache[key] = cached
        return cached

    def _log_pinned_links(self) -> None:
        """One INFO line per run for links kept on their own database."""
        if self._pinned_logged or not self._pinned_links:
            return
        self._pinned_logged = True
        by_db: dict[str, int] = {}
        for src, _code in self._pinned_links:
            by_db[src] = by_db.get(src, 0) + 1
        detail = ", ".join(f"{db}: {n}" for db, n in sorted(by_db.items()))
        _log.info(
            "Prospective run: %d link(s) from non-base databases kept their own "
            "database in every year (%s); premise generates no variant of them.",
            len(self._pinned_links), detail,
        )

    def _rewrite_db(self, flat: list, year: int, db: str | None = None) -> list:
        if db is None:
            # Block: resolve the nearest-earlier anchor db for this year.
            if not self.prospective_dbs:
                _log.debug("_rewrite_db(year=%d): no prospective_dbs, keeping base links", year)
                return flat
            match = resolve_database_for_year(year, self.prospective_dbs)
            if match is None:
                _log.warning(
                    "_rewrite_db(year=%d): resolve_database_for_year returned None "
                    "(prospective_dbs=%s)", year, self.prospective_dbs,
                )
                return flat
            target_db, matched_year = match
            _log.info(
                "_rewrite_db(year=%d): matched → db=%r (year=%d) from %d candidates",
                year, target_db, matched_year, len(self.prospective_dbs),
            )
        else:
            # Interpolation: caller pins an explicit bracketing-anchor db.
            target_db = db
        # The decision is SHARED with the single-product translator -- see
        # core/prospective_links.py: by code, then by the base activity's name,
        # reference product and location (premise 2.5.2 re-codes every
        # dataset). A link from a non-base database is pinned silently; a base
        # link that cannot be matched stays on the base and is counted.
        rewritten = []
        for m in flat:
            if m.ecoinvent_activity is None:
                rewritten.append(m)
                continue
            link = m.ecoinvent_activity
            self._translator.remember_links([link])
            res = self._translator.resolve(link.database, link.code, target_db, exists=self._activity_exists)
            if res.how == FELL_BACK:
                msg = res.message
                if msg not in self._link_warnings:
                    self._link_warnings.append(msg)
            elif res.how == PINNED:
                self._pinned_links.add((link.database, link.code))
            if res.database == link.database and res.code == link.code:
                rewritten.append(m)
                continue
            new_link = link.model_copy(update={"database": res.database, "code": res.code})
            rewritten.append(m.model_copy(update={"ecoinvent_activity": new_link}))
        return rewritten

    def link_summaries(self) -> list[dict]:
        """One summary per prospective database this run resolved links against."""
        return self._translator.summaries()

    def _prospective_base_db(self) -> str | None:
        """The base this run's prospective databases were generated from.

        Prefers the base the caller declared; falls back to the pLCA registry
        so a caller that omitted it still gets the intent-based rule rather
        than degrading to a bare existence probe.
        """
        declared = getattr(self, "fallback_base_db", None)
        if declared:
            return declared
        cached = getattr(self, "_base_db_cache", "unset")
        if cached != "unset":
            return cached
        resolved = None
        try:
            import bw2data

            from mapper.core.prospective_links import base_db_for

            # ``prospective_dbs`` is a list of ``(name, year)`` tuples (see
            # resolve_database_for_year). This read ``first.get("name")``, which
            # is None for a tuple -- so the base was never found, the shared
            # rule degraded to the existence probe, and every mapper-tailpipe
            # link was reported as "not found ... fell back" in every year.
            first = (self.prospective_dbs or [None])[0]
            if isinstance(first, (tuple, list)) and first:
                name = first[0]
            elif isinstance(first, dict):
                name = first.get("name")
            else:
                name = None
            resolved = base_db_for(bw2data.projects.current, name)
        except Exception:
            resolved = None
        self._base_db_cache = resolved
        return resolved

    def _activity_exists(self, db: str, code: str) -> bool | None:
        """Cached bw2 existence probe. ``None`` == cannot tell.

        PER RUN, never module-level: bw2 project state is mutable (a database
        import or a premise generation changes what a key resolves to), which
        is the same rule the unit-mismatch cache follows.

        A target database that is not in this project returns None rather than
        False -- absence of the DATABASE says nothing about the CODE, and
        treating it as a known absence would pin every row of a run whose
        target simply is not loaded.
        """
        key = (db, code)
        if key in self._exists_cache:
            return self._exists_cache[key]
        try:
            import bw2data

            if db not in bw2data.databases:
                self._exists_cache[key] = None
                return None
            bw2data.get_activity((db, code))
            ok: bool | None = True
        except Exception:
            ok = False
        self._exists_cache[key] = ok
        return ok

    def _flatten(
        self, archetype_id: str, year: int | None = None, scope: str = "all",
        db: str | None = None,
    ) -> list:
        y = int(year) if year is not None else 0
        key = (archetype_id, y, scope, db)
        if key in self._flat_cache_year:
            return self._flat_cache_year[key]
        # Year-varying parameters resolve per year (keyed on the real year);
        # non-year-varying returns the resolve-once archetype (year ignored).
        arc = self._resolved_archetype(archetype_id, year)
        flat = (
            flatten_roots_for_year_and_scope(
                arc.bom, y, scope, self._lever_values(year),
                levers_in_play=self._param_table is not None,
            )
            if year is not None and (has_evolution(arc.bom) or has_global_levers(arc.bom))
            else flatten_roots_for_scope(arc.bom, scope)
        )
        flat = self._rewrite_db(flat, y, db=db) if year is not None else flat
        self._flat_cache_year[key] = flat
        return flat

    def _compute_year_scores(self, yr, scope: str, counts):
        """Temporal handling for the projected pipeline.

        ``block`` (default): identical to the base — one solve on the
        year-resolved (nearest-earlier anchor) background.

        ``interpolate``: bracket the year between premise anchors. EXACT /
        CLAMP → single solve on that anchor db (matches block for those years,
        so anchor + clamped years never drift). BRACKET a<Y<b → solve the SAME
        year-Y demand against db_a AND db_b and linearly blend the per-category
        scalar scores by ``frac=(Y−a)/(b−a)``. Share/material attribution comes
        from the db_a build (amounts are db-invariant → identical to db_b)."""
        if self.temporal_mode != "interpolate" or not self.prospective_dbs:
            return super()._compute_year_scores(yr, scope, counts)
        bracket = resolve_bracket(yr.year, self.prospective_dbs)
        if bracket is None:
            return super()._compute_year_scores(yr, scope, counts)
        if bracket.upper_db is None:
            # Single solve (exact anchor or clamped) — no blend.
            agg = self._build_aggregated(yr, scope, counts, db=bracket.lower_db)
            if agg is None:
                return None
            return self.run_lca(agg.aggregated, self.methods), agg
        # Bracket — two solves on the same year-Y demand, blend per category.
        agg_a = self._build_aggregated(yr, scope, counts, db=bracket.lower_db)
        if agg_a is None:
            return None
        agg_b = self._build_aggregated(yr, scope, counts, db=bracket.upper_db)
        scores_a = self.run_lca(agg_a.aggregated, self.methods)
        scores_b = self.run_lca(agg_b.aggregated, self.methods) if agg_b is not None else scores_a
        blended = blend_method_scores(scores_a, scores_b, bracket.frac, self.methods)
        return blended, agg_a


# ── Multi-subsystem aggregation ──────────────────────────────────────────────

# Separator used when prefixing cohort/material keys with a subsystem id.
# Keeps keys unique across subsystems when aggregating results, so the UI can
# recover the source via ``key.split(SUBSYSTEM_KEY_SEP, 1)``.
SUBSYSTEM_KEY_SEP = "::"


def identity_cohort_mapping(
    subsystem: Subsystem, scaling_by_archetype: dict[str, float] | None = None,
) -> dict[str, tuple[str, float]]:
    """Build a cohort→(archetype_id, scaling_factor) map for a dependent subsystem.

    Dependent subsystems key their cohorts by ``dependent_archetype_id``, so
    the mapping is an identity: each archetype points at a BOM archetype of
    the same id. ``scaling_by_archetype`` overrides the default 1.0.
    """
    archetype_ids = {r.dependent_archetype_id for r in subsystem.dependency_rules}
    scales = scaling_by_archetype or {}
    return {aid: (aid, float(scales.get(aid, 1.0))) for aid in archetype_ids}


def build_subsystem_cohort_mapping(
    subsystem: Subsystem,
) -> tuple[dict[str, tuple[str, float]], list[str]]:
    """Return ``(mapping, unmapped)`` for a dependent subsystem.

    Uses the user-defined ``subsystem.cohort_mappings`` if present. EVERY
    user-set mapping entry is applied, so the mapping works regardless of how
    the subsystem derives its cohorts — from ``dependency_rules`` (rules mode)
    OR from its own uploaded inflows/outflows (manual mode), which reference
    cohort keys that never appear in ``dependency_rules``. Cohorts KNOWN to
    carry stock (rule targets) that lack a mapping (or are mapped to a blank
    archetype id) are returned in ``unmapped`` so callers can skip them and
    surface a warning. If the subsystem has no user-defined mappings at all,
    falls back to identity mapping for backward compatibility.
    """
    cm = subsystem.cohort_mappings or {}
    if not cm:
        return identity_cohort_mapping(subsystem), []

    # Apply every user-set mapping entry (rule-mode targets AND manual-mode
    # cohorts alike). The previous implementation only looked at cohorts
    # referenced by dependency_rules, so a subsystem whose stock comes from
    # manual flows (no rules) got an EMPTY mapping — its cohort mapping was
    # silently ignored in Material Flows / Impact Assessment.
    mapping: dict[str, tuple[str, float]] = {}
    for aid, entry in cm.items():
        if not aid or entry is None or not entry.archetype_id:
            continue
        mapping[aid] = (entry.archetype_id, float(entry.scaling_factor or 1.0))

    # Warn only about cohorts we KNOW carry stock (rule targets) that are still
    # unmapped — avoids flagging every declared-but-empty cartesian cohort.
    rule_ids = {
        r.dependent_archetype_id for r in subsystem.dependency_rules if r.dependent_archetype_id
    }
    unmapped = sorted(aid for aid in rule_ids if aid not in mapping)
    return mapping, unmapped


def _prefix_key(subsystem_id: str, key: str) -> str:
    return f"{subsystem_id}{SUBSYSTEM_KEY_SEP}{key}"


def aggregate_subsystem_results(
    results_by_subsystem: dict[str, list[DSMLCAResult]],
    *,
    prefix_keys: bool = True,
) -> list[DSMLCAResult]:
    """Merge per-subsystem DSMLCAResults into one list, one entry per method.

    Each input value is the output of ``DSMLCAPipeline.calculate(scope)`` run
    for one subsystem. Years and methods are expected to align across
    subsystems, but missing years are tolerated — they're taken as zero.
    Cohort and material dict keys are prefixed with the subsystem id by
    default (``"{sub_id}::{key}"``) so the UI can split impact by subsystem.

    The merged result's ``mfa_system_id`` is set to the first non-empty
    subsystem id encountered (callers that need a different id can overwrite).
    Raises ``ValueError`` if the input is empty.
    """
    if not results_by_subsystem:
        raise ValueError("results_by_subsystem is empty")

    # Order subsystems deterministically for reproducible merging.
    ordered_subs = sorted(results_by_subsystem.keys())

    # First pass: collect the union of methods and years.
    method_keys: list[tuple] = []
    seen_methods: set[tuple] = set()
    for sid in ordered_subs:
        for r in results_by_subsystem[sid]:
            mkey = tuple(r.method)
            if mkey not in seen_methods:
                seen_methods.add(mkey)
                method_keys.append(mkey)

    # For each method: accumulate by year.
    merged: list[DSMLCAResult] = []
    first_system_id = next(
        (r.mfa_system_id for sid in ordered_subs for r in results_by_subsystem[sid] if r.mfa_system_id),
        "",
    )

    for mkey in method_keys:
        year_acc: dict[int, DSMLCAYearResult] = {}
        unit = ""
        scope = ""
        method_label = ""
        stages: list[str] = []
        seen_stages: set[str] = set()

        for sid in ordered_subs:
            method_result = next(
                (r for r in results_by_subsystem[sid] if tuple(r.method) == mkey),
                None,
            )
            if method_result is None:
                continue
            unit = unit or method_result.unit
            scope = scope or method_result.scope
            method_label = method_label or method_result.method_label
            for name in method_result.stages_included:
                if name not in seen_stages:
                    seen_stages.add(name)
                    stages.append(name)

            for yr in method_result.years:
                target = year_acc.get(yr.year)
                if target is None:
                    target = DSMLCAYearResult(
                        year=yr.year,
                        total_impact=0.0,
                        impact_by_cohort={},
                        impact_by_material={},
                        count_by_cohort={},
                        unit=yr.unit or unit,
                    )
                    year_acc[yr.year] = target
                target.total_impact += yr.total_impact
                if not target.unit:
                    target.unit = yr.unit
                for k, v in yr.impact_by_cohort.items():
                    new_k = _prefix_key(sid, k) if prefix_keys else k
                    target.impact_by_cohort[new_k] = (
                        target.impact_by_cohort.get(new_k, 0.0) + v
                    )
                for k, v in yr.impact_by_material.items():
                    new_k = _prefix_key(sid, k) if prefix_keys else k
                    target.impact_by_material[new_k] = (
                        target.impact_by_material.get(new_k, 0.0) + v
                    )
                for k, v in yr.count_by_cohort.items():
                    new_k = _prefix_key(sid, k) if prefix_keys else k
                    target.count_by_cohort[new_k] = (
                        target.count_by_cohort.get(new_k, 0.0) + v
                    )

        years_sorted = sorted(year_acc.values(), key=lambda y: y.year)
        total = sum(y.total_impact for y in years_sorted)
        peak_year = 0
        peak_impact = 0.0
        for y in years_sorted:
            if abs(y.total_impact) > abs(peak_impact):
                peak_impact = y.total_impact
                peak_year = y.year

        merged.append(
            DSMLCAResult(
                mfa_system_id=first_system_id,
                method=list(mkey),
                method_label=method_label,
                scope=scope,
                unit=unit,
                years=years_sorted,
                summary=DSMLCASummary(
                    total_impact=total,
                    peak_year=peak_year,
                    peak_impact=peak_impact,
                ),
                stages_included=stages,
            )
        )

    return merged
