# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Project-state-desync guard.

Bug class: the backend's ``bw2data.projects.current`` and the frontend's
displayed project can drift out of sync (most commonly after a backend
restart resets bw2's active project to ``default``). Any write
endpoint that reads ``_current_project()`` / ``get_current_project()``
for storage scope is then vulnerable to **silent misrouting**: the user
thinks they're saving to project A, the data lands in project B with
no warning, and the original project's view appears to "lose" the
work.

Fix: include an ``X-Mapper-Project`` header on every request indicating
which project the client thinks it's on. This dependency validates the
header against the backend's actual ``bw2data.projects.current`` and
returns **409 Conflict** with a clear error on mismatch. The frontend
catches the 409 and triggers a project re-sync.

The routes that calculate, and those that start a database job (pLCA generation,
ecoinvent import, LCIA install), use ``verify_calculation_project``: on another
project than the caller believes, a calculation returns plausible, wrong numbers
and a job writes its databases to the wrong place. It refuses early, and leaves
the name with ``core/project_gate.py``, which checks it again in the step that
registers the work; from then on the project cannot change until the work ends.
A route that other code calls as a plain function takes it in ``dependencies``,
not as an argument.

Apply via:

    @router.post("/foo", dependencies=[Depends(verify_project_state)])

Or, when the handler needs the project value, take it as a parameter:

    @router.post("/foo")
    async def post_foo(_: None = Depends(verify_project_state), ...):

The header is **optional** — when absent, no check is performed
(preserves backward compat with non-browser clients, tests, and curl
debugging). The frontend always sends it.
"""
from __future__ import annotations

from fastapi import Header

from mapper.core import project_gate
from mapper.core.bw2_wrapper import get_current_project


def verify_project_state(
    x_mapper_project: str | None = Header(default=None),
) -> str:
    """FastAPI dependency. 409 Conflict if the client's expected project
    doesn't match the backend's active bw2 project. Returns the current
    project name on success (header absent is treated as success).
    """
    current = get_current_project()
    if x_mapper_project is None or x_mapper_project.strip() == "":
        return current
    if x_mapper_project != current:
        raise project_gate.project_mismatch(x_mapper_project, current)
    return current


async def verify_calculation_project(
    x_mapper_project: str | None = Header(default=None),
) -> None:
    """:func:`verify_project_state` for a route that calculates or starts a
    database job (see the module doc).

    ``async`` on purpose: a sync dependency runs on a worker thread, where the
    expected name would be set in a copy of the context and lost.
    """
    project_gate.expect_project((x_mapper_project or "").strip() and x_mapper_project or None)
    project_gate.check()
