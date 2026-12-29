# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A calculation route refuses a request that names another project.

The five routes ignored ``X-Mapper-Project``, so a caller whose idea of the open
project was out of date got numbers from another project. Each route is driven
over HTTP on a tiny Brightway world in a temporary folder, with the real
calculation behind it: a matching header computes, a different one is a 409 and
nothing starts, and no header computes as before.

Two of the routes call another guarded one as a plain function (multi-product
calls the archetype route, the scenario fan-out calls ``/impact/calculate``), and
AESA parameter cases call the archetype route too, so those paths are included.
"""
from __future__ import annotations

import time

import pytest

pytest.importorskip("bw2data")
pytest.importorskip("bw2calc")

import bw2data  # noqa: E402
from anyio.from_thread import start_blocking_portal  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tests import _foreground_world as W  # noqa: E402
from tests._foreground_world import BASE, METHODS, Q0, archetype, material  # noqa: E402
from tests.test_aesa_single_product import _single_product, _sp_config  # noqa: E402

SYS = "guard-sys"


@pytest.fixture()
def world():
    """(client, project name), with one archetype and a one-cohort fleet."""
    from mapper.api import bom, dsm, parameters
    from mapper.main import app
    from mapper.models.bom_schemas import CohortMapping, CohortMappingEntry
    from mapper.models.dsm_schemas import (
        DimensionDef, SimulationResult, SimulationSummary, SystemDefinition, TimeHorizon, YearResult,
    )
    from mapper.models.parameter_schemas import Parameter, ParameterTable

    with W.world([archetype("arc", material())]) as project:
        dsm._systems[project] = {SYS: SystemDefinition(
            id=SYS, name="Guard fleet", time_horizon=TimeHorizon(start_year=2025, end_year=2025),
            dimensions=[DimensionDef(name="t", display_name="Type", labels=["x"])])}
        dsm._results[project] = {SYS: SimulationResult(system_id=SYS, years=[
            YearResult(year=2025, stock={"x": 1.0}, stock_by_age={}, inflow={"x": 1.0}, outflow={},
                       outflow_by_age={})],
            summary=SimulationSummary(total_stock_start=1.0, total_stock_end=1.0,
                                      total_inflows=1.0, total_outflows=0.0))}
        bom._cohort_mappings[project] = {SYS: CohortMapping(
            mfa_system_id=SYS, mappings=[CohortMappingEntry(cohort_key="x", archetype_id="arc")])}
        parameters._tables[project] = ParameterTable(
            parameters={"p": Parameter(name="p", base_value=1.0, scenarios={"High": 2.0})},
            scenarios=["Base", "High"])
        client = TestClient(app)
        try:
            # One event loop for all requests, without the app's startup: a fleet
            # worker reports to the loop of the request that launched it.
            with start_blocking_portal() as portal:
                client.portal = portal
                yield client, project
        finally:
            for store in (dsm._systems, dsm._results, dsm._states, bom._cohort_mappings):
                store.pop(project, None)


@pytest.fixture()
def started(monkeypatch):
    """What each route starts, recorded and then really run."""
    from mapper.api import impact, lca
    from mapper.core.aesa_engine import AESAEngine

    log: list[str] = []

    def spy(owner, name, label, wrap=lambda f: f):
        real = getattr(owner, name)

        def recorded(*a, **k):
            log.append(label)
            return real(*a, **k)

        monkeypatch.setattr(owner, name, wrap(recorded))

    spy(lca, "_calculate_archetype_lca_sync", "archetype")
    spy(lca, "_calculate_activity_lca_sync", "activity")
    spy(impact, "_get_system", "impact")
    spy(AESAEngine, "compute", "aesa", staticmethod)
    return log


def _impact_result(client, task_id):
    for _ in range(300):
        r = client.get(f"/api/impact/results/{task_id}")
        if r.status_code != 425:  # 425: not finished yet
            assert r.status_code == 200, r.text
            return r.json()
        time.sleep(0.05)
    raise AssertionError("the impact task did not finish")


def _impact_total(client, task_id):
    return _impact_result(client, task_id)["results"][0]["years"][0]["total_impact"]


def _check_archetype(client, body):
    assert body["results"][0]["score"] == pytest.approx(Q0)


def _check_multi(client, body):
    assert [i["status"] for i in body["items"]] == ["success", "success"], body
    assert body["items"][0]["archetype_result"]["results"][0]["score"] == pytest.approx(Q0)
    assert body["items"][1]["activity_result"]["results"][0]["score"] == pytest.approx(3.0)


def _check_impact(client, body):
    assert _impact_total(client, body["task_id"]) == pytest.approx(Q0)


def _check_scenarios(client, body):
    assert set(body["scenarios"]) == {"Base", "High"}
    for task_id in body["scenarios"].values():
        assert _impact_total(client, task_id) == pytest.approx(Q0)


def _check_aesa(client, body):
    assert body["results"]


IMPACT = {"mfa_system_id": SYS, "mode": "static", "scope": "inflows", "methods": METHODS}

#: route: (body, check of the 200 answer, what must have started)
ROUTES = {
    "/api/lca/calculate-archetype": (
        {"archetype_id": "arc", "methods": METHODS}, _check_archetype, {"archetype"}),
    "/api/lca/calculate-multi-product": (
        {"methods": METHODS, "scope": "all", "items": [
            {"type": "archetype", "archetype_id": "arc"},
            {"type": "activity", "database": BASE, "code": "a1", "amount": 3.0}]},
        _check_multi, {"archetype", "activity"}),
    "/api/impact/calculate": ({**IMPACT, "parameter_set_id": "Base"}, _check_impact, {"impact"}),
    "/api/impact/calculate-scenarios": (
        {**IMPACT, "scenarios": ["Base", "High"]}, _check_scenarios, {"impact"}),
    "/api/aesa/compute": (
        {"config": _sp_config().model_dump(), "single_product_result": _single_product().model_dump(),
         "reference_year": 2025}, _check_aesa, {"aesa"}),
}

each_route = pytest.mark.parametrize("route", ROUTES)


@each_route
def test_a_matching_header_computes(world, started, route):
    client, project = world
    body, check, expected = ROUTES[route]
    r = client.post(route, json=body, headers={"X-Mapper-Project": project})
    assert r.status_code == 200, r.text
    check(client, r.json())
    assert set(started) >= expected


@each_route
def test_no_header_computes_as_before(world, started, route):
    client, _ = world
    body, check, expected = ROUTES[route]
    r = client.post(route, json=body)
    assert r.status_code == 200, r.text
    check(client, r.json())
    assert set(started) >= expected


@each_route
def test_another_project_is_a_409_and_nothing_starts(world, started, route):
    from mapper.api import impact

    client, project = world
    before, tasks = {p.name for p in bw2data.projects}, set(impact._TASKS)
    r = client.post(route, json=ROUTES[route][0], headers={"X-Mapper-Project": "Some other project"})
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "project_state_mismatch"
    assert (detail["expected_project"], detail["current_project"]) == ("Some other project", project)
    assert started == []
    assert set(impact._TASKS) == tasks
    # Refused, not followed: the project stays, and none is created for the name.
    assert bw2data.projects.current == project
    assert {p.name for p in bw2data.projects} == before


def test_aesa_parameter_cases_still_reach_the_archetype_route(world, started):
    """``/aesa/compute`` awaits the archetype route as a plain function, once a case."""
    client, project = world
    h = {"X-Mapper-Project": project}
    result = client.post("/api/lca/calculate-archetype", headers=h,
                         json={"archetype_id": "arc", "methods": METHODS}).json()
    started.clear()
    r = client.post("/api/aesa/compute", headers=h, json={
        "config": _sp_config().model_dump(), "single_product_result": result,
        "reference_year": 2025, "parameter_cases": ["High"]})
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()["cases"]] == ["parameter:High"]
    assert started.count("archetype") == 1
