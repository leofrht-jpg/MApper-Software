# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati


"""The LCA Calculator's score is the contribution tree's total.

The page sent no database for the score while the tree got the selected one, so
a run labelled prospective showed the static score. Score and tree are driven
through their real routes on the same tiny Brightway world, in which every
database has its own CO2 per kg: 1.0 in the base, 0.875 / 0.75 /
0.625 in 2030 / 2040 / 2050 (exact in the float32 Brightway stores). A score from the wrong database cannot pass.
"""
from __future__ import annotations

import pytest

pytest.importorskip("bw2data")
pytest.importorskip("bw2calc")

import bw2data  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tests import _foreground_world as W  # noqa: E402
from tests._foreground_world import (  # noqa: E402
    ACID, BASE, GWP, METHODS, Q0, archetype, at, learning, material, pro,
)

CO2 = {pro(2030): 0.875, pro(2040): 0.75, pro(2050): 0.625}
BIG = "fy-big"  # a second, larger static database: the same activities, its own codes and impacts
OTHER = "fy-other"  # a static database that holds none of the linked activities


@pytest.fixture()
def client():
    from mapper.main import app

    with W.world([
        archetype("rate", material(evolution=learning())),
        archetype("flat", material()),
    ], co2=CO2):
        rows = {(OTHER, "zz"): {
            "name": "something else", "unit": "kilogram", "location": "DK", "type": "process",
            "reference product": "something else",
            "exchanges": [{"input": (OTHER, "zz"), "amount": 1.0, "type": "production"}]}}
        bw2data.Database(OTHER).write(rows)
        big = {(BIG, f"big-{c}"): {**ds, "exchanges": [
            {**e, "input": (BIG, f"big-{c}")} if e["type"] == "production" else e for e in ds["exchanges"]]}
            for (_, c), ds in W._db(BIG, 2.0).items()}
        big |= {(BIG, f"f{i}"): {
            "name": f"filler {i}", "unit": "kilogram", "location": "GLO", "type": "process",
            "reference product": f"filler {i}",
            "exchanges": [{"input": (BIG, f"f{i}"), "amount": 1.0, "type": "production"}]} for i in range(5)}
        bw2data.Database(BIG).write(big)
        yield TestClient(app)


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _tree(c, method, **kw):
    return c.post("/api/lca/contribution-analysis", json={"method": list(method), **kw})


def _archetype(c, aid, db, **kw):
    return c.post("/api/lca/calculate-archetype", json={
        "archetype_id": aid, "methods": METHODS, "compute_database": db, **kw})


def _activities(c, items, db=None):
    body = {"activities": items, "methods": METHODS}
    if db is not None:
        body["compute_database"] = db
    return c.post("/api/lca/calculate-activities", json=body)


def _item(code="a1", amount=3.0, database=BASE):
    return {"database": database, "code": code, "amount": amount}


DATABASES = [BASE, pro(2030), pro(2040), pro(2050)]


@pytest.mark.parametrize("db", DATABASES)
@pytest.mark.parametrize("aid", ["rate", "flat"])
def test_the_archetype_score_is_the_tree_total(client, aid, db):
    """database x learning rate x indicator x amounts."""
    amounts = {"Manufacturing": 2.0}
    score = _ok(_archetype(client, aid, db, stage_amounts=amounts))
    year = None if db == BASE else int(db[-4:])
    kg = 2.0 * (at(year) if aid == "rate" and year else Q0)
    want = {GWP: kg * CO2.get(db, 1.0), ACID: kg * 0.5}
    for m, r in zip((GWP, ACID), score["results"]):
        tree = _ok(_tree(client, m, target_type="archetype", archetype_id=aid,
                         stage_amounts=amounts, compute_database=db, year=year))
        assert r["score"] == pytest.approx(want[m], rel=1e-9), m
        assert r["score"] == pytest.approx(tree["score"], rel=1e-9), m
    assert score["compute_database"] == db


@pytest.mark.parametrize("db", DATABASES)
def test_the_activity_score_is_the_tree_total(client, db):
    """database x indicator."""
    score = _ok(_activities(client, [_item()], db))
    want = {GWP: 3.0 * CO2.get(db, 1.0), ACID: 1.5}
    for m, r in zip((GWP, ACID), score["results"]):
        tree = _ok(_tree(client, m, target_type="activity", **_item(), compute_database=db))
        assert r["score"] == pytest.approx(want[m], rel=1e-9), m
        assert r["score"] == pytest.approx(tree["score"], rel=1e-9), m
    assert score["compute_database"] == db


def test_several_activities_each_follow_the_database(client):
    """activities x indicators: every share moves, and they still add up."""
    out = _ok(_activities(client, [_item("a1", 3.0), _item("a2", 5.0)], pro(2040)))
    for r, per_kg in zip(out["results"], (0.75, 0.5)):
        assert {c["code"]: c["impact"] for c in r["contributions"]} == pytest.approx(
            {"a1": 3.0 * per_kg, "a2": 5.0 * per_kg})
        assert r["score"] == pytest.approx(8.0 * per_kg)
        # The row still names the activity the user picked.
        assert {c["database"] for c in r["contributions"]} == {BASE}


def test_the_activity_result_says_how_its_links_were_found(client):
    out = _ok(_activities(client, [_item("a1"), _item("a2")], pro(2040)))
    (s,) = out["link_translation"]
    assert (s["database"], s["linked"], s["by_code"], s["fell_back"]) == (pro(2040), 2, 2, 0)


def test_no_database_leaves_the_activity_scores_as_they_were(client):
    out = _ok(_activities(client, [_item("a1", 3.0), _item("a2", 5.0)]))
    assert [r["score"] for r in out["results"]] == [8.0, 4.0]
    assert out["compute_database"] is None
    assert out["link_translation"] == [] and out["warnings"] == []


@pytest.mark.parametrize("kind", ["archetype", "activity"])
def test_a_static_database_without_the_links_is_refused_like_the_tree(client, kind):
    """Static database, not the linked one: score and tree give one answer."""
    if kind == "archetype":
        score = _archetype(client, "rate", OTHER)
        tree = _tree(client, GWP, target_type="archetype", archetype_id="rate", compute_database=OTHER)
    else:
        score = _activities(client, [_item()], OTHER)
        tree = _tree(client, GWP, target_type="activity", **_item(), compute_database=OTHER)
    assert score.status_code == tree.status_code == 422
    assert score.json()["detail"] == tree.json()["detail"]
    detail = score.json()["detail"]
    assert detail["error"] == "prospective_db_mismatch"
    # It is not a prospective database, and there is nothing to regenerate.
    assert "prospective" not in detail["message"].lower()
    assert OTHER in detail["message"]


def test_an_activity_of_another_database_moves_to_the_selected_one(client):
    """A 2030 activity with the static base selected is scored in the base,
    exactly as its tree is."""
    item = _item(database=pro(2030))
    score = _ok(_activities(client, [item], BASE))
    tree = _ok(_tree(client, GWP, target_type="activity", **item, compute_database=BASE))
    assert score["results"][0]["score"] == pytest.approx(3.0) == pytest.approx(tree["score"])


def test_a_superstructure_database_is_refused_for_activities(client):
    from mapper.core import plca_storage

    name = "fy-super"
    plca_storage.register(bw2data.projects.current, {
        "name": name, "base_db": BASE, "iam": "remind", "ssp": "SSP2-NPi", "mode": "superstructure"})
    score = _activities(client, [_item()], name)
    arc = _archetype(client, "flat", name)
    assert score.status_code == arc.status_code >= 400
    assert score.json()["detail"] == arc.json()["detail"]


def test_a_database_with_no_registry_year_is_refused_by_both(client):
    """The tree could otherwise use the page's year and the score none."""
    from mapper.core import plca_storage

    db = pro(2040)
    plca_storage.register(bw2data.projects.current, {
        "name": db, "base_db": BASE, "iam": "remind", "ssp": "SSP2-NPi", "year": None, "mode": "separate"})
    score = _archetype(client, "rate", db)
    tree = _tree(client, GWP, target_type="archetype", archetype_id="rate", compute_database=db, year=2040)
    assert score.status_code == tree.status_code == 400
    assert score.json()["detail"] == tree.json()["detail"]


@pytest.mark.parametrize("db,shown,year", [
    (pro(2040), pro(2040), "at 2040"), (None, f"as linked ({BASE})", "as entered"),
    (BIG, f"{BIG} (1 linked activity taken from it instead of {BASE})", "as entered")])
def test_the_export_names_the_database(client, db, shown, year):
    from mapper.api.lca import _build_lca_export_workbook
    from mapper.models.schemas import ArchetypeLCACalculateResult

    out = _ok(_archetype(client, "flat", db))
    wb = _build_lca_export_workbook([ArchetypeLCACalculateResult(**out)])
    rows = {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}
    assert rows["Background database"] == shown
    assert rows["Foreground quantities"] == year


# ── "As linked", the default: each activity in its own database ──────────────


@pytest.mark.parametrize("kind", ["archetype", "activity"])
def test_as_linked_equals_the_linked_database_and_the_tree(client, kind):
    """Two static databases hold the same activities with different impacts. The
    larger one must not take over: as linked == linked database == tree."""
    target = (dict(target_type="archetype", archetype_id="flat") if kind == "archetype"
              else dict(target_type="activity", **_item(amount=100.0)))

    def score(db):
        out = _ok(_archetype(client, "flat", db) if kind == "archetype"
                  else _activities(client, [_item(amount=100.0)], db))
        tree = _ok(_tree(client, GWP, **target, compute_database=db))
        assert out["results"][0]["score"] == pytest.approx(tree["score"], rel=1e-9), db
        return out

    default, linked, big = score(None), score(BASE), score(BIG)
    assert default["results"][0]["score"] == linked["results"][0]["score"] == 100.0
    assert big["results"][0]["score"] == 200.0  # the two databases do differ
    assert default["compute_database"] is None and default["databases_used"] == [BASE]


def test_as_linked_scores_a_2030_activity_in_2030(client):
    item = _item(database=pro(2030))
    score = _ok(_activities(client, [item]))
    tree = _ok(_tree(client, GWP, target_type="activity", **item, compute_database=None))
    assert score["results"][0]["score"] == pytest.approx(3.0 * 0.875) == pytest.approx(tree["score"])
    assert score["databases_used"] == [pro(2030)]


def test_as_linked_names_every_database_used(client):
    out = _ok(_activities(client, [_item(), _item(database=pro(2040))]))
    assert out["databases_used"] == [BASE, pro(2040)]


@pytest.mark.parametrize("db,moved", [(BASE, {}), (BIG, {BASE: 2}), (pro(2040), {BASE: 2})])
def test_the_result_counts_the_activities_taken_from_another_database(client, db, moved):
    out = _ok(_activities(client, [_item("a1"), _item("a2")], db))
    got = {}
    for s in out["link_translation"]:
        got |= s["moved_from"]
    assert got == moved
    assert out["databases_used"] == [db]


def test_an_activity_that_stays_behind_is_not_counted_as_moved(client):
    """3 activities, 1 not in the selected database: 2 moved, 1 stays (below the 50% refusal)."""
    out = _ok(_activities(client, [_item("a1"), _item("a2"), _item("zz", database=OTHER)], BIG))
    (s,) = out["link_translation"]
    assert s["moved_from"] == {BASE: 2} and s["fell_back"] == 1
    assert out["databases_used"] == [BIG, OTHER]


def test_a_2030_activity_with_2040_selected_says_where_it_was_scored(client):
    """2040 was not generated from 2030, so the activity keeps its own database."""
    out = _ok(_activities(client, [_item(database=pro(2030))], pro(2040)))
    assert out["results"][0]["score"] == pytest.approx(3.0 * 0.875)
    assert out["databases_used"] == [pro(2030)]
