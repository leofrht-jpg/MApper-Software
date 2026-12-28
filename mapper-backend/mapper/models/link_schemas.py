# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""How a run's links to the base database were found in a prospective
database (core/prospective_links.py). One summary per prospective database,
so per year for a trajectory or a fleet run."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LinkFallback(BaseModel):
    """A linked activity that stayed on the base database: its result is static."""

    database: str
    code: str
    name: str = ""
    location: str = ""
    #: missing: no activity with the same name, reference product and location;
    #: ambiguous: several; unit_mismatch: the match has a different unit.
    reason: Literal["missing", "ambiguous", "unit_mismatch"]


class LinkTranslationSummary(BaseModel):
    #: The prospective database.
    database: str
    #: The base it was generated from, when known.
    base_database: str | None = None
    #: Distinct activities linked to the base.
    linked: int
    by_code: int
    #: Found by name, reference product and location (premise 2.5.2 re-codes
    #: every dataset): normal, no warning.
    by_attributes: int
    fell_back: int
    fallbacks: list[LinkFallback] = Field(default_factory=list)
    #: Activities now taken from ``database``, by the database they were linked
    #: to. Expected for a generated database; for a static one the user should
    #: be told (the LCA Calculator does).
    moved_from: dict[str, int] = Field(default_factory=dict)
