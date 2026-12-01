# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Vintage-aware time resolution in the fleet pipeline.

The rule (``mapper.core.time_basis``): stock rows resolve at the calendar year
t, inflow and outflow rows at the vintage v = t - age, with overrides on
``BOMNode.time_basis`` (inherited, nearest ancestor wins) and
``Parameter.time_basis`` (wherever the parameter is referenced). The
background database follows t.

Every expected value is computed HERE from the fixture's own numbers, never by
calling the resolver under test: asserting an engine against the function it
uses verifies nothing.
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from starlette.datastructures import Headers, UploadFile

from mapper.core.dsm_lca_engine import DSMLCAPipeline, ProjectedDSMLCAPipeline
from mapper.core.material_flow_engine import compute_material_flows
from mapper.core.time_basis import TimeBasisResolver
from mapper.models.bom_schemas import Archetype
from mapper.models.parameter_schemas import Parameter, ParameterKeyframe, ParameterTable

from tests._vintage_fixtures import (
    DB,
    GOLDEN,
    METHODS,
    PROSPECTIVE,
    _pinned_exists,
    all_fast_path_results,
    fake_runner,
    fast_path_cases,
    lr,
    mat,
    simulate,
    stage,
)

GW = METHODS[0]
BIRTH = 2030
BASE_MASS = 300.0
RATE = -0.03
LR_BASE = 2025


def battery_mass(year: int) -> float:
    """The learning-rate formula, written out here (not resolve_quantity)."""
    return BASE_MASS * (1.0 + RATE) ** (year - LR_BASE)


def acceptance_archetype() -> Archetype:
    """Battery mass with the SAME -3 %/yr learning rate on the manufacturing
    row and on the end-of-life row."""
    return Archetype(id="arc-ev", name="EV", bom=[
        stage("m", "Manufacturing", "inflows", [
            mat("m1", "Battery", "battery", qty=BASE_MASS, evolution=lr(RATE, LR_BASE)),
        ]),
        stage("e", "End of Life", "outflows", [
            mat("e1", "Battery treatment", "battery_eol", qty=BASE_MASS,
                evolution=lr(RATE, LR_BASE)),
        ]),
    ])


def acceptance_sim():
    """One inflow cohort in 2030, Weibull survival, retirements to 2060."""
    return simulate({BIRTH: {"A": 1000.0}}, BIRTH, 2060, ["A"], weibull=(3.0, 9.0))


def projected(archetypes, sim, mapping=None, table=None, **kw):
    p = ProjectedDSMLCAPipeline(
        simulation_result=sim, archetypes=archetypes,
        cohort_mappings=mapping or {"A": ("arc-ev", 1.0)}, methods=METHODS,
        lca_runner=kw.pop("runner", fake_runner()), parameter_table=table or ParameterTable(),
        parameter_scenario="Base", **kw,
    )
    p._activity_exists = _pinned_exists.__get__(p)
    return p


def static(archetypes, sim, mapping, table, **kw):
    return DSMLCAPipeline(
        simulation_result=sim, archetypes=archetypes, cohort_mappings=mapping,
        methods=METHODS, lca_runner=kw.pop("runner", fake_runner()),
        parameter_table=table, parameter_scenario="Base", **kw,
    )


def year(sim, y):
    return next(r for r in sim.years if r.year == y)


# ── Core acceptance ─────────────────────────────────────────────────────────


def test_end_of_life_battery_mass_equals_the_2030_manufacturing_mass_at_every_age():
    sim = acceptance_sim()
    pipe = projected({"arc-ev": acceptance_archetype()}, sim)
    made = pipe._build_aggregated(year(sim, BIRTH), "inflows", year(sim, BIRTH).inflow)
    per_unit_made = made.material_totals["Battery"] / 1000.0
    assert per_unit_made == battery_mass(BIRTH)

    retirement_years = [r.year for r in sim.years if r.outflow.get("A", 0.0) > 0]
    assert len(retirement_years) >= 20, "the fixture must retire units over many ages"
    for y in retirement_years:
        yr = year(sim, y)
        agg = pipe._build_aggregated(yr, "outflows", yr.outflow)
        # Exactly the 2030 mass times the units retired: not 2045's, not any
        # blend. Equality, not approx -- one cohort means one vintage.
        assert agg.material_totals["Battery treatment"] == battery_mass(BIRTH) * yr.outflow["A"], y
        # And it is NOT the calendar-year mass (the pre-change behaviour).
        if y != BIRTH:
            assert agg.material_totals["Battery treatment"] != pytest.approx(
                battery_mass(y) * yr.outflow["A"])


def test_the_acceptance_numbers_reach_the_lca_demand():
    """The vintage mass is what the solver is asked for, year by year."""
    sim = acceptance_sim()
    calls: list = []
    pipe = projected({"arc-ev": acceptance_archetype()}, sim, runner=fake_runner(calls))
    res = pipe.calculate("outflows")
    by_year = {r.year: r.total_impact for r in res[0].years}
    for y, total in by_year.items():
        n = year(sim, y).outflow.get("A", 0.0)
        # No prospective databases: every link stays on the base db (factor 1).
        expected = battery_mass(BIRTH) * n * -1.3
        assert total == pytest.approx(expected, rel=1e-12), y


# ── Use phase stays calendar ────────────────────────────────────────────────

EPK = [(2025, 0.20), (2045, 0.14)]


def epk(y: int) -> float:
    (y0, v0), (y1, v1) = EPK
    if y <= y0:
        return v0
    if y >= y1:
        return v1
    return v0 + (y - y0) / (y1 - y0) * (v1 - v0)


def use_phase_table(epk_basis=None) -> ParameterTable:
    return ParameterTable(parameters={
        "energy_per_km": Parameter(
            name="energy_per_km", base_value=99.0, time_basis=epk_basis,
            keyframes=[ParameterKeyframe(year=y, value=v) for y, v in EPK]),
        "annual_km": Parameter(name="annual_km", base_value=10000.0),
    })


def use_phase_archetype(node_basis=None) -> Archetype:
    return Archetype(id="arc-u", name="Car", bom=[
        stage("u", "Use Phase", "stock", [
            mat("u1", "Electricity", "elec", expr="energy_per_km * annual_km", unit="kWh",
                time_basis=node_basis),
        ]),
    ])


def mixed_age_sim():
    return simulate(
        {y: {"A": 100.0} for y in range(2025, 2041)}, 2025, 2040, ["A"],
        initial_stock={"A|4": 80.0, "A|11": 30.0},
    )


def test_a_keyframed_use_phase_parameter_takes_year_t_for_every_cohort():
    sim = mixed_age_sim()
    pipe = static({"arc-u": use_phase_archetype()}, sim, {"A": ("arc-u", 1.0)}, use_phase_table())
    for yr in sim.years:
        ages = [a for a, c in yr.stock_by_age["A"].items() if c > 0]
        assert len(ages) >= 2
        agg = pipe._build_aggregated(yr, "stock", yr.stock)
        assert agg.material_totals["Electricity"] == pytest.approx(
            yr.stock["A"] * epk(yr.year) * 10000.0, rel=1e-12), yr.year


# ── The cross: a vintage AND a calendar parameter in one expression ─────────

DENSITY = [(2015, 8.0), (2040, 4.0)]   # kg per kWh at manufacture: VINTAGE
YIELD = [(2025, 0.5), (2040, 0.95)]    # recycling yield at treatment: CALENDAR


def interp(anchors, y):
    (y0, v0), (y1, v1) = anchors
    if y <= y0:
        return v0
    if y >= y1:
        return v1
    return v0 + (y - y0) / (y1 - y0) * (v1 - v0)


def cross_table(density_basis="vintage", yield_basis="calendar") -> ParameterTable:
    return ParameterTable(parameters={
        "kg_per_kwh": Parameter(name="kg_per_kwh", base_value=999.0, time_basis=density_basis,
                                keyframes=[ParameterKeyframe(year=y, value=v) for y, v in DENSITY]),
        "recycling_yield": Parameter(name="recycling_yield", base_value=999.0,
                                     time_basis=yield_basis,
                                     keyframes=[ParameterKeyframe(year=y, value=v) for y, v in YIELD]),
    })


def cross_archetype() -> Archetype:
    return Archetype(id="arc-x", name="Pack", bom=[
        stage("e", "End of Life", "outflows", [
            mat("e1", "Recovered material", "steel_eol",
                expr="kg_per_kwh * 60 * recycling_yield"),
        ]),
    ])


def test_a_vintage_and_a_calendar_parameter_resolve_each_at_its_own_year():
    sim = simulate({y: {"A": 200.0} for y in range(2020, 2036)}, 2020, 2035, ["A"],
                   initial_stock={"A|3": 150.0, "A|8": 90.0, "A|14": 40.0}, weibull=(2.0, 7.0))
    pipe = static({"arc-x": cross_archetype()}, sim, {"A": ("arc-x", 1.0)}, cross_table())
    checked = 0
    for yr in sim.years:
        ages = {a: c for a, c in yr.outflow_by_age["A"].items() if c > 0}
        if len(ages) < 2:
            continue
        checked += 1
        expected = sum(c * interp(DENSITY, yr.year - a) * 60 * interp(YIELD, yr.year)
                       for a, c in ages.items())
        agg = pipe._build_aggregated(yr, "outflows", yr.outflow)
        assert agg.material_totals["Recovered material"] == pytest.approx(expected, rel=1e-12), yr.year
        # Per age, too: two ages in one year give two different densities and
        # ONE yield.
        for a in ages:
            flat = pipe._resolver.flatten("arc-x", "outflows", yr.year, yr.year - a)
            assert flat[0].quantity == pytest.approx(
                interp(DENSITY, yr.year - a) * 60 * interp(YIELD, yr.year), rel=1e-14)
    assert checked >= 10


# ── Overrides ───────────────────────────────────────────────────────────────


def test_a_vintage_parameter_in_a_use_phase_row_resolves_at_the_vintage():
    sim = mixed_age_sim()
    pipe = static({"arc-u": use_phase_archetype()}, sim, {"A": ("arc-u", 1.0)},
                  use_phase_table(epk_basis="vintage"))
    for yr in sim.years:
        expected = sum(c * epk(yr.year - a) * 10000.0 for a, c in yr.stock_by_age["A"].items())
        agg = pipe._build_aggregated(yr, "stock", yr.stock)
        assert agg.material_totals["Electricity"] == pytest.approx(expected, rel=1e-12), yr.year


def test_a_vintage_node_override_on_a_use_phase_row_resolves_its_parameters_at_the_vintage():
    sim = mixed_age_sim()
    pipe = static({"arc-u": use_phase_archetype(node_basis="vintage")}, sim,
                  {"A": ("arc-u", 1.0)}, use_phase_table())
    yr = year(sim, 2034)
    expected = sum(c * epk(2034 - a) * 10000.0 for a, c in yr.stock_by_age["A"].items())
    assert pipe._build_aggregated(yr, "stock", yr.stock).material_totals["Electricity"] == \
        pytest.approx(expected, rel=1e-12)


def eol_with_calendar_subtree() -> Archetype:
    """End of Life (vintage by default) > Battery pack component set to
    CALENDAR > a learning-rate material, plus a sibling at the default."""
    return Archetype(id="arc-ev", name="EV", bom=[
        stage("e", "End of Life", "outflows", [
            BOMNodeComponent("c1", "Battery pack", [
                mat("e1", "Battery treatment", "battery_eol", qty=BASE_MASS,
                    evolution=lr(RATE, LR_BASE)),
            ], time_basis="calendar"),
            mat("e2", "Steel scrap", "steel_eol", qty=BASE_MASS, evolution=lr(RATE, LR_BASE)),
        ]),
    ])


def BOMNodeComponent(nid, name, children, time_basis=None):
    from mapper.models.bom_schemas import BOMNode

    return BOMNode(id=nid, name=name, node_type="component", quantity=1.0, unit="piece",
                   children=children, time_basis=time_basis)


def test_a_calendar_override_on_an_end_of_life_subtree_resolves_at_t():
    sim = acceptance_sim()
    pipe = projected({"arc-ev": eol_with_calendar_subtree()}, sim)
    for y in (2036, 2041, 2050):
        yr = year(sim, y)
        agg = pipe._build_aggregated(yr, "outflows", yr.outflow)
        n = yr.outflow["A"]
        assert agg.material_totals["Battery treatment"] == pytest.approx(battery_mass(y) * n, rel=1e-12)
        # The sibling outside the override keeps the stage default (vintage).
        assert agg.material_totals["Steel scrap"] == battery_mass(BIRTH) * n


def test_the_nearest_ancestor_wins():
    from mapper.models.bom_schemas import BOMNode

    arc = Archetype(id="arc-ev", name="EV", bom=[
        stage("e", "End of Life", "outflows", [
            BOMNodeComponent("c1", "Pack", [
                BOMNode(id="c2", name="Module", node_type="component", quantity=1.0,
                        unit="piece", time_basis="vintage", children=[
                            mat("e1", "Cells", "battery_eol", qty=BASE_MASS,
                                evolution=lr(RATE, LR_BASE)),
                        ]),
                mat("e2", "Casing", "steel_eol", qty=BASE_MASS, evolution=lr(RATE, LR_BASE)),
            ], time_basis="calendar"),
        ], time_basis="vintage"),
    ])
    res = TimeBasisResolver({"arc-ev": arc})
    flat = {m.name: m.quantity for m in res.flatten("arc-ev", "outflows", 2045, 2030)}
    assert flat["Cells"] == battery_mass(2030)    # Module (vintage) beats Pack (calendar)
    assert flat["Casing"] == battery_mass(2045)   # Pack (calendar) beats the stage


def test_a_parameter_basis_beats_the_enclosing_node_basis():
    """Precedence: Parameter.time_basis, then the node, then the stage."""
    sim = mixed_age_sim()
    pipe = static({"arc-u": use_phase_archetype(node_basis="vintage")}, sim,
                  {"A": ("arc-u", 1.0)}, use_phase_table(epk_basis="calendar"))
    yr = year(sim, 2034)
    agg = pipe._build_aggregated(yr, "stock", yr.stock)
    assert agg.material_totals["Electricity"] == pytest.approx(
        yr.stock["A"] * epk(2034) * 10000.0, rel=1e-12)


# ── Fast path: byte-identical to main ───────────────────────────────────────


def _canonical(results: dict) -> str:
    return json.dumps(results, sort_keys=True)


def test_projects_without_vintage_relevant_content_are_byte_identical_to_main():
    """Full result JSON, every pipeline kind x scope plus Material Flows, from
    the live engines and from main's engines (frozen copies of 89f139a in
    tests/_main_reference), same inputs, same process, compared byte for byte.

    Same process means same libm and same solver, so this is exact on every
    platform. It replaced a comparison against a file written on a Mac, which
    Windows CI failed in the last digit (2341006.0200157915 vs
    2341006.020015792): the Weibull hazard and the learning-rate pow differ
    between the platforms' maths libraries, not between the two engines."""
    from tests._main_reference import dsm_lca_engine_89f139a as main_lca
    from tests._main_reference import material_flow_engine_89f139a as main_mf

    now = all_fast_path_results()
    main = all_fast_path_results(engines=(main_lca, main_mf))
    assert now.keys() == main.keys()
    for case in main:
        assert now[case].keys() == main[case].keys(), case
        for key in main[case]:
            assert _canonical(now[case][key]) == _canonical(main[case][key]), f"{case} / {key}"


def test_the_frozen_main_engines_still_reproduce_the_golden_file():
    """The frozen copies ARE main: on the platform the golden file was written
    on (macOS, 89f139a, commit 32d7bdf), they reproduce it exactly. Elsewhere
    the platform maths library moves the last digit, so the file cannot be
    compared byte for byte there; the in-process test above is the guarantee
    on every platform."""
    if sys.platform != "darwin":
        pytest.skip("golden file written with macOS libm; the in-process comparison covers this platform")
    from tests._main_reference import dsm_lca_engine_89f139a as main_lca
    from tests._main_reference import material_flow_engine_89f139a as main_mf

    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    main = json.loads(_canonical(all_fast_path_results(engines=(main_lca, main_mf))))
    assert main == golden


def test_the_fast_path_cases_really_are_outside_the_vintage_path():
    """Guards the guard: if a fixture case started exercising the vintage path
    the comparison above would be testing something else."""
    for name, archetypes, table, _sim, _m in fast_path_cases():
        res = TimeBasisResolver(archetypes, parameter_table=table)
        for aid in archetypes:
            for scope in ("stock", "outflows"):
                assert not res.in_play(aid, scope), (name, aid, scope)


# ── Engine parity ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("scope", ["inflows", "outflows", "all"])
def test_material_flows_and_the_fleet_pipeline_report_the_same_quantities(scope):
    sim = acceptance_sim()
    arcs = {"arc-ev": acceptance_archetype()}
    pipe = projected(arcs, sim)
    mf = compute_material_flows(sim, arcs, {"A": ("arc-ev", 1.0)}, scope)
    mf_by_name = {s.name: s.values for s in mf.materials}
    scopes = ("inflows", "stock", "outflows") if scope == "all" else (scope,)
    compared = 0
    for yr in sim.years:
        pipe_totals: dict[str, float] = {}
        for sc in scopes:
            counts = pipe._counts_for_year(yr, sc)
            agg = pipe._build_aggregated(yr, sc, counts)
            if agg is None:
                continue
            for k, v in agg.material_totals.items():
                pipe_totals[k] = pipe_totals.get(k, 0.0) + v
        for name, qty in pipe_totals.items():
            assert mf_by_name[name][yr.year] == qty, (name, yr.year)
            compared += 1
    # One inflow cohort is one manufacturing year; the other scopes span ages.
    assert compared >= (1 if scope == "inflows" else 20)


# ── Interpolate mode: background follows t, foreground follows v ────────────


def test_interpolate_mode_blends_on_the_calendar_year_with_vintage_quantities():
    sim = acceptance_sim()
    calls: list = []
    pipe = projected({"arc-ev": acceptance_archetype()}, sim, runner=fake_runner(calls),
                     prospective_dbs=PROSPECTIVE, fallback_base_db=DB, temporal_mode="interpolate")
    res = {r.year: r.total_impact for r in pipe.calculate("outflows")[0].years}
    n = year(sim, 2035).outflow["A"]
    # 2035 brackets 2030 <-> 2040 (frac 0.5) because the BACKGROUND follows
    # the calendar year. Following the vintage (2030, an anchor) would give a
    # single solve on pro-2030 and factor 0.9.
    expected = battery_mass(BIRTH) * n * -1.3 * (0.5 * 0.9 + 0.5 * 0.7)
    assert res[2035] == pytest.approx(expected, rel=1e-12)
    dbs_2035 = [{db for db, _ in d} for d in calls
                if d and abs(sum(d.values()) - battery_mass(BIRTH) * n) < 1e-6]
    assert {"pro-2030"} in dbs_2035 and {"pro-2040"} in dbs_2035


def test_block_mode_takes_the_calendar_years_anchor_not_the_vintages():
    """Block mode: each solve uses the nearest-earlier anchor of the CALENDAR
    year. A 2030-built unit retired in 2045 is treated on pro-2040, with its
    2030 battery mass. (Under interpolation the bracket db is passed in
    explicitly, so this is the mode where the rewrite year decides.)"""
    sim = acceptance_sim()
    calls: list = []
    pipe = projected({"arc-ev": acceptance_archetype()}, sim, runner=fake_runner(calls),
                     prospective_dbs=PROSPECTIVE, fallback_base_db=DB, temporal_mode="block")
    res = {r.year: r.total_impact for r in pipe.calculate("outflows")[0].years}
    for y, factor in ((2035, 0.9), (2045, 0.7), (2050, 0.7)):
        n = year(sim, y).outflow["A"]
        assert res[y] == pytest.approx(battery_mass(BIRTH) * n * -1.3 * factor, rel=1e-12), y
    assert any(db == "pro-2040" for d in calls for db, _ in d)


def test_forced_retirements_are_split_by_age_too():
    """A stock-driven fleet retires units by force (oldest first). The DSM
    keeps those in `forced_retirement_by_age`, not `outflow_by_age`; both
    must reach the vintage split, or the forced units fall into the residual
    and resolve at the calendar year."""
    sim = simulate(
        {}, 2025, 2040, ["A"],
        initial_stock={"A|2": 400.0, "A|6": 300.0, "A|11": 200.0},
        stock_driven={y: {"A": max(150.0, 900.0 - 110 * (y - 2025))} for y in range(2025, 2041)},
    )
    forced_years = [r for r in sim.years if sum(r.forced_retirement_by_age.get("A", {}).values()) > 0]
    assert len(forced_years) >= 3, "the fixture must force retirements"
    pipe = projected({"arc-ev": acceptance_archetype()}, sim)
    for yr in forced_years:
        ages: dict[int, float] = {}
        for src in (yr.outflow_by_age, yr.forced_retirement_by_age):
            for a, c in src.get("A", {}).items():
                ages[a] = ages.get(a, 0.0) + c
        expected = sum(c * battery_mass(yr.year - a) for a, c in ages.items())
        agg = pipe._build_aggregated(yr, "outflows", yr.outflow)
        assert agg.material_totals["Battery treatment"] == pytest.approx(expected, rel=1e-12), yr.year
    assert pipe.warnings == [], pipe.warnings


# ── Dependent subsystems: calendar, with a warning, and the run computes ────


def test_a_subsystem_eol_row_with_year_content_resolves_at_calendar_and_warns():
    sim = acceptance_sim()
    pipe = projected({"arc-ev": acceptance_archetype()}, sim, age_tracked=False,
                     subsystem_name="Charging stations")
    res = pipe.calculate("all")
    assert res and res[0].summary.total_impact != 0.0
    assert any("Charging stations" in w and "Battery treatment" in w for w in pipe.warnings), pipe.warnings
    yr = year(sim, 2045)
    agg = pipe._build_aggregated(yr, "outflows", yr.outflow)
    assert agg.material_totals["Battery treatment"] == pytest.approx(
        battery_mass(2045) * yr.outflow["A"], rel=1e-12)

    mf = compute_material_flows(sim, {"arc-ev": acceptance_archetype()}, {"A": ("arc-ev", 1.0)},
                                "outflows", age_tracked=False, subsystem_name="Charging stations")
    assert any("Charging stations" in w and "Battery treatment" in w for w in mf.warnings)


def test_a_subsystem_without_year_content_does_not_warn():
    sim = acceptance_sim()
    arc = Archetype(id="arc-ev", name="EV", bom=[
        stage("e", "End of Life", "outflows", [mat("e1", "Steel scrap", "steel_eol", qty=5.0)])])
    pipe = projected({"arc-ev": arc}, sim, age_tracked=False, subsystem_name="Stations")
    pipe.calculate("all")
    assert pipe.warnings == []


def _route_fixtures(monkeypatch, project="vintage-route-test"):
    """Registries for the real bom routes: a primary fleet with no year
    content, and one dependent subsystem whose archetype has a learning-rate
    end-of-life row."""
    from mapper.api import bom, dsm
    from mapper.api import subsystems as subs_api
    from mapper.core import subsystem_engine
    from mapper.models.bom_schemas import CohortMapping, CohortMappingEntry
    from mapper.models.subsystem_schemas import Subsystem, SubsystemCohortMapping

    sim = acceptance_sim()
    plain = Archetype(id="arc-plain", name="Car", bom=[
        stage("e", "End of Life", "outflows", [mat("p1", "Steel scrap", "steel_eol", qty=5.0)])])
    # Two year-dependent end-of-life rows: a learning rate (which the static
    # pipeline ignores without a lever, as it always has, and Material Flows
    # applies) and a keyframed parameter (which the static pipeline resolves
    # and Material Flows, handed pre-resolved archetypes, cannot see).
    station = Archetype(id="arc-st", name="Station", bom=[
        stage("e", "End of Life", "outflows", [
            mat("s1", "Battery treatment", "battery_eol", qty=BASE_MASS, evolution=lr(RATE, LR_BASE)),
            mat("s2", "Recovered material", "steel_eol", expr="kg_per_kwh * 60"),
        ]),
    ])
    sub = Subsystem(id="sub-1", name="Charging stations", type="dependent",
                    cohort_mappings={"st": SubsystemCohortMapping(archetype_id="arc-st")})
    sub_sim = simulate({BIRTH: {"st": 10.0}}, BIRTH, 2060, ["st"], weibull=(3.0, 9.0))

    monkeypatch.setattr(bom, "_current_project", lambda: project)
    monkeypatch.setattr(bom, "_get_system",
                        lambda _i: SimpleNamespace(name="Fleet", unit_name="cars", dimensions=[]))
    monkeypatch.setitem(dsm._results, project, {"sys": sim})
    monkeypatch.setitem(bom._archetypes, project, {"arc-plain": plain, "arc-st": station})
    monkeypatch.setitem(bom._cohort_mappings, project, {"sys": CohortMapping(
        mfa_system_id="sys", mappings=[CohortMappingEntry(cohort_key="A", archetype_id="arc-plain")])})
    monkeypatch.setitem(bom._dsm_lca_results, project, {})
    monkeypatch.setattr(subs_api, "get_subsystems_for_system", lambda _sid, _p=None: {"sub-1": sub})
    monkeypatch.setattr(subsystem_engine, "subsystem_has_stock_source", lambda _s: True)
    monkeypatch.setattr(subsystem_engine, "compute_subsystem_result", lambda *a, **k: sub_sim)
    monkeypatch.setattr(bom, "PersistentLCARunner", lambda: fake_runner())
    from mapper.api import parameters as params_api

    monkeypatch.setitem(params_api._tables, project, cross_table())
    return bom


def test_the_dsm_lca_route_carries_the_subsystem_warning_and_computes(monkeypatch):
    from mapper.models.bom_schemas import DSMLCARequest

    bom = _route_fixtures(monkeypatch)
    out = asyncio.run(bom.run_dsm_lca("sys", DSMLCARequest(methods=[list(GW)], scope="all")))
    assert out.results and out.results[0].summary.total_impact != 0.0
    hits = [w for w in out.warnings if "Charging stations" in w and "Recovered material" in w]
    assert len(hits) == 1, out.warnings
    assert "kg_per_kwh" in hits[0]


def test_the_material_flows_route_carries_the_subsystem_warning(monkeypatch):
    from mapper.models.bom_schemas import MaterialFlowRequest

    bom = _route_fixtures(monkeypatch)
    out = asyncio.run(bom.material_flows("sys", MaterialFlowRequest(scope="outflows")))
    assert out.materials
    assert any("Charging stations" in w and "Battery treatment" in w for w in out.warnings), out.warnings


# ── Workbook round trips ────────────────────────────────────────────────────


def test_bom_workbook_round_trips_time_basis_on_any_row():
    from mapper.api.bom import _build_export_workbook, _parse_bom_workbook

    arc = eol_with_calendar_subtree()
    arc.bom.append(stage("m", "Manufacturing", "inflows", [
        mat("m1", "Battery", "battery", qty=1.0, time_basis="vintage")], time_basis="calendar"))
    buf = io.BytesIO()
    _build_export_workbook(arc).save(buf)
    roots, warnings, _ = _parse_bom_workbook(load_workbook(io.BytesIO(buf.getvalue())))
    got = {}

    def walk(n):
        got[n.name] = n.time_basis
        for c in n.children or []:
            walk(c)

    for r in roots:
        walk(r)
    assert got["Battery pack"] == "calendar"
    assert got["Battery treatment"] is None and got["Steel scrap"] is None
    assert got["Manufacturing"] == "calendar"
    assert got["Battery"] == "vintage"
    assert not [w for w in warnings if "Time Basis" in w]


def test_bom_workbook_without_the_column_imports_as_inherit_and_bad_values_warn():
    from openpyxl import Workbook

    from mapper.api.bom import _parse_bom_workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "BOM"
    ws.append(["Stage", "Parent", "Name", "Type", "Quantity", "Unit", "Time Basis"])
    ws.append(["End of Life", "", "End of Life", "component", 1, "piece", ""])
    ws.append(["End of Life", "End of Life", "Steel", "material", 2, "kg", "someday"])
    roots, warnings, _ = _parse_bom_workbook(wb)
    assert roots[0].children[0].time_basis is None
    assert any("invalid Time Basis 'someday'" in w for w in warnings)


def test_parameter_workbook_round_trips_time_basis(monkeypatch):
    from mapper.api import parameters as params_api

    table = ParameterTable(parameters={
        "kg_per_kwh": Parameter(name="kg_per_kwh", base_value=5.0, time_basis="vintage"),
        "recycling_yield": Parameter(name="recycling_yield", base_value=0.9, time_basis="calendar"),
        "annual_km": Parameter(name="annual_km", base_value=10000.0),
    })
    buf = io.BytesIO()
    params_api._build_workbook(table).save(buf)
    monkeypatch.setattr(params_api, "_current_project", lambda: "vintage-param-test")
    upload = UploadFile(file=io.BytesIO(buf.getvalue()), filename="p.xlsx",
                        headers=Headers({"content-type": "application/octet-stream"}))
    out = asyncio.run(params_api.import_table(upload, mode="replace"))
    assert out.parameters["kg_per_kwh"].time_basis == "vintage"
    assert out.parameters["recycling_yield"].time_basis == "calendar"
    assert out.parameters["annual_km"].time_basis is None
    # "Time Basis" is a fixed column, never a scenario.
    assert "Time Basis" not in out.scenarios


def test_setting_time_basis_moves_the_hash_and_leaving_it_unset_does_not():
    from mapper.core.content_hash import bom_hash, parameter_table_hash

    arc = acceptance_archetype()
    before = bom_hash(arc)
    # Unset is hashed as nothing at all, so every stored hash stays valid.
    assert bom_hash(arc.model_copy(deep=True)) == before
    arc2 = arc.model_copy(deep=True)
    arc2.bom[1].time_basis = "calendar"
    assert bom_hash(arc2) != before

    t = use_phase_table()
    t2 = use_phase_table(epk_basis="vintage")
    assert parameter_table_hash(t) != parameter_table_hash(t2)


def test_the_impact_route_carries_the_subsystem_warning_and_computes(monkeypatch):
    """POST /impact/calculate through the app, worker run to completion with
    the LCA solve faked: the subsystem warning reaches the result's meta."""
    import bw2data
    import httpx

    from mapper.api import bom, dsm
    from mapper.api import impact as impact_api
    from mapper.api import subsystems as subs_api
    from mapper.main import app
    from mapper.models.bom_schemas import CohortMapping, CohortMappingEntry
    from mapper.models.dsm_schemas import DimensionDef, SystemDefinition, TimeHorizon
    from mapper.models.subsystem_schemas import Subsystem, SubsystemCohortMapping

    project = impact_api._current_project()
    sim = acceptance_sim()
    system = SystemDefinition(id="sys-v", name="Fleet", time_horizon=TimeHorizon(start_year=BIRTH, end_year=2060),
                              dimensions=[DimensionDef(name="kind", display_name="Kind", labels=["A"])])
    plain = Archetype(id="arc-plain-v", name="Car", bom=[
        stage("e", "End of Life", "outflows", [mat("p1", "Steel scrap", "steel_eol", qty=5.0)])])
    station = Archetype(id="arc-st-v", name="Station", bom=[
        stage("e", "End of Life", "outflows", [
            mat("s2", "Recovered material", "steel_eol", expr="kg_per_kwh * 60")])])
    sub = Subsystem(id="sub-v", name="Charging stations", type="dependent",
                    cohort_mappings={"st": SubsystemCohortMapping(archetype_id="arc-st-v")})
    sub_sim = simulate({BIRTH: {"st": 10.0}}, BIRTH, 2060, ["st"], weibull=(3.0, 9.0))

    from mapper.api import parameters as params_api

    monkeypatch.setitem(dsm._systems.setdefault(project, {}), "sys-v", system)
    monkeypatch.setitem(dsm._results.setdefault(project, {}), "sys-v", sim)
    monkeypatch.setitem(bom._archetypes.setdefault(project, {}), "arc-plain-v", plain)
    monkeypatch.setitem(bom._archetypes[project], "arc-st-v", station)
    monkeypatch.setitem(bom._cohort_mappings.setdefault(project, {}), "sys-v", CohortMapping(
        mfa_system_id="sys-v", mappings=[CohortMappingEntry(cohort_key="A", archetype_id="arc-plain-v")]))
    monkeypatch.setitem(params_api._tables, project, cross_table())
    monkeypatch.setattr(subs_api, "get_subsystems_for_system", lambda _sid, _p=None: {"sub-v": sub})
    monkeypatch.setattr(impact_api, "subsystem_has_stock_source", lambda _s: True)
    monkeypatch.setattr(impact_api, "compute_subsystem_result", lambda *a, **k: sub_sim)

    class _Runner:
        factorizations = redo_calls = method_switches = 0

        def __call__(self, demand, methods):
            return fake_runner()(demand, methods)

    monkeypatch.setattr(impact_api, "PersistentLCARunner", _Runner)
    monkeypatch.setattr(bw2data, "methods", {GW: {}})

    # The worker publishes progress with loop.call_soon_threadsafe on the
    # loop that served the POST, so that loop must stay alive until the worker
    # is done. A bare TestClient().post() closes its portal loop on return and
    # the worker then failed with "Event loop is closed" (Windows CI: the
    # worker is slower there, so it lost the race; the Mac happened to win it).
    # httpx's ASGITransport goes through the app's routing like TestClient, and
    # unlike `with TestClient(app)` it does not run the startup hook, which
    # reinstalls the parameter tables and would drop the fixture's table.
    async def post_and_wait():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.post("/api/impact/calculate", json={
                "mfa_system_id": "sys-v", "mode": "static", "scope": "all",
                "methods": [list(GW)]})
            assert r.status_code == 200, r.text
            task = impact_api._TASKS[r.json()["task_id"]]
            for _ in range(600):
                if task.done:
                    break
                await asyncio.sleep(0.05)
            return task

    task = asyncio.run(post_and_wait())
    assert task.done and not task.error, task.error
    meta = task.result.meta
    hits = [w for w in meta.warnings if "Charging stations" in w and "Recovered material" in w]
    assert len(hits) == 1, meta.warnings
    assert task.result.results[0].summary.total_impact != 0.0
