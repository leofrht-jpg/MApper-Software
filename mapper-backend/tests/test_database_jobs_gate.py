# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A project change never moves a running database job to another project.

Measured before the gate knew these jobs: a switch during the calculations of a
pLCA generation wrote the databases to the new project, while the registry
entries went to the old one.

The jobs run through their real routes and threads, in the two synthetic
projects of ``test_project_gate``. Only the long steps are fakes: premise, the
ecoinvent download, and the body of each LCIA install.
"""
from __future__ import annotations

import ast
import json
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("bw2data")
pytest.importorskip("bw2calc")

import bw2data  # noqa: E402
from conftest import _left_running  # noqa: E402

from mapper.core import project_gate as gate  # noqa: E402
from mapper.core.brightway_lock import brightway_write, wait_until_waiting  # noqa: E402
from tests import _foreground_world as W  # noqa: E402
from tests._foreground_world import BASE, PATTERN, Q0  # noqa: E402
from tests.ecoinvent_release_fixture import write_release  # noqa: E402
from tests.test_project_gate import (  # noqa: E402, F401 - `world` and `pause` are fixtures
    ARCHETYPE, T, _changes, _from_outside, _refused, _switch, _until, pause, world,
)
from tests.test_worker_launch_coverage import _launch_sites  # noqa: E402

NEW = f"{PATTERN}_2035"  # not one of the world's own years
METHOD = ("gate", "installed", "method")

#: kind -> (what the message calls it, can it be stopped, its name at the write lock)
JOBS = {
    "pLCA generation": ("pLCA generation", True, "pLCA generation"),
    "import, account": ("An ecoinvent import", False, "ecoinvent import"),
    "import, local files": ("An ecoinvent import", False, "ecoinvent import"),
    "LCIA install": ("An LCIA method install", True, "LCIA method install"),
    "LCIA install, custom file": ("An LCIA method install", True, "LCIA method install"),
    "LCIA install, ecoinvent file": ("An LCIA method install", True, "LCIA method install"),
}
STOPPABLE = [k for k, (_, can_stop, _) in JOBS.items() if can_stop]
each_job = pytest.mark.parametrize("kind", JOBS)


def _message(kind: str) -> str:
    what, can_stop, _ = JOBS[kind]
    return f"{what} is running. Wait for it to finish{' or stop it' if can_stop else ''}, then try again."


@pytest.fixture()
def jobs(world, pause, tmp_path, monkeypatch):  # noqa: F811
    """``start(kind, project)`` starts a job through its route. ``step`` runs inside
    its thread, before anything is written and outside the write lock where the
    real job is outside it. ``last`` runs at the very end of the thread's work."""
    from mapper.api import ecoinvent, lcia_methods, plca, tasks
    from mapper.core import premise_engine
    from mapper.core.lcia_method_engine import InstallResult

    hooks = SimpleNamespace(step=lambda: None, last=lambda: None)

    class FakePremise:
        def __init__(self, **kw):
            pass

        def update(self):
            hooks.step()

        def write_db_to_brightway(self, name):
            for n in name:
                bw2data.Database(n).write(W._db(n))

    monkeypatch.setattr(premise_engine, "NewDatabase", FakePremise)
    monkeypatch.setattr(premise_engine, "load_premise_key", lambda: b"key")
    monkeypatch.setattr(premise_engine, "IAM_FILES_DIR", tmp_path / "iam")
    monkeypatch.setattr(plca, "premise_key_available", lambda: True)

    datasets = write_release(tmp_path / "release")
    monkeypatch.setattr(ecoinvent.ei, "Settings", lambda **kw: None)
    monkeypatch.setattr(ecoinvent.ei, "EcoinventRelease", lambda settings: SimpleNamespace(
        login=lambda: None, get_release=lambda **kw: datasets.parent))
    reconcile, finish = ecoinvent._reconcile_biosphere, ecoinvent._finish
    monkeypatch.setattr(ecoinvent, "_reconcile_biosphere", lambda *a: (hooks.step(), reconcile(*a)))
    monkeypatch.setattr(ecoinvent, "_finish", lambda *a: (finish(*a), hooks.last())[0])

    def install(*args, on_progress, **kwargs):
        on_progress("reading", 0.1)
        hooks.step()
        on_progress("writing", 0.8)
        with brightway_write("LCIA method install"):
            bw2data.Method(METHOD).register(unit="kg")
            bw2data.Method(METHOD).write([((W.BIO, "co2"), 1.0)])
        return InstallResult(method_id="x", method_tuples=[METHOD])

    monkeypatch.setattr(lcia_methods, "install_method", install)
    monkeypatch.setattr(lcia_methods, "install_excel", install)
    monkeypatch.setattr(lcia_methods.ei_file, "prepare", lambda *a, **k: (None, None, None))
    monkeypatch.setattr(lcia_methods.ei_file, "install", install)
    unregister = tasks.unregister
    monkeypatch.setattr(tasks, "unregister", lambda task_id: (hooks.last(), unregister(task_id)))

    def start(kind, project=world.a):
        url, kw = {
            "pLCA generation": ("/api/plca/generate", {"json": {
                "base_db": BASE, "iam": "remind", "ssp": "SSP2-NPi", "years": [2035], "mode": "separate", "source_version": "3.10"}}),
            "import, account": ("/api/ecoinvent/import", {"json": {
                "username": "u", "password": "p", "version": "3.99", "system_model": "cutoff"}}),
            "import, local files": ("/api/ecoinvent/import-local", {"json": {
                "db_name": "local-ei", "dirpath": str(datasets)}}),
            "LCIA install": ("/api/impact/methods/install", {"json": {"method_id": "ef_v3_1"}}),
            "LCIA install, custom file": ("/api/impact/methods/install-custom", {
                "files": {"file": ("m.xlsx", b"x")}, "data": {"name_tuple": json.dumps(METHOD), "unit": "kg"}}),
            "LCIA install, ecoinvent file": ("/api/impact/methods/ecoinvent-file/install", {
                "files": {"file": ("m.xlsx", b"x"), "master_data": ("e.xml", b"x")},
                "data": {"methods": json.dumps([list(METHOD)])}}),
        }[kind]
        return world.client.post(url, headers={"X-Mapper-Project": project} if project else {}, **kw)

    before = set(threading.enumerate())
    yield SimpleNamespace(hooks=hooks, start=start)
    # End the job threads while the fakes and the temporary projects still exist, also
    # after a failed assertion. The THREADS, not the gate: it is empty when a job is
    # not registered. conftest.py fails a test whose thread outlives this.
    pause.go()
    end = time.monotonic() + T
    while left := _left_running(before):  # a pool worker drops out once it is idle
        assert time.monotonic() < end, f"{left[0].name} did not end within {T:.0f} s"
        left[0].join(0.05)
    assert gate.state()["database_jobs"] == []


def _started(r) -> str:
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _switch_refused(world, kind) -> None:  # noqa: F811
    detail = _refused(_from_outside(world, _switch, world, world.b), running="database_job")
    assert detail["message"] == _message(kind)
    assert bw2data.projects.current == world.a


def _ended() -> None:
    _until(lambda: not gate.state()["database_jobs"], "the job is no longer registered")


def _switch_works(world) -> None:  # noqa: F811
    _ended()
    for name in (world.b, world.a):
        r = _switch(world, name)
        assert r.status_code == 200, r.text


def _has_output(kind) -> bool:
    """Whether the CURRENT project holds what the job writes."""
    name = {"pLCA generation": NEW, "import, account": "ecoinvent-3.99-cutoff",
            "import, local files": "local-ei"}.get(kind)
    return name in bw2data.databases if name else METHOD in bw2data.methods


# ── the job stays in its project ──────────────────────────────────────────────

@each_job
def test_a_switch_during_the_job_is_refused_and_the_output_stays(world, jobs, pause, monkeypatch, kind):  # noqa: F811
    seen = []
    real = bw2data.projects.set_current
    monkeypatch.setattr(bw2data.projects, "set_current", lambda *a, **k: (seen.append(a), real(*a, **k)))
    jobs.hooks.step = pause.here
    _started(jobs.start(kind))
    pause.wait()
    _switch_refused(world, kind)
    pause.go()
    _ended()
    assert seen == [], "the job itself must never change the project"
    assert _has_output(kind)
    assert _switch(world, world.b).status_code == 200
    assert not _has_output(kind)


def test_plca_databases_and_registry_entry_end_up_in_the_same_project(world, jobs, pause):  # noqa: F811
    from mapper.core import plca_storage

    jobs.hooks.step = pause.here
    _started(jobs.start("pLCA generation"))
    pause.wait()
    _switch_refused(world, "pLCA generation")
    pause.go()
    _ended()
    assert NEW in {e["name"] for e in plca_storage.load_registry(world.a)}
    assert NEW not in {e["name"] for e in plca_storage.load_registry(world.b)}
    assert NEW in {d["name"] for d in world.client.get("/api/plca/databases").json()}


# ── from the start of the request to the end of the thread ────────────────────

@each_job
def test_the_request_itself_is_registered(world, jobs, monkeypatch, kind):  # noqa: F811
    """Asked inside the route, before its thread exists."""
    from mapper.api import ecoinvent, tasks

    refusals = []

    def ask(real):
        def asked(*args):
            try:
                with gate.project_change("project switch"):
                    refusals.append(None)
            except gate.ProjectBusy as e:
                refusals.append(e.detail["message"])
            return real(*args)
        return asked

    monkeypatch.setattr(tasks, "register", ask(tasks.register))
    monkeypatch.setattr(ecoinvent, "create_task", ask(ecoinvent.create_task))
    _started(jobs.start(kind))
    assert refusals == [_message(kind)]


@each_job
def test_the_thread_keeps_the_registration_until_it_ends(world, jobs, pause, kind):  # noqa: F811
    jobs.hooks.last = pause.here
    _started(jobs.start(kind))
    pause.wait()
    assert _has_output(kind), "the pause must come after the write"
    _switch_refused(world, kind)
    pause.go()
    _switch_works(world)


@each_job
def test_a_switch_is_refused_while_the_job_waits_for_the_write_lock(world, jobs, kind):  # noqa: F811
    with brightway_write("database delete"):
        _started(jobs.start(kind))
        assert wait_until_waiting(JOBS[kind][2], T)
        _switch_refused(world, kind)
    _ended()
    assert _has_output(kind)
    _switch_works(world)


# ── the gate opens again on every ending ──────────────────────────────────────

@each_job
def test_after_an_error_a_switch_works(world, jobs, pause, kind):  # noqa: F811
    def fail():
        pause.here()
        raise RuntimeError("planted failure")

    jobs.hooks.step = fail
    _started(jobs.start(kind))
    pause.wait()
    _switch_refused(world, kind)
    pause.go()
    _switch_works(world)
    assert not _has_output(kind)


@pytest.mark.parametrize("kind", STOPPABLE)
def test_a_stopped_job_holds_the_gate_until_its_thread_has_ended(world, jobs, pause, kind):  # noqa: F811
    jobs.hooks.step = pause.here
    task = _started(jobs.start(kind))
    pause.wait()
    assert world.post(f"/api/tasks/{task}/cancel").status_code == 200
    _switch_refused(world, kind)
    pause.go()
    _switch_works(world)
    assert not _has_output(kind)


@pytest.mark.parametrize("kind", [k for k in JOBS if k not in STOPPABLE])
def test_a_job_whose_message_does_not_offer_a_stop_has_none(world, jobs, pause, kind):  # noqa: F811
    jobs.hooks.step = pause.here
    task = _started(jobs.start(kind))
    pause.wait()
    assert world.post(f"/api/tasks/{task}/cancel").status_code == 404
    pause.go()
    _ended()


@each_job
def test_a_thread_that_fails_to_start_opens_the_gate(world, jobs, monkeypatch, kind):  # noqa: F811
    from mapper.api import lcia_methods, plca
    from mapper.core import tasks

    def no_thread(*a, **k):
        raise RuntimeError("can't start new thread")

    for module in (plca, lcia_methods, tasks):
        monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=no_thread))
    with pytest.raises(RuntimeError, match="can't start new thread"):
        jobs.start(kind)
    assert gate.state()["database_jobs"] == []
    _switch_works(world)


# ── a job that must not start ─────────────────────────────────────────────────

@each_job
def test_a_request_that_names_another_project_is_refused(world, jobs, kind):  # noqa: F811
    r = jobs.start(kind, project=world.b)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "project_state_mismatch"
    assert gate.state()["database_jobs"] == []
    assert not _has_output(kind)


@each_job
def test_the_project_name_is_checked_in_the_step_that_registers(world, jobs, monkeypatch, kind):  # noqa: F811
    """A switch that fits between the header check and the registration."""
    check = gate.check

    def switched_right_after():
        check()
        bw2data.projects.set_current(world.b)

    monkeypatch.setattr(gate, "check", switched_right_after)
    r = jobs.start(kind)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "project_state_mismatch"
    assert gate.state()["database_jobs"] == []


@each_job
def test_a_job_during_a_project_change_is_refused(world, jobs, kind):  # noqa: F811
    with gate.project_change("project copy"):
        detail = _refused(_from_outside(world, jobs.start, kind), running="project_change")
    assert detail["message"] == "A project change is running. Wait for it to finish, then try again."
    assert not _has_output(kind)


@each_job
def test_a_request_without_the_header_still_works(world, jobs, kind):  # noqa: F811
    _started(jobs.start(kind, project=None))
    _ended()
    assert _has_output(kind)


# ── jobs, calculations and the other project changes ──────────────────────────

@each_job
def test_a_calculation_can_start_while_a_job_runs(world, jobs, pause, kind):  # noqa: F811
    jobs.hooks.step = pause.here
    _started(jobs.start(kind))
    pause.wait()
    r = _from_outside(world, world.post, "/api/lca/calculate-archetype", ARCHETYPE)
    assert r.status_code == 200, r.text
    assert r.json()["results"][0]["score"] == pytest.approx(Q0)
    _switch_refused(world, kind)  # the end of the calculation did not open the gate
    pause.go()
    _switch_works(world)


def test_a_job_is_named_before_a_calculation_because_it_lasts_longer(world):  # noqa: F811
    with gate.calculation("Monte Carlo"), gate.database_job(gate.PLCA_GENERATION):
        _switch_refused(world, "pLCA generation")
        assert gate.state() == {"calculations": ["Monte Carlo"], "database_jobs": ["pLCA generation"],
                                "project_change": None}


@pytest.mark.parametrize("change", ["switch", "create", "duplicate", "rename", "delete", "import",
                                    "export of another project", "demo", "subsystem route"])
def test_every_project_change_is_refused_during_a_job(world, change):  # noqa: F811
    before = {p.name for p in bw2data.projects}
    with gate.database_job(gate.ECOINVENT_IMPORT):
        detail = _refused(_from_outside(world, _changes(world)[change]), running="database_job")
        assert detail["message"] == _message("import, account")
        assert bw2data.projects.current == world.a
        assert {p.name for p in bw2data.projects} == before


def test_every_route_that_starts_a_thread_hands_its_registration_over():
    """A new long job that forgets the gate fails here, by name."""
    missing = []
    for site, (path, _) in _launch_sites().items():
        name = site.split(":")[1]
        source = path.read_text(encoding="utf-8")
        fn = next(n for n in ast.walk(ast.parse(source))
                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
        if "handed_to_thread(" not in ast.get_source_segment(source, fn):
            missing.append(site)
    assert not missing
