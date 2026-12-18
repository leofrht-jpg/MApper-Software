# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Export names through the real routes.

1. The HTTP 500: Starlette encodes response headers as Latin-1, so a
   ``Content-Disposition`` name holding an en dash raised UnicodeEncodeError
   and every backend-named export of such an item failed. Driven through
   ``mapper.main.app`` with synthetic data.
2. A template's extension matches the content it serves (the subsystem
   initial-stock template was CSV named ``.xlsx``).
3. A sweep: no route in ``mapper/api`` writes a file name by hand.
"""

from __future__ import annotations

import ast
import asyncio
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from mapper.main import app
from mapper.models.schemas import ArchetypeLCACalculateResult, ArchetypeLCAMethodResult

API_DIR = Path(__file__).resolve().parents[1] / "mapper" / "api"
EN_DASH_ARCHETYPE = "V2 FH – 77 kWh"


def _filename(cd: str) -> str:
    return cd.split('filename="', 1)[1].split('"', 1)[0]


def _result(name: str) -> dict:
    return ArchetypeLCACalculateResult(
        archetype_id="a1", archetype_name=name, scope="all", amount=1.0,
        stages_included=["Manufacturing"],
        results=[ArchetypeLCAMethodResult(
            method=["EF v3.1", "climate change", "global warming potential (GWP100)"],
            method_label="climate change", score=1.0, unit="kg CO2-eq", contributions=[],
        )],
    ).model_dump()


# ── 1. the 500 ────────────────────────────────────────────────────────────────


def test_an_en_dash_name_exports_through_the_real_route():
    """On main this returned 500 (UnicodeEncodeError in the header)."""
    with TestClient(app) as c:
        r = c.post("/api/impact/export-single-product-static", json={
            "archetype_name": EN_DASH_ARCHETYPE, "scope": "all",
            "scenarios": [{"label": "Base", "result": _result(EN_DASH_ARCHETYPE)}],
        })
    assert r.status_code == 200, r.text[:300]
    cd = r.headers["content-disposition"]
    cd.encode("latin-1")
    assert re.fullmatch(r"LCA_1m_V2-FH-77-kWh_\d{8}-\d{4}\.xlsx", _filename(cd))
    assert "filename*=UTF-8''" in cd


def test_the_exact_name_from_the_bug_report_is_served_without_a_500():
    """``V2_FH_–_77_kWh_LCA.xlsx`` handed straight to the shared response:
    even a raw name a caller forgot to slug can no longer break the header."""
    from mapper.api.cohort_export import excel_response

    mini = FastAPI()

    @mini.get("/x")
    def _x():
        return excel_response(Workbook(), "V2_FH_–_77_kWh_LCA.xlsx", kind="data", is_demo=False)

    r = TestClient(mini).get("/x")
    assert r.status_code == 200
    assert "filename*=UTF-8''V2_FH_%E2%80%93_77_kWh_LCA.xlsx" in r.headers["content-disposition"]


@pytest.mark.parametrize("name", ["Łódź “fleet”", "Čeština", "電池パック", "a/b:c*?"])
def test_other_non_latin1_names_export_too(name):
    with TestClient(app) as c:
        r = c.post("/api/lca/monte-carlo/export", json={
            "result": {
                "archetype_id": "a", "archetype_name": name, "scope": "all",
                "n_iterations": 10, "seed": 1, "distributions": [],
            },
            "coverage": None,
        })
    assert r.status_code == 200, r.text[:300]
    fn = _filename(r.headers["content-disposition"])
    assert fn.isascii() and not set(fn) & set('\\/:*?"<>|')


# ── 2. extension matches content ─────────────────────────────────────────────

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.mark.parametrize("method,path", [
    ("get", "/api/parameters/template"),
    ("get", "/api/bom/template"),
    ("get", "/api/authored-databases/excel/template"),
])
def test_a_template_is_named_for_its_content(method, path):
    with TestClient(app) as c:
        r = getattr(c, method)(path)
    assert r.status_code == 200, r.text[:200]
    fn = _filename(r.headers["content-disposition"])
    assert fn.startswith("TPL-"), fn
    assert not re.search(r"\d{8}-\d{4}", fn), "a blank template has no timestamp"
    assert r.headers["content-type"].startswith(XLSX) == fn.endswith(".xlsx")


def test_the_initial_stock_template_is_csv_and_named_csv():
    from mapper.api import dsm as dsm_api
    from mapper.api import subsystems as sub_api
    from mapper.models.dsm_schemas import DimensionDef, SystemDefinition, TimeHorizon
    from mapper.models.subsystem_schemas import Subsystem

    sys_id, sub_id = "sys-csv", "sub-csv"
    dsm_api._proj_systems()[sys_id] = SystemDefinition(
        id=sys_id, name="Fleet", time_horizon=TimeHorizon(start_year=2025, end_year=2030),
        dimensions=[DimensionDef(name="c", display_name="C", labels=["a"])],
    )
    sub_api._sys_subs(sys_id)[sub_id] = Subsystem(
        id=sub_id, name="Fueling – Infrastructure", type="dependent", depends_on=sys_id,
        dimensions=[DimensionDef(name="s", display_name="S", labels=["x"])], dependency_rules=[],
    )
    try:
        resp = asyncio.run(sub_api.template_subsystem_stock(sys_id, sub_id))
    finally:
        dsm_api._proj_systems().pop(sys_id, None)
        sub_api._proj_subs().pop(sys_id, None)
    assert resp.media_type == "text/csv"
    assert _filename(resp.headers["content-disposition"]) == "TPL-initial-stock_Fueling-Infrastructure.csv"


# ── 3. no hand-built names ───────────────────────────────────────────────────

_NAME_LITERAL = re.compile(r"[A-Za-z0-9_}\)]\.(xlsx|xls|csv|txt|svg|png|pdf|gz)$")
# Fallback names for an UPLOADED file with no name; they name nothing we export.
_ALLOWED = {
    ("bom.py", "upload.xlsx"): "fallback name of an uploaded cohort file",
    ("lcia_methods.py", "method.xlsx"): "fallback name of an uploaded LCIA file",
}


def _literals(tree: ast.AST):
    ext_args = {
        id(kw.value) for n in ast.walk(tree) if isinstance(n, ast.Call)
        for kw in n.keywords if kw.arg == "ext"
    }
    for n in ast.walk(tree):
        if id(n) in ext_args:
            continue
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "\n" not in n.value:
            if _NAME_LITERAL.search(n.value):
                yield n.lineno, n.value
        elif isinstance(n, ast.JoinedStr) and n.values:
            last = n.values[-1]
            if isinstance(last, ast.Constant) and _NAME_LITERAL.search(str(last.value)):
                yield n.lineno, ast.unparse(n)


def test_no_route_writes_a_file_name_by_hand():
    offenders = []
    for f in sorted(API_DIR.glob("*.py")):
        for line, text in _literals(ast.parse(f.read_text("utf-8"))):
            if (f.name, text) not in _ALLOWED:
                offenders.append(f"{f.name}:{line} {text}")
    assert not offenders, "build export names with mapper.core.export_names:\n" + "\n".join(offenders)


def test_only_the_shared_response_writes_content_disposition():
    offenders = []
    for f in sorted(API_DIR.glob("*.py")):
        if f.name == "cohort_export.py":
            continue
        for n in ast.walk(ast.parse(f.read_text("utf-8"))):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.lower() == "content-disposition":
                offenders.append(f"{f.name}:{n.lineno}")
    assert not offenders, "use excel_response / download_response: " + ", ".join(offenders)


def test_the_sweep_catches_a_hand_built_name():
    tree = ast.parse('def r(n):\n    return f"{n}_LCA.xlsx", "parameters.xlsx", export_name("X", n, ext="xlsx")')
    found = [t for _, t in _literals(tree)]
    assert any("_LCA.xlsx" in t for t in found)
    assert "parameters.xlsx" in found
    assert "xlsx" not in found
