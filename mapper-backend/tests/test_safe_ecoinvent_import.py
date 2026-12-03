# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""An ecoinvent import never overwrites a database silently, and deleting one is safe.

Measured on a copy of a real project (2026-12-03): re-importing ecoinvent 3.10
under its existing name went through bw2io's overwrite, which with bw2data
3.6.6 deleted every row and then failed on VACUUM inside its own transaction;
the rollback did not restore the rows, so the database was left empty. Separately,
#202 refused the import because 398 biosphere3 flows had the release's UUID but
a newer name. These tests use the three-activity synthetic release and a
throwaway Brightway directory; nothing touches a real project.
"""
from __future__ import annotations

import json
import tarfile

import bw2data
import pytest
from fastapi.testclient import TestClient

from mapper.api import bom as bom_api
from mapper.api import ecoinvent as ei_api
from mapper.core import database_admin, plca_storage
from mapper.core.ecoinvent_biosphere import BiosphereConflict
from mapper.core.tasks import Task
from mapper.models.bom_schemas import Archetype, BOMNode, EcoinventLink

from test_ecoinvent_biosphere_coverage import (  # noqa: F401 - fixtures
    BIO, DB, _old_biosphere, _rows, bw_project, old_project, release,
)


def _all_rows(db_name):
    """Activities AND exchanges of ``db_name``, for a byte-for-byte comparison."""
    from bw2data.backends.peewee import ExchangeDataset

    exc = sorted(
        (r.input_database, r.input_code, r.output_code, r.type, json.dumps(r.data, sort_keys=True, default=str))
        for r in ExchangeDataset.select().where(ExchangeDataset.output_database == db_name)
    )
    return _rows(db_name), exc


def _import(release, **kw):
    task = Task(task_id="t")
    return ei_api._import_local_worker(task, DB, str(release), **kw), task


def _archetype_linking(code: str, rows: int = 2) -> Archetype:
    kids = [BOMNode(id=f"m{i}", name=f"row {i}", node_type="material", quantity=1.0, unit="kg",
                    ecoinvent_activity=EcoinventLink(database=DB, code=code, name="x"))
            for i in range(rows)]
    return Archetype(id="arc-1", name="Vehicle", bom=[BOMNode(
        id="s", name="Manufacturing", node_type="component", quantity=1.0, scope="inflows", children=kids)])


@pytest.fixture()
def imported(old_project, release, monkeypatch):
    """A project holding the release under DB, and an archetype linking it."""
    _import(release)
    codes = sorted(a["code"] for a in bw2data.Database(DB))
    project = bw2data.projects.current
    monkeypatch.setitem(bom_api._archetypes, project, {"arc-1": _archetype_linking(codes[0])})
    return codes


@pytest.fixture()
def client():
    from mapper.main import app

    return TestClient(app)


# ── 1. never overwrite silently ──────────────────────────────────────────────


def test_the_local_route_refuses_an_existing_name_and_changes_nothing(imported, release, client):
    before, bio_before = _all_rows(DB), _rows(BIO)
    r = client.post("/api/ecoinvent/import-local", json={"db_name": DB, "dirpath": str(release)})
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["error"] == "database_exists" and d["database"] == DB and f"'{DB}'" in d["message"]
    assert d["archetypes"] == [{"id": "arc-1", "name": "Vehicle", "rows": 2}]
    assert _all_rows(DB) == before and _rows(BIO) == bio_before


def test_the_account_route_refuses_before_downloading(imported, client, monkeypatch):
    def never(*a, **k):
        raise AssertionError("nothing may be downloaded for a refused import")
    monkeypatch.setattr(ei_api.ei, "Settings", never)
    before = _all_rows(DB)
    r = client.post("/api/ecoinvent/import", json={
        "username": "u", "password": "p", "version": "fixture", "system_model": "cutoff"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "database_exists"
    assert _all_rows(DB) == before


def test_the_worker_refuses_too_when_called_without_replace(imported, release):
    before = _all_rows(DB)
    with pytest.raises(RuntimeError, match="already exists"):
        _import(release)
    assert _all_rows(DB) == before


def test_bw2data_overwrite_is_the_trap_this_avoids(imported, release):
    """Kept as a measurement: writing over a database of more than 500 activities
    the way bw2io does fails, and leaves it empty. If this ever stops failing,
    bw2data fixed it; the delete-first path stays correct either way."""
    import bw2io
    from peewee import OperationalError

    _add_filler(600)
    imp = bw2io.SingleOutputEcospold2Importer(dirpath=str(release), db_name=DB,
                                              biosphere_database_name=BIO, use_mp=False)
    imp.apply_strategies()
    imp.match_database(BIO, fields=["name", "unit", "categories"])
    with pytest.raises(OperationalError, match="VACUUM"):
        imp.write_database()
    assert len(bw2data.Database(DB)) == 0


def _add_filler(n: int) -> None:
    """Make DB large enough (> 500) for bw2data's delete to VACUUM."""
    db = bw2data.Database(DB)
    data = db.load()
    for i in range(n):
        data[(DB, f"filler-{i}")] = {"name": f"filler {i}", "unit": "kilogram", "exchanges": []}
    db.write(data)


def test_replace_backs_up_deletes_then_imports_and_keeps_the_codes(imported, release, tmp_path):
    _add_filler(600)                                   # the overwrite path would wipe this one
    result, task = _import(release, replace_existing=True, backup_dir=str(tmp_path / "backups"))

    assert sorted(a["code"] for a in bw2data.Database(DB)) == imported      # filler gone, codes kept
    link = bom_api._archetypes[bw2data.projects.current]["arc-1"].bom[0].children[0].ecoinvent_activity
    assert bw2data.get_activity((link.database, link.code))["code"] == imported[0]   # the BOM link resolves
    assert result["exchanges_dropped"] == 0 and result["exchanges_linked"] == result["exchanges_stored"]

    backups = list((tmp_path / "backups").glob("brightway2-project-*-backup.*.tar.gz"))
    assert len(backups) == 1
    with tarfile.open(backups[0]) as tar:
        names = tar.getnames()
        member = next(m for m in tar.getmembers() if m.name.endswith(".project-name.json"))
        assert json.load(tar.extractfile(member)) == {"name": bw2data.projects.current}
    assert any(n.endswith("databases.db") for n in names)


def test_the_backup_restores_with_bw2io(imported, release, tmp_path):
    import bw2io

    path = database_admin.backup_project(tmp_path)
    restored = bw2io.restore_project_directory(str(path), project_name="pytest-restored-copy")
    original = bw2data.projects.current
    try:
        bw2data.projects.set_current(restored)
        assert sorted(a["code"] for a in bw2data.Database(DB)) == imported
    finally:
        bw2data.projects.set_current(original)


def test_a_failure_after_the_delete_is_said_plainly(imported, release, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(ei_api, "_read_and_write_local", boom)
    task = Task(task_id="t")
    with pytest.raises(RuntimeError) as exc:
        ei_api._import_local_worker(task, DB, str(release), replace_existing=True, backup_dir=str(tmp_path))
    msg = str(exc.value)
    assert f"'{DB}' was deleted" in msg and "disk full" in msg and "no longer has" in msg
    assert str(tmp_path) in msg and "restore_project_directory" in msg
    assert task.result["error"] == "import_failed_after_delete" and task.result["backup"].startswith(str(tmp_path))
    assert task.message == msg
    assert DB not in bw2data.databases


def test_a_failure_after_the_delete_without_a_backup_says_so(imported, release, monkeypatch):
    monkeypatch.setattr(ei_api, "_read_and_write_local", lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
    with pytest.raises(RuntimeError, match="No backup was made"):
        _import(release, replace_existing=True)


def test_a_bad_backup_folder_is_refused_before_anything_starts(imported, release, client, tmp_path):
    f = tmp_path / "a-file"
    f.write_text("x")
    r = client.post("/api/ecoinvent/import-local", json={
        "db_name": DB, "dirpath": str(release), "replace_existing": True, "backup_dir": str(f)})
    assert r.status_code == 400 and "is a file" in r.json()["detail"]


def test_both_routes_delete_through_the_one_safe_function():
    import inspect
    for fn in (ei_api._import_worker, ei_api._import_local_worker):
        src = inspect.getsource(fn)
        assert "_prepare_replace(" in src and "_delete_for_replace(" in src and "_failed_after_delete(" in src
    assert "database_admin.delete_database(" in inspect.getsource(ei_api._delete_for_replace)


# ── 2. the biosphere rule: code + categories ─────────────────────────────────


def test_a_renamed_flow_is_linked_by_uuid_and_reported(bw_project, release):
    old = _old_biosphere()
    old[(BIO, "f1-co2")] = {**old[(BIO, "f1-co2")], "name": "Carbon dioxide (3.9 name)"}
    old[(BIO, "f2-ch4")] = {**old[(BIO, "f2-ch4")], "name": "Methane-55", "unit": "kilo Becquerel"}
    bw2data.Database(BIO).write(old)
    before = _rows(BIO)

    result, task = _import(release)

    assert result["flows_renamed"] == 2
    by_code = {r["code"]: r for r in result["renamed_flows"]}
    assert by_code["f1-co2"]["name_in_project"] == "Carbon dioxide (3.9 name)"
    assert by_code["f1-co2"]["name_in_release"] == "Carbon dioxide, fossil"
    assert by_code["f2-ch4"]["unit_in_project"] == "kilo Becquerel" and by_code["f2-ch4"]["unit_in_release"] == "kilogram"
    assert "2 flows matched by UUID" in task.message
    after = _rows(BIO)
    for key, value in before.items():
        assert after[key] == value, f"{key} was modified (biosphere3 is insert only)"
    linked = {e.input["code"] for a in bw2data.Database(DB) for e in a.exchanges() if e["type"] == "biosphere"}
    assert {"f1-co2", "f2-ch4"} <= linked
    assert result["exchanges_dropped"] == 0


def test_a_categories_conflict_still_refuses_and_names_the_flow(bw_project, release):
    old = _old_biosphere()
    old[(BIO, "f2-ch4")] = {**old[(BIO, "f2-ch4")], "categories": ("soil",)}
    bw2data.Database(BIO).write(old)
    with pytest.raises(BiosphereConflict) as exc:
        _import(release)
    assert "Methane, fossil (f2-ch4)" in str(exc.value) and "['soil']" in str(exc.value)
    assert DB not in bw2data.databases


# ── 3. Delete database ───────────────────────────────────────────────────────


def test_references_name_archetypes_and_derived_databases(imported, client):
    project = bw2data.projects.current
    derived = f"{DB}_premise_x_2030"
    bw2data.Database(derived).write({(derived, "a"): {"name": "a", "unit": "kilogram", "exchanges": []}})
    plca_storage.register(project, {"name": derived, "base_db": DB})
    r = client.get(f"/api/databases/{DB}/references")
    assert r.status_code == 200
    d = r.json()
    assert d["archetypes"] == [{"id": "arc-1", "name": "Vehicle", "rows": 2}]
    assert d["derived"] == [derived] and d["deletable"] is True and d["authored"] is False


def test_delete_removes_the_base_database_and_unregisters_a_premise_one(imported, client):
    project = bw2data.projects.current
    derived = f"{DB}_premise_x_2030"
    bw2data.Database(derived).write({(derived, "a"): {"name": "a", "unit": "kilogram", "exchanges": []}})
    plca_storage.register(project, {"name": derived, "base_db": DB})

    assert client.delete(f"/api/databases/{DB}").json() == {"deleted": DB}
    from bw2data.backends.peewee import ActivityDataset
    assert DB not in bw2data.databases
    assert ActivityDataset.select().where(ActivityDataset.database == DB).count() == 0
    assert client.delete(f"/api/databases/{derived}").status_code == 200
    assert plca_storage.load_registry(project) == []


def test_biosphere3_is_refused_while_another_database_remains(imported, client):
    r = client.delete(f"/api/databases/{BIO}")
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["error"] == "database_delete_refused" and d["others"] == [DB] and DB in d["message"]
    assert BIO in bw2data.databases
    refs = client.get(f"/api/databases/{BIO}/references").json()
    assert refs["deletable"] is False and DB in refs["refusal"]

    assert client.delete(f"/api/databases/{DB}").status_code == 200
    assert client.delete(f"/api/databases/{BIO}").status_code == 200
    assert bw2data.databases == {} or BIO not in bw2data.databases


def test_an_authored_database_is_deleted_through_its_own_route(imported, client, monkeypatch):
    from mapper.api import databases as db_api
    monkeypatch.setattr(db_api, "_authored_names", lambda project: {DB})
    r = client.delete(f"/api/databases/{DB}")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "database_delete_refused"
    assert DB in bw2data.databases


def test_delete_refuses_inside_an_open_transaction(imported):
    from bw2data.backends.peewee import sqlite3_lci_db
    with sqlite3_lci_db.atomic():
        with pytest.raises(RuntimeError, match="transaction is open"):
            database_admin.delete_database(DB)
    assert sorted(a["code"] for a in bw2data.Database(DB)) == imported


def test_an_unknown_database_is_a_404(bw_project, client):
    assert client.delete("/api/databases/nope").status_code == 404
    assert client.get("/api/databases/nope/references").status_code == 404


# ── 4. uninstall by tag in a copied project ──────────────────────────────────


TAGGED = ("ReCiPe 2016 v1.03, midpoint (H) [ecoinvent 3.10 LCIA]", "climate change", "GWP100")
OTHER = ("ReCiPe 2016 v1.03, midpoint (H)", "climate change", "GWP100")


@pytest.fixture()
def copied_project_methods(old_project, tmp_path, monkeypatch):
    from mapper.core import lcia_method_engine as lme

    monkeypatch.setattr(lme, "CACHE_ROOT", tmp_path / "lcia_methods")
    for t in (TAGGED, OTHER):
        m = bw2data.Method(t)
        m.register(unit="kg")
        m.write([((BIO, "f1-co2"), 1.0)])
    # the manifest records the install for the ORIGINAL project only
    (tmp_path / "lcia_methods" / "ecoinvent_lcia_3_10").mkdir(parents=True)
    (tmp_path / "lcia_methods" / "ecoinvent_lcia_3_10" / "manifest.json").write_text(json.dumps({
        "method_id": "ecoinvent_lcia_3_10", "installer": "ecoinvent_lcia", "ecoinvent_version": "3.10",
        "projects": {"the original": {"method_tuples": [list(TAGGED)]}}}))
    return lme


def test_a_copied_project_lists_the_tagged_methods_for_removal(copied_project_methods):
    lme = copied_project_methods
    library = lme.list_library()
    entry = next(e for e in library if e["id"] == "ecoinvent_lcia_3_10")
    assert not any(e["source"] == "bundled" and e["name"] == TAGGED[0] for e in library), \
        "the tagged family must not also show as a bundled family without Uninstall"
    assert entry["found_by_tag"] is True and entry["removable"] is True
    assert entry["tagged_methods"] == [list(TAGGED)]


def test_uninstall_by_tag_removes_exactly_the_tagged_methods(copied_project_methods, client):
    lme = copied_project_methods
    assert lme.uninstall("ecoinvent_lcia_3_10") == 0           # the old behaviour: nothing found
    assert TAGGED in bw2data.methods
    r = client.delete("/api/impact/methods/ecoinvent_lcia_3_10?by_tag=true")
    assert r.status_code == 200 and r.json()["tuples_removed"] == 1
    assert TAGGED not in bw2data.methods and OTHER in bw2data.methods
    manifest = json.loads((lme.CACHE_ROOT / "ecoinvent_lcia_3_10" / "manifest.json").read_text())
    assert list(manifest["projects"]) == ["the original"]       # the original's record is kept


def test_by_tag_never_widens_a_recorded_install(copied_project_methods):
    lme = copied_project_methods
    extra = ("CML [ecoinvent 3.10 LCIA]", "x", "y")
    m = bw2data.Method(extra)
    m.register(unit="kg")
    m.write([((BIO, "f1-co2"), 1.0)])
    p = lme.CACHE_ROOT / "ecoinvent_lcia_3_10" / "manifest.json"
    mf = json.loads(p.read_text())
    mf["projects"][bw2data.projects.current] = {"method_tuples": [list(TAGGED)]}
    p.write_text(json.dumps(mf))
    assert lme.uninstall("ecoinvent_lcia_3_10", by_tag=True) == 1
    assert extra in bw2data.methods                              # not recorded: left alone
