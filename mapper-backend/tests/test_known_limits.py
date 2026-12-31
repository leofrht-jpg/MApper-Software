# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Notices about known limits of the bundled LCIA methods and ecoinvent 3.10.

Everything here is a synthetic project in a temporary folder: a biosphere with
made-up codes, small databases, and methods named like the bundled ones. The
decision must come from the data (factors, amounts, method metadata), so the
databases carry neutral names unless a test is about the name.
"""
from __future__ import annotations

import gc
import os
import shutil
import uuid
from contextlib import contextmanager

import bw2data
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from mapper.core import known_limits as kl
from mapper.core import method_provenance as mp
from tests import _foreground_world as W
from tests._foreground_world import BASE, archetype, material, pro

BIO = "biosphere3"
AIR = ("air", "non-urban air or from high stacks")
BUNDLED = {"filename": "LCIA_Implementation_3.9.xlsx"}

EF = "EF v3.1"
CARC = (EF, "human toxicity: carcinogenic", "comparative toxic unit for human (CTUh)")
NONCARC = (EF, "human toxicity: non-carcinogenic", "comparative toxic unit for human (CTUh)")
ECOTOX = (EF, "ecotoxicity: freshwater", "comparative toxic unit for ecosystems (CTUe)")
MARINE = (EF, "eutrophication: marine", "fraction of nutrients reaching marine end compartment (N)")
CLIMATE = (EF, "climate change", "global warming potential (GWP100)")
EN15804 = ("EF v3.1 EN15804", "climate change", "global warming potential (GWP100)")
RECIPE = "ReCiPe 2016 v1.03, midpoint (H)"
RE_GW = (RECIPE, "climate change", "global warming potential (GWP1000)")
RE_TETP = (RECIPE, "ecotoxicity: terrestrial", "terrestrial ecotoxicity potential (TETP)")
RE_ACID = (RECIPE, "acidification: terrestrial", "terrestrial acidification potential (TAP)")
TAG = "[ecoinvent 3.10 LCIA] EF v3.1"
OWN_CARC = (TAG, "human toxicity: carcinogenic", "comparative toxic unit for human (CTUh)")
OWN_CLIMATE = (TAG, "climate change", "global warming potential (GWP100)")

#: method -> (metadata, {flow code: factor})
METHODS = {
    CARC: (BUNDLED, {"cr3": 7.6e-5}),
    NONCARC: (BUNDLED, {"co2+": 1e-6}),
    ECOTOX: (BUNDLED, {"co2+": 2018.0, "iron": 158.0}),
    MARINE: (BUNDLED, {"n": 1.0}),
    CLIMATE: (BUNDLED, {"fossil": 1.0}),
    EN15804: (BUNDLED, {"fossil": 1.0, "bio": 1.0, "uptake": -1.0}),
    RE_GW: (BUNDLED, {"fossil": 1.0, "bio": 1.0}),
    RE_TETP: (BUNDLED, {"co2+": 59200.0}),
    RE_ACID: (BUNDLED, {"so2": 1.0}),
    OWN_CARC: ({}, {"anth": 7.8e-6}),
    OWN_CLIMATE: ({}, {"fossil": 1.0}),
}
FLOWS = {
    "fossil": ("Carbon dioxide, fossil", ("air",)), "bio": ("Carbon dioxide, non-fossil", ("air",)),
    "uptake": ("Carbon dioxide, in air", ("natural resource", "in air")),
    "co2+": ("Cobalt II", AIR), "anth": ("Anthracene", AIR), "cr3": ("Chromium III", AIR),
    "iron": ("Iron ion", ("water",)), "n": ("Nitrogen", ("water",)), "so2": ("Sulfur dioxide", ("air",)),
}
NEW = [f"new{i}" for i in range(12)]  # flows ecoinvent added after 3.9


def database(name, *, new=True, cobalt=7e-8, anthracene=None, coke="coke production"):
    """One coke dataset and one steel dataset that uses it."""
    def act(code, title, exchanges):
        return {"name": title, "unit": "kilogram", "location": "RoW", "type": "process",
                "reference product": title,
                "exchanges": [{"input": (name, code), "amount": 1.0, "type": "production"}, *exchanges]}

    def bio(code, amount):
        return {"input": (BIO, code), "amount": amount, "type": "biosphere"}

    return {
        (name, "coke"): act("coke", coke, [bio("co2+", cobalt), bio("so2", 0.1)]
                            + ([bio("anth", anthracene)] if anthracene is not None else [])),
        (name, "steel"): act("steel", "steel production", [
            {"input": (name, "coke"), "amount": 0.4, "type": "technosphere"},
            bio("fossil", 2.0), bio("bio", 0.3), bio("cr3", 1e-6), bio("co2+", 2e-6),
            *([bio(c, 1.0) for c in NEW] if new else [])]),
    }


@contextmanager
def project(databases: dict, monkeypatch, methods=None):
    projects = bw2data.projects
    original = projects.current
    temp_dir = projects._use_temp_directory()
    projects.db.change_path(os.path.join(temp_dir, "projects.db"))
    monkeypatch.setattr(kl, "flows_of_ecoinvent_39", lambda: frozenset(FLOWS))
    kl.clear_cache()
    try:
        projects.set_current(f"pytest-limits-{uuid.uuid4().hex[:8]}")
        bw2data.Database(BIO).write({
            (BIO, c): {"name": n, "categories": cat, "unit": "kilogram", "type": "emission"}
            for c, (n, cat) in {**FLOWS, **{c: (c, ("air",)) for c in NEW}}.items()})
        for name, data in databases.items():
            bw2data.Database(name).write(data)
        for m in methods or METHODS:
            meta, factors = METHODS[m]
            bw2data.Method(m).register(unit="x", **meta)
            bw2data.Method(m).write([((BIO, c), v) for c, v in factors.items()])
        yield
    finally:
        kl.clear_cache()
        projects._restore_orig_directory()
        projects.set_current(original, update=False)
        gc.collect()
        shutil.rmtree(temp_dir, ignore_errors=True)


def got(methods=METHODS, databases=None) -> dict[str, set]:
    return {n.code: {tuple(m) for m in n.methods} for n in kl.limits_for(methods, databases)}


OLDER, BIOGENIC, COKE, COKE_CARC = (
    "older_lcia_factors", "biogenic_co2_not_credited", "coke_error_ecoinvent_310",
    "coke_error_carcinogenic")


# ── Older factors ───────────────────────────────────────────────────────────

def test_older_factors_only_for_the_confirmed_indicators(monkeypatch):
    with project({"db": database("db")}, monkeypatch):
        assert got()[OLDER] == {CARC, ECOTOX, MARINE, RE_TETP}


def test_no_older_factors_notice_when_the_database_only_uses_39_flows(monkeypatch):
    with project({"db": database("db", new=False)}, monkeypatch):
        assert OLDER not in got()


def test_an_ecoinvent_method_never_gets_the_older_factors_notice(monkeypatch):
    with project({"db": database("db")}, monkeypatch):
        assert got([OWN_CARC, OWN_CLIMATE]) == {}


def test_a_method_that_is_not_from_the_bundled_file_gets_no_older_factors_notice(monkeypatch):
    """Same name, another source: the metadata decides, not the name."""
    monkeypatch.setitem(METHODS, CARC, ({"filename": "my_factors.xlsx"}, {"cr3": 1.0}))
    with project({"db": database("db")}, monkeypatch):
        assert CARC not in got()[OLDER]


@pytest.mark.parametrize("category, expected", [
    ("human toxicity: carcinogenic, inorganics", True),
    ("human toxicity: carcinogenic, organics", True),
    ("ecotoxicity: freshwater, organics", True),
    ("ecotoxicity: freshwater, inorganics", True),
    ("human toxicity: carcinogenic no LT", True),
    ("human toxicity: non-carcinogenic", False),
    ("human toxicity: non-carcinogenic, organics", False),
    ("ecotoxicity: freshwater, metals", False),
    ("eutrophication: freshwater", False),
    ("climate change", False),
])
def test_the_ef_rule_per_category(category, expected):
    assert kl.differs_from_ecoinvent_file((EF, category, "x")) is expected


@pytest.mark.parametrize("method, expected", [
    (("CML v4.8 2016", "human toxicity", "human toxicity (HTP inf)"), True),
    (("CML v4.8 2016", "acidification", "x"), False),
    (("ReCiPe 2016 v1.03, endpoint (H)", "ecosystem quality", "ecotoxicity: marine"), True),
    (("ReCiPe 2016 v1.03, endpoint (H)", "ecosystem quality", "climate change: x"), False),
    (("TRACI v2.1", "human toxicity: carcinogenic", "x"), False),
])
def test_recipe_and_cml_only_for_toxicity(method, expected):
    assert kl.differs_from_ecoinvent_file(method) is expected


def test_the_version_is_read_per_database(monkeypatch):
    """One project, one 3.9 and one newer database: the run on the 3.9 one gets nothing."""
    with project({"old": database("old", new=False), "new": database("new")}, monkeypatch):
        assert OLDER in got(databases=["new"])
        assert OLDER not in got(databases=["old"])


@pytest.mark.parametrize("name, expected", [
    ("ecoinvent-3.10-cutoff", True), ("ecoinvent-3.12-cutoff", True),
    ("ecoinvent-3.9.1-cutoff", False), ("my data", False)])
def test_the_name_only_decides_when_the_data_do_not(name, expected, monkeypatch):
    with project({name: database(name, new=False)}, monkeypatch):
        assert (OLDER in got()) is expected


# ── Biogenic CO2 ────────────────────────────────────────────────────────────

def test_biogenic_only_for_a_release_without_credited_uptake(monkeypatch):
    with project({"db": database("db", new=False)}, monkeypatch):
        assert got() == {BIOGENIC: {RE_GW}}


# ── Coke error ──────────────────────────────────────────────────────────────

def test_uncorrected_310_gets_the_coke_notice_for_the_affected_indicators(monkeypatch):
    with project({"db": database("db", cobalt=0.056, anthracene=0.53)}, monkeypatch):
        out = got()
        assert out[COKE] == {NONCARC, ECOTOX, RE_TETP}
        assert out[COKE_CARC] == {OWN_CARC}
        (n,) = [n for n in kl.limits_for([RE_TETP]) if n.code == COKE]
        assert n.databases == ["db"]


def test_a_corrected_310_gets_no_coke_notice(monkeypatch):
    with project({"db": database("db", cobalt=7.4e-8, anthracene=2.5e-6)}, monkeypatch):
        assert not {COKE, COKE_CARC} & set(got())


def test_a_premise_database_without_anthracene_gets_it(monkeypatch):
    with project({"db": database("db", cobalt=4.5e-4)}, monkeypatch):
        out = got()
        assert out[COKE] == {NONCARC, ECOTOX, RE_TETP}
        assert COKE_CARC not in out  # no wrong Anthracene to multiply


def test_a_large_cobalt_emission_outside_coke_production_is_not_the_error(monkeypatch):
    with project({"db": database("db", cobalt=0.05, coke="cobalt production")}, monkeypatch):
        assert COKE not in got()


def test_the_coke_error_shows_the_version_when_no_new_flow_does(monkeypatch):
    with project({"db": database("db", new=False, cobalt=0.056)}, monkeypatch):
        assert OLDER in got()


def test_a_run_on_another_database_gets_no_coke_notice(monkeypatch):
    with project({"bad": database("bad", cobalt=0.056), "good": database("good")}, monkeypatch):
        assert COKE in got(databases=["bad"])
        assert COKE not in got(databases=["good"])


def test_a_database_that_links_to_the_uncorrected_one_gets_it(monkeypatch):
    linked = {("mine", "x"): {"name": "x", "unit": "kilogram", "exchanges": [
        {"input": ("mine", "x"), "amount": 1.0, "type": "production"},
        {"input": ("bad", "steel"), "amount": 1.0, "type": "technosphere"}]}}
    with project({"bad": database("bad", cobalt=0.056), "mine": linked}, monkeypatch):
        assert COKE in got(databases=["mine"])


def test_a_climate_only_run_gets_no_toxicity_notice(monkeypatch):
    with project({"db": database("db", cobalt=0.056, anthracene=0.53)}, monkeypatch):
        assert got([CLIMATE, EN15804]) == {}


# ── Cache ───────────────────────────────────────────────────────────────────

def test_computed_once_and_again_when_methods_or_databases_change(monkeypatch):
    calls = []
    real = kl._compute
    monkeypatch.setattr(kl, "_compute", lambda *a: calls.append(1) or real(*a))
    with project({"db": database("db")}, monkeypatch, methods=[CLIMATE, RE_GW]):
        got(); got()
        assert len(calls) == 1
        bw2data.Method(RE_TETP).register(unit="x", **BUNDLED)
        bw2data.Method(RE_TETP).write([((BIO, "co2+"), 1.0)])
        assert got()[OLDER] == {RE_TETP}
        bw2data.Database("bad").write(database("bad", cobalt=0.056))
        assert COKE in got()
        assert len(calls) == 3


def test_a_corrected_database_loses_the_notice_after_the_rewrite(monkeypatch):
    with project({"db": database("db", cobalt=0.056)}, monkeypatch):
        assert COKE in got()
        bw2data.Database("db").write(database("db"))
        assert COKE not in got()


def test_methods_and_databases_that_are_not_processed_are_read_from_their_rows(monkeypatch):
    with project({"db": database("db", cobalt=0.056, anthracene=0.53)}, monkeypatch):
        expected = got()
        assert {COKE, COKE_CARC, BIOGENIC, OLDER} == set(expected)
        for m in METHODS:
            os.remove(bw2data.Method(m).filepath_processed())
        os.remove(bw2data.Database("db").filepath_processed())
        kl.clear_cache()
        assert got() == expected
        assert not os.path.exists(bw2data.Database("db").filepath_processed())  # read only


def test_a_failure_never_reaches_the_caller(monkeypatch):
    monkeypatch.setattr(kl, "_project_limits", lambda: 1 / 0)
    assert kl.limits_for([CARC]) == []


# ── Surfaces ────────────────────────────────────────────────────────────────

def test_the_route_lists_every_affected_method(monkeypatch):
    from mapper.main import app

    with project({"db": database("db")}, monkeypatch):
        body = TestClient(app).get("/api/methods/known-limits").json()
    assert {n["code"] for n in body} == {OLDER, BIOGENIC}
    assert list(RE_GW) in next(n for n in body if n["code"] == BIOGENIC)["methods"]


def test_the_texts_have_no_dashes_and_no_numbers_for_older_factors():
    for text in kl.MESSAGES.values():
        assert "—" not in text and "--" not in text
    assert "%" not in kl.MESSAGES[OLDER]


FIXED = [kl.KnownLimit(code=BIOGENIC, message="says so", methods=[list(W.GWP)], databases=[])]


def _run(monkeypatch, limits):
    """The same archetype and activity runs, with the notices on or off."""
    from mapper.main import app

    monkeypatch.setattr(kl, "limits_for", limits)
    c = TestClient(app)
    arc = c.post("/api/lca/calculate-archetype", json={
        "archetype_id": "A", "methods": W.METHODS, "scope": "all"})
    pros = c.post("/api/lca/calculate-archetype", json={
        "archetype_id": "A", "methods": W.METHODS, "scope": "all", "compute_database": pro(2040)})
    act = c.post("/api/lca/calculate-activities", json={
        "activities": [{"database": BASE, "code": "a1", "amount": 2.0}], "methods": W.METHODS})
    for r in (arc, pros, act):
        assert r.status_code == 200, r.text
    return [r.json() for r in (arc, pros, act)]


def test_runs_carry_the_notices_and_every_number_is_the_same(monkeypatch):
    asked = []

    def limits(methods, databases=None):
        asked.append((sorted(tuple(m) for m in methods), sorted(databases)))
        return FIXED

    with W.world([archetype("A", material())], co2={pro(2040): 0.25}):
        without = _run(monkeypatch, lambda *_a, **_k: [])
        with_notes = _run(monkeypatch, limits)
    for a, b in zip(without, with_notes):
        assert a["results"] == b["results"]
        assert a["known_limits"] == [] and b["known_limits"][0]["code"] == BIOGENIC
    every = sorted(tuple(m) for m in W.METHODS)
    assert asked == [(every, [BASE]), (every, [pro(2040)]), (every, [BASE])]


def test_the_databases_of_a_fleet_run():
    from types import SimpleNamespace as NS

    from mapper.api.impact import _databases_of_run as used

    keys = {("base", "a"), ("mine", "b")}
    anchors = [("base_2030", 2030), ("base_2040", 2040)]
    assert used(keys, [], None, []) == {"base", "mine"}
    assert used(keys, anchors, "base", [NS(fell_back=0)]) == {"mine", "base_2030", "base_2040"}
    assert used(keys, anchors, "base", [NS(fell_back=2)]) == {"base", "mine", "base_2030", "base_2040"}


def test_aesa_keeps_the_notices_of_the_mapped_methods_and_names_the_boundary():
    from mapper.core.aesa_engine import aesa_known_limits
    from mapper.models.aesa_schemas import MethodPBMapping

    mapping = [MethodPBMapping(pb_id="EF_climate", method_tuple=list(RE_GW))]
    both = [kl.KnownLimit(code=BIOGENIC, message="m", methods=[list(RE_GW), list(EN15804)]),
            kl.KnownLimit(code=COKE, message="m", methods=[list(RE_TETP)], databases=["db"])]
    (n,) = aesa_known_limits(both, mapping)
    assert n.code == BIOGENIC and n.methods == [list(RE_GW)] and n.pb_ids == ["EF_climate"]
    assert aesa_known_limits(None, mapping) is None


def test_exports_list_the_notices_under_the_methods(monkeypatch):
    monkeypatch.setattr(mp, "known_limits_for", lambda methods: FIXED)
    wb = Workbook()
    mp.add_method_sheet(wb, mp.describe_methods([W.GWP, W.ACID]))
    rows = [[c.value for c in r] for r in wb[mp.SHEET].iter_rows()]
    at = next(i for i, r in enumerate(rows) if r[0] == mp.LIMITS_LABEL)
    assert rows[at + 1][:3] == ["Notice", "Indicators", "Databases"]
    assert rows[at + 2][0] == "says so" and str(W.GWP) in rows[at + 2][1]


def test_an_export_prefers_the_notices_recorded_with_the_result(monkeypatch):
    monkeypatch.setattr(mp, "known_limits_for", lambda methods: pytest.fail("recorded: do not look up"))
    assert mp.describe_methods([W.GWP], limits=FIXED).limits == FIXED
    assert mp.describe_methods([W.ACID], limits=FIXED).limits == []  # not an exported method


def test_an_export_without_notices_has_no_extra_rows(monkeypatch):
    wb = Workbook()
    mp.add_method_sheet(wb, mp.describe_methods([W.GWP]))
    assert mp.LIMITS_LABEL not in [r[0].value for r in wb[mp.SHEET].iter_rows()]


def test_recorded_is_none_when_one_result_does_not_know():
    class R:
        def __init__(self, known_limits): self.known_limits = known_limits
    other = kl.KnownLimit(code=BIOGENIC, message="says so", methods=[list(W.ACID)], databases=["d"])
    assert kl.recorded([R(FIXED), R(None)]) is None
    (m,) = kl.recorded([R(FIXED), R([other]), R(FIXED)])
    assert m.methods == [list(W.GWP), list(W.ACID)] and m.databases == ["d"]
