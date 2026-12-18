# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A superstructure database is refused as a single-year compute target.

premise 2.5.2 reassigns every activity code in a superstructure export
(``reset_all_codes``), so translating a BOM into one found nothing: every row
fell back to base ecoinvent and Single product > Projected showed "No data for
the selected method". A student hit it on Windows 0.5.3 with
``ecoinvent-3.12-cutoff_premise_remind_ssp1-npi_superstructure_2030-2050``.

Every route taking a compute database now answers 400 before any work, read
from a synthetic registry: no Brightway project is opened, switched or written.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mapper.core import plca_storage
from mapper.main import app

SUP = "ecoinvent-3.12-cutoff_premise_remind_ssp1-npi_superstructure_2030-2050"
YEARLESS = "ecoinvent-3.12-cutoff_premise_remind_ssp2-npi_odd"
SEP = "ecoinvent-3.12-cutoff_premise_remind_ssp1-npi_2030"
MESSAGE = (
    f"{SUP} is a superstructure database. MApper cannot compute impacts "
    "from it yet. Generate this scenario again in pLCA Developer."
)
METHOD = ["EF v3.1", "climate change", "global warming potential (GWP100)"]


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(plca_storage, "load_registry", lambda project: [
        {"name": SUP, "base_db": "ecoinvent-3.12-cutoff", "iam": "remind", "ssp": "SSP1-NPi",
         "mode": "superstructure", "year": None, "years": [2030, 2040, 2050]},
        {"name": YEARLESS, "base_db": "ecoinvent-3.12-cutoff", "iam": "remind", "ssp": "SSP2-NPi",
         "mode": "separate", "year": None, "years": []},
        {"name": SEP, "base_db": "ecoinvent-3.12-cutoff", "iam": "remind", "ssp": "SSP1-NPi",
         "mode": "separate", "year": 2030, "years": [2030]},
    ])


# One request per guarded route, each otherwise valid enough to reach the guard.
ROUTES = {
    "calculate-archetype": (
        "/api/lca/calculate-archetype",
        {"archetype_id": "a1", "methods": [METHOD], "compute_database": SUP},
    ),
    "contribution-analysis": (
        "/api/lca/contribution-analysis",
        {"target_type": "archetype", "archetype_id": "a1", "method": METHOD, "compute_database": SUP},
    ),
    "contribution-analysis multi-year": (
        "/api/lca/contribution-analysis/multi-year",
        {"target_type": "archetype", "archetype_id": "a1", "method": METHOD, "years": [2030],
         # For a superstructure the frontend's pattern is the name itself.
         "compute_database_pattern": SUP},
    ),
    "calculate-multi-product": (
        "/api/lca/calculate-multi-product",
        {"items": [{"type": "archetype", "archetype_id": "a1"}], "methods": [METHOD],
         "compute_database": SUP},
    ),
    "monte-carlo": (
        "/api/lca/monte-carlo",
        {"archetype_id": "a1", "methods": [METHOD], "compute_database": SUP},
    ),
    "monte-carlo multi": (
        "/api/lca/monte-carlo/multi",
        {"archetype_ids": ["a1", "a2"], "methods": [METHOD], "compute_database": SUP},
    ),
}


@pytest.mark.parametrize("route", list(ROUTES))
def test_the_route_refuses_a_superstructure_database(route):
    path, body = ROUTES[route]
    with TestClient(app) as c:
        r = c.post(path, json=body)
    assert r.status_code == 400, r.text[:300]
    assert r.json()["detail"] == MESSAGE


def test_a_separate_entry_with_no_year_is_refused_too():
    with TestClient(app) as c:
        r = c.post("/api/lca/calculate-archetype",
                   json={"archetype_id": "a1", "methods": [METHOD], "compute_database": YEARLESS})
    assert r.status_code == 400
    assert r.json()["detail"].startswith(f"{YEARLESS} is a superstructure database.")


@pytest.mark.parametrize("name", [SEP, "ecoinvent-3.12-cutoff", None, ""])
def test_a_per_year_or_base_database_passes_the_guard(name):
    from mapper.api.lca import refuse_superstructure_database

    refuse_superstructure_database(name)  # does not raise


def test_the_message_has_no_dash_punctuation():
    assert "—" not in MESSAGE and "--" not in MESSAGE
