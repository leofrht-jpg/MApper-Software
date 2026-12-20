# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Lean Brightway writes for generated prospective databases, and the stage timers.

premise's write of each year went through bw2data's full write: a project-wide
drop and rebuild of the lci indexes and a Whoosh search index, per database
(MApper-premise-timing_Report_v2.md). ``prospective_writes.lean_writes`` keeps
the indexes and defers the search index for the named databases only.

All on synthetic databases in a throwaway Brightway directory.
"""
from __future__ import annotations

import io
import logging
import sqlite3
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mapper.core import premise_engine as pe
from mapper.core import prospective_writes as pw

N = 150  # >= 100: bw2data's drop-and-rebuild path applies from 100 datasets


@pytest.fixture
def project():
    from bw2data import projects

    original = projects.current
    projects._use_temp_directory()  # throwaway base dir, never the real one
    try:
        projects.set_current(f"pytest-pwrite-{uuid.uuid4().hex[:8]}")
        yield projects
    finally:
        # No index thread may hold files in the temp folder when it goes
        # (Windows refuses to remove an open file).
        assert pw.wait_until_idle(timeout=60), "background search index still running"
        projects._restore_orig_directory()
        projects.set_current(original, update=False)


def _data(name: str, n: int = N, bad: bool = False) -> dict:
    data = {}
    for i in range(n):
        excs = [{"input": (name, f"a{i}"), "amount": 1.0, "type": "production"}]
        if i:
            excs.append({"input": (name, f"a{i - 1}"), "amount": 0.5, "type": "technosphere"})
        if bad and i == n - 1:
            excs.append({"input": (name, "a0"), "type": "technosphere"})  # no amount
        data[(name, f"a{i}")] = {"name": f"steel making {name} {i}", "unit": "kg",
                                 "location": "GLO", "reference product": "steel",
                                 "exchanges": excs}
    return data


def _lci_indexes(projects) -> set[str]:
    con = sqlite3.connect(Path(projects.dir) / "lci" / "databases.db")
    try:
        return {r[0] for r in con.execute("select name from sqlite_master where type='index'")}
    finally:
        con.close()


INDEXES = {"activitydataset_key", "exchangedataset_input", "exchangedataset_output"}


def _spy(monkeypatch):
    """Count bw2data's index drops and rebuilds per database name."""
    from bw2data.backends.peewee import SQLiteBackend

    pw._install()
    calls = {"drop": [], "add": []}
    drop, add = SQLiteBackend._drop_indices, SQLiteBackend._add_indices

    def d(self):
        calls["drop"].append(self.name)
        return drop(self)

    def a(self):
        calls["add"].append(self.name)
        return add(self)
    monkeypatch.setattr(SQLiteBackend, "_drop_indices", d)
    monkeypatch.setattr(SQLiteBackend, "_add_indices", a)
    return calls


# ── lean writes ────────────────────────────────────────────────────────────────

def test_a_named_write_keeps_the_indexes_and_skips_the_search_index(project, monkeypatch):
    import bw2data

    calls = _spy(monkeypatch)
    with pw.lean_writes(["prospective"]) as stages:
        bw2data.Database("prospective").write(_data("prospective"))
    assert "prospective" not in calls["drop"], "the project-wide index drop ran"
    assert "prospective" not in calls["add"], "the project-wide index rebuild ran"
    assert INDEXES <= _lci_indexes(project)
    assert bw2data.databases["prospective"]["searchable"] is False
    assert not pw.is_searchable("prospective")
    assert bw2data.Database("prospective").search("steel") == []  # no index yet
    st = stages["prospective"]
    assert st.search_index_skipped and st.total > 0 and st.sqlite_write > 0 and st.process > 0
    assert len(bw2data.Database("prospective")) == N
    assert not pw._ACTIVE


def test_other_databases_written_meanwhile_keep_the_full_write(project, monkeypatch):
    import bw2data

    calls = _spy(monkeypatch)
    with pw.lean_writes(["prospective"]):
        bw2data.Database("other").write(_data("other"))
    assert calls["drop"] == ["other"] and "other" in calls["add"]
    assert pw.is_searchable("other")
    assert len(bw2data.Database("other").search("steel", limit=500)) == N


def test_the_lean_write_writes_the_same_rows(project):
    import bw2data

    bw2data.Database("full").write({("full", k[1]): {**v, "exchanges": [{**e, "input": ("full", e["input"][1])} for e in v["exchanges"]]}
                                    for k, v in _data("x").items()})
    with pw.lean_writes(["lean"]):
        bw2data.Database("lean").write({("lean", k[1]): {**v, "exchanges": [{**e, "input": ("lean", e["input"][1])} for e in v["exchanges"]]}
                                        for k, v in _data("x").items()})

    def rows(name):
        db = bw2data.Database(name)
        return sorted((a["code"], a["name"], sorted((e.input["code"], e["amount"], e["type"]) for e in a.exchanges()))
                      for a in db)
    assert rows("full") == rows("lean")


def test_a_failed_write_still_leaves_the_indexes_in_place(project):
    import bw2data
    from bw2data.backends.peewee import sqlite3_lci_db

    # A state an older version or a crash can leave behind: indexes dropped.
    with sqlite3_lci_db.transaction():
        for ix in INDEXES:
            sqlite3_lci_db.execute_sql(f'DROP INDEX IF EXISTS "{ix}"')
    assert not (INDEXES & _lci_indexes(project))
    with pytest.raises(Exception):
        with pw.lean_writes(["prospective"]):
            bw2data.Database("prospective").write(_data("prospective", bad=True))
    assert INDEXES <= _lci_indexes(project)
    assert not pw._ACTIVE, "a failed write left the name registered"


def test_no_write_no_touch(project, monkeypatch):
    called = []
    monkeypatch.setattr(pw, "ensure_lci_indexes", lambda: called.append(1) or 0.0)
    with pw.lean_writes(["never-written"]):
        pass
    assert called == []


def test_an_exception_in_the_block_is_not_swallowed(project):
    with pytest.raises(ValueError, match="boom"):
        with pw.lean_writes(["x"]) as st:
            st["x"].started_at = 1.0  # as if a write had started
            raise ValueError("boom")


def test_the_same_name_cannot_be_written_twice_at_once(project):
    with pw.lean_writes(["x"]):
        with pytest.raises(RuntimeError, match="already being written"):
            with pw.lean_writes(["x"]):
                pass


# ── search index built afterwards, and search meanwhile ───────────────────────

def test_the_background_build_makes_it_searchable(project):
    import bw2data

    with pw.lean_writes(["prospective"]):
        bw2data.Database("prospective").write(_data("prospective"))
    done = pw.build_search_indexes(bw2data.projects.current, ["prospective"])
    assert done == ["prospective"]
    assert pw.is_searchable("prospective")
    assert len(bw2data.Database("prospective").search("steel", limit=500)) == N


def test_the_build_runs_in_the_background_after_done(project):
    import bw2data

    with pw.lean_writes(["prospective"]):
        bw2data.Database("prospective").write(_data("prospective"))
    pw.build_search_indexes_in_background(bw2data.projects.current, ["prospective"])
    assert pw.wait_until_idle(timeout=60)
    assert pw.is_searchable("prospective")
    assert not bw2data.databases["prospective"].get(pw.PENDING_KEY)


def test_a_project_switch_stops_the_build_and_leaves_it_unsearchable(project):
    import bw2data

    with pw.lean_writes(["prospective"]):
        bw2data.Database("prospective").write(_data("prospective"))
    done = pw.build_search_indexes(bw2data.projects.current, ["prospective"],
                                   current_project=lambda: "another project")
    assert done == [] and not pw.is_searchable("prospective")


def test_search_all_finds_a_database_that_is_not_indexed_yet(project):
    import bw2data

    from mapper.core.bw2_wrapper import get_activities, search_all_activities

    with pw.lean_writes(["prospective"]):
        bw2data.Database("prospective").write(_data("prospective"))
    hits = search_all_activities("steel making prospective 7", limit=50)
    assert any(h["name"] == "steel making prospective 7" for h in hits)
    # Browsing and per-database search never used the index.
    items, total = get_activities("prospective", search="prospective 7")
    assert total >= 1 and any(i["name"] == "steel making prospective 7" for i in items)


def test_the_search_route_finds_it_too(project):
    import bw2data
    from fastapi.testclient import TestClient

    from mapper.main import app

    with pw.lean_writes(["prospective"]):
        bw2data.Database("prospective").write(_data("prospective"))
    r = TestClient(app).get("/api/activities/search-all", params={"search": "prospective 12", "limit": 50})
    assert r.status_code == 200, r.text
    assert any(a["name"] == "steel making prospective 12" for a in r.json())


# ── forwarding premise's output ─────────────────────────────────────────────────

def test_log_lines_forward_full_lines_and_throttle_progress_bars(monkeypatch):
    # A freshly booted CI runner: the monotonic clock is still near 0.
    monkeypatch.setattr(pw.time, "monotonic", lambda: 5.0)
    got = []
    s = pw.LogLines(got.append, original=None, bar_interval=3600)
    # The first bar update is always logged, whatever the machine's uptime
    # (time.monotonic() starts near 0 on a freshly booted CI runner).
    s.write("- Extracting source database\nWriting activities 10%\rWriting activities 50%\r")
    s.write("Writing activities 100%\n")
    assert got[0] == "- Extracting source database"
    assert "Writing activities 10%" in got and "Writing activities 50%" not in got
    assert got[-1] == "Writing activities 100%"


def test_log_lines_have_a_fileno_even_without_a_console():
    import os

    s = pw.LogLines(lambda line: None, original=None)
    fd = s.fileno()
    os.fstat(fd)  # a real, open descriptor
    os.isatty(fd)  # pyprind's call; must not raise. (os.devnull is a tty on Windows.)
    os.write(fd, b"x")  # and writable
    s.close_devnull()
    s2 = pw.LogLines(lambda line: None, original=io.StringIO())  # no real fd
    assert isinstance(s2.fileno(), int)
    s2.close_devnull()


# ── stage timers in mapper.log ────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _iam_dir_in_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(pe, "IAM_FILES_DIR", tmp_path / "premise_iam")


def test_a_generation_logs_every_stage_and_forwards_premise_output(project, monkeypatch, caplog):
    import bw2data

    ndb = MagicMock(name="NewDatabase")

    from mapper.core import brightway_lock

    def write_db_to_brightway(name):
        assert brightway_lock.held_by_me(), "premise writes without the Brightway lock"
        print("Write new database(s) to Brightway.")
        for n in name:
            bw2data.Database(n).write(_data(n))
            print(f"Brightway database written: {n}")
    ndb.write_db_to_brightway.side_effect = write_db_to_brightway

    def factory(**kwargs):
        print("- Extracting source database")
        return ndb
    monkeypatch.setattr(pe, "NewDatabase", factory)
    monkeypatch.setattr(pe, "load_premise_key", lambda: b"fake-key")
    gen = pe.ProspectiveDBGenerator(base_db="ecoinvent-3.10-cutoff", iam="remind", ssp="SSP2-NPi",
                                    years=[2025, 2030], mode="separate")
    with caplog.at_level(logging.INFO):
        result = gen.generate()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "pLCA stage: start," in text and "databases in the project" in text
    assert "pLCA stage: setup done at" in text and "pLCA stage: update done at" in text
    for n in result.names:
        assert f"pLCA write {n}: export preparation" in text
        assert "SQLite write" in text and "search index skipped (built in the background)" in text
        assert not pw.is_searchable(n)
    assert "pLCA stage: done at" in text
    assert "- Extracting source database" in text  # premise's own output, forwarded
    assert "Brightway database written:" in text
    assert sys.stdout is sys.__stdout__ or not isinstance(sys.stdout, pw.LogLines)
    assert INDEXES <= _lci_indexes(project)


def test_the_premise_arguments_and_names_are_unchanged(monkeypatch):
    ndb = MagicMock(name="NewDatabase")
    factory = MagicMock(return_value=ndb)
    monkeypatch.setattr(pe, "NewDatabase", factory)
    monkeypatch.setattr(pe, "load_premise_key", lambda: b"fake-key")
    gen = pe.ProspectiveDBGenerator(base_db="ecoinvent-3.10-cutoff", iam="remind", ssp="SSP2-NPi",
                                    years=[2025], mode="separate")
    result = gen.generate()
    kw = factory.call_args.kwargs
    assert set(kw) == {"scenarios", "source_db", "source_version", "key", "system_model", "quiet",
                       "generate_reports", "keep_imports_uncertainty"}
    assert kw["quiet"] is True and kw["generate_reports"] is False and kw["keep_imports_uncertainty"] is False
    ndb.update.assert_called_once_with()
    ndb.write_db_to_brightway.assert_called_once_with(name=["ecoinvent-3.10-cutoff_premise_remind_ssp2-npi_2025"])
    assert result.names == ["ecoinvent-3.10-cutoff_premise_remind_ssp2-npi_2025"]


# ── the background build and other Brightway writes ─────────────────────────────

def _lean(name: str = "prospective", n: int = N) -> None:
    import bw2data

    with pw.lean_writes([name]):
        bw2data.Database(name).write(_data(name, n))


def _wait(cond, timeout: float = 30.0) -> bool:
    import threading

    ev = threading.Event()
    for _ in range(int(timeout * 100)):
        if cond():
            return True
        ev.wait(0.01)  # a bounded wait on a condition, not a fixed sleep
    return cond()


def test_the_index_build_yields_to_a_brightway_write_and_never_overlaps_it(project, monkeypatch):
    import threading

    import bw2data

    from mapper.core import brightway_lock

    _lean()
    monkeypatch.setattr(pw, "CHECK_EVERY", 1)
    in_write = threading.Event()
    writer_done = threading.Event()
    overlaps = []

    docs_at_write = []

    def writer():
        with brightway_lock.brightway_write("test write"):
            in_write.set()
            docs_at_write.append(len(seen))
            bw2data.Database("other").write(_data("other", 5))
            in_write.clear()
        writer_done.set()

    started = []

    seen = []

    def after_doc(name, i):
        seen.append(i)
        if in_write.is_set():
            overlaps.append(i)
        if i == 0 and not started:
            started.append(threading.Thread(target=writer, daemon=True))
            started[0].start()
            assert _wait(brightway_lock.writer_waiting), "the writer never asked for the lock"
    monkeypatch.setattr(pw, "_after_document", after_doc)

    pw.build_search_indexes_in_background(bw2data.projects.current, ["prospective"])
    assert writer_done.wait(timeout=60), "the write waited for the whole index build"
    assert pw.wait_until_idle(timeout=60)
    assert overlaps == [], "the index build ran while another write held the lock"
    assert docs_at_write and docs_at_write[0] < N, "the write waited for the whole index build"
    assert pw.is_searchable("prospective")
    assert len(bw2data.Database("prospective").search("steel", limit=500)) == N
    assert len(bw2data.Database("other")) == 5


def test_every_brightway_writer_takes_the_lock():
    from mapper.api import ecoinvent
    from mapper.core import bw2_wrapper, database_admin, demo_project

    for fn in [bw2_wrapper.switch_project, bw2_wrapper.create_project, bw2_wrapper.duplicate_project,
               bw2_wrapper.rename_project, bw2_wrapper.delete_project, bw2_wrapper.import_project,
               database_admin.delete_database, ecoinvent._import_worker, ecoinvent._import_local_worker,
               demo_project._write_synthetic_technosphere]:
        assert getattr(fn, "__holds_brightway_write__", None), f"{fn.__qualname__} writes without the lock"


def test_authored_writes_take_the_lock():
    from mapper.core import authored_engine, brightway_lock

    seen = []
    bd = MagicMock()
    bd.Database.return_value.write.side_effect = lambda data: seen.append(brightway_lock.held_by_me())
    bd.databases = MagicMock()
    bd.databases.__contains__.side_effect = lambda n: seen.append(brightway_lock.held_by_me()) or True
    backend = authored_engine.Bw2Backend.__new__(authored_engine.Bw2Backend)
    backend._bd = bd
    backend.write("auth", {}, "fp")
    backend.delete("auth")
    assert seen and all(seen)


def test_a_build_that_fails_halfway_stays_unsearchable_and_is_retried(project, monkeypatch):
    import bw2data

    from mapper.core.bw2_wrapper import search_all_activities

    _lean()

    def boom(name, i):
        if i == 40:
            raise OSError("disk full")
    monkeypatch.setattr(pw, "_after_document", boom)
    assert pw.build_search_indexes(bw2data.projects.current, ["prospective"]) == []
    assert not pw.is_searchable("prospective")
    assert pw.pending_search_indexes() == ["prospective"]
    # Search keeps scanning it.
    assert any(h["name"] == "steel making prospective 99"
               for h in search_all_activities("steel making prospective 99", limit=50))

    monkeypatch.setattr(pw, "_after_document", None)
    assert pw.resume_search_indexes() == ["prospective"]
    assert pw.wait_until_idle(timeout=60)
    assert pw.is_searchable("prospective") and pw.pending_search_indexes() == []
    assert len(bw2data.Database("prospective").search("steel", limit=500)) == N


def test_an_index_left_half_built_by_a_quit_is_never_treated_as_complete(project):
    import bw2data
    from bw2data.search import IndexManager

    _lean()
    # What a quit mid-build leaves: some documents in the folder, uncommitted
    # or committed, and the database still marked pending.
    im = IndexManager(bw2data.Database("prospective").filename)
    ix = pw._fresh_index(bw2data.Database("prospective").filename)
    w = ix.writer()
    for ds in list(bw2data.Database("prospective"))[:10]:
        w.add_document(**im._format_dataset(ds))
    w.commit()
    ix.close()

    assert not pw.is_searchable("prospective")
    assert pw.pending_search_indexes() == ["prospective"]
    # The next start finds it and rebuilds from an empty index.
    assert pw.resume_search_indexes() == ["prospective"]
    assert pw.wait_until_idle(timeout=60)
    assert pw.is_searchable("prospective")
    assert len(bw2data.Database("prospective").search("steel", limit=500)) == N


def test_the_startup_resumes_unfinished_indexes(project):
    import bw2data
    from fastapi.testclient import TestClient

    from mapper.main import app

    _lean()
    with TestClient(app):
        assert pw.wait_until_idle(timeout=60)
    assert pw.is_searchable("prospective")


def test_a_database_deleted_while_its_index_builds_stops_the_build_cleanly(project, monkeypatch):
    import threading

    import bw2data
    from bw2data.backends.peewee import ActivityDataset

    from mapper.core import brightway_lock, database_admin

    _lean()
    path = pw._index_path(bw2data.Database("prospective").filename)
    monkeypatch.setattr(pw, "CHECK_EVERY", 1)
    errors = []
    deleted = threading.Event()

    def delete():
        try:
            database_admin.delete_database("prospective")
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        deleted.set()

    docs = []

    def after_doc(name, i):
        docs.append(i)
        if i == 0:
            threading.Thread(target=delete, daemon=True).start()
            assert _wait(brightway_lock.writer_waiting), "the delete never asked for the lock"
    monkeypatch.setattr(pw, "_after_document", after_doc)

    pw.build_search_indexes_in_background(bw2data.projects.current, ["prospective"])
    assert deleted.wait(timeout=60) and pw.wait_until_idle(timeout=60)
    assert errors == []
    assert "prospective" not in bw2data.databases
    assert ActivityDataset.select().where(ActivityDataset.database == "prospective").count() == 0
    assert not path.exists(), "the index folder of a deleted database was left behind"
    assert len(docs) < N, "the build did not stop"


def test_deleting_a_database_not_indexed_yet_runs_bw2datas_delete_to_the_end(project):
    """A database written without its search index deletes completely: rows,
    index folder and the parameter cleanup that bw2data runs after the folder."""
    import bw2data

    from mapper.core import database_admin

    from bw2data.parameters import DatabaseParameter, parameters

    _lean()
    parameters.new_database_parameters([{"name": "p_prospective", "amount": 1}], "prospective")
    path = pw._index_path(bw2data.Database("prospective").filename)
    database_admin.delete_database("prospective")
    assert "prospective" not in bw2data.databases and not path.exists()
    # The step after the folder removal ran too.
    assert DatabaseParameter.select().where(DatabaseParameter.database == "prospective").count() == 0
