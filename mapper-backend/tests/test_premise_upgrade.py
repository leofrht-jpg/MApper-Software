# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""premise 2.5.2: ecoinvent version handling, error reporting, the wurst guard.

0.5.1 sent every base database to premise as ecoinvent 3.10 (the request
default; the page never sent a version), and on Windows a failed wurst import
reached the user only as "'NoneType' object is not callable", with nothing in
mapper.log. These tests pin the three replacements: the version is detected
and checked before anything starts, a failure is logged with its traceback and
shown with its type, and a None extractor is reported as the ImportError
behind it.
"""
from __future__ import annotations

import logging
import logging.config
import sys
import time

import pytest
import yaml

from mapper.core import premise_engine as pe


# ── version detection ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, expected", [
    ("ecoinvent-3.10-cutoff", "3.10"),
    ("ecoinvent-3.11-cutoff", "3.11"),
    ("ecoinvent-3.12-cutoff", "3.12"),
    ("ecoinvent-3.12-consequential", "3.12"),
    ("ecoinvent_3_11_cutoff", "3.11"),
    ("ecoinvent 3.10.1 cutoff", "3.10.1"),
    ("ecoinvent-3.13-cutoff", "3.13"),
])
def test_the_version_is_read_from_the_name(name, expected):
    assert pe.detect_ecoinvent_version(name) == (expected, "name")


def test_stored_metadata_wins_over_the_name():
    # premise 2.4.9.2+ writes ecoinvent_version on the databases it exports.
    assert pe.detect_ecoinvent_version(
        "ecoinvent-3.10-cutoff", {"ecoinvent_version": "3.12"}
    ) == ("3.12", "metadata")


def test_a_name_without_a_version_is_undetected():
    assert pe.detect_ecoinvent_version("my-background", {"format": "x"}) == (None, None)


@pytest.mark.parametrize("version", ["3.10", "3.11", "3.12"])
def test_supported_versions_are_accepted(version):
    assert pe.check_ecoinvent_version(f"ecoinvent-{version}-cutoff", version) == version


@pytest.mark.parametrize("version", ["3.13", "3.4"])
def test_an_unsupported_version_is_refused_naming_premise_and_the_range(version):
    with pytest.raises(ValueError) as e:
        pe.check_ecoinvent_version(f"ecoinvent-{version}-cutoff", version)
    msg = str(e.value)
    assert f"premise {pe.premise_version()} does not support ecoinvent {version}" in msg
    assert f"ecoinvent {pe.supported_range_text()}" in msg


def test_an_undetected_version_is_refused_not_defaulted():
    with pytest.raises(ValueError, match="Cannot tell which ecoinvent version"):
        pe.check_ecoinvent_version("my-background", None)


def test_the_generator_refuses_before_anything_starts():
    with pytest.raises(ValueError, match="does not support ecoinvent 3.13"):
        pe.ProspectiveDBGenerator(
            base_db="ecoinvent-3.13-cutoff", iam="remind", ssp="SSP2-NPi", years=[2030],
        )
    with pytest.raises(ValueError, match="Cannot tell"):
        pe.ProspectiveDBGenerator(
            base_db="background", iam="remind", ssp="SSP2-NPi", years=[2030],
        )


def test_the_generator_takes_3_12_from_the_name():
    gen = pe.ProspectiveDBGenerator(
        base_db="ecoinvent-3.12-cutoff", iam="remind", ssp="SSP1-NPi", years=[2030],
    )
    assert gen.source_version == "3.12"


# ── the installed premise ────────────────────────────────────────────────────

def test_installed_premise_supports_3_10_to_3_12():
    versions = pe.supported_ecoinvent_versions()
    assert {"3.10", "3.11", "3.12"} <= set(versions), versions


def test_the_scenario_list_matches_the_installed_premise():
    """Every pathway offered is one premise accepts and can download.

    The list was measured against one Zenodo record. If premise moves to
    another record, the files may differ: check the record, then update
    SSPS_BY_IAM and IAM_SCENARIO_RECORD_ID together.
    """
    from premise import scenario_downloader

    assert scenario_downloader.ZENODO_IAM_SCENARIO_RECORD_ID == pe.IAM_SCENARIO_RECORD_ID
    constants = pe._premise_constants()
    supported = set(constants["SUPPORTED_PATHWAYS"])
    unavailable = set(constants.get("UNAVAILABLE_PATHWAYS") or [])
    models = set(constants["SUPPORTED_MODELS"])
    for iam, pathways in pe.SSPS_BY_IAM.items():
        assert iam in models, iam
        for pathway in pathways:
            assert pathway in supported, (iam, pathway)
            assert pathway not in unavailable, (iam, pathway)


def test_the_real_premise_loads_and_the_self_check_passes():
    """The import chain the frozen self-check runs, on this environment."""
    new_database = pe.load_premise()
    assert new_database.__name__ == "NewDatabase"
    ok, report = pe.premise_import_report()
    assert ok, report
    assert "ok   wurst.brightway.extract_database" in report


# ── the None guard ───────────────────────────────────────────────────────────

class _FailingFinder:
    """Makes one module's import raise the way a missing DLL does on Windows."""

    def __init__(self, name: str):
        self.name = name

    def find_spec(self, fullname, path=None, target=None):
        if fullname == self.name:
            raise ImportError(f"DLL load failed while importing {fullname}: synthetic")
        return None


def _break_import(monkeypatch, name: str) -> None:
    monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(sys, "meta_path", [_FailingFinder(name), *sys.meta_path])


def test_a_none_extractor_is_reported_as_the_import_error_behind_it(monkeypatch):
    """wurst sets extract_brightway2_databases = None when its Brightway module
    fails to import. The guard imports it again and reports that error."""
    import wurst

    pe.load_premise()  # premise itself imports fine here
    monkeypatch.setattr(wurst, "extract_brightway2_databases", None)
    _break_import(monkeypatch, "wurst.brightway.extract_database")

    with pytest.raises(pe.PremiseUnavailableError) as e:
        pe.load_premise()
    msg = str(e.value)
    assert "wurst's Brightway extractor failed to import" in msg
    assert "(ImportError: DLL load failed while importing wurst.brightway.extract_database" in msg


def test_a_premise_import_failure_names_its_cause(monkeypatch):
    monkeypatch.setitem(sys.modules, "premise.new_database", None)
    with pytest.raises(pe.PremiseUnavailableError, match="could not be loaded: .*Error"):
        pe.load_premise()


def test_the_self_check_fails_on_the_first_broken_module(monkeypatch):
    _break_import(monkeypatch, "wurst.brightway.extract_database")
    ok, report = pe.premise_import_report()
    assert not ok
    assert "FAIL wurst.brightway.extract_database" in report
    assert "ImportError: DLL load failed" in report
    assert "premise.new_database" not in report  # stops at the first failure


def test_a_broken_premise_does_not_stop_the_backend_starting(monkeypatch):
    """The early import (kept for logging order) swallows a failure; the run
    that needs premise then reports it with its cause."""
    _break_import(monkeypatch, "premise.new_database")
    pe._import_premise_early()  # must not raise
    with pytest.raises(pe.PremiseUnavailableError, match="DLL load failed"):
        pe.load_premise()


def test_a_run_leaves_mappers_loggers_enabled(monkeypatch, tmp_path):
    """premise reconfigures logging during a run with disable_existing_loggers;
    the failure that follows must still reach mapper.log."""
    from unittest.mock import MagicMock

    victim = logging.getLogger("mapper.api.plca")
    ndb = MagicMock()

    def update():
        logging.config.dictConfig({"version": 1, "disable_existing_loggers": True})
        raise RuntimeError("transformation failed")

    ndb.update.side_effect = update
    monkeypatch.setattr(pe, "NewDatabase", MagicMock(return_value=ndb))
    monkeypatch.setattr(pe, "load_premise_key", lambda: b"k")
    gen = pe.ProspectiveDBGenerator(
        base_db="ecoinvent-3.12-cutoff", iam="remind", ssp="SSP1-NPi", years=[2030],
        iam_dir=tmp_path,
    )
    with pytest.raises(RuntimeError, match="transformation failed"):
        gen.generate()
    assert not victim.disabled


# ── the route: refusal up front, errors with type and traceback ──────────────

@pytest.fixture
def plca_client(monkeypatch):
    import bw2data
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from mapper.api import plca

    monkeypatch.setattr(bw2data, "databases", {
        "ecoinvent-3.12-cutoff": {},
        "ecoinvent-3.13-cutoff": {},
        "background": {},
    })
    monkeypatch.setattr(plca, "premise_key_available", lambda: True)
    monkeypatch.setattr(plca, "get_current_project", lambda: "synthetic")
    app = FastAPI()
    app.include_router(plca.router, prefix="/api")
    with TestClient(app) as client:
        yield client, plca


def _body(base_db: str) -> dict:
    return {"base_db": base_db, "iam": "remind", "ssp": "SSP1-NPi",
            "years": [2025, 2030], "mode": "superstructure"}


def test_generate_refuses_an_unsupported_version_with_400(plca_client):
    client, _ = plca_client
    r = client.post("/api/plca/generate", json=_body("ecoinvent-3.13-cutoff"))
    assert r.status_code == 400
    assert "does not support ecoinvent 3.13" in r.json()["detail"]
    r = client.post("/api/plca/generate", json=_body("background"))
    assert r.status_code == 400
    assert "Cannot tell which ecoinvent version" in r.json()["detail"]


def test_a_request_version_that_contradicts_the_database_is_refused(plca_client):
    client, _ = plca_client
    r = client.post("/api/plca/generate",
                    json={**_body("ecoinvent-3.12-cutoff"), "source_version": "3.10"})
    assert r.status_code == 400
    assert "is ecoinvent 3.12" in r.json()["detail"]


def test_base_version_reports_before_starting(plca_client):
    client, _ = plca_client
    ok = client.get("/api/plca/base-version", params={"name": "ecoinvent-3.12-cutoff"}).json()
    assert ok["version"] == "3.12" and ok["source"] == "name" and ok["supported"] is True
    assert ok["message"] is None
    bad = client.get("/api/plca/base-version", params={"name": "ecoinvent-3.13-cutoff"}).json()
    assert bad["supported"] is False and "3.13" in bad["message"]
    assert client.get("/api/plca/base-version", params={"name": "nope"}).status_code == 404


def test_base_candidates_give_the_base_version_verdict_for_every_database(plca_client, monkeypatch):
    """The dropdown's list: every non-prospective database, with the same
    verdict /base-version gives, supported ones first. biosphere3 and a
    database with no version in its name are listed as unsupported."""
    import bw2data

    from mapper.core import plca_storage

    client, plca = plca_client
    prospective = "ecoinvent-3.12-cutoff_premise_remind_ssp1-npi_2030"
    monkeypatch.setattr(bw2data, "databases", {
        "biosphere3": {},
        "ecoinvent-3.13-cutoff": {},
        "background": {},
        "ecoinvent-3.12-cutoff": {},
        "ecoinvent-3.10-cutoff": {},
        prospective: {},
    })
    monkeypatch.setattr(plca_storage, "load_registry",
                        lambda project: [{"name": prospective}] if project == "synthetic" else [])

    listed = client.get("/api/plca/base-candidates").json()
    names = [e["base_db"] for e in listed]
    assert names == [
        "ecoinvent-3.10-cutoff", "ecoinvent-3.12-cutoff",
        "background", "biosphere3", "ecoinvent-3.13-cutoff",
    ]
    assert prospective not in names
    assert [e["supported"] for e in listed] == [True, True, False, False, False]
    for entry in listed:
        single = client.get("/api/plca/base-version", params={"name": entry["base_db"]}).json()
        assert entry == single
    by_name = {e["base_db"]: e for e in listed}
    assert "Cannot tell which ecoinvent version 'biosphere3' is" in by_name["biosphere3"]["message"]
    assert by_name["background"]["version"] is None


def test_base_candidates_are_all_unsupported_without_premise(plca_client, monkeypatch):
    client, plca = plca_client

    def _missing(*_a, **_k):
        raise pe.PremiseUnavailableError("premise is not installed")

    monkeypatch.setattr(plca, "check_ecoinvent_version", _missing)
    listed = client.get("/api/plca/base-candidates").json()
    assert listed and all(e["supported"] is False for e in listed)
    assert {e["message"] for e in listed} == {"premise is not installed"}
    single = client.get("/api/plca/base-version", params={"name": "ecoinvent-3.12-cutoff"}).json()
    assert single["message"] == "premise is not installed"


def test_scenarios_report_premise_and_the_supported_range(plca_client):
    client, _ = plca_client
    body = client.get("/api/plca/scenarios").json()
    assert body["premise_version"] == pe.premise_version()
    assert "3.12" in body["ecoinvent_versions"]
    assert "SSP1-NPi" in body["ssps_by_iam"]["remind"]
    assert "SSP1-Base" not in body["ssps_by_iam"]["remind"]


def test_a_failure_is_logged_with_traceback_and_shown_with_its_type(plca_client, monkeypatch, caplog):
    """The 0.5.1 symptom, reproduced: the worker raises TypeError deep inside.
    The UI must get the type with the message; mapper.log the full traceback."""
    client, plca = plca_client
    seen = {}

    class ExplodingGenerator:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self._cb = None

        def generate(self):
            extractor = None
            return extractor("ecoinvent-3.12-cutoff")  # 'NoneType' object is not callable

    monkeypatch.setattr(plca, "ProspectiveDBGenerator", ExplodingGenerator)
    caplog.set_level(logging.ERROR, logger="mapper.api.plca")

    r = client.post("/api/plca/generate", json=_body("ecoinvent-3.12-cutoff"))
    assert r.status_code == 200, r.text
    assert seen["source_version"] == "3.12"
    task = plca._TASKS[r.json()["task_id"]]
    deadline = time.monotonic() + 5
    while not task.done and time.monotonic() < deadline:
        time.sleep(0.02)

    assert task.done
    assert task.error == "TypeError: 'NoneType' object is not callable"
    records = [rec for rec in caplog.records if "pLCA generation failed" in rec.getMessage()]
    assert records, "the failure was not logged"
    assert records[0].exc_info is not None, "the traceback was not logged"
    assert "ecoinvent-3.12-cutoff" in records[0].getMessage()


def test_premise_constants_are_read_without_importing_premise():
    """The version check must work when premise's import is what is broken."""
    import inspect

    src = inspect.getsource(pe._premise_constants)
    assert "find_spec" in src and "import_module" not in src
    data = pe._premise_constants()
    assert isinstance(data, dict) and "SUPPORTED_EI_VERSIONS" in data
    assert yaml  # constants.yaml is parsed with PyYAML, which the spec bundles


# ── databases generated with retired scenarios keep working ──────────────────

_OLD = [
    {"name": "ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150_2030",
     "base_db": "ecoinvent-3.10-cutoff", "iam": "remind", "ssp": "SSP2-PkBudg1150",
     "mode": "separate", "year": 2030, "years": [2030], "created_at": "2026-04-24T09:40:07Z"},
    {"name": "ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150_2040",
     "base_db": "ecoinvent-3.10-cutoff", "iam": "remind", "ssp": "SSP2-PkBudg1150",
     "year": 2040, "created_at": "2026-04-24T09:40:07Z"},  # pre-superstructure entry
    {"name": "ecoinvent-3.10-cutoff_premise_remind_ssp1-base_2030",
     "base_db": "ecoinvent-3.10-cutoff", "iam": "remind", "ssp": "SSP1-Base",
     "mode": "separate", "year": 2030, "years": [2030], "created_at": "t"},
]


def test_retired_scenarios_are_not_offered_for_generation():
    offered = {(iam, s) for iam, ss in pe.SSPS_BY_IAM.items() for s in ss}
    for retired in ("SSP1-Base", "SSP2-Base", "SSP5-Base", "SSP2-PkBudg1150", "SSP1-PkBudg500"):
        assert ("remind", retired) not in offered


def test_databases_from_retired_scenarios_still_list_and_resolve(monkeypatch, plca_client):
    """The catalogue only feeds the generation dropdown: the registry, the
    Prospective databases list and prospective calculations never check it."""
    import bw2data

    from mapper.core import plca_storage

    client, _ = plca_client
    monkeypatch.setattr(plca_storage, "load_registry", lambda project: [dict(e) for e in _OLD])
    monkeypatch.setattr(bw2data, "databases", {e["name"]: {} for e in _OLD})

    listed = client.get("/api/plca/databases").json()
    assert [d["name"] for d in listed] == [
        "ecoinvent-3.10-cutoff_premise_remind_ssp1-base_2030",
        "ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150_2030",
        "ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150_2040",
    ]
    assert {d["ssp"] for d in listed} == {"SSP1-Base", "SSP2-PkBudg1150"}

    resolved = plca_storage.resolve_prospective_dbs(
        "synthetic", "ecoinvent-3.10-cutoff", "remind", "SSP2-PkBudg1150")
    assert resolved == [
        ("ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150_2030", 2030),
        ("ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150_2040", 2040),
    ]


def test_every_offered_year_is_inside_every_scenario_file():
    """Measured 2026-12-16 by decrypting all 32 files of record 22227290: REMIND,
    REMIND-EU, IMAGE and TIAM-UCL cover 2005 to 2100, MESSAGE 2020 to 2100. The
    page offers 2025 to 2100, inside every one of them."""
    assert min(pe.AVAILABLE_YEARS) >= 2020 and max(pe.AVAILABLE_YEARS) <= 2100
