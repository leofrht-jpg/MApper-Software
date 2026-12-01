# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Material Flow engine — physical quantities through the DSM system.

Combines DSM vehicle counts x archetype BOMs x learning rates to produce
year-by-year material quantities (kg, kWh, tkm, etc.).  No LCA — this is
the physical inventory that feeds into Impact Assessment.
"""
from __future__ import annotations

import time
from typing import Any

from mapper.models.bom_schemas import (
    Archetype,
    MaterialFlowResult,
    MaterialSeries,
)
from mapper.models.dsm_schemas import SimulationResult, YearResult

from mapper.core.dsm_lca_engine import DanglingArchetypeError, UnmappedCohortError
from mapper.core.bom_engine import (
    find_node_in_roots,
    flatten_roots_for_scope,
    flatten_roots_for_year_and_scope,
    has_evolution,
    stages_in_scope,
    FlattenedMaterial,
)
from mapper.core.run_provenance import stamp as _run_stamp
from mapper.core.time_basis import (
    TimeBasisResolver,
    split_by_vintage,
    subsystem_vintage_warnings,
)


_ATOMIC_SCOPES = ("inflows", "stock", "outflows")


# ── Helpers ─────────────────────────────────────────────────────────────────


def _counts_for_year(yr: YearResult, scope: str) -> dict[str, float]:
    if scope == "inflows":
        return yr.inflow
    if scope == "outflows":
        return yr.outflow
    if scope == "stock":
        return yr.stock
    raise ValueError(f"Unknown scope: {scope!r}")


def _year_in_range(year: int, year_start: int | None, year_end: int | None) -> bool:
    if year_start is not None and year < year_start:
        return False
    if year_end is not None and year > year_end:
        return False
    return True


def _group_key(
    mat: FlattenedMaterial, group_by: str, archetype_name: str,
) -> tuple[str, str]:
    """Return ``(display_name, unit)`` for grouping.

    For "stage" and "archetype" group_by modes, unit is left empty so
    materials with different physical units are merged into a single
    series per stage / archetype.  The dominant unit is resolved later
    by ``_compute_single_scope``.
    """
    if group_by == "component":
        name = mat.path[1] if len(mat.path) > 2 else (mat.path[0] if mat.path else mat.name)
        return (name, mat.unit)
    if group_by == "stage":
        name = mat.path[0] if mat.path else "Unknown"
        return (name, "")
    if group_by == "archetype":
        return (archetype_name, "")
    # default: "material"
    return (mat.name, mat.unit)


def _collect_stages(archetypes: dict[str, Archetype], scope: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for arc in archetypes.values():
        for name in stages_in_scope(arc.bom, scope):
            if name not in seen:
                seen.add(name)
                out.append(name)
    return out


# ── Single-scope computation ───────────────────────────────────────────────


def _compute_single_scope(
    sim: SimulationResult,
    archetypes: dict[str, Archetype],
    cohort_mappings: dict[str, tuple[str, float]],
    scope: str,
    year_start: int | None,
    year_end: int | None,
    group_by: str,
    resolver: TimeBasisResolver,
    age_tracked: bool,
    warnings: list[str],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Accumulate material quantities for one atomic scope.

    Returns ``accum`` keyed by ``(display_name, unit)`` → dict with
    ``values``, ``by_archetype``, and metadata fields.

    The time-basis rule is the fleet LCA pipeline's, from the same resolver:
    a stock or outflow row whose vintage resolution can differ from its
    calendar one is accumulated per age at its birth year; everything else
    keeps the totals path below, unchanged.
    """
    accum: dict[tuple[str, str], dict[str, Any]] = {}
    flat_cache: dict[tuple[str, int | None, str], list[FlattenedMaterial]] = {}
    # Track per-unit totals for group_by modes that merge across units.
    unit_totals: dict[tuple[str, str], dict[str, float]] = {}

    for yr in sim.years:
        if not _year_in_range(yr.year, year_start, year_end):
            continue
        counts = _counts_for_year(yr, scope)

        for cohort_key, count in counts.items():
            if count <= 0:
                continue
            # Both of these used to `continue`. Material Flows is a
            # calculation whose numbers users read and export, so the same
            # argument applies here as in `dsm_lca_engine`: a cohort that
            # carries stock and resolves to nothing makes the flow totals
            # smaller with no warning, which is indistinguishable from a
            # genuinely smaller fleet. The dangling-archetype case is the
            # original WP5 shape, still open here after the LCA engine closed
            # it -- one engine raised while its sibling stepped over the same
            # condition on the same data.
            mapping = cohort_mappings.get(cohort_key)
            if not mapping:
                raise UnmappedCohortError(
                    f"Cohort {cohort_key!r} carries stock ({count:g} unit(s) in "
                    f"{yr.year}) but has NO cohort-mapping entry, so its material "
                    f"flows would be dropped and the totals would come back "
                    f"smaller with no warning. Add a mapping for it in the "
                    f"Cohort mapping editor."
                )
            archetype_id, scaling_factor = mapping
            arc = archetypes.get(archetype_id)
            if arc is None:
                raise DanglingArchetypeError(
                    f"Cohort {cohort_key!r} maps to archetype id "
                    f"{archetype_id!r}, which does not exist in this project. "
                    f"Re-open the cohort mapping and re-link it; a re-import in "
                    f"Replace mode mints new archetype ids and orphans the "
                    f"mapping."
                )

            def calendar_flat() -> list[FlattenedMaterial]:
                # Flatten BOM (with cache).
                use_year = yr.year if has_evolution(arc.bom) else None
                cache_key = (archetype_id, use_year, scope)
                if cache_key not in flat_cache:
                    if use_year is not None:
                        flat_cache[cache_key] = flatten_roots_for_year_and_scope(
                            arc.bom, use_year, scope
                        )
                    else:
                        flat_cache[cache_key] = flatten_roots_for_scope(arc.bom, scope)
                return flat_cache[cache_key]

            if age_tracked and resolver.in_play(archetype_id, scope):
                split = split_by_vintage(yr, scope, cohort_key, count)
                parts = [
                    (c * scaling_factor, resolver.flatten(archetype_id, scope, yr.year, v))
                    for c, v in split.parts
                ]
                if split.residual:
                    msg = (
                        f"Cohort {cohort_key!r}, {yr.year} ({scope}): "
                        f"{split.residual:g} unit(s) of the cohort total have no age "
                        f"in the simulation result, so they are resolved at the "
                        f"calendar year rather than their vintage. Re-run the DSM "
                        f"simulation to record ages for every unit."
                    )
                    if msg not in warnings:
                        warnings.append(msg)
                    parts.append((split.residual * scaling_factor, calendar_flat()))
            else:
                parts = [(count * scaling_factor, calendar_flat())]

            for effective, flat in parts:
                _accumulate(accum, unit_totals, flat, effective, yr.year, arc, group_by)

    # Resolve dominant unit for keys that merged across units.
    for key, ut in unit_totals.items():
        if key in accum:
            accum[key]["unit"] = max(ut, key=ut.get)

    return accum


def _accumulate(
    accum: dict[tuple[str, str], dict[str, Any]],
    unit_totals: dict[tuple[str, str], dict[str, float]],
    flat: list[FlattenedMaterial],
    effective: float,
    year: int,
    arc: Archetype,
    group_by: str,
) -> None:
    """Add ``flat`` x ``effective`` units into ``accum`` for ``year``."""
    for mat in flat:
        qty = mat.quantity * effective
        if qty == 0:
            continue
        key = _group_key(mat, group_by, arc.name)

        # Track per-unit contributions when key merges across units.
        if key[1] == "":
            if key not in unit_totals:
                unit_totals[key] = {}
            unit_totals[key][mat.unit] = (
                unit_totals[key].get(mat.unit, 0.0) + abs(qty)
            )

        if key not in accum:
            ea = mat.ecoinvent_activity
            accum[key] = {
                "values": {},
                "by_archetype": {},
                "unit": mat.unit,
                "stage": mat.path[0] if mat.path else "",
                "component": mat.path[1] if len(mat.path) > 2 else "",
                "ecoinvent_name": ea.name if ea else "",
                "ecoinvent_code": ea.code if ea else "",
                "evolution_method": None,
                "evolution_rate": None,
            }

        entry = accum[key]
        entry["values"][year] = entry["values"].get(year, 0.0) + qty

        # Per-archetype sub-breakdown.
        arc_name = arc.name
        if arc_name not in entry["by_archetype"]:
            entry["by_archetype"][arc_name] = {}
        entry["by_archetype"][arc_name][year] = (
            entry["by_archetype"][arc_name].get(year, 0.0) + qty
        )

        # Track evolution (first non-fixed wins).
        if entry["evolution_method"] is None and group_by == "material":
            node = find_node_in_roots(arc.bom, mat.node_id)
            if node and node.evolution and node.evolution.method != "fixed":
                entry["evolution_method"] = node.evolution.method
                entry["evolution_rate"] = (
                    node.evolution.learning_rate
                    if node.evolution.method == "learning_rate"
                    else node.evolution.rebound_rate
                )


def _accum_to_series(accum: dict[tuple[str, str], dict[str, Any]]) -> list[MaterialSeries]:
    series: list[MaterialSeries] = []
    for (name, _unit), data in accum.items():
        series.append(
            MaterialSeries(
                name=name,
                unit=data["unit"],
                ecoinvent_name=data["ecoinvent_name"],
                ecoinvent_code=data["ecoinvent_code"],
                stage=data["stage"],
                component=data["component"],
                values=data["values"],
                by_archetype=data["by_archetype"],
                evolution_method=data["evolution_method"],
                evolution_rate=data["evolution_rate"],
            )
        )
    series.sort(key=lambda s: sum(s.values.values()), reverse=True)
    return series


# ── Public API ──────────────────────────────────────────────────────────────


def compute_material_flows(
    sim: SimulationResult,
    archetypes: dict[str, Archetype],
    cohort_mappings: dict[str, tuple[str, float]],
    scope: str,
    year_start: int | None = None,
    year_end: int | None = None,
    group_by: str = "material",
    *,
    age_tracked: bool = True,
    subsystem_name: str | None = None,
) -> MaterialFlowResult:
    """Year-by-year material quantities for one scope.

    ``archetypes`` arrive with their expressions already resolved (the caller
    resolves them against the parameter table), so the time-basis resolver
    here has no parameter table: it applies the vintage rule to what this
    engine resolves per year, MaterialEvolution. ``age_tracked=False`` is for
    a dependent subsystem (no ages): vintage rows resolve at the calendar year
    and the result's ``warnings`` names each, under ``subsystem_name``.
    """
    t0 = time.perf_counter()
    warnings: list[str] = []
    resolver = TimeBasisResolver(archetypes, apply_evolution=lambda arc: True)
    if not age_tracked:
        scopes = _ATOMIC_SCOPES if scope == "all" else (scope,)
        warnings.extend(subsystem_vintage_warnings(
            resolver, subsystem_name or "(unnamed)",
            [aid for aid, _ in cohort_mappings.values()], scopes,
        ))

    if scope == "all":
        # Run three sub-scopes and merge.
        merged: dict[tuple[str, str], dict] = {}
        all_stages: list[str] = []
        for sub_scope in _ATOMIC_SCOPES:
            part = _compute_single_scope(
                sim, archetypes, cohort_mappings, sub_scope,
                year_start, year_end, group_by,
                resolver, age_tracked, warnings,
            )
            for key, data in part.items():
                if key not in merged:
                    merged[key] = {
                        "values": {},
                        "by_archetype": {},
                        "unit": data["unit"],
                        "stage": data["stage"],
                        "component": data["component"],
                        "ecoinvent_name": data["ecoinvent_name"],
                        "ecoinvent_code": data["ecoinvent_code"],
                        "evolution_method": data["evolution_method"],
                        "evolution_rate": data["evolution_rate"],
                    }
                target = merged[key]
                for yr, qty in data["values"].items():
                    target["values"][yr] = target["values"].get(yr, 0.0) + qty
                for arc_name, arc_years in data["by_archetype"].items():
                    if arc_name not in target["by_archetype"]:
                        target["by_archetype"][arc_name] = {}
                    for yr, qty in arc_years.items():
                        target["by_archetype"][arc_name][yr] = (
                            target["by_archetype"][arc_name].get(yr, 0.0) + qty
                        )
                if target["evolution_method"] is None and data["evolution_method"]:
                    target["evolution_method"] = data["evolution_method"]
                    target["evolution_rate"] = data["evolution_rate"]
            all_stages.extend(_collect_stages(archetypes, sub_scope))

        materials = _accum_to_series(merged)
        # Deduplicate stages while preserving order.
        seen: set[str] = set()
        stages: list[str] = []
        for s in all_stages:
            if s not in seen:
                seen.add(s)
                stages.append(s)
    else:
        accum = _compute_single_scope(
            sim, archetypes, cohort_mappings, scope,
            year_start, year_end, group_by,
            resolver, age_tracked, warnings,
        )
        materials = _accum_to_series(accum)
        stages = _collect_stages(archetypes, scope)

    # Determine actual year range from the data.
    all_years: set[int] = set()
    for m in materials:
        all_years.update(m.values.keys())
    actual_start = min(all_years) if all_years else (year_start or 0)
    actual_end = max(all_years) if all_years else (year_end or 0)

    return MaterialFlowResult(
        **_run_stamp(),
        scope=scope,
        stages_included=stages,
        year_start=actual_start,
        year_end=actual_end,
        group_by=group_by,
        materials=materials,
        elapsed_seconds=round(time.perf_counter() - t0, 3),
        warnings=warnings,
    )
