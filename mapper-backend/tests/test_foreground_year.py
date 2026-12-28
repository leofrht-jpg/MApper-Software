# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Every path resolves the foreground at the year it computes for.

The report: one archetype with a learning rate and one without gave identical
results. ``resolve_quantity`` was right, but only the fleet Projected pipeline
and Material Flows ever called it. Each path is driven through its real route
on a real (tiny) Brightway world, with 100 kg at -2% per year from 2025 next
to the same 100 kg without a rate. At 2040: 100 x 0.98^15 = 73.86 kg.
"""
from __future__ import annotations

import time

import pytest

pytest.importorskip("bw2data")
pytest.importorskip("bw2calc")

from fastapi.testclient import TestClient  # noqa: E402

from tests import _foreground_world as W  # noqa: E402
from tests._foreground_world import (  # noqa: E402
    ACID, GWP, METHODS, Q0, Q2040, archetype, at, learning, material, pro,
)


@pytest.fixture()
def client():
    from mapper.main import app

    with W.world([
        archetype("rate", material(evolution=learning())),
        archetype("flat", material()),
    ]):
        yield TestClient(app)


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _poll(c, url):
    for _ in range(300):
        g = c.get(url)
        if g.status_code != 409:
            return _ok(g)
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def _single(c, aid, **kw):
    return _ok(c.post("/api/lca/calculate-archetype",
                      json={"archetype_id": aid, "methods": METHODS, **kw}))


def _contribution(c, aid, **kw):
    return _ok(c.post("/api/lca/contribution-analysis", json={
        "target_type": "archetype", "archetype_id": aid, "method": list(GWP), **kw}))


def _multi_year(c, aid, **kw):
    t = _ok(c.post("/api/lca/contribution-analysis/multi-year", json={
        "target_type": "archetype", "archetype_id": aid, "method": list(GWP), **kw}))
    return _poll(c, f"/api/lca/contribution-analysis/multi-year/{t['task_id']}")


def _mc(c, aid, **kw):
    t = _ok(c.post("/api/lca/monte-carlo", json={
        "archetype_id": aid, "methods": METHODS, "iterations": 5, "seed": 3, **kw}))
    return _poll(c, f"/api/lca/monte-carlo/{t['task_id']}")


def _paired(c, ids, **kw):
    t = _ok(c.post("/api/lca/monte-carlo/multi", json={
        "archetype_ids": ids, "methods": METHODS, "iterations": 5, "seed": 3, **kw}))
    return _poll(c, f"/api/lca/monte-carlo/multi/{t['task_id']}")


def _trajectory(c, aid, **kw):
    r = _ok(c.post("/api/lca/calculate-archetype-trajectory", json={
        "archetype_id": aid, "methods": METHODS, "base_db": W.BASE, "iam": "remind",
        "ssp": "SSP2-NPi", **kw}))
    return {y["year"]: {tuple(m["method"]): m["score"] for m in y["method_scores"]} for y in r["years"]}


def _scores(res):
    return {tuple(m["method"]): m["score"] for m in res["results"]}


# ── Single product ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("aid,expected", [("rate", Q2040), ("flat", Q0)])
def test_single_prospective(client, aid, expected):
    res = _single(client, aid, compute_database=pro(2040))
    assert _scores(res)[GWP] == pytest.approx(expected)
    assert _scores(res)[ACID] == pytest.approx(expected / 2)
    # The quantity on screen and in Excel is the one behind the score.
    assert res["results"][0]["contributions"][0]["quantity"] == pytest.approx(expected)


@pytest.mark.parametrize("aid", ["rate", "flat"])
def test_single_static_keeps_the_quantities_as_entered(client, aid):
    assert _scores(_single(client, aid))[GWP] == pytest.approx(Q0)


def test_multi_item_prospective(client):
    res = _ok(client.post("/api/lca/calculate-multi-product", json={
        "items": [{"type": "archetype", "archetype_id": a} for a in ("rate", "flat")],
        "methods": METHODS, "compute_database": pro(2040)}))
    got = {i["item_id"]: _scores(i["archetype_result"]) for i in res["items"]}
    assert got["rate"][GWP] == pytest.approx(Q2040)
    assert got["rate"][ACID] == pytest.approx(Q2040 / 2)
    assert got["flat"][GWP] == pytest.approx(Q0)


@pytest.mark.parametrize("mode", ["block", "interpolate"])
def test_trajectory(client, mode):
    rate = _trajectory(client, "rate", temporal_mode=mode)
    flat = _trajectory(client, "flat", temporal_mode=mode)
    assert sorted(rate) == list(range(2030, 2051))
    for y in rate:  # every year, not only the anchors
        assert rate[y][GWP] == pytest.approx(at(y))
        assert rate[y][ACID] == pytest.approx(at(y) / 2)
        assert flat[y][GWP] == pytest.approx(Q0)


# ── Contribution analysis ────────────────────────────────────────────────────


@pytest.mark.parametrize("aid,expected", [("rate", Q2040), ("flat", Q0)])
def test_contribution_prospective(client, aid, expected):
    res = _contribution(client, aid, compute_database=pro(2040))
    assert res["score"] == pytest.approx(expected)
    assert res["by_stage"][0]["score"] == pytest.approx(expected)


def test_contribution_static_at_the_chosen_year(client):
    assert _contribution(client, "rate", year=2040)["score"] == pytest.approx(Q2040)
    assert _contribution(client, "flat", year=2040)["score"] == pytest.approx(Q0)


@pytest.mark.parametrize("pattern", [None, W.PATTERN])
def test_contribution_multi_year(client, pattern):
    for aid, want in (("rate", at), ("flat", lambda _y: Q0)):
        res = _multi_year(client, aid, years=[2030, 2040], compute_database_pattern=pattern)
        assert {p["year"]: p["score"] for p in res["trajectory"]} == pytest.approx(
            {2030: want(2030), 2040: want(2040)})


def test_multi_year_uses_each_calendar_year_even_if_the_registry_disagrees(client, monkeypatch):
    from mapper.core import plca_storage

    monkeypatch.setattr(plca_storage, "get_metadata", lambda _p, _db: {"year": 2050})
    res = _multi_year(client, "rate", years=[2030, 2040], compute_database_pattern=W.PATTERN)
    assert {p["year"]: p["score"] for p in res["trajectory"]} == pytest.approx(
        {2030: at(2030), 2040: at(2040)})


# ── Monte Carlo ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("aid,expected", [("rate", Q2040), ("flat", Q0)])
def test_monte_carlo_prospective(client, aid, expected):
    d = {tuple(x["method"]): x for x in _mc(client, aid, compute_database=pro(2040))["distributions"]}
    for m, want in ((GWP, expected), (ACID, expected / 2)):
        assert d[m]["deterministic"] == pytest.approx(want)
        assert d[m]["samples"] == pytest.approx([want] * 5)


def test_monte_carlo_paired_prospective(client):
    res = _paired(client, ["rate", "flat"], compute_database=pro(2040))
    for it, want in zip(res["items"], (Q2040, Q0)):
        d = {tuple(x["method"]): x for x in it["distributions"]}
        assert d[GWP]["samples"] == pytest.approx([want] * 5)
        assert d[ACID]["samples"] == pytest.approx([want / 2] * 5)


# ── Fleet ────────────────────────────────────────────────────────────────────


def _fleet(kind, years=(2025, 2040)):
    """Per-year GWP of one unit entering each year."""
    from mapper.api import bom
    from mapper.core.bw2_wrapper import MultiDBPersistentRunner
    from mapper.core.dsm_lca_engine import DSMLCAPipeline, ProjectedDSMLCAPipeline
    from mapper.core.material_flow_engine import compute_material_flows
    from mapper.models.dsm_schemas import SimulationResult, SimulationSummary, YearResult

    arcs = dict(bom._proj_archetypes())
    out = {}
    for aid in ("rate", "flat"):
        sim = SimulationResult(system_id="s", years=[
            YearResult(year=y, stock={aid: 1.0}, stock_by_age={}, inflow={aid: 1.0}, outflow={},
                       outflow_by_age={}) for y in years],
            summary=SimulationSummary(total_stock_start=1.0, total_stock_end=1.0,
                                      total_inflows=2.0, total_outflows=0.0))
        maps = {aid: (aid, 1.0)}
        if kind == "material-flows":
            mf = compute_material_flows(sim, arcs, maps, "inflows")
            out[aid] = dict(mf.materials[0].values)
            continue
        common = dict(simulation_result=sim, archetypes=arcs, cohort_mappings=maps,
                      methods=[GWP, ACID], lca_runner=MultiDBPersistentRunner())
        pipe = DSMLCAPipeline(**common) if kind == "static" else ProjectedDSMLCAPipeline(
            **common, prospective_dbs=[(pro(y), y) for y in W.YEARS], fallback_base_db=W.BASE,
            temporal_mode=kind.split("-")[1])
        res = pipe.calculate("inflows")
        assert [y.total_impact for y in res[1].years] == pytest.approx(
            [y.total_impact / 2 for y in res[0].years])
        out[aid] = {y.year: y.total_impact for y in res[0].years}
    return out


@pytest.mark.parametrize("kind", [
    "static", "projected-block", "projected-interpolate", "material-flows"])
def test_fleet(client, kind):
    got = _fleet(kind)
    assert got["rate"] == pytest.approx({2025: Q0, 2040: Q2040})
    assert got["flat"] == pytest.approx({2025: Q0, 2040: Q0})


# ── The rule for the year ────────────────────────────────────────────────────


def _install(*arcs):
    from mapper.api import bom

    for a in arcs:
        bom._proj_archetypes()[a.id] = a


def _params(**values):
    """``name=number`` or ``name={year: value}`` (keyframes)."""
    from mapper.api import parameters
    from mapper.models.parameter_schemas import Parameter, ParameterKeyframe, ParameterTable

    parameters._tables[parameters._current_project()] = ParameterTable(parameters={
        n: Parameter(name=n, base_value=v) if not isinstance(v, dict) else Parameter(
            name=n, base_value=next(iter(v.values())),
            keyframes=[ParameterKeyframe(year=y, value=x) for y, x in v.items()])
        for n, v in values.items()})


def test_the_result_says_which_year_and_how_many_rows_change(client):
    res = _single(client, "rate", compute_database=pro(2040))
    assert (res["foreground_year"], res["evolving_materials"], res["warnings"]) == (2040, 1, [])
    static = _single(client, "rate")
    assert (static["foreground_year"], static["evolving_materials"]) == (None, 1)
    assert _single(client, "flat")["evolving_materials"] == 0
    # A static run against the base BY NAME is still static: no year, no warning.
    named = _single(client, "rate", compute_database=W.BASE)
    assert (named["foreground_year"], named["warnings"]) == (None, [])


def test_the_year_comes_from_the_registry_not_the_name(client):
    import bw2data

    from mapper.core import plca_storage

    plca_storage.register(bw2data.projects.current, {
        "name": pro(2040), "base_db": W.BASE, "iam": "remind", "ssp": "SSP2-NPi", "year": 2035})
    res = _single(client, "rate", compute_database=pro(2040))
    assert res["foreground_year"] == 2035
    assert _scores(res)[GWP] == pytest.approx(at(2035))


def test_a_prospective_database_without_a_year_keeps_the_quantities_and_warns(client):
    import bw2data

    from mapper.core import plca_storage

    plca_storage.unregister(bw2data.projects.current, pro(2040))
    res = _single(client, "rate", compute_database=pro(2040))
    assert _scores(res)[GWP] == pytest.approx(Q0)
    assert [w for w in res["warnings"] if "no year on record" in w and pro(2040) in w]
    mc = _mc(client, "rate", compute_database=pro(2040))
    assert any("no year on record" in w for w in mc["warnings"])
    paired = _paired(client, ["rate", "flat"], compute_database=pro(2040))
    assert sum("no year on record" in w for w in paired["warnings"]) == 1
    # Contribution analysis has a second source: the year the user chose.
    assert _contribution(client, "rate", compute_database=pro(2040), year=2040)["score"] == \
        pytest.approx(Q2040)


def test_the_database_year_wins_over_the_chosen_one(client):
    res = _contribution(client, "rate", compute_database=pro(2040), year=2030)
    assert res["score"] == pytest.approx(Q2040)
    assert (res["year"], res["foreground_year"]) == (2030, 2040)


def test_a_static_contribution_without_a_year_is_unchanged(client):
    res = _contribution(client, "rate")
    assert res["score"] == pytest.approx(Q0)
    assert res["foreground_year"] is None


@pytest.mark.parametrize("evolution,q2040,q2030", [
    (W.rebound(0.01), Q0 * 1.01 ** 15, Q0 * 1.01 ** 5),
    (W.milestones(), 70.0, 90.0),
])
def test_rebound_and_milestones(client, evolution, q2040, q2030):
    _install(archetype("other", material(evolution=evolution)))
    assert _scores(_single(client, "other", compute_database=pro(2040)))[GWP] == pytest.approx(q2040)
    assert _scores(_single(client, "other"))[GWP] == pytest.approx(Q0)
    tr = _multi_year(client, "other", years=[2030, 2040])["trajectory"]
    assert [p["score"] for p in tr] == pytest.approx([q2030, q2040])


def test_keyframes_and_the_learning_rate_use_the_same_year(client):
    _params(mass={2025: 100.0, 2045: 200.0})  # 175 in 2040
    _install(archetype("both", material(qty=1.0, quantity_expression="mass", evolution=learning())))
    want = 175.0 * 0.98 ** 15
    assert _scores(_single(client, "both", compute_database=pro(2040)))[GWP] == pytest.approx(want)
    assert _contribution(client, "both", compute_database=pro(2040))["score"] == pytest.approx(want)
    assert _trajectory(client, "both")[2040][GWP] == pytest.approx(want)
    assert _mc(client, "both", compute_database=pro(2040))["distributions"][0]["samples"] == \
        pytest.approx([want] * 5)
    assert _scores(_single(client, "both"))[GWP] == pytest.approx(100.0)  # no year: as before


def test_a_childs_learning_rate_survives_the_splice(client):
    from mapper.models.bom_schemas import ArchetypeInclude

    _install(archetype("parent", material("Frame", "a2"),
                       includes=[ArchetypeInclude(archetype_id="rate", quantity=2.0)]))
    want = Q0 + 2 * Q2040
    res = _single(client, "parent", compute_database=pro(2040))
    assert _scores(res)[GWP] == pytest.approx(want)
    assert res["evolving_materials"] == 1
    assert _contribution(client, "parent", compute_database=pro(2040))["score"] == pytest.approx(want)
    assert _mc(client, "parent", compute_database=pro(2040))["distributions"][0]["samples"] == \
        pytest.approx([want] * 5)


def test_rows_sharing_an_activity_keep_their_own_quantity(client):
    _install(archetype("shared", material("A", evolution=learning()), material("B")))
    res = _single(client, "shared", compute_database=pro(2040))
    got = {c["name"]: (c["quantity"], c["impact"]) for c in res["results"][0]["contributions"]}
    assert got["A"] == pytest.approx((Q2040, Q2040))
    assert got["B"] == pytest.approx((Q0, Q0))


# ── Monte Carlo: the sampled factor multiplies the evolved quantity ──────────


@pytest.mark.parametrize("how", ["row", "parameter"])
@pytest.mark.parametrize("paired", [False, True])
def test_the_sampled_factor_multiplies_the_evolved_quantity(client, how, paired):
    from mapper.api import parameters
    from mapper.models.bom_schemas import RowUncertainty

    unc = RowUncertainty(pedigree={"reliability": 5, "completeness": 5}, basic_variance=0.01)
    if how == "row":
        a, b = (material(evolution=e, uncertainty=unc) for e in (learning(), None))
    else:
        _params(mass=Q0)
        t = parameters._table_for()
        t.parameters["mass"] = t.parameters["mass"].model_copy(update={"uncertainty": unc})
        a, b = (material(qty=1.0, quantity_expression="mass", evolution=e) for e in (learning(), None))
    _install(archetype("mc-rate", a), archetype("mc-flat", b))

    def samples(aid, db):
        if paired:
            r = _paired(client, [aid, "flat"], compute_database=db)["items"][0]
        else:
            r = _mc(client, aid, compute_database=db)
        return [d["samples"] for d in r["distributions"]]

    rate, flat = samples("mc-rate", pro(2040)), samples("mc-flat", pro(2040))
    static = samples("mc-rate", None)
    assert len(set(flat[0])) == 5  # it really samples
    for m in (0, 1):  # both indicators
        assert rate[m] == pytest.approx([x * 0.98 ** 15 for x in flat[m]])
        assert static[m] == pytest.approx(flat[m])


def test_pedigree_coverage_weighs_the_evolved_quantities(client):
    _install(archetype("cov", material("A", evolution=learning()), material("B", "a2")))
    r = _ok(client.get("/api/lca/material-pedigree/coverage", params={
        "archetype_id": "cov", "method": "|".join(GWP), "compute_database": pro(2040)}))
    assert {u["name"]: u["impact"] for u in r["top_unscored"]} == pytest.approx({"A": Q2040, "B": Q0})


# ── Contribution cache ───────────────────────────────────────────────────────


@pytest.mark.parametrize("route,body", [
    ("apply-learning-rate", {"learning_rate": -0.05}),
    ("apply-rebound-effect", {"rebound_rate": 0.02}),
    ("apply-milestones", {"node_id": "n-Steel", "milestones": [
        {"year": 2030, "quantity": 10.0}, {"year": 2050, "quantity": 30.0}]}),
])
def test_editing_an_evolution_clears_the_cached_tree(client, route, body):
    from mapper.models.bom_schemas import ArchetypeInclude

    _install(archetype("parent", material("Frame", "a2"),
                       includes=[ArchetypeInclude(archetype_id="rate", quantity=1.0)]))
    kw = dict(compute_database=pro(2040))
    assert _contribution(client, "rate", **kw)["score"] == pytest.approx(Q2040)
    assert _contribution(client, "parent", **kw)["score"] == pytest.approx(Q0 + Q2040)
    _ok(client.post(f"/api/bom/archetypes/rate/{route}", json=body))
    want = {"apply-learning-rate": Q0 * 0.95 ** 15, "apply-rebound-effect": Q0 * 1.02 ** 15,
            "apply-milestones": 20.0}[route]
    res = _contribution(client, "rate", **kw)
    assert (res["score"], res["cached"]) == (pytest.approx(want), False)
    # An archetype that INCLUDES the edited one is stale too.
    assert _contribution(client, "parent", **kw)["score"] == pytest.approx(Q0 + want)


def test_editing_a_keyframed_parameter_clears_the_cached_tree(client):
    from mapper.api import parameters

    _params(mass={2025: 100.0, 2045: 200.0})
    _install(archetype("expr", material(qty=1.0, quantity_expression="mass")))
    kw = dict(compute_database=pro(2040))
    assert _contribution(client, "expr", **kw)["score"] == pytest.approx(175.0)
    assert _contribution(client, "expr", **kw)["cached"] is True
    table = parameters._table_for().model_dump(mode="json")
    table["parameters"]["mass"]["keyframes"][1]["value"] = 300.0
    _ok(client.put("/api/parameters/table", json=table))
    assert _contribution(client, "expr", **kw)["score"] == pytest.approx(250.0)


def test_the_foreground_year_is_part_of_the_cached_identity(client):
    from mapper.core import plca_storage
    import bw2data

    kw = dict(compute_database=pro(2040))
    _contribution(client, "rate", **kw)
    plca_storage.register(bw2data.projects.current, {
        "name": pro(2040), "base_db": W.BASE, "iam": "remind", "ssp": "SSP2-NPi", "year": 2030})
    assert _contribution(client, "rate", **kw)["score"] == pytest.approx(at(2030))


# ── Fleet: static follows the projected pipeline's rule ──────────────────────


def test_static_fleet_equals_projected_on_copies_of_the_base(client):
    """Every stage, ages and vintages included: with prospective databases that
    are copies of the base, only the foreground is left to disagree."""
    from mapper.core.bw2_wrapper import MultiDBPersistentRunner
    from mapper.core.dsm_lca_engine import DSMLCAPipeline, ProjectedDSMLCAPipeline
    from mapper.models.bom_schemas import Archetype, BOMNode
    from tests._vintage_fixtures import simulate

    arc = Archetype(id="life", name="life", bom=[
        BOMNode(id=s, name=n, node_type="component", quantity=1.0, unit="unit", scope=s, children=[
            material(f"{s} evolving", evolution=e, id=f"{s}-1"), material(f"{s} fixed", "a2", id=f"{s}-2")])
        for s, n, e in (("inflows", "Manufacturing", learning()), ("stock", "Use Phase", W.rebound()),
                        ("outflows", "End of Life", W.milestones()))])
    sim = simulate({y: {"A": 10.0} for y in range(2025, 2046)}, 2025, 2045, ["A"], weibull=(3.0, 6.0))
    common = dict(simulation_result=sim, archetypes={"life": arc}, cohort_mappings={"A": ("life", 1.0)},
                  methods=[GWP, ACID])
    for scope in ("inflows", "stock", "outflows", "all"):
        s = DSMLCAPipeline(**common, lca_runner=MultiDBPersistentRunner()).calculate(scope)
        p = ProjectedDSMLCAPipeline(
            **common, lca_runner=MultiDBPersistentRunner(), fallback_base_db=W.BASE,
            prospective_dbs=[(pro(y), y) for y in W.YEARS]).calculate(scope)
        for a, b in zip(s, p):
            assert [y.total_impact for y in a.years] == pytest.approx([y.total_impact for y in b.years])
    # ... and it is the evolution that both apply, not two flat runs agreeing.
    pipe = DSMLCAPipeline(**common, lca_runner=MultiDBPersistentRunner())
    assert pipe._flatten("life", 2040, "inflows")[0].quantity == pytest.approx(Q2040)
    assert pipe._resolver.in_play("life", "outflows")


def test_year_none_is_the_flatten_as_it_was():
    from mapper.core.bom_engine import flatten_bom, flatten_root_with_amounts

    root = archetype("x", material("A", qty=0.1 + 0.2, evolution=learning()), material("B")).bom[0]
    pairs = flatten_root_with_amounts(root, {"Manufacturing": 3.0})
    assert [m.model_dump() for m, _ in pairs] == [m.model_dump() for m in flatten_bom(root)]
    assert [m.quantity for m, _ in flatten_root_with_amounts(root, {}, year=2040)] == \
        pytest.approx([0.3 * 0.98 ** 15, Q0])


# ── Exports ──────────────────────────────────────────────────────────────────


def _cells(response):
    from io import BytesIO

    from openpyxl import load_workbook

    assert response.status_code == 200, response.text
    return [[c for c in row] for ws in load_workbook(BytesIO(response.content))
            for row in ws.iter_rows(values_only=True)]


def _foreground_cells(response):
    return [r[1] for r in _cells(response) if r and str(r[0]).startswith("Foreground quantities")]


AS_ENTERED = "as entered (the run has no year; 1 material changes over time)"


def test_exports_state_the_year_and_the_evolved_quantity(client):
    c = client
    pro_r, stat = _single(c, "rate", compute_database=pro(2040)), _single(c, "rate")
    x = c.post("/api/lca/export-archetype", json={"results": [pro_r, stat]})
    assert _foreground_cells(x) == ["at 2040", AS_ENTERED]
    steel = [r for r in _cells(x) if len(r) > 4 and r[1] == "Steel"]
    assert steel and steel[0][4] == pytest.approx(Q2040)

    run = {"db_name": pro(2040), "iam": "remind", "ssp": "SSP2-NPi", "year": 2040, "result": pro_r}
    base = {"archetype_name": "rate", "scope": "all"}
    x = c.post("/api/impact/export-single-product-static", json={
        **base, "scenarios": [{"label": "Base", "result": stat}]})
    assert _foreground_cells(x) == [AS_ENTERED]
    x = c.post("/api/impact/export-single-product-prospective", json={**base, "runs": [run]})
    assert [r for r in _cells(x) if r[:5] == [pro(2040), "remind", "SSP2-NPi", 2040, "at 2040"]]
    x = c.post("/api/impact/export-single-product-comparison", json={
        **base, "static_result": stat, "projected_runs": [run]})
    assert _foreground_cells(x) == [AS_ENTERED]
    assert [r for r in _cells(x) if r[:5] == [pro(2040), "remind", "SSP2-NPi", 2040, "at 2040"]]

    multi = _ok(c.post("/api/lca/calculate-multi-product", json={
        "items": [{"type": "archetype", "archetype_id": a} for a in ("rate", "flat")],
        "methods": METHODS, "compute_database": pro(2040)}))
    x = c.post("/api/impact/export-multi-product", json={
        "result": multi, "scope": "all", "compute_database": pro(2040)})
    assert [r[-1] for r in _cells(x) if r[1:2] == ["archetype"] and r[0] in (1, 2)][:2] == ["at 2040"] * 2


def test_monte_carlo_and_contribution_exports_state_the_year(client):
    c = client
    kw = dict(compute_database=pro(2040))
    x = c.post("/api/lca/monte-carlo/export", json={"result": _mc(c, "rate", **kw)})
    assert _foreground_cells(x) == ["at 2040"]
    x = c.post("/api/lca/monte-carlo/multi/export", json={"result": _paired(c, ["rate", "flat"], **kw)})
    assert _foreground_cells(x) == ["at 2040"]
    x = c.post("/api/lca/monte-carlo/multi/export", json={"result": _paired(c, ["rate", "flat"])})
    assert _foreground_cells(x) == [AS_ENTERED, "as entered"]
    x = c.post("/api/lca/contribution-analysis/export", json={"result": _contribution(c, "rate", **kw)})
    assert _foreground_cells(x) == ["at 2040"]
    x = c.post("/api/lca/contribution-analysis/multi-year/export", json={
        "result": _multi_year(c, "rate", years=[2030, 2040])})
    assert _foreground_cells(x) == ["at 2030", "at 2040"]


def test_a_result_stored_before_this_says_not_recorded(client):
    old = _single(client, "rate", compute_database=pro(2040))
    old.pop("foreground_year"), old.pop("evolving_materials")
    assert _foreground_cells(client.post("/api/lca/export-archetype", json={"results": [old]})) == \
        ["not recorded"]


# ── The marker that tells an old result from a new one ──────────────────────

def test_a_contribution_result_records_the_evolving_materials(client):
    """None means computed before 0.5.6, so a new result never leaves it None."""
    for aid, n in (("rate", 1), ("flat", 0)):
        for db in (None, pro(2040)):
            assert _contribution(client, aid, compute_database=db)["evolving_materials"] == n
            # The second call is served from the cache and says the same.
            assert _contribution(client, aid, compute_database=db)["evolving_materials"] == n
    act = _ok(client.post("/api/lca/contribution-analysis", json={
        "target_type": "activity", "database": W.BASE, "code": "a1", "method": list(GWP)}))
    assert act["evolving_materials"] is None  # an activity has no quantities to evolve


def test_the_archetype_list_says_which_archetypes_evolve():
    from mapper.main import app
    from mapper.models.bom_schemas import ArchetypeInclude

    child = archetype("child", material(evolution=learning()))
    parent = archetype("parent", material(name="Own"), includes=[
        ArchetypeInclude(archetype_id="child", quantity=1.0)])
    with W.world([child, parent, archetype("flat", material())]):
        rows = {a["id"]: a["evolving_materials"] for a in _ok(TestClient(app).get("/api/bom/archetypes"))}
    assert rows == {"child": 1, "parent": 1, "flat": 0}
