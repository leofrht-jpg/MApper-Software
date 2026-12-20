# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""What the UI can see of the Brightway write lock and the search indexes.

- every project and database operation waits for the lock OFF the event loop,
  so the app keeps answering (a status request is served while it waits);
- ``GET /api/brightway/status`` says who holds the lock and who waits;
- a waiting pLCA generation and ecoinvent import say so on their task;
- each search index goes pending, building (with progress), ready or failed;
- LCIA method installs write under the lock (a project switch would otherwise
  move the rest of the install into another project).

Synthetic data in a throwaway Brightway directory; every wait is on an event
or condition with a timeout.
"""
from __future__ import annotations

import logging
import threading
import uuid
from unittest.mock import MagicMock

import pytest

from mapper.core import brightway_lock as bl
from mapper.core import premise_engine as pe
from mapper.core import prospective_writes as pw

T = 30.0  # seconds; generous, every wait ends as soon as its event fires


@pytest.fixture
def project():
    from bw2data import projects

    import os

    original = projects.current
    temp_dir = projects._use_temp_directory()  # throwaway base dir, never the real one
    # bw2data's temp mode keeps the project registry in ":memory:", which is one
    # per connection: the worker threads the routes now run on would see no
    # projects at all. A file in the same temp dir behaves like the real app.
    projects.db.change_path(os.path.join(temp_dir, "projects.db"))
    try:
        projects.set_current(f"pytest-bwstatus-{uuid.uuid4().hex[:8]}")
        yield projects
    finally:
        assert pw.wait_until_idle(timeout=60), "background search index still running"
        projects._restore_orig_directory()
        projects.set_current(original, update=False)


def _data(name: str, n: int = 150) -> dict:
    return {
        (name, f"a{i}"): {
            "name": f"steel making {name} {i}", "unit": "kg", "location": "GLO",
            "reference product": "steel",
            "exchanges": [{"input": (name, f"a{i}"), "amount": 1.0, "type": "production"}],
        }
        for i in range(n)
    }


def _lean(name: str = "prospective", n: int = 150) -> None:
    import bw2data

    with pw.lean_writes([name]):
        bw2data.Database(name).write(_data(name, n))


class Holder:
    """Holds the Brightway write lock on its own thread until released."""

    def __init__(self, what: str = "pLCA generation", detail: str | None = "writing 2035") -> None:
        self.held, self.release = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._run, args=(what, detail), daemon=True)

    def _run(self, what, detail):
        with bl.brightway_write(what, detail=detail):
            self.held.set()
            self.release.wait(T)

    def __enter__(self):
        self.thread.start()
        assert self.held.wait(T)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.thread.join(T)
        assert not self.thread.is_alive()


# ── the lock's state ──────────────────────────────────────────────────────────

def test_the_lock_state_names_the_holder_and_the_waiters():
    assert bl.lock_state() == {"holder": None, "waiting": []}
    with Holder("pLCA generation", "writing 2035"):
        done = threading.Event()

        def waiter():
            with bl.brightway_write("project switch"):
                pass
            done.set()
        threading.Thread(target=waiter, daemon=True).start()
        assert bl.wait_until_waiting("project switch", T)
        state = bl.lock_state()
        assert state["holder"]["what"] == "pLCA generation"
        assert state["holder"]["detail"] == "writing 2035"
        assert state["holder"]["description"] == "the pLCA generation"
        assert [w["what"] for w in state["waiting"]] == ["project switch"]
    assert done.wait(T)
    assert bl.lock_state() == {"holder": None, "waiting": []}


def test_set_detail_updates_only_the_lock_this_thread_holds():
    bl.set_detail("ignored")  # not held: nothing happens
    with bl.brightway_write("pLCA generation"):
        bl.set_detail("writing 2040")
        assert bl.lock_state()["holder"]["detail"] == "writing 2040"
        with bl.brightway_write("database delete"):  # re-entrant: the holder stays
            assert bl.lock_state()["holder"]["what"] == "pLCA generation"
    assert bl.lock_state()["holder"] is None


def test_on_wait_is_called_only_when_the_lock_is_busy():
    seen = []
    with bl.brightway_write("x", on_wait=seen.append):
        pass
    assert seen == []
    with Holder("ecoinvent import", None):
        done = threading.Event()

        def waiter():
            with bl.brightway_write("pLCA generation", on_wait=seen.append):
                done.set()
        threading.Thread(target=waiter, daemon=True).start()
        assert bl.wait_until_waiting("pLCA generation", T)
    assert done.wait(T)
    assert [h["what"] for h in seen] == ["ecoinvent import"]


# ── every project and database operation waits off the event loop ─────────────

def _export_archive(project) -> bytes:
    from mapper.core.bw2_wrapper import export_project

    path = export_project(project.current, mode="modelling")
    try:
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def _cases(project):
    import bw2data

    here = project.current
    bw2data.Database("deletable").write(_data("deletable", 3))
    bw2data.Database("prospective-x").write(_data("prospective-x", 3))
    archive = _export_archive(project)
    copy = f"{here}-copy"
    return [
        ("project create", "post", "/api/projects/create", {"json": {"name": f"{here}-new"}}, 200),
        ("project copy", "post", "/api/projects/duplicate", {"json": {"source_name": here, "new_name": copy}}, 200),
        ("project rename", "post", "/api/projects/rename", {"json": {"name": copy, "new_name": f"{copy}-r"}}, 200),
        ("project switch", "post", "/api/projects/switch", {"json": {"name": here}}, 200),
        ("project delete", "delete", f"/api/projects/{here}-new", {}, 200),
        ("project import", "post", "/api/projects/import",
         {"files": {"file": ("p.mapperproj.tar.gz", archive, "application/gzip")}}, None),
        ("project switch", "post", "/api/projects/switch", {"json": {"name": here}}, 200),
        ("database delete", "delete", "/api/databases/deletable", {}, 200),
        ("database delete", "delete", "/api/plca/databases/prospective-x", {}, 200),
        ("LCIA method install", "delete", "/api/impact/methods/not-installed", {}, None),
    ]


def test_every_project_and_database_operation_waits_off_the_event_loop(project):
    from fastapi.testclient import TestClient

    from mapper.main import app

    with TestClient(app) as client:
        for what, method, url, kwargs, expected in _cases(project):
            result: dict = {}
            with Holder("pLCA generation", "writing 2035"):
                def call():
                    result["r"] = getattr(client, method)(url, **kwargs)
                t = threading.Thread(target=call, daemon=True)
                t.start()
                assert bl.wait_until_waiting(what, T), f"{url} never waited for the lock"
                # The app still answers while the operation waits: it is not
                # blocking the event loop.
                status: dict = {}
                s = threading.Thread(target=lambda: status.update(r=client.get("/api/brightway/status")), daemon=True)
                s.start()
                s.join(T)
                assert "r" in status, f"{url} blocked the event loop while it waited"
                body = status["r"].json()
                assert body["lock"]["holder"]["detail"] == "writing 2035"
                assert what in [w["what"] for w in body["lock"]["waiting"]]
                assert t.is_alive(), f"{url} finished without the lock"
            t.join(T)
            assert "r" in result, f"{url} never finished"
            if expected is not None:
                assert result["r"].status_code == expected, (url, result["r"].text)
            else:
                assert result["r"].status_code < 500, (url, result["r"].text)


# ── waiting reported on tasks ─────────────────────────────────────────────────

def test_a_generation_that_waits_says_so_and_lists_every_stage(project, monkeypatch, tmp_path):
    import bw2data

    monkeypatch.setattr(pe, "IAM_FILES_DIR", tmp_path / "iam")
    ndb = MagicMock(name="NewDatabase")

    def write(name):
        for n in name:
            bw2data.Database(n).write(_data(n))
    ndb.write_db_to_brightway.side_effect = write
    monkeypatch.setattr(pe, "NewDatabase", lambda **kw: ndb)
    monkeypatch.setattr(pe, "load_premise_key", lambda: b"fake-key")

    stages: list[str] = []
    waiting = threading.Event()

    def on_progress(stage, pct):
        if not stages or stages[-1] != stage:
            stages.append(stage)
        if stage.startswith("Waiting"):
            waiting.set()

    gen = pe.ProspectiveDBGenerator(base_db="ecoinvent-3.10-cutoff", iam="remind", ssp="SSP2-NPi",
                                    years=[2025, 2030], mode="separate", on_progress=on_progress)
    result: dict = {}
    with Holder("ecoinvent import", None):
        t = threading.Thread(target=lambda: result.update(r=gen.generate()), daemon=True)
        t.start()
        assert waiting.wait(T)
        assert t.is_alive()
    t.join(T)
    assert "r" in result
    assert stages == [
        "Setup", "Calculations (all years)", "Preparing 2025",
        "Waiting for the ecoinvent import to finish", "Preparing 2025",
        "Writing 2025", "Preparing 2030", "Writing 2030", "Done",
    ]
    assert pw.wait_until_idle(timeout=60)


def test_a_moment_behind_the_search_index_is_not_a_stage(project, monkeypatch, tmp_path):
    import bw2data

    monkeypatch.setattr(pe, "IAM_FILES_DIR", tmp_path / "iam")
    ndb = MagicMock(name="NewDatabase")
    ndb.write_db_to_brightway.side_effect = lambda name: [bw2data.Database(n).write(_data(n)) for n in name]
    monkeypatch.setattr(pe, "NewDatabase", lambda **kw: ndb)
    monkeypatch.setattr(pe, "load_premise_key", lambda: b"fake-key")
    stages: list[str] = []
    gen = pe.ProspectiveDBGenerator(base_db="ecoinvent-3.10-cutoff", iam="remind", ssp="SSP2-NPi", years=[2025],
                                    mode="separate", on_progress=lambda st, pct: stages.append(st))
    asked = threading.Event()
    release = threading.Event()

    def index():
        with bl.background_hold("some database"):
            asked.set()
            release.wait(T)
    threading.Thread(target=index, daemon=True).start()
    assert asked.wait(T)
    t = threading.Thread(target=gen.generate, daemon=True)
    t.start()
    assert bl.wait_until_waiting("pLCA generation", T)
    release.set()
    t.join(T)
    assert not any(s.startswith("Waiting") for s in stages), stages
    assert pw.wait_until_idle(timeout=60)


def test_the_lock_detail_follows_the_year_being_written(project, monkeypatch, tmp_path):
    import bw2data

    monkeypatch.setattr(pe, "IAM_FILES_DIR", tmp_path / "iam")
    ndb = MagicMock(name="NewDatabase")
    details = []

    def write(name):
        for n in name:
            bw2data.Database(n).write(_data(n))
            details.append(bl.lock_state()["holder"]["detail"])
    ndb.write_db_to_brightway.side_effect = write
    monkeypatch.setattr(pe, "NewDatabase", lambda **kw: ndb)
    monkeypatch.setattr(pe, "load_premise_key", lambda: b"fake-key")
    pe.ProspectiveDBGenerator(base_db="ecoinvent-3.10-cutoff", iam="remind", ssp="SSP2-NPi",
                              years=[2025, 2030], mode="separate").generate()
    assert details == ["writing 2025", "writing 2030"]
    assert pw.wait_until_idle(timeout=60)


def test_an_ecoinvent_import_that_waits_says_so_on_its_task():
    from mapper.api.ecoinvent import _report_lock_wait
    from mapper.core.tasks import Task

    task = Task(task_id="t")
    task.update("extracting", 0.3, "")
    worker = bl.holds_brightway_write("ecoinvent import", on_wait=_report_lock_wait)(lambda task: "ok")
    out: dict = {}
    with Holder("pLCA generation", "writing 2035"):
        t = threading.Thread(target=lambda: out.update(r=worker(task)), daemon=True)
        t.start()
        assert bl.wait_until_waiting("ecoinvent import", T)
        assert task.message == "Waiting for the pLCA generation to finish. This will continue automatically."
        assert task.step == "extracting"  # the step stays, so the stepper keeps its place
    t.join(T)
    assert out["r"] == "ok"


def test_the_plca_task_keeps_each_stage_with_its_elapsed_time(monkeypatch):
    from mapper.api import plca

    clock = iter([0.0, 10.0, 11.0, 70.0, 75.0, 75.0])
    monkeypatch.setattr(plca.time, "monotonic", lambda: next(clock))
    task = plca._TaskState()
    task.enter_stage("Setup")                     # 0
    task.enter_stage("Calculations (all years)")  # 10
    task.enter_stage("Calculations (all years)")  # 11, repeated: ignored
    task.enter_stage("Writing 2030")              # 70
    task.finish_stages()                          # 75
    assert task.stages() == [  # 75
        {"label": "Setup", "seconds": 10.0, "done": True},
        {"label": "Calculations (all years)", "seconds": 60.0, "done": True},
        {"label": "Writing 2030", "seconds": 5.0, "done": True},
    ]


# ── search index state ────────────────────────────────────────────────────────

def _states() -> dict:
    return {s["database"]: s for s in pw.search_index_states()}


def test_index_states_go_pending_building_ready(project, monkeypatch):
    import bw2data
    from fastapi.testclient import TestClient

    from mapper.main import app

    _lean()
    assert _states()["prospective"]["state"] == "pending"
    seen = []
    monkeypatch.setattr(pw, "_after_document", lambda name, i: i == 9 and seen.append(_states()["prospective"]))
    assert pw.build_search_indexes(bw2data.projects.current, ["prospective"]) == ["prospective"]
    assert seen == [{"database": "prospective", "state": "building", "done": 10, "total": 150}]
    assert _states()["prospective"]["state"] == "ready"
    body = TestClient(app).get("/api/brightway/status").json()
    assert {"database": "prospective", "state": "ready", "done": None, "total": None} in body["search_indexes"]


def test_a_failed_index_is_failed_until_built_again(project, monkeypatch):
    import bw2data

    _lean()

    def boom(name, i):
        if i == 3:
            raise OSError("disk full")
    monkeypatch.setattr(pw, "_after_document", boom)
    logging.getLogger("mapper.core.prospective_writes").disabled = True
    try:
        pw.build_search_indexes(bw2data.projects.current, ["prospective"])
    finally:
        logging.getLogger("mapper.core.prospective_writes").disabled = False
    assert _states()["prospective"]["state"] == "failed"
    monkeypatch.setattr(pw, "_after_document", None)
    pw.build_search_indexes(bw2data.projects.current, ["prospective"])
    assert _states()["prospective"]["state"] == "ready"


def test_an_index_that_yields_is_pending_and_a_deleted_one_disappears(project, monkeypatch):
    import bw2data

    from mapper.core import database_admin

    _lean()
    monkeypatch.setattr(pw, "CHECK_EVERY", 1)
    seen = []

    def after(name, i):
        if i == 0:
            threading.Thread(target=lambda: database_admin.delete_database("prospective"), daemon=True).start()
            assert bl.wait_until_waiting("database delete", T)
            seen.append("asked")
    monkeypatch.setattr(pw, "_after_document", after)
    orig = pw._set_state
    monkeypatch.setattr(pw, "_set_state", lambda p, n, st, **kw: (seen.append(st), orig(p, n, st, **kw)))
    pw.build_search_indexes(bw2data.projects.current, ["prospective"])
    assert seen[:3] == ["building", "asked", "pending"]  # yielded to the delete
    assert seen[-1] is None and "prospective" not in _states()  # gone: no row


# ── LCIA method installs write under the lock ─────────────────────────────────

def test_lcia_installs_and_uninstalls_write_under_the_lock(monkeypatch, tmp_path):
    import bw2io

    from mapper.core import lcia_ecoinvent_file, lcia_method_engine as lme

    assert lme.uninstall.__holds_brightway_write__ == "LCIA method install"
    assert lme.install_bundled_ef.__holds_brightway_write__ == "LCIA method install"
    assert lcia_ecoinvent_file.install.__holds_brightway_write__ == "LCIA method install"

    monkeypatch.setattr(lme, "CACHE_ROOT", tmp_path)
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "m.bw2package").write_bytes(b"x")  # cached: no download
    held = []
    monkeypatch.setattr(bw2io.BW2Package, "import_file", classmethod(lambda cls, p: held.append(bl.held_by_me())))
    entry = {"id": "m", "name": "M", "variants": {"3.10": {"url": "http://invalid", "filename": "m.bw2package"}}}
    with pytest.raises(lme.InstallError):  # registers nothing: refused, as before
        lme.install_bw2package(entry, ecoinvent_version="3.10")
    assert held == [True]
