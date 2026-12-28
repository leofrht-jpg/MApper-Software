# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati
"""The Sala2020_EF planetary boundaries are the published ones.

Until 0.5.6 the file held rounded placeholders, seven of them 7 to 40 times too
low, and nothing on screen said so. The values are typed here a second time on
purpose: a test that read them back from the data file would check nothing.

Sources: Table 3 of Sala et al. (2020), J. Environ. Manage. 269: 110686, except
land use, which the paper gives in kg soil loss while EF reports it in Pt. The Pt
value is from the JRC table "Set of PB factors used in Environmental Footprint
(3.0)" (E. Sanye Mengual, European Resources Forum, 1 December 2022).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mapper.core.aesa_engine import _zone_for_sr, load_boundary_sets

DATA = Path(__file__).resolve().parents[1] / "mapper" / "data" / "aesa" / "boundary_sets.json"

PUBLISHED = {
    "climate_change": (6.81e12, "kg CO2 eq/yr"),
    "ozone_depletion": (5.39e8, "kg CFC-11 eq/yr"),
    "eutrophication_marine": (2.01e11, "kg N eq/yr"),
    "eutrophication_freshwater": (5.81e9, "kg P eq/yr"),
    "eutrophication_terrestrial": (6.13e12, "mol N eq/yr"),
    "acidification": (1.00e12, "mol H+ eq/yr"),
    "land_use": (3.98e15, "Pt/yr"),
    "water_use": (1.82e14, "m3 depriv./yr"),
    "particulate_matter": (5.16e5, "disease incidence/yr"),
    "photochemical_ozone_formation": (4.07e11, "kg NMVOC eq/yr"),
    "human_toxicity_cancer": (9.62e5, "CTUh/yr"),
    "human_toxicity_non_cancer": (4.10e6, "CTUh/yr"),
    "ecotoxicity_freshwater": (1.31e14, "CTUe/yr"),
    "ionising_radiation": (5.27e14, "kBq U-235 eq/yr"),
    "resource_use_fossils": (2.24e14, "MJ/yr"),
    "resource_use_minerals_metals": (2.19e8, "kg Sb eq/yr"),
}


@pytest.fixture(scope="module")
def sala():
    return load_boundary_sets()["Sala2020_EF"]


def test_all_16_values_and_units_are_the_published_ones(sala):
    got = {bid: (b.pb_value, b.unit) for bid, b in sala.boundaries.items()}
    assert got == PUBLISHED


@pytest.mark.parametrize("bid,daly_per_unit", [
    ("human_toxicity_cancer", 11.5),
    ("human_toxicity_non_cancer", 2.7),
    ("ionising_radiation", 2.10e-8),
])
def test_the_human_health_values_follow_from_the_papers_derivation(sala, bid, daly_per_unit):
    """Table 4: an acceptable burden of 0.0016 DALY per person and year, times
    the 2010 population, divided by the DALY per unit. Catches a wrong exponent
    even if the same slip were typed into PUBLISHED."""
    expected = 0.0016 * 6_916_183_482 / daly_per_unit
    assert sala.boundaries[bid].pb_value == pytest.approx(expected, rel=0.01)


def test_the_zone_of_uncertainty_is_one_to_two_times_the_boundary(sala):
    """Section 2.2.4 of the paper."""
    for bid, b in sala.boundaries.items():
        assert b.zone_of_uncertainty == (b.pb_value, 2 * b.pb_value), bid


def test_the_engine_classifies_on_the_ratio_with_the_same_limits():
    assert [_zone_for_sr(x) for x in (1.0, 1.001, 2.0, 2.001)] == [
        "safe", "zone_of_uncertainty", "zone_of_uncertainty", "high_risk"]


def test_no_value_is_provisional_and_the_loader_carries_the_sources(sala):
    assert [bid for bid, b in sala.boundaries.items() if b.provisional] == []
    land = sala.boundaries["land_use"].source
    assert "umweltbundesamt.de" in land and "Sala et al. (2020)" in land
    assert [bid for bid, b in sala.boundaries.items() if b.source] == ["land_use"]
    assert "2.0" in sala.note and "EF v3.1" in sala.note


def test_the_notice_no_longer_calls_the_values_approximations():
    notice = json.loads(DATA.read_text(encoding="utf-8"))["_notice"]
    assert "approximation" not in notice.lower()
    assert "Table 3" in notice and "reference package 2.0" in notice
