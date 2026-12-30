# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A project change and a calculation never overlap (``core/project_gate.py``).

Measured before the gate: a request waiting for ``compute_lock`` returned the
other project's score, a multi-item table held items of two projects, and a
fleet run took one year from one project and two from the other.

Two synthetic projects, A and B, in one temporary Brightway folder. They hold
the same databases, archetype and fleet under the same ids, but B emits twice
the CO2 per kg, so a number that came from B is visible as twice the right one.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

pytest.importorskip("bw2data")
pytest.importorskip("bw2calc")

import bw2data  # noqa: E402
from anyio.from_thread import start_blocking_portal  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from mapper.core import project_gate as gate  # noqa: E402
from tests import _foreground_world as W  # noqa: E402
from tests._foreground_world import BASE, METHODS, PATTERN, Q0, YEARS, archetype, material, pro  # noqa: E402
from tests.test_aesa_single_product import _sp_config  # noqa: E402

T = 30.0  # seconds; every wait ends as soon as its condition holds
SYS = "gate-sys"
MESSAGE = "Wait for it to finish or stop it, then try again."


# ── the world: projects A and B ───────────────────────────────────────────────

def _install_models(project: str) -> None:
    from mapper.api import bom, dsm, parameters
    from mapper.models.bom_schemas import CohortMapping, CohortMappingEntry
    from mapper.models.dsm_schemas import (
        DimensionDef, SimulationResult, SimulationSummary, SystemDefinition, TimeHorizon, YearResult,
    )
    from mapper.models.parameter_schemas import Parameter, ParameterTable

    dsm._systems[project] = {SYS: SystemDefinition(
        id=SYS, name="Gate fleet", time_horizon=TimeHorizon(start_year=2030, end_year=2050),
        dimensions=[DimensionDef(name="t", display_name="Type", labels=["x"])])}
    dsm._results[project] = {SYS: SimulationResult(system_id=SYS, years=[
        YearResult(year=y, stock={"x": 1.0}, stock_by_age={}, inflow={"x": 1.0}, outflow={}, outflow_by_age={})
        for y in YEARS],
        summary=SimulationSummary(total_stock_start=1.0, total_stock_end=1.0,
                                  total_inflows=3.0, total_outflows=0.0))}
    bom._archetypes[project] = {"arc": archetype("arc", material())}
    bom._cohort_mappings[project] = {SYS: CohortMapping(
        mfa_system_id=SYS, mappings=[CohortMappingEntry(cohort_key="x", archetype_id="arc")])}
    parameters._tables[project] = ParameterTable(
        parameters={"p": Parameter(name="p", base_value=1.0, scenarios={"High": 2.0})},
        scenarios=["Base", "High"])


def _write_databases_of_b(project: str) -> None:
    from mapper.core import plca_storage

    bw2data.Database(W.BIO).write({
        (W.BIO, f): {"name": n, "unit": "kilogram", "type": "emission", "categories": ("air",)}
        for f, n in (("co2", "Carbon dioxide, fossil"), ("so2", "Sulfur dioxide"))})
    for m, flow, unit in ((W.GWP, "co2", "kg CO2-eq"), (W.ACID, "so2", "mol H+-eq")):
        bw2data.Method(m).register(unit=unit)
        bw2data.Method(m).write([((W.BIO, flow), 1.0)])
    bw2data.Database(BASE).write(W._db(BASE, 2.0))
    for y in YEARS:
        bw2data.Database(pro(y)).write(W._db(pro(y), 2.0))
        plca_storage.register(project, {"name": pro(y), "base_db": BASE, "iam": "remind",
                                        "ssp": "SSP2-NPi", "year": y, "mode": "separate"})


@pytest.fixture()
def world():
    from mapper.api import bom, dsm, parameters
    from mapper.core import prospective_writes as pw
    from mapper.main import app

    with W.world([archetype("arc", material())]) as a:
        b = f"{a}-B"
        bw2data.projects.set_current(b)  # a new project in the temporary folder
        _write_databases_of_b(b)
        bw2data.projects.set_current(a)
        for p in (a, b):
            _install_models(p)
        client = TestClient(app)
        try:
            # One event loop for all requests, which may come from several threads.
            with start_blocking_portal() as portal, ThreadPoolExecutor(8) as pool:
                client.portal = portal
                yield SimpleNamespace(
                    client=client, a=a, b=b, pool=pool,
                    post=lambda url, body=None, project=a: client.post(
                        url, json=body, headers={"X-Mapper-Project": project} if project else {}))
        finally:
            assert pw.wait_until_idle(timeout=60)
            for store in (dsm._systems, dsm._results, dsm._states, bom._cohort_mappings,
                          bom._archetypes, parameters._tables):
                for p in (a, b):
                    store.pop(p, None)
            assert gate.state() == {"calculations": [], "database_jobs": [], "project_change": None}


def _until(condition, what: str) -> None:
    end = time.monotonic() + T
    while not condition():
        assert time.monotonic() < end, f"timed out waiting until {what}"
        time.sleep(0.01)


def _open() -> None:
    _until(lambda: not gate.state()["calculations"], "no calculation is registered")


class Pause:
    """Stops a calculation at a chosen step until ``go`` is called."""

    def __init__(self):
        self.reached, self._go = threading.Event(), threading.Event()

    def here(self):
        self.reached.set()
        assert self._go.wait(T), "the test never let the calculation go on"

    def wait(self):
        assert self.reached.wait(T), "the calculation never reached the pause"

    def go(self):
        self._go.set()


@pytest.fixture()
def pause():
    p = Pause()
    yield p
    p.go()


def _refused(r, *, running: str) -> dict:
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "project_busy", detail
    assert detail["running"] == running, detail
    assert "—" not in detail["message"] and "--" not in detail["message"]
    return detail


def _from_outside(world, call, *args):
    """Send a request while this test itself holds the gate. From a pool thread:
    the test client copies the caller's context, and a request would take itself
    for a part of the test's own project change."""
    return world.pool.submit(call, *args).result(T)


def _switch(world, name):
    return world.post("/api/projects/switch", {"name": name})


def _switch_refused(world) -> None:
    detail = _refused(_switch(world, world.b), running="calculation")
    assert detail["message"].startswith("A calculation is running")
    assert detail["message"].endswith(MESSAGE)
    assert bw2data.projects.current == world.a


def _switch_works(world) -> None:
    _open()
    for name in (world.b, world.a):
        r = _switch(world, name)
        assert r.status_code == 200, r.text
        assert bw2data.projects.current == name


# ── requests, and the number each must give ───────────────────────────────────

ARCHETYPE = {"archetype_id": "arc", "methods": METHODS}
MULTI = {"methods": METHODS, "scope": "all", "items": [
    {"type": "archetype", "archetype_id": "arc"},
    {"type": "activity", "database": BASE, "code": "a1", "amount": 3.0}]}
FLEET = {"mfa_system_id": SYS, "mode": "projected", "scope": "inflows", "methods": METHODS[:1],
         "scenario": {"base_db": BASE, "iam": "remind", "ssp": "SSP2-NPi"}, "parameter_set_id": "Base"}
MC = {"archetype_id": "arc", "methods": METHODS, "iterations": 5}
MC_MULTI = {"archetype_ids": ["arc"], "methods": METHODS, "iterations": 5}
YEARLY = {"target_type": "archetype", "archetype_id": "arc", "method": METHODS[0],
          "years": list(YEARS), "compute_database_pattern": PATTERN}
ACTIVITY = {"functional_unit": {"key": f"('{BASE}', 'a1')", "amount": 1.0}, "method": METHODS[0]}


def _poll(world, url):
    end = time.monotonic() + T
    while time.monotonic() < end:
        r = world.client.get(url)
        if r.status_code == 200 and r.json().get("status") != "running":
            return r.json()
        assert r.status_code in (200, 404, 409, 425), r.text  # not finished yet
        time.sleep(0.02)
    raise AssertionError(f"{url} did not finish")


def _fleet_by_year(world, task_id) -> dict[int, float]:
    result = _poll(world, f"/api/impact/results/{task_id}")
    return {y["year"]: y["total_impact"] for y in result["results"][0]["years"]}


#: Routes whose work goes on in a thread after the answer: (url, body, module holding the thread).
THREADED = {
    "fleet": ("/api/impact/calculate", FLEET, "mapper.api.impact"),
    "fleet, several cases": (
        "/api/impact/calculate-scenarios", {**FLEET, "scenarios": ["Base", "High"]}, "mapper.api.impact"),
    "Monte Carlo": ("/api/lca/monte-carlo", MC, "mapper.api.monte_carlo"),
    "Monte Carlo, paired": ("/api/lca/monte-carlo/multi", MC_MULTI, "mapper.api.monte_carlo"),
    "contribution, several years": (
        "/api/lca/contribution-analysis/multi-year", YEARLY, "mapper.api.lca"),
    "one activity": ("/api/lca/calculate", ACTIVITY, "mapper.core.tasks"),
}
each_thread = pytest.mark.parametrize("kind", THREADED)


# ── the measured cases: every number comes from A ─────────────────────────────

def test_b_really_gives_other_numbers(world):
    """Without this the tests below could pass on two equal projects."""
    assert _switch(world, world.b).status_code == 200
    r = world.post("/api/lca/calculate-archetype", ARCHETYPE, world.b)
    assert r.json()["results"][0]["score"] == pytest.approx(2 * Q0)
    task = world.post("/api/impact/calculate", FLEET, world.b).json()["task_id"]
    assert _fleet_by_year(world, task) == pytest.approx({y: 2 * Q0 for y in YEARS})
    _open()


def test_a_request_waiting_for_the_compute_lock_blocks_a_switch(world):
    from mapper.api.heavy import compute_lock

    with compute_lock:
        waiting = world.pool.submit(world.post, "/api/lca/calculate-archetype", ARCHETYPE)
        _until(lambda: gate.state()["calculations"], "the waiting request is registered")
        _switch_refused(world)
        assert not waiting.done()
    r = waiting.result(T)
    assert r.status_code == 200, r.text
    assert r.json()["results"][0]["score"] == pytest.approx(Q0)
    _switch_works(world)


def test_a_switch_between_two_items_is_refused(world, pause, monkeypatch):
    from mapper.api import lca

    real = lca.calculate_activity_lca

    async def second_item(body):  # between the items, before the second one registers itself
        await asyncio.to_thread(pause.here)
        return await real(body)

    monkeypatch.setattr(lca, "calculate_activity_lca", second_item)
    running = world.pool.submit(world.post, "/api/lca/calculate-multi-product", MULTI)
    pause.wait()
    _switch_refused(world)
    pause.go()
    r = running.result(T)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert items[0]["archetype_result"]["results"][0]["score"] == pytest.approx(Q0)
    assert items[1]["activity_result"]["results"][0]["score"] == pytest.approx(3.0)
    _switch_works(world)


def _pause_second_year(monkeypatch, pause, then=lambda: None):
    from mapper.api import impact

    real, solves = impact._progress_runner, []

    def paused_runner(*args, **kwargs):
        run = real(*args, **kwargs)

        def solve(demand, methods):
            solves.append(1)
            if len(solves) == 2:
                pause.here()
                then()
            return run(demand, methods)
        return solve

    monkeypatch.setattr(impact, "_progress_runner", paused_runner)


def test_a_switch_between_two_years_of_a_fleet_run_is_refused(world, pause, monkeypatch):
    _pause_second_year(monkeypatch, pause)
    r = world.post("/api/impact/calculate", FLEET)
    assert r.status_code == 200, r.text
    pause.wait()
    _switch_refused(world)
    pause.go()
    assert _fleet_by_year(world, r.json()["task_id"]) == pytest.approx({y: Q0 for y in YEARS})
    _switch_works(world)


def _aesa_config() -> dict:
    """The AESA test configuration, mapped to this world's two methods."""
    config = _sp_config().model_dump()
    for mapping, method in zip(config["method_mapping"], METHODS, strict=True):
        mapping["method_tuple"] = method
    return config


def test_a_switch_before_an_aesa_parameter_case_is_refused(world, pause, monkeypatch):
    from mapper.api import lca

    base = world.post("/api/lca/calculate-archetype", ARCHETYPE).json()
    body = {"config": _aesa_config(), "single_product_result": base,
            "reference_year": 2025, "parameter_cases": ["High"]}
    undisturbed = world.post("/api/aesa/compute", body).json()

    real = lca.calculate_archetype_lca

    async def rerun(case_body):
        await asyncio.to_thread(pause.here)
        return await real(case_body)

    monkeypatch.setattr(lca, "calculate_archetype_lca", rerun)
    running = world.pool.submit(world.post, "/api/aesa/compute", body)
    pause.wait()
    _switch_refused(world)
    pause.go()
    r = running.result(T)
    assert r.status_code == 200, r.text
    assert undisturbed["cases"][0]["results"], "the comparison below would be empty"
    assert r.json()["cases"] == undisturbed["cases"]
    _switch_works(world)


def test_a_switch_between_two_material_flow_scenarios_is_refused(world, pause, monkeypatch):
    from mapper.api import bom

    real, calls = bom.material_flows, []

    async def second_run(system_id, body):
        calls.append(body)
        if len(calls) == 2:
            await asyncio.to_thread(pause.here)
        return await real(system_id, body)

    monkeypatch.setattr(bom, "material_flows", second_run)
    running = world.pool.submit(
        world.post, f"/api/dsm/systems/{SYS}/material-flows-multi",
        {"scope": "inflows", "parameter_scenarios": ["Base", "High"]})
    pause.wait()
    _switch_refused(world)
    pause.go()
    r = running.result(T)
    assert r.status_code == 200, r.text
    assert len(r.json()["runs"]) == 2
    _switch_works(world)


def test_switching_away_and_back_is_refused_at_the_first_step(world, pause, monkeypatch):
    """A -> B -> A ends on the right project, so a check at the end would miss it."""
    _pause_second_year(monkeypatch, pause)
    task = world.post("/api/impact/calculate", FLEET).json()["task_id"]
    pause.wait()
    seen = []
    real = bw2data.projects.set_current
    monkeypatch.setattr(bw2data.projects, "set_current", lambda *a, **k: (seen.append(a), real(*a, **k)))
    _switch_refused(world)
    _refused(_switch(world, world.a), running="calculation")
    assert seen == []
    pause.go()
    assert _fleet_by_year(world, task) == pytest.approx({y: Q0 for y in YEARS})
    _open()


# ── the gate opens again on every ending ──────────────────────────────────────

@each_thread
def test_the_thread_keeps_the_registration_until_it_ends(world, pause, monkeypatch, kind):
    """Paused in the thread's own clean-up: the route has long answered."""
    from mapper.api import tasks

    real = tasks.unregister
    monkeypatch.setattr(tasks, "unregister", lambda task_id: (pause.here(), real(task_id)))
    url, body, _ = THREADED[kind]
    r = world.post(url, body)
    assert r.status_code == 200, r.text
    pause.wait()
    _switch_refused(world)
    pause.go()
    _switch_works(world)


@each_thread
def test_a_thread_that_fails_to_start_opens_the_gate(world, monkeypatch, kind):
    import importlib

    def no_thread(*a, **k):
        raise RuntimeError("can't start new thread")

    url, body, module = THREADED[kind]
    monkeypatch.setattr(importlib.import_module(module), "threading",
                        SimpleNamespace(Thread=no_thread, Lock=threading.Lock))
    with pytest.raises(RuntimeError, match="can't start new thread"):
        world.post(url, body)
    assert gate.state()["calculations"] == []
    _switch_works(world)


def test_after_an_error_in_the_thread_a_switch_works(world, pause, monkeypatch):
    def fail():
        raise RuntimeError("planted failure")

    _pause_second_year(monkeypatch, pause, then=fail)
    task = world.post("/api/impact/calculate", FLEET).json()["task_id"]
    pause.wait()
    _switch_refused(world)
    pause.go()
    _switch_works(world)
    r = world.client.get(f"/api/impact/results/{task}")
    assert r.status_code == 500 and "planted failure" in r.text


def test_after_a_refused_request_a_switch_works(world):
    r = world.post("/api/lca/calculate-archetype", {**ARCHETYPE, "archetype_id": "missing"})
    assert r.status_code == 404, r.text
    r = world.post("/api/impact/calculate", {**FLEET, "methods": []})
    assert r.status_code == 400, r.text
    assert gate.state()["calculations"] == []
    _switch_works(world)


def test_a_stopped_run_holds_the_gate_until_its_thread_has_ended(world, pause, monkeypatch):
    _pause_second_year(monkeypatch, pause)
    task = world.post("/api/impact/calculate", FLEET).json()["task_id"]
    pause.wait()
    assert world.post(f"/api/tasks/{task}/cancel").status_code == 200
    _switch_refused(world)  # stopped, but the thread is still inside a solve
    pause.go()
    _switch_works(world)
    assert world.client.get(f"/api/impact/results/{task}").json()["cancelled"] is True


# ── a calculation that arrives during a project change ────────────────────────

CALCULATIONS = {
    "archetype": ("/api/lca/calculate-archetype", ARCHETYPE),
    "multi-item": ("/api/lca/calculate-multi-product", MULTI),
    "simulation": (f"/api/dsm/systems/{SYS}/simulate", None),
    "material flows": (f"/api/dsm/systems/{SYS}/material-flows-multi",
                       {"scope": "inflows", "parameter_scenarios": ["Base"]}),
    "subsystems": (f"/api/dsm/systems/{SYS}/subsystems/compute-all", None),
    "AESA": ("/api/aesa/compute", {"config": _sp_config().model_dump()}),
    **{k: (url, body) for k, (url, body, _) in THREADED.items()},
}


@pytest.mark.parametrize("kind", CALCULATIONS)
def test_a_calculation_during_a_project_change_is_refused(world, kind):
    url, body = CALCULATIONS[kind]
    with gate.project_change("project copy"):
        detail = _refused(_from_outside(world, world.post, url, body), running="project_change")
        assert detail["message"] == "A project change is running. Wait for it to finish, then try again."
        assert gate.state()["calculations"] == []
    _open()


def test_a_real_switch_that_waits_for_the_write_lock_already_refuses_calculations(world):
    """The change enters the gate BEFORE it waits for the lock, so a calculation
    cannot start while the switch waits and be caught by it later."""
    from mapper.core.brightway_lock import brightway_write, wait_until_waiting

    with brightway_write("pLCA generation"):
        switching = world.pool.submit(_switch, world, world.b)
        assert wait_until_waiting("project switch", T)
        _refused(world.post("/api/lca/calculate-archetype", ARCHETYPE), running="project_change")
    assert switching.result(T).status_code == 200
    assert bw2data.projects.current == world.b


def test_a_calculation_during_a_temporary_change_is_not_told_the_project_is_wrong(world):
    """An export of another project moves the current project and puts it back.
    ``project_state_mismatch`` would make the window follow it and drop results."""
    with gate.project_change("project export"):
        bw2data.projects.set_current(world.b)
        try:
            _refused(_from_outside(world, world.post, "/api/lca/calculate-archetype", ARCHETYPE),
                     running="project_change")
        finally:
            bw2data.projects.set_current(world.a)


def test_the_project_name_is_checked_in_the_same_step_as_the_registration(world, monkeypatch):
    """A switch that fits between the request's header check and its registration."""
    from mapper.api import heavy, lca

    async def switched_meanwhile(fn, *a, **k):
        bw2data.projects.set_current(world.b)
        return await heavy.run_heavy(fn, *a, **k)

    monkeypatch.setattr(lca, "run_heavy", switched_meanwhile)
    r = world.post("/api/lca/calculate-archetype", ARCHETYPE)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "project_state_mismatch"
    assert gate.state()["calculations"] == []


# ── what counts as a project change ───────────────────────────────────────────

def _changes(world):
    c = world.client
    return {
        "switch": lambda: _switch(world, world.b),
        "create": lambda: world.post("/api/projects/create", {"name": "gate-new"}),
        "duplicate": lambda: world.post("/api/projects/duplicate", {"source_name": world.a, "new_name": "gate-copy"}),
        "rename": lambda: world.post("/api/projects/rename", {"name": world.b, "new_name": "gate-renamed"}),
        "delete": lambda: c.delete(f"/api/projects/{world.b}"),
        "import": lambda: c.post("/api/projects/import", files={"file": ("p.tar.gz", b"x")}),
        "export of another project": lambda: world.post(
            "/api/projects/export", {"name": world.b, "mode": "modelling"}),
        "demo": lambda: world.post("/api/demo/load"),
        "subsystem route": lambda: world.client.get(
            f"/api/dsm/systems/{SYS}/subsystems", headers={"X-Mapper-Project": world.b}),
    }


@pytest.mark.parametrize("change", ["switch", "create", "duplicate", "rename", "delete", "import",
                                    "export of another project", "demo", "subsystem route"])
def test_every_project_change_is_refused_during_a_calculation(world, change):
    before = {p.name for p in bw2data.projects}
    with gate.calculation("fleet impact assessment"):
        detail = _refused(_changes(world)[change](), running="calculation")
        assert detail["message"] == f"A calculation is running (fleet impact assessment). {MESSAGE}"
        assert bw2data.projects.current == world.a
        assert {p.name for p in bw2data.projects} == before
    assert gate.state() == {"calculations": [], "database_jobs": [], "project_change": None}


def test_an_export_of_the_open_project_works_during_a_calculation(world):
    with gate.calculation("fleet impact assessment"):
        r = world.post("/api/projects/export", {"name": world.a, "mode": "modelling"})
        assert r.status_code == 200, r.text
        assert r.content[:2] == b"\x1f\x8b"  # gzip


def test_an_export_of_another_project_works_and_comes_back(world):
    r = world.post("/api/projects/export", {"name": world.b, "mode": "modelling"})
    assert r.status_code == 200, r.text
    assert bw2data.projects.current == world.a


def test_only_one_project_change_at_a_time(world):
    with gate.project_change("project copy"):
        detail = _refused(_from_outside(world, _switch, world, world.b), running="project_change")
        assert detail["message"] == "Another project change is running. Wait for it to finish, then try again."
        assert bw2data.projects.current == world.a


def test_a_failed_project_change_opens_the_gate(world):
    r = world.post("/api/projects/duplicate", {"source_name": "no such project", "new_name": "x"})
    assert r.status_code == 400, r.text
    assert gate.state()["project_change"] is None
    assert world.post("/api/lca/calculate-archetype", ARCHETYPE).status_code == 200


# ── subsystem routes follow the header's project ──────────────────────────────

def test_a_subsystem_request_does_not_switch_the_project_during_a_run(world, pause, monkeypatch):
    _pause_second_year(monkeypatch, pause)
    task = world.post("/api/impact/calculate", FLEET).json()["task_id"]
    pause.wait()
    url = f"/api/dsm/systems/{SYS}/subsystems"
    _refused(world.client.get(url, headers={"X-Mapper-Project": world.b}), running="calculation")
    assert bw2data.projects.current == world.a
    assert world.client.get(url, headers={"X-Mapper-Project": world.a}).status_code == 200
    pause.go()
    assert _fleet_by_year(world, task) == pytest.approx({y: Q0 for y in YEARS})
    _open()
    assert world.client.get(url, headers={"X-Mapper-Project": world.b}).status_code == 200
    assert bw2data.projects.current == world.b


def test_parallel_subsystem_requests_after_a_restart_all_answer(world):
    """The page sends several at once: the first one switches, the others wait
    for that short switch instead of being refused."""
    entered = threading.Event()

    def switching():
        with gate.project_change("project switch"):
            entered.set()
            time.sleep(0.3)
            bw2data.projects.set_current(world.b)

    first = world.pool.submit(switching)
    assert entered.wait(T)
    r = world.client.get(f"/api/dsm/systems/{SYS}/subsystems", headers={"X-Mapper-Project": world.b})
    first.result(T)
    assert r.status_code == 200, r.text
    assert bw2data.projects.current == world.b


# ── calculations among themselves ─────────────────────────────────────────────

def test_two_calculations_can_be_registered_together(world):
    from mapper.api.heavy import compute_lock

    with compute_lock:
        two = [world.pool.submit(world.post, "/api/lca/calculate-archetype", ARCHETYPE) for _ in range(2)]
        _until(lambda: len(gate.state()["calculations"]) == 2, "both are registered")
    for r in two:
        assert r.result(T).json()["results"][0]["score"] == pytest.approx(Q0)
    _switch_works(world)


def test_a_calculation_inside_a_calculation_is_not_refused():
    with gate.calculation("multi-item comparison"):
        with gate.calculation("archetype LCA"):
            assert gate.state()["calculations"] == ["multi-item comparison", "archetype LCA"]
        with pytest.raises(HTTPException) as e:
            with gate.project_change("project switch"):
                raise AssertionError("entered")
        assert "(multi-item comparison)" in e.value.detail["message"]
    assert gate.state()["calculations"] == []


# ── no project change in the source without the gate ──────────────────────────

PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "mapper"
SWITCHING = {"set_current", "copy_project"}


def _is_gate(call: ast.AST) -> bool:
    return isinstance(call, ast.Call) and ast.unparse(call.func).split(".")[-1] in (
        "project_change", "changes_project")


def _project_changes(source: str) -> list[tuple[str, int, bool]]:
    """(function, line, behind the gate) of every place that changes the current project."""
    found: list[tuple[str, int, bool]] = []

    def visit(node: ast.AST, name: str, gated: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = node.name
            gated = any(_is_gate(d) for d in node.decorator_list)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            gated = gated or any(_is_gate(i.context_expr) for i in node.items)
        # Any mention, not only a call: passed to a threadpool it switches just the same.
        if isinstance(node, ast.Attribute) and node.attr in SWITCHING:
            found.append((name, node.lineno, gated))
        for child in ast.iter_child_nodes(node):
            visit(child, name, gated)

    visit(ast.parse(source), "<module>", False)
    return found


def test_every_project_change_in_the_source_is_behind_the_gate():
    places = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        for name, line, gated in _project_changes(path.read_text(encoding="utf-8")):
            where = f"{path.relative_to(PACKAGE).as_posix()}:{name}"
            places.setdefault(where, []).append((line, gated))
    ungated = [f"{w}:{line}" for w, hits in places.items() for line, gated in hits if not gated]
    assert not ungated, (
        f"these change the current project without entering the gate: {ungated}. Decorate the "
        "function with project_gate.changes_project(...) or use `with project_gate.project_change(...)`.")
    # The list itself, so a scan that finds nothing cannot pass, and a new place is looked at.
    assert set(places) == {
        "api/demo.py:load_demo",
        "api/subsystems.py:_reconcile_project_from_header",
        "core/bw2_wrapper.py:switch_project",
        "core/bw2_wrapper.py:create_project",
        "core/bw2_wrapper.py:duplicate_project",
        "core/bw2_wrapper.py:delete_project",
        "core/bw2_wrapper.py:_export_to_file",
        "core/bw2_wrapper.py:import_project",
        "core/demo_project.py:build_demo_project",
    }


@pytest.mark.parametrize("source,gated", [
    ("def f():\n    projects.set_current('x')", False),
    ("def f():\n    run(projects.set_current, 'x')", False),
    ("def f():\n    projects.copy_project('x', switch=True)", False),
    ("def f():\n    with project_change('x'):\n        pass\n    projects.set_current('x')", False),
    ("@changes_project('x')\ndef f():\n    def g():\n        projects.set_current('x')", False),
    ("@changes_project('x')\ndef f():\n    projects.set_current('x')", True),
    ("def f():\n    with gate.project_change('x'):\n        projects.set_current('x')", True),
])
def test_the_scan_tells_a_gated_change_from_an_ungated_one(source, gated):
    assert [g for _, _, g in _project_changes(source)] == [gated]


def test_a_project_change_enters_the_gate_before_it_waits_for_the_write_lock():
    """The other order would let calculations start while the change waits, and
    then refuse it after the wait. A decorator listed first is entered first."""
    tree = ast.parse((PACKAGE / "core" / "bw2_wrapper.py").read_text(encoding="utf-8"))
    order = {}
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            names = [ast.unparse(d.func) for d in fn.decorator_list if isinstance(d, ast.Call)]
            if "changes_project" in names:
                order[fn.name] = names
    assert set(order) == {"switch_project", "create_project", "duplicate_project",
                          "rename_project", "delete_project", "import_project"}
    for name, names in order.items():
        assert names == ["changes_project", "holds_brightway_write"], name


@pytest.mark.parametrize("module,route", [
    ("impact", "post_calculate"), ("impact", "post_calculate_scenarios"),
    ("monte_carlo", "post_monte_carlo"), ("monte_carlo", "post_monte_carlo_multi"),
    ("lca", "start_multi_year_contribution"), ("lca", "calculate_lca"),
    ("lca", "calculate_multi_product_lca"), ("aesa", "post_compute"), ("bom", "material_flows_multi")])
def test_a_calculation_route_registers_before_it_reads_anything(module, route):
    """These read the project before their thread starts or between two steps."""
    import importlib

    assert getattr(getattr(importlib.import_module(f"mapper.api.{module}"), route), "__calculates__", None)


def test_the_change_routes_hold_the_gate_past_the_brightway_part():
    """Rename, delete, copy and import also move MApper's own storage after the
    Brightway call; the gate has to cover that too."""
    from mapper.api import databases, demo

    for route in (databases.post_switch_project, databases.post_create_project,
                  databases.post_duplicate_project, databases.post_rename_project,
                  databases.delete_project_endpoint, databases.post_import_project, demo.load_demo):
        assert getattr(route, "__changes_project__", None), route.__name__
