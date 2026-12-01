# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Shared fixtures for the vintage time-resolution tests.

Not a test module (leading underscore): imported by ``test_vintage_time_basis``
and by the script that wrote ``tests/data/vintage_fastpath_golden.json``.

The golden file was generated from ``origin/main`` (89f139a) BEFORE the
vintage change existed, by ``python -m tests._vintage_fixtures write``. The
fast-path test compares today's full result JSON against it, so "byte-identical
to main" is a checked property rather than a claim. Do NOT regenerate it from
a branch that carries the change: the file would then certify the change
against itself.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from mapper.core.dsm_engine import DynamicStockModel
from mapper.models.bom_schemas import Archetype, BOMNode, EcoinventLink, MaterialEvolution
from mapper.models.dsm_schemas import (
    DimensionDef,
    DSMSystemState,
    InflowData,
    ModeConfig,
    StockTargetData,
    SurvivalConfig,
    SystemDefinition,
    TimeHorizon,
    get_base_scenario,
    materialize_scenario,
)
from mapper.models.parameter_schemas import Parameter, ParameterKeyframe, ParameterTable

GOLDEN = Path(__file__).parent / "data" / "vintage_fastpath_golden.json"

METHODS = [
    ("EF v3.1", "climate change", "global warming potential (GWP100)"),
    ("EF v3.1", "acidification", "accumulated exceedance (AE)"),
]
DB = "ei-test"

# Deterministic characterisation factors per (code, method category). Distinct
# primes so a quantity landing on the wrong activity moves the score.
_CF = {
    ("battery", "climate change"): 7.0, ("battery", "acidification"): 0.11,
    ("steel", "climate change"): 2.0, ("steel", "acidification"): 0.013,
    ("elec", "climate change"): 0.3, ("elec", "acidification"): 0.0017,
    ("battery_eol", "climate change"): -1.3, ("battery_eol", "acidification"): 0.019,
    ("steel_eol", "climate change"): 0.05, ("steel_eol", "acidification"): 0.0003,
}
# A prospective db name multiplies every factor, so a background that follows
# the wrong year shows up in the score.
_DB_FACTOR = {DB: 1.0, "pro-2030": 0.9, "pro-2040": 0.7, "pro-2050": 0.5}


def fake_runner(calls: list | None = None):
    """``{method: (score, unit)}`` from a demand dict. Records every demand."""

    def run(demand, methods):
        if calls is not None:
            calls.append(dict(demand))
        out = {}
        for m in methods:
            s = 0.0
            for (db, code), amt in demand.items():
                s += amt * _CF[(code, m[1])] * _DB_FACTOR[db]
            out[tuple(m)] = (s, "kg CO2-eq" if m[1] == "climate change" else "mol H+-eq")
        return out

    return run


def link(code: str) -> EcoinventLink:
    return EcoinventLink(database=DB, code=code, name=f"{code} act", location="GLO")


def mat(nid, name, code, qty=1.0, expr=None, unit="kg", evolution=None, levers=None,
        time_basis=None) -> BOMNode:
    kw = {"time_basis": time_basis} if time_basis is not None else {}
    return BOMNode(
        id=nid, name=name, node_type="material", quantity=qty, quantity_expression=expr,
        unit=unit, ecoinvent_activity=link(code), evolution=evolution,
        global_levers=levers, **kw,
    )


def stage(nid, name, scope, children, time_basis=None) -> BOMNode:
    kw = {"time_basis": time_basis} if time_basis is not None else {}
    return BOMNode(id=nid, name=name, node_type="component", quantity=1.0, unit="piece",
                   scope=scope, children=children, **kw)


def lr(rate, base_year=2025) -> MaterialEvolution:
    return MaterialEvolution(method="learning_rate", learning_rate=rate, base_year=base_year)


# ── DSM ─────────────────────────────────────────────────────────────────────


def simulate(
    inflows: dict[int, dict[str, float]],
    start: int,
    end: int,
    labels: list[str],
    initial_stock: dict[str, float] | None = None,
    weibull: tuple[float, float] = (2.5, 8.0),
    stock_driven: dict[int, dict[str, float]] | None = None,
):
    """Run the REAL DynamicStockModel. ``stock_driven`` switches every cohort to
    survival_stock with those targets, which produces forced retirements."""
    system = SystemDefinition(
        id="s", name="vintage fixture",
        time_horizon=TimeHorizon(start_year=start, end_year=end),
        dimensions=[DimensionDef(name="kind", display_name="Kind", labels=labels)],
    )
    state = DSMSystemState(
        system_id="s",
        survival_configs=[SurvivalConfig(method="weibull", weibull_shape=weibull[0],
                                         weibull_scale=weibull[1])],
    )
    base = get_base_scenario(state)
    base.mode_configs = [ModeConfig(dimension_filters={},
                                    mode="survival_stock" if stock_driven else "survival_inflow")]
    base.inflows = [InflowData(year=y, counts=c) for y, c in sorted(inflows.items())]
    if stock_driven:
        base.stock_targets = [StockTargetData(year=y, counts=c) for y, c in sorted(stock_driven.items())]
    base.initial_stock = dict(initial_stock or {})
    return DynamicStockModel(system, materialize_scenario(state)).simulate()


# ── Fast-path scenarios (no vintage-relevant year dependence) ───────────────


def _plain_archetype() -> Archetype:
    return Archetype(id="arc-plain", name="Plain car", bom=[
        stage("m", "Manufacturing", "inflows", [
            mat("m1", "Battery", "battery", expr="battery_mass"),
            mat("m2", "Body steel", "steel", qty=900.0),
        ]),
        stage("u", "Use Phase", "stock", [
            mat("u1", "Electricity", "elec", expr="energy_per_km * annual_km", unit="kWh"),
        ]),
        stage("e", "End of Life", "outflows", [
            mat("e1", "Battery treatment", "battery_eol", expr="-battery_mass"),
            mat("e2", "Steel scrap", "steel_eol", qty=-850.0),
        ]),
    ])


def _calendar_only_archetype() -> Archetype:
    """Year-dependent content ONLY where the basis is calendar or v == t:
    manufacturing (inflows: v = t) and the use phase (stock: calendar). End of
    life carries nothing that varies by year, so the new rule must reproduce
    main exactly."""
    return Archetype(id="arc-cal", name="Calendar-only car", bom=[
        stage("m", "Manufacturing", "inflows", [
            mat("m1", "Battery", "battery", expr="battery_mass", evolution=lr(-0.03),
                levers=["p_bp"]),
            mat("m2", "Body steel", "steel", qty=900.0),
        ]),
        stage("u", "Use Phase", "stock", [
            mat("u1", "Electricity", "elec", expr="energy_per_km * annual_km", unit="kWh",
                evolution=lr(-0.01)),
        ]),
        stage("e", "End of Life", "outflows", [
            mat("e1", "Battery treatment", "battery_eol", qty=-300.0),
            mat("e2", "Steel scrap", "steel_eol", qty=-850.0),
        ]),
    ])


def fast_path_table(keyframed: bool) -> ParameterTable:
    kf = [ParameterKeyframe(year=2025, value=0.20), ParameterKeyframe(year=2045, value=0.14)]
    pbp = [ParameterKeyframe(year=2025, value=1.0), ParameterKeyframe(year=2050, value=0.6)]
    return ParameterTable(parameters={
        "battery_mass": Parameter(name="battery_mass", base_value=300.0),
        "energy_per_km": Parameter(name="energy_per_km", base_value=0.18,
                                   keyframes=kf if keyframed else None),
        "annual_km": Parameter(name="annual_km", base_value=12000.0),
        "p_bp": Parameter(name="p_bp", base_value=1.0, keyframes=pbp if keyframed else None),
    })


def fast_path_cases():
    """(case name, archetypes, table, sim, cohort mapping)."""
    sim_inflow = simulate(
        {y: {"A": 100.0 + 5 * (y - 2025), "B": 40.0} for y in range(2025, 2041)},
        2025, 2040, ["A", "B"],
        initial_stock={"A|3": 50.0, "A|7": 20.0, "B|12": 10.0},
    )
    sim_stock = simulate(
        {}, 2025, 2040, ["A", "B"],
        initial_stock={"A|2": 400.0, "A|9": 300.0, "B|5": 200.0},
        stock_driven={y: {"A": max(150.0, 700.0 - 110 * (y - 2025)), "B": 200.0 + 3 * (y - 2025)}
                      for y in range(2025, 2041)},
    )
    plain = {"arc-plain": _plain_archetype()}
    cal = {"arc-cal": _calendar_only_archetype()}
    return [
        ("plain/inflow", plain, fast_path_table(False), sim_inflow,
         {"A": ("arc-plain", 1.0), "B": ("arc-plain", 1.4)}),
        ("plain/stock-driven", plain, fast_path_table(False), sim_stock,
         {"A": ("arc-plain", 1.0), "B": ("arc-plain", 0.8)}),
        ("calendar-only/inflow", cal, fast_path_table(True), sim_inflow,
         {"A": ("arc-cal", 1.0), "B": ("arc-cal", 1.4)}),
        ("calendar-only/stock-driven", cal, fast_path_table(True), sim_stock,
         {"A": ("arc-cal", 1.0), "B": ("arc-cal", 0.8)}),
    ]


PROSPECTIVE = [("pro-2030", 2030), ("pro-2040", 2040)]


def _pinned_exists(self, db, code):  # prospective probe without Brightway
    return True


def run_fast_path_case(archetypes, table, sim, mapping, engines=None) -> dict:
    """Full result JSON for every pipeline kind x scope, and Material Flows.

    ``engines`` is ``(lca_module, material_flow_module)``; default the live
    ones. The fast-path test passes the frozen main copies in
    ``tests/_main_reference`` to compute main's answer in the same process.
    """
    if engines is None:
        from mapper.core import dsm_lca_engine as lca_mod
        from mapper.core import material_flow_engine as mf_mod
    else:
        lca_mod, mf_mod = engines
    DSMLCAPipeline = lca_mod.DSMLCAPipeline
    ProjectedDSMLCAPipeline = lca_mod.ProjectedDSMLCAPipeline
    compute_material_flows = mf_mod.compute_material_flows
    from mapper.core.bom_engine import resolve_archetype_with_engine
    from mapper.core.parameter_engine import ParameterEngine

    out: dict = {}
    for scope in ("inflows", "stock", "outflows", "all"):
        static = DSMLCAPipeline(
            simulation_result=sim, archetypes=archetypes, cohort_mappings=mapping,
            methods=METHODS, lca_runner=fake_runner(), parameter_table=table,
            parameter_scenario="Base",
        ).calculate(scope)
        out[f"static/{scope}"] = [r.model_dump(mode="json") for r in static]
        for mode in ("block", "interpolate"):
            p = ProjectedDSMLCAPipeline(
                simulation_result=sim, archetypes=archetypes, cohort_mappings=mapping,
                methods=METHODS, lca_runner=fake_runner(), parameter_table=table,
                parameter_scenario="Base", prospective_dbs=PROSPECTIVE,
                fallback_base_db=DB, temporal_mode=mode,
            )
            p._activity_exists = _pinned_exists.__get__(p)
            out[f"projected-{mode}/{scope}"] = [r.model_dump(mode="json") for r in p.calculate(scope)]
        # Material Flows, as bom.material_flows calls it: archetypes resolved
        # once against the table.
        eng = ParameterEngine(table, scenario="Base")
        resolved = {k: resolve_archetype_with_engine(a, eng) for k, a in archetypes.items()}
        mf = compute_material_flows(sim, resolved, mapping, scope).model_dump(mode="json")
        for volatile in ("elapsed_seconds", "computed_at", "mapper_version"):
            mf.pop(volatile, None)
        out[f"material-flows/{scope}"] = mf
    return out


def all_fast_path_results(engines=None) -> dict:
    return {name: run_fast_path_case(a, t, s, m, engines) for name, a, t, s, m in fast_path_cases()}


if __name__ == "__main__" and sys.argv[1:] == ["write"]:
    GOLDEN.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN.write_text(json.dumps(all_fast_path_results(), sort_keys=True),
                      encoding="utf-8")
    print(f"wrote {GOLDEN}")
