# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""The backend half of the export-name parity.

The cases live in ONE fixture, ``tests/fixtures/export_names.json``, which the
frontend test (``mapper-frontend/tests/exportName.test.ts``) reads too.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from mapper.core.export_names import (
    MAX_NAME,
    content_disposition,
    export_name,
    method_short,
    slug,
    stamp,
    template_name,
)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "export_names.json").read_text("utf-8"))
NOW = datetime.fromisoformat(FIXTURE["now"])
SHAPE = re.compile(r"^(DEMO_)?[A-Za-z][A-Za-z0-9-]*(_[A-Za-z0-9.+-]+)*(@\dx)?\.[a-z.]+$")


def _call(a: dict) -> str:
    return export_name(
        a["kind"], a["subject"], params=a.get("params", []), extra=a.get("extra", 0),
        extra_subs=a.get("extraSubs", 0), ext=a["ext"], demo=a.get("demo", False), now=NOW,
        timestamp=a.get("timestamp", True), suffix=a.get("suffix", ""),
        fallback=a.get("fallback", "unnamed"),
    )


@pytest.mark.parametrize("c", FIXTURE["slug"], ids=[c["case"] for c in FIXTURE["slug"]])
def test_slug(c):
    assert slug(c["in"]) == c["out"]


def test_the_fixture_covers_the_characters_the_rule_exists_for():
    inputs = " ".join(c["in"] for c in FIXTURE["slug"])
    for ch in ["–", "“", "‘", "Ł", "Č", "東"]:
        assert ch in inputs


@pytest.mark.parametrize("c", FIXTURE["export_name"], ids=[c["case"] for c in FIXTURE["export_name"]])
def test_export_name(c):
    assert _call(c["args"]) == c["out"]


@pytest.mark.parametrize("c", FIXTURE["template_name"], ids=[c["case"] for c in FIXTURE["template_name"]])
def test_template_name(c):
    a = c["args"]
    assert template_name(a["artifact"], a["subject"], a["ext"], demo=a.get("demo", False)) == c["out"]


@pytest.mark.parametrize("kind", FIXTURE["invalid_kinds"])
def test_unknown_kind_is_refused(kind):
    with pytest.raises(ValueError, match="unknown export kind"):
        export_name(kind, "x", ext="xlsx")


@pytest.mark.parametrize("name", [c["out"] for c in FIXTURE["export_name"] + FIXTURE["template_name"]])
def test_properties(name):
    assert SHAPE.match(name), name
    assert len(name) <= MAX_NAME
    assert name.isascii() and name.isprintable()
    assert not set(name) & set('\\/:*?"<>|')


def test_timestamp_is_local_time():
    assert stamp(datetime(2026, 12, 18, 0, 30)) == "20261218-0030"


def test_content_disposition_encodes_as_latin1_even_for_a_raw_name():
    # Starlette encodes headers as Latin-1: this is the line that raised.
    raw = "V2_FH_–_77_kWh_LCA.xlsx"
    header = content_disposition(raw)
    header.encode("latin-1")
    assert "filename*=UTF-8''V2_FH_%E2%80%93_77_kWh_LCA.xlsx" in header
    assert 'filename="V2_FH___77_kWh_LCA.xlsx"' in header


def test_content_disposition_keeps_an_ascii_name_identical_in_both_forms():
    name = "DEMO_LCA_25m_Car-Fleet+1sub_20261218-1530.xlsx"
    assert content_disposition(name) == (
        f"attachment; filename=\"{name}\"; filename*=UTF-8''{name}"
    )


@pytest.mark.parametrize("c", FIXTURE["method_short"], ids=[c["case"] for c in FIXTURE["method_short"]])
def test_method_short(c):
    assert method_short(c["in"]) == c["out"]
