# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Translating base links into a prospective database whose codes changed.

premise 2.5.2 gives every dataset a new code, and a code-only lookup made every
"prospective" result the static one. Links are now matched by code, then by the
base activity's name, reference product and location with the unit checked;
the rest fall back with a reason, are summarised on the result, and a run
where more than half fall back is refused.

Real Brightway solves on synthetic databases in a throwaway directory.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException

from mapper.core import plca_storage
from mapper.core import prospective_links as pl
from mapper.models.bom_schemas import Archetype, ArchetypeInclude, BOMNode, EcoinventLink

BIO = "bio-test"
BASE = "eco-base"
PROS = "eco-base_premise_remind_ssp2-npi_2030"
METHOD = ("test", "gwp")

#: code -> (name, product, location, unit, kg CO2 per unit in base)
ACTS = {
    "a1": ("steel production", "steel", "GLO", "kilogram", 2.0),
    "a2": ("market for electricity", "electricity", "DE", "kilowatt hour", 0.5),
    "a3": ("cement production", "cement", "CH", "kilogram", 0.8),
    "a4": ("glass production", "glass", "RER", "kilogram", 1.0),
    "a5": ("copper production", "copper", "GLO", "kilogram", 3.0),
    "a6": ("aluminium production", "aluminium", "GLO", "kilogram", 8.0),
}


@pytest.fixture
def project():
    from bw2data import projects

    original = projects.current
    temp_dir = projects._use_temp_directory()
    # A file registry: the routes run on worker threads (see test_brightway_status).
    projects.db.change_path(os.path.join(temp_dir, "projects.db"))
    try:
        projects.set_current(f"pytest-translate-{uuid.uuid4().hex[:8]}")
        _write_base()
        yield projects
    finally:
        projects._restore_orig_directory()
        projects.set_current(original, update=False)


def _act(db, code, name, product, location, unit, co2):
    return {
        "name": name, "reference product": product, "location": location, "unit": unit, "type": "process",
        "exchanges": [
            {"input": (db, code), "amount": 1.0, "type": "production"},
            {"input": (BIO, "co2"), "amount": co2, "type": "biosphere"},
        ],
    }


def _write_base():
    import bw2data

    bw2data.Database(BIO).write({(BIO, "co2"): {"name": "Carbon dioxide", "unit": "kilogram",
                                                "type": "emission", "categories": ("air",)}})
    bw2data.Database(BASE).write({(BASE, c): _act(BASE, c, *a) for c, a in ACTS.items()})
    m = bw2data.Method(METHOD)
    m.register(unit="kg CO2-eq")
    m.write([((BIO, "co2"), 1.0)])


def _write_prospective(*, new_codes=True, drop=(), duplicate=(), unit=None):
    """A premise-like copy: halved CO2, optionally new codes (premise 2.5.2),
    a dataset removed, one duplicated, one with another unit."""
    import bw2data

    data = {}
    for c, (name, product, location, u, co2) in ACTS.items():
        if c in drop:
            continue
        code = uuid.uuid4().hex if new_codes else c
        data[(PROS, code)] = _act(PROS, code, name, product, location, (unit or {}).get(c, u), co2 / 2)
        if c in duplicate:
            dup = uuid.uuid4().hex
            data[(PROS, dup)] = _act(PROS, dup, name, product, location, u, co2 / 2)
    bw2data.Database(PROS).write(data)
    plca_storage.register(bw2data.projects.current, {
        "name": PROS, "base_db": BASE, "iam": "remind", "ssp": "SSP2-NPi",
        "mode": "separate", "year": 2030, "years": [2030],
    })


def _mat(code, qty, scope_unit=None):
    name, product, location, unit, _ = ACTS[code]
    return BOMNode(id=f"n-{code}", name=name, node_type="material", quantity=qty, unit=scope_unit or unit,
                   ecoinvent_activity=EcoinventLink(database=BASE, code=code, name=name, location=location,
                                                    unit=unit, reference_product=product))


def _archetype(codes, qty=1.0, includes=(), arc_id="arc"):
    return Archetype(id=arc_id, name=arc_id, bom=[
        BOMNode(id=f"s-{arc_id}", name="Manufacturing", node_type="component", scope="inflows",
                children=[_mat(c, qty) for c in codes])], includes=list(includes))


def _run(monkeypatch, arc, compute_database, others=()):
    from mapper.api import bom as bom_mod
    from mapper.api import lca as lca_mod
    from mapper.models.schemas import ArchetypeLCACalculateRequest

    registry = {a.id: a for a in (arc, *others)}
    monkeypatch.setattr(bom_mod, "_get_archetype", lambda i: registry[i])
    monkeypatch.setattr(bom_mod, "_proj_archetypes", lambda: registry)
    return asyncio.run(lca_mod.calculate_archetype_lca(ArchetypeLCACalculateRequest(
        archetype_id=arc.id, methods=[list(METHOD)], scope="all", compute_database=compute_database)))


def _score(res) -> float:
    return res.results[0].score


# ── translation ───────────────────────────────────────────────────────────────

def test_every_code_new_translates_by_attributes_and_the_result_is_prospective(project, monkeypatch):
    _write_prospective(new_codes=True)
    arc = _archetype(["a1", "a2"], qty=2.0)
    static = _run(monkeypatch, arc, None)
    prospective = _run(monkeypatch, arc, PROS)
    assert _score(static) == pytest.approx(2 * 2.0 + 2 * 0.5)
    assert _score(prospective) == pytest.approx((2 * 2.0 + 2 * 0.5) / 2)
    (s,) = prospective.link_translation
    assert (s.database, s.base_database, s.linked, s.by_code, s.by_attributes, s.fell_back) == (
        PROS, BASE, 2, 0, 2, 0)
    assert prospective.warnings == []
    assert static.link_translation == []


def test_unchanged_codes_translate_by_code(project, monkeypatch):
    _write_prospective(new_codes=False)
    res = _run(monkeypatch, _archetype(["a1", "a2"]), PROS)
    (s,) = res.link_translation
    assert (s.by_code, s.by_attributes, s.fell_back) == (2, 0, 0)
    assert _score(res) == pytest.approx((2.0 + 0.5) / 2)


def test_each_fallback_reason_is_named_and_summarised(project, monkeypatch):
    # 3 of 6 fall back: at the threshold, so the run goes ahead.
    _write_prospective(new_codes=True, drop=("a3",), duplicate=("a4",), unit={"a2": "megajoule"})
    res = _run(monkeypatch, _archetype(list(ACTS)), PROS)
    (s,) = res.link_translation
    assert (s.linked, s.by_attributes, s.fell_back) == (6, 3, 3)
    reasons = {(f.name, f.location): f.reason for f in s.fallbacks}
    assert reasons == {
        ("cement production", "CH"): "missing",
        ("glass production", "RER"): "ambiguous",
        ("market for electricity", "DE"): "unit_mismatch",
    }
    # The fallbacks compute on the base, the rest on the prospective database.
    expected = 2.0 / 2 + 0.5 + 0.8 + 1.0 + 3.0 / 2 + 8.0 / 2
    assert _score(res) == pytest.approx(expected)


def test_included_rows_are_translated_too(project, monkeypatch):
    _write_prospective(new_codes=True)
    child = _archetype(["a2"], arc_id="child")
    parent = _archetype(["a1"], arc_id="parent", includes=[ArchetypeInclude(archetype_id="child", quantity=1.0)])
    res = _run(monkeypatch, parent, PROS, others=(child,))
    (s,) = res.link_translation
    assert (s.linked, s.by_attributes, s.fell_back) == (2, 2, 0)
    assert _score(res) == pytest.approx((2.0 + 0.5) / 2)


def test_links_to_a_non_base_database_are_untouched(project, monkeypatch):
    import bw2data

    _write_prospective(new_codes=True)
    bw2data.Database("mapper-tailpipe").write({("mapper-tailpipe", "tp"): _act("mapper-tailpipe", "tp", "petrol combustion", "petrol", "GLO", "kilogram", 3.0)})
    arc = _archetype(["a1"])
    arc.bom[0].children.append(BOMNode(id="n-tp", name="tailpipe", node_type="material", quantity=1.0, unit="kilogram",
                                       ecoinvent_activity=EcoinventLink(database="mapper-tailpipe", code="tp", name="petrol combustion")))
    res = _run(monkeypatch, arc, PROS)
    (s,) = res.link_translation
    assert (s.linked, s.by_attributes, s.fell_back) == (1, 1, 0)  # the tailpipe link is not counted
    assert _score(res) == pytest.approx(2.0 / 2 + 3.0)


def test_the_base_activity_is_authoritative_and_the_link_is_the_fallback(project):
    """The base row's attributes win over the link's; when the base row cannot
    be read, the link's stored attributes are used."""
    _write_prospective(new_codes=True)
    t = pl.LinkTranslator(base_db=BASE)
    t.remember_links([EcoinventLink(database=BASE, code="a1", name="WRONG", location="XX", unit="kilogram")])
    assert t.resolve(BASE, "a1", PROS).how == pl.BY_ATTRIBUTES  # base row read, link ignored
    t2 = pl.LinkTranslator(base_db=BASE)
    t2.remember_links([EcoinventLink(database=BASE, code="gone", name="steel production", location="GLO",
                                     unit="kilogram", reference_product="steel")])
    res = t2.resolve(BASE, "gone", PROS)  # no base row: the link's attributes
    assert res.how == pl.BY_ATTRIBUTES and res.database == PROS


def test_the_index_is_built_once_per_database_per_run(project, monkeypatch):
    _write_prospective(new_codes=True)
    t = pl.LinkTranslator(base_db=BASE)
    builds = []
    real = t._build_index
    monkeypatch.setattr(t, "_build_index", lambda db: (builds.append(db), real(db))[1])
    for c in ACTS:
        assert t.resolve(BASE, c, PROS).how == pl.BY_ATTRIBUTES
    assert builds == [PROS]  # one pass over the database, not one per key


# ── the guard ─────────────────────────────────────────────────────────────────

def test_more_than_half_falling_back_refuses_the_run(project, monkeypatch):
    _write_prospective(new_codes=True, drop=("a1", "a2", "a3", "a4"))
    with pytest.raises(HTTPException) as exc:
        _run(monkeypatch, _archetype(list(ACTS)), PROS)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"] == "prospective_db_mismatch"
    assert "Regenerate the prospective database" in exc.value.detail["message"]
    assert exc.value.detail["summary"]["fell_back"] == 4


def test_half_or_less_falling_back_runs(project, monkeypatch):
    _write_prospective(new_codes=True, drop=("a1", "a2", "a3"))  # 3 of 6
    res = _run(monkeypatch, _archetype(list(ACTS)), PROS)
    assert res.link_translation[0].fell_back == 3


def test_the_threshold_is_one_named_constant():
    assert pl.MAX_FALLBACK_SHARE == 0.5
    src = Path(pl.__file__).read_text(encoding="utf-8")
    assert src.count("MAX_FALLBACK_SHARE * ") == 1


def test_contribution_analysis_reports_the_summary(project, monkeypatch):
    from mapper.api import bom as bom_mod
    from mapper.api import lca as lca_mod
    from mapper.models.schemas import ContributionAnalysisRequest

    _write_prospective(new_codes=True)
    arc = _archetype(["a1", "a2"])
    monkeypatch.setattr(bom_mod, "_get_archetype", lambda i: arc)
    monkeypatch.setattr(bom_mod, "_proj_archetypes", lambda: {arc.id: arc})
    lca_mod._contribution_cache.clear()
    res = asyncio.run(lca_mod.calculate_contribution_analysis(ContributionAnalysisRequest(
        target_type="archetype", archetype_id=arc.id, method=list(METHOD), scope="all",
        compute_database=PROS, max_depth=1)))
    (s,) = res.link_translation
    assert (s.by_attributes, s.fell_back) == (2, 0)


# ── fleet ─────────────────────────────────────────────────────────────────────

def _fleet_pipeline(arc, translator=None):
    from mapper.core.dsm_lca_engine import ProjectedDSMLCAPipeline
    from mapper.models.dsm_schemas import SimulationResult, SimulationSummary, YearResult

    sim = SimulationResult(
        system_id="sys", years=[YearResult(year=y, stock={"c": 1.0}, stock_by_age={}, inflow={"c": 1.0},
                                           outflow={}, outflow_by_age={}) for y in (2030, 2031)],
        summary=SimulationSummary(total_stock_start=1.0, total_stock_end=1.0, total_inflows=2.0, total_outflows=0.0),
    )
    seen = []

    def runner(demand, methods):
        seen.append(dict(demand))
        return {tuple(m): (sum(demand.values()), "kg") for m in methods}
    pipe = ProjectedDSMLCAPipeline(
        simulation_result=sim, archetypes={arc.id: arc}, cohort_mappings={"c": (arc.id, 1.0)},
        methods=[METHOD], lca_runner=runner, prospective_dbs=[(PROS, 2030)], fallback_base_db=BASE,
        temporal_mode="block", link_translator=translator,
    )
    return pipe, seen


def test_the_fleet_translates_the_same_way_and_reports_it(project):
    _write_prospective(new_codes=True, drop=("a3",))
    pipe, seen = _fleet_pipeline(_archetype(["a1", "a2", "a3"]))
    pipe.calculate("all")
    keys = {k for d in seen for k in d}
    assert (BASE, "a3") in keys  # the missing one stays on the base
    on_pros = {code for db, code in keys if db == PROS}
    assert len(on_pros) == 2 and not on_pros & set(ACTS)  # the NEW codes, not the base ones
    assert {code for db, code in keys if db == BASE} == {"a3"}
    (s,) = pipe.link_summaries()
    assert (s["linked"], s["by_attributes"], s["fell_back"]) == (3, 2, 1)
    assert s["fallbacks"][0]["reason"] == "missing"


def test_the_fleet_refuses_a_mismatched_database(project):
    _write_prospective(new_codes=True, drop=("a1", "a2"))
    pipe, _ = _fleet_pipeline(_archetype(["a1", "a2", "a3"]))
    with pytest.raises(pl.ProspectiveLinkMismatch):
        pipe.calculate("all")


def test_the_fleet_route_puts_the_summary_on_the_result():
    """The route shares one translator across the system's pipelines and puts
    its summaries in meta.link_translation (the route needs a whole DSM system
    to drive, so this one is read from the source)."""
    src = (Path(__file__).resolve().parents[1] / "mapper" / "api" / "impact.py").read_text(encoding="utf-8")
    assert "link_translator=link_translator," in src
    assert "link_translation=link_translator.summaries()," in src
