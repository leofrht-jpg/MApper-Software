# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Reads during a Brightway write: SQLite settings and the event loop.

- every connection to the project database waits up to 30 s for a lock (not
  peewee's 5 s), also after a project switch; the journal mode is untouched;
- Database Explorer reads run off the event loop, so the status endpoint
  answers while a read waits for a locked database;
- a project copy and a full export carry every row in the database file
  itself, nothing left in a -wal file;
- project export runs off the event loop and waits for a Brightway write.

Synthetic data in a throwaway Brightway directory; every wait has a timeout.
"""
from __future__ import annotations

import io
import os
import sqlite3
import tarfile
import threading
import uuid
from pathlib import Path

import pytest

from mapper.core import brightway_lock as bl
from mapper.core import sqlite_settings as ss

T = 30.0


@pytest.fixture
def project():
    from bw2data import projects

    original = projects.current
    temp_dir = projects._use_temp_directory()
    # A file, not ":memory:": the routes run on worker threads (see #297's test).
    projects.db.change_path(os.path.join(temp_dir, "projects.db"))
    try:
        ss.install()
        projects.set_current(f"pytest-sqlite-{uuid.uuid4().hex[:8]}")
        yield projects
    finally:
        from mapper.core import prospective_writes as pw

        assert pw.wait_until_idle(timeout=60)
        projects._restore_orig_directory()
        projects.set_current(original, update=False)


def _data(name: str, n: int = 120) -> dict:
    return {
        (name, f"a{i}"): {
            "name": f"steel making {i}", "unit": "kg", "location": "GLO", "reference product": "steel",
            "exchanges": [{"input": (name, f"a{i}"), "amount": 1.0, "type": "production"}],
        }
        for i in range(n)
    }


def _lci(projects) -> Path:
    return Path(projects.dir) / "lci" / "databases.db"


def _fresh_connection_pragma(name: str):
    """Value of a pragma on a NEW connection of bw2data's lci database (a new thread)."""
    from bw2data.backends.peewee import sqlite3_lci_db

    out = {}

    def q():
        out["v"] = sqlite3_lci_db.db.execute_sql(f"PRAGMA {name};").fetchone()[0]
        sqlite3_lci_db.db.close()
    t = threading.Thread(target=q)
    t.start()
    t.join(T)
    return out["v"]


# ── settings ──────────────────────────────────────────────────────────────────

def test_every_project_database_connection_waits_30_s_for_a_lock(project):
    assert _fresh_connection_pragma("busy_timeout") == 30000
    assert _fresh_connection_pragma("journal_mode") == "delete"  # left as it is


def test_a_project_switch_gets_the_same_timeout(project):
    project.set_current(f"pytest-sqlite-{uuid.uuid4().hex[:8]}")
    assert _fresh_connection_pragma("busy_timeout") == 30000


def test_other_bw2data_databases_keep_their_settings(project):
    from bw2data.project import projects

    out = {}
    t = threading.Thread(target=lambda: out.update(v=projects.db.execute_sql("PRAGMA busy_timeout;").fetchone()[0]))
    t.start()
    t.join(T)
    assert out["v"] == 5000  # the project registry is not the project database


# ── a reader during a write ───────────────────────────────────────────────────

def test_reads_run_off_the_event_loop_and_the_status_answers_meanwhile(project):
    """A read that waits for a writer holding the file EXCLUSIVE does not stop
    the app: the status endpoint in particular keeps answering."""
    import bw2data
    from fastapi.testclient import TestClient

    from mapper.main import app

    bw2data.Database("db").write(_data("db"))
    routes = [
        "/api/activities/db",
        "/api/activities/db/distinct-values",
        "/api/activities/detail/db/a1",
        "/api/activities/search-all?search=steel",
        "/api/databases",
    ]
    with TestClient(app) as client:
        for url in routes:
            locker = sqlite3.connect(_lci(project), timeout=T, isolation_level=None)
            locker.execute("BEGIN EXCLUSIVE")
            result: dict = {}
            t = threading.Thread(target=lambda: result.update(r=client.get(url)), daemon=True)
            try:
                t.start()
                t.join(1.0)  # the read is now waiting on the locked file
                assert t.is_alive(), f"{url} did not wait for the lock"
                status: dict = {}
                s = threading.Thread(target=lambda: status.update(r=client.get("/api/brightway/status")), daemon=True)
                s.start()
                s.join(10)
                assert "r" in status and status["r"].status_code == 200, f"{url} blocked the event loop"
            finally:
                locker.execute("ROLLBACK")
                locker.close()
            t.join(T)
            assert result["r"].status_code < 500, (url, result["r"].text)


# ── copies carry everything in the database file ──────────────────────────────

def _rows_in_file_alone(db_file: Path, database: str) -> int:
    """Count rows reading ONLY the database file (no -wal next to it)."""
    copy = db_file.parent / f"solo-{uuid.uuid4().hex[:6]}.db"
    copy.write_bytes(db_file.read_bytes())
    try:
        con = sqlite3.connect(f"file:{copy.as_posix()}?mode=ro", uri=True)
        try:
            return con.execute("select count(*) from activitydataset where database=?", (database,)).fetchone()[0]
        finally:
            con.close()
    finally:
        copy.unlink()
        for suffix in ("-wal", "-shm"):
            Path(str(copy) + suffix).unlink(missing_ok=True)


def test_a_project_copy_holds_every_row_in_its_database_file(project, monkeypatch, tmp_path):
    import shutil

    import bw2data
    from bw2data import project as bw_project

    from mapper.core.bw2_wrapper import duplicate_project

    # Snapshot the copied database file as the copy left it, before SQLite
    # opens it (opening would fold a copied -wal in and hide the difference).
    snapshot = tmp_path / "copied.db"
    real_copytree = shutil.copytree

    def copytree(src, dst, *a, **k):
        out = real_copytree(src, dst, *a, **k)
        copied = Path(dst) / "lci" / "databases.db"
        if copied.exists() and not snapshot.exists():  # the top-level call, not a recursion
            shutil.copyfile(copied, snapshot)
        return out
    monkeypatch.setattr(bw_project.shutil, "copytree", copytree)

    bw2data.Database("db").write(_data("db"))
    source = project.current
    # Another connection stays open, as the app's worker threads keep theirs:
    # then closing bw2data's own connection does not checkpoint by itself.
    other = sqlite3.connect(_lci(project))
    other.execute("select count(*) from activitydataset").fetchone()
    try:
        new = duplicate_project(source, f"{source}-copy")
    finally:
        other.close()
    assert new == project.current
    assert _rows_in_file_alone(snapshot, "db") == 120


def test_a_full_export_holds_every_row_in_its_database_file(project, tmp_path):
    import bw2data

    from mapper.core.bw2_wrapper import export_project

    bw2data.Database("db").write(_data("db"))
    path = export_project(project.current, mode="full")
    try:
        with tarfile.open(path) as tar:
            member = next(m for m in tar.getmembers() if m.name.endswith("lci/databases.db"))
            data = tar.extractfile(member).read()
            wal_members = [m for m in tar.getmembers() if m.name.endswith("databases.db-wal") and m.size > 0]
    finally:
        Path(path).unlink(missing_ok=True)
    assert wal_members == []
    f = tmp_path / "databases.db"
    f.write_bytes(data)
    assert _rows_in_file_alone(f, "db") == 120


# ── export off the event loop ─────────────────────────────────────────────────

def test_project_export_waits_off_the_event_loop(project):
    import bw2data
    from fastapi.testclient import TestClient

    from mapper.main import app

    bw2data.Database("db").write(_data("db", 5))
    with TestClient(app) as client:
        held, release = threading.Event(), threading.Event()

        def hold():
            with bl.brightway_write("pLCA generation", detail="writing 2035"):
                held.set()
                release.wait(T)
        h = threading.Thread(target=hold, daemon=True)
        h.start()
        assert held.wait(T)
        result: dict = {}
        t = threading.Thread(target=lambda: result.update(r=client.post(
            "/api/projects/export", json={"name": project.current, "mode": "modelling"})), daemon=True)
        try:
            t.start()
            assert bl.wait_until_waiting("project export", T), "the export did not wait for the lock"
            status: dict = {}
            s = threading.Thread(target=lambda: status.update(r=client.get("/api/brightway/status")), daemon=True)
            s.start()
            s.join(10)
            assert "r" in status, "the export blocked the event loop"
            assert "project export" in [w["what"] for w in status["r"].json()["lock"]["waiting"]]
        finally:
            release.set()
            h.join(T)
        t.join(T)
        assert result["r"].status_code == 200
        assert io.BytesIO(result["r"].content).getbuffer().nbytes > 0
