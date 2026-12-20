# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""What is writing to Brightway right now, and the background search indexes.

``GET /api/brightway/status`` is cheap (no database I/O beyond reading the
project's database registry) so the UI can ask once a second while one of its
own requests waits for the Brightway write lock (core/brightway_lock.py).
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from mapper.core.brightway_lock import lock_state
from mapper.core.prospective_writes import search_index_states

router = APIRouter()


class LockEntry(BaseModel):
    #: The operation's kind ("pLCA generation", "project switch", ...).
    what: str
    #: Optional detail ("writing 2035", or the database a search index is for).
    detail: str | None = None
    #: Plain description for messages ("the pLCA generation").
    description: str
    #: Seconds held, or waited so far.
    seconds: float


class LockState(BaseModel):
    holder: LockEntry | None = None
    waiting: list[LockEntry] = []


class SearchIndexState(BaseModel):
    database: str
    #: "pending", "building", "ready" or "failed".
    state: str
    done: int | None = None
    total: int | None = None


class BrightwayStatus(BaseModel):
    lock: LockState
    search_indexes: list[SearchIndexState]


@router.get("/brightway/status", response_model=BrightwayStatus)
def get_brightway_status() -> BrightwayStatus:
    # A plain ``def``: FastAPI runs it on the threadpool, and it never waits.
    return BrightwayStatus(lock=LockState(**lock_state()), search_indexes=search_index_states())
