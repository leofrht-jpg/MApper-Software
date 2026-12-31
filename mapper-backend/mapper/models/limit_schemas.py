# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Notices about known limits of the methods and databases a result rests on
(core/known_limits.py). An annotation: it never changes a number."""
from __future__ import annotations

from pydantic import BaseModel, Field


class KnownLimit(BaseModel):
    #: Key of the help registry (``mapper-frontend/src/data/diagnostics.json``).
    code: str
    message: str
    #: The affected indicators, as full method tuples.
    methods: list[list[str]] = Field(default_factory=list)
    #: The databases the notice is about. Empty when it is about the method.
    databases: list[str] = Field(default_factory=list)
