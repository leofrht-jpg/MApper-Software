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
    t = pw.build_search_indexes_in_background(bw2data.projects.current, ["prospective"])
    t.join(timeout=60)
    assert not t.is_alive() and t.daemon
    assert pw.is_searchable("prospective")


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

def test_log_lines_forward_full_lines_and_throttle_progress_bars():
    got = []
    s = pw.LogLines(got.append, original=None, bar_interval=3600)
    s.write("- Extracting source database\nWriting activities 10%\rWriting activities 50%\r")
    s.write("Writing activities 100%\n")
    assert got[0] == "- Extracting source database"
    assert "Writing activities 10%" in got and "Writing activities 50%" not in got
    assert got[-1] == "Writing activities 100%"


def test_log_lines_have_a_fileno_even_without_a_console():
    import os

    s = pw.LogLines(lambda line: None, original=None)
    assert os.isatty(s.fileno()) is False  # pyprind's call; must not raise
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

    def write_db_to_brightway(name):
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
