# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A tiny real Brightway world for the foreground-year tests.

Not a test module. Everything lives in a THROWAWAY Brightway directory
(``projects._use_temp_directory``) and in the storage roots the conftest
redirects; no real project is opened.

One base database with two activities, and a prospective copy of it for 2030,
2040 and 2050. Every activity emits 1 kg CO2 and 0.5 kg SO2 per kg, in every
database, so under ``GWP`` a score IS the kilograms in the demand and nothing
the background does can hide or imitate a change of the foreground.
"""
from __future__ import annotations

import gc
import os
import shutil
import uuid
from contextlib import contextmanager

import bw2data

from mapper.models.bom_schemas import (
    Archetype,
    BOMNode,
    EcoinventLink,
    MaterialEvolution,
    QuantityMilestone,
)

BIO = "fy-bio"
BASE = "fy-base"
PATTERN = "fy-base_premise_remind_ssp2-npi"
YEARS = (2030, 2040, 2050)
GWP = ("FY", "climate", "gwp")
ACID = ("FY", "acidification", "ae")
METHODS = [list(GWP), list(ACID)]

RATE = -0.02
Q0 = 100.0


def at(year: int) -> float:
    """100 kg at -2% per year from 2025."""
    return Q0 * (1.0 + RATE) ** (year - 2025)


Q2040 = at(2040)  # 73.86 kg


def pro(year: int) -> str:
    return f"{PATTERN}_{year}"


def learning(rate: float = RATE) -> MaterialEvolution:
    return MaterialEvolution(method="learning_rate", learning_rate=rate, base_year=2025)


def rebound(rate: float = 0.01) -> MaterialEvolution:
    return MaterialEvolution(method="rebound_effect", rebound_rate=rate, base_year=2025)


def milestones() -> MaterialEvolution:
    return MaterialEvolution(method="milestones", milestones=[
        QuantityMilestone(year=2030, quantity=90.0), QuantityMilestone(year=2050, quantity=50.0)])


def material(name="Steel", code="a1", qty=Q0, evolution=None, **kw) -> BOMNode:
    return BOMNode(
        id=kw.pop("id", f"n-{name}"), name=name, node_type="material", quantity=qty, unit="kilogram",
        ecoinvent_activity=EcoinventLink(database=BASE, code=code, name=f"{code} activity"),
        evolution=evolution, **kw)


def archetype(aid: str, *mats: BOMNode, **kw) -> Archetype:
    return Archetype(id=aid, name=aid, bom=[BOMNode(
        id=f"{aid}-m", name="Manufacturing", node_type="component", quantity=1.0,
        unit="unit", scope="inflows", children=list(mats))], **kw)


def _db(name: str, co2: float = 1.0) -> dict:
    return {(name, c): {
        "name": f"{c} activity", "unit": "kilogram", "location": "GLO", "type": "process",
        "reference product": f"{c} product",
        "exchanges": [
            {"input": (name, c), "amount": 1.0, "type": "production"},
            {"input": (BIO, "co2"), "amount": co2, "type": "biosphere"},
            {"input": (BIO, "so2"), "amount": 0.5, "type": "biosphere"},
        ]} for c in ("a1", "a2")}


@contextmanager
def world(archetypes: list[Archetype], co2: dict[str, float] | None = None):
    """``co2``: kg CO2 per kg of product, by database name (1.0 where absent),
    so a test can see WHICH database a score came from."""
    co2 = co2 or {}
    from mapper.api import bom, lca, parameters
    from mapper.core import plca_storage

    projects = bw2data.projects
    original = projects.current
    project = f"pytest-foreground-year-{uuid.uuid4().hex[:8]}"
    temp_dir = projects._use_temp_directory()  # throwaway base dir, not the real one
    # Temp mode keeps the project registry in ":memory:", one per connection, so a
    # worker thread would see no projects. A file behaves like the real app.
    projects.db.change_path(os.path.join(temp_dir, "projects.db"))
    try:
        projects.set_current(project)
        bw2data.Database(BIO).write({
            (BIO, f): {"name": n, "unit": "kilogram", "type": "emission", "categories": ("air",)}
            for f, n in (("co2", "Carbon dioxide, fossil"), ("so2", "Sulfur dioxide"))})
        for m, flow, unit in ((GWP, "co2", "kg CO2-eq"), (ACID, "so2", "mol H+-eq")):
            bw2data.Method(m).register(unit=unit)
            bw2data.Method(m).write([((BIO, flow), 1.0)])
        bw2data.Database(BASE).write(_db(BASE, co2.get(BASE, 1.0)))
        for y in YEARS:
            bw2data.Database(pro(y)).write(_db(pro(y), co2.get(pro(y), 1.0)))
            plca_storage.register(project, {
                "name": pro(y), "base_db": BASE, "iam": "remind", "ssp": "SSP2-NPi",
                "year": y, "mode": "separate"})
        bom._archetypes[project] = {a.id: a for a in archetypes}
        lca._contribution_cache.clear()
        yield project
    finally:
        lca._contribution_cache.clear()
        bom._archetypes.pop(project, None)
        parameters._tables.pop(project, None)
        projects._restore_orig_directory()
        projects.set_current(original, update=False)
        gc.collect()
        shutil.rmtree(temp_dir, ignore_errors=True)
