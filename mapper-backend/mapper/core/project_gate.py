# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A calculation or a database job, and a project change, never overlap.

Brightway has ONE current project for the whole process, and a calculation
reads it again at every step. A switch in the middle gave results mixed from
two projects. A database job does the same for up to an hour: a switch during a
pLCA generation wrote the databases to the new project.

- A **calculation** registers for as long as it runs, including while it waits
  for ``heavy.compute_lock``. Any number may be registered together.
- A **database job** (:class:`DatabaseJob`: pLCA generation, ecoinvent import,
  LCIA install) registers in the same way, also while it waits for the Brightway
  write lock. Calculations and jobs do not block each other here.
- A **project change** (anything that calls ``projects.set_current``) enters
  only when neither is registered, and one at a time.

Neither waits for the other: whoever comes second is refused with a 409
``project_busy``. That is not ``project_state_mismatch``, which makes the window
follow the backend's project and drop its results.

How to use it::

    @calculates("AESA")                      # a route: for the whole request
    with calculation("AESA"): ...            # the same, for a block
    with handed_to_thread("fleet", run) as worker:   # until the thread ends
        threading.Thread(target=worker, daemon=True).start()

    @runs_database_job(PLCA_GENERATION)      # a route that starts a database job
    with handed_to_thread(PLCA_GENERATION, run) as worker: ...

    @changes_project("project switch")       # function or route
    with project_change("project switch"): ...

A calculation inside a registered calculation always gets in, because no change
can be running then. A project change inside a project change passes through
(rename calls copy and delete).

Lock order: a project change enters the gate BEFORE it waits for the Brightway
write lock, a calculation registers BEFORE it waits for ``compute_lock``, and a
database job BEFORE it waits for the write lock.
The gate itself blocks nobody, so it cannot deadlock with either.
"""
from __future__ import annotations

import functools
import inspect
import itertools
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterator, TypeVar

import bw2data
from fastapi import HTTPException

F = TypeVar("F", bound=Callable)


@dataclass(frozen=True)
class DatabaseJob:
    """Long work that writes databases or methods into the open project."""

    what: str  #: starts the sentence the user reads: "<what> is running."
    can_stop: bool  #: whether the user can stop it, so the message may say so


PLCA_GENERATION = DatabaseJob("pLCA generation", can_stop=True)
ECOINVENT_IMPORT = DatabaseJob("An ecoinvent import", can_stop=False)
LCIA_INSTALL = DatabaseJob("An LCIA method install", can_stop=True)

_COND = threading.Condition()  # guards the two below
_running: dict[int, str | DatabaseJob] = {}  # a calculation is its name
_change: str | None = None
_ids = itertools.count(1)

#: True inside a project change. ``run_in_threadpool`` copies the context, so the
#: function a route runs on a worker thread sees it too.
_inside_change: ContextVar[bool] = ContextVar("mapper_inside_project_change", default=False)
#: The project the request named in ``X-Mapper-Project``, for the routes that register.
_expected: ContextVar[str | None] = ContextVar("mapper_expected_project", default=None)


class ProjectBusy(HTTPException):
    """409: a project change met a calculation, a database job or another change."""

    def __init__(self, running: str, message: str) -> None:
        super().__init__(status_code=409, detail={
            "error": "project_busy", "message": message, "running": running})


def project_mismatch(expected: str, current: str) -> HTTPException:
    """409: the client believes another project is open."""
    return HTTPException(status_code=409, detail={
        "error": "project_state_mismatch",
        "message": (f"Project state mismatch: client expects '{expected}' but backend is on "
                    f"'{current}'. Refresh the page or switch projects."),
        "expected_project": expected,
        "current_project": current,
    })


def state() -> dict:
    """The registered calculations and database jobs, oldest first, and the project
    change running."""
    with _COND:
        return {"calculations": [r for r in _running.values() if isinstance(r, str)],
                "database_jobs": [r.what for r in _running.values() if isinstance(r, DatabaseJob)],
                "project_change": _change}


# ── calculations and database jobs ──────────────────────────────────────────

def _check_locked() -> None:
    if _change is not None:
        raise ProjectBusy("project_change",
                          "A project change is running. Wait for it to finish, then try again.")
    expected, current = _expected.get(), bw2data.projects.current
    if expected is not None and expected != current:
        raise project_mismatch(expected, current)


def expect_project(name: str | None) -> None:
    """The project this request is about. Every registration it makes checks the
    name in the same step, so no switch fits between the check and the start."""
    _expected.set(name)


def check() -> None:
    """Raise what a calculation or database job starting now would raise. Registers nothing."""
    with _COND:
        _check_locked()


def _register(what: str | DatabaseJob) -> int:
    with _COND:
        _check_locked()
        cid = next(_ids)
        _running[cid] = what
        return cid


def _release(cid: int) -> None:
    with _COND:
        _running.pop(cid, None)


@contextmanager
def calculation(what: str) -> Iterator[None]:
    """Register a calculation for the block. ``what`` names it for the user."""
    cid = _register(what)
    try:
        yield
    finally:
        _release(cid)


@contextmanager
def handed_to_thread(what: str | DatabaseJob, run: Callable[..., Any]) -> Iterator[Callable[..., Any]]:
    """Register a calculation or database job that a thread goes on with. Start the thread on the
    yielded function: the registration lasts until that function ends, however it
    ends. If the block raises (the thread did not start), it ends at once."""
    cid = _register(what)

    @functools.wraps(run)
    def worker(*args: Any, **kwargs: Any) -> Any:
        try:
            return run(*args, **kwargs)
        finally:
            _release(cid)

    try:
        yield worker
    except BaseException:
        _release(cid)
        raise


def calculates(what: str) -> Callable[[F], F]:
    """Decorator: :func:`calculation` around the whole function or route."""
    return _around(lambda: calculation(what), "__calculates__", what)


@contextmanager
def database_job(job: DatabaseJob) -> Iterator[None]:
    """Register a database job for the block."""
    cid = _register(job)
    try:
        yield
    finally:
        _release(cid)


def runs_database_job(job: DatabaseJob) -> Callable[[F], F]:
    """Decorator: :func:`database_job` around the whole function or route."""
    return _around(lambda: database_job(job), "__runs_database_job__", job.what)


# ── project changes ───────────────────────────────────────────────────────────

@contextmanager
def project_change(what: str, wait_for_other_change: float = 0.0) -> Iterator[None]:
    """Enter as THE project change, or raise :class:`ProjectBusy`.

    ``wait_for_other_change``: seconds to let another project change finish
    first. It never waits for a calculation or a database job.
    """
    global _change
    if _inside_change.get():
        yield
        return
    with _COND:
        if wait_for_other_change:
            _COND.wait_for(lambda: _change is None, timeout=wait_for_other_change)
        # A job first: it is the one that takes longest.
        job = next((r for r in _running.values() if isinstance(r, DatabaseJob)), None)
        if job is not None:
            raise ProjectBusy("database_job", f"{job.what} is running. Wait for it to finish"
                                              f"{' or stop it' if job.can_stop else ''}, then try again.")
        if _running:
            name = next(iter(_running.values()))
            raise ProjectBusy("calculation", f"A calculation is running ({name}). "
                                             "Wait for it to finish or stop it, then try again.")
        if _change is not None:
            raise ProjectBusy("project_change", "Another project change is running. "
                                                "Wait for it to finish, then try again.")
        _change = what
    token = _inside_change.set(True)
    try:
        yield
    finally:
        _inside_change.reset(token)
        with _COND:
            _change = None
            _COND.notify_all()


def changes_project(what: str) -> Callable[[F], F]:
    """Decorator: :func:`project_change` around the whole function or route."""
    return _around(lambda: project_change(what), "__changes_project__", what)


def _around(enter: Callable[[], Any], mark: str, what: str) -> Callable[[F], F]:
    def deco(fn: F) -> F:
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                with enter():
                    return await fn(*args, **kwargs)
        else:
            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                with enter():
                    return fn(*args, **kwargs)
        setattr(wrapper, mark, what)
        return wrapper  # type: ignore[return-value]
    return deco
