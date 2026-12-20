# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""One lock for every Brightway write MApper makes in this process.

Brightway keeps a project's activities and exchanges in one SQLite file. Two
writers at once, or a writer during a long read, fail with "database is
locked" (seen on Windows in a student's log). MApper's writers did not share a
lock: pLCA generation, ecoinvent imports, database deletes, project copies and
authored databases each ran on their own thread.

- Writers hold :func:`brightway_write` (or are decorated with
  :func:`holds_brightway_write`) for the whole write. It is re-entrant.
- The background search index build (``prospective_writes``) holds the same lock
  through :func:`background_hold`, but it is not a writer the user waits for: it
  checks :func:`writer_waiting` as it goes and gives the lock up when a writer
  asks for it, then retries.

Lock order: ``api/heavy.compute_lock`` may be held when this one is taken, never
the other way round.
"""
from __future__ import annotations

import functools
import threading
from contextlib import contextmanager
from typing import Callable, Iterator, TypeVar

F = TypeVar("F", bound=Callable)

_LOCK = threading.RLock()
_COND = threading.Condition()
_waiting = 0
_local = threading.local()


def _depth() -> int:
    return getattr(_local, "depth", 0)


def held_by_me() -> bool:
    """True when the current thread holds the lock (as a writer or in the background)."""
    return _depth() > 0


def writer_waiting() -> bool:
    """True when a writer is waiting for the lock."""
    with _COND:
        return _waiting > 0


def wait_until_no_writer_waits(timeout: float | None = None) -> bool:
    """Block until no writer is waiting (or ``timeout``). Returns True if none waits."""
    with _COND:
        return _COND.wait_for(lambda: _waiting == 0, timeout=timeout)


@contextmanager
def brightway_write(what: str = "") -> Iterator[None]:
    """Hold the lock for a Brightway write. A background index build yields to it."""
    global _waiting
    if held_by_me():  # re-entrant: no need to announce a wait
        _LOCK.acquire()
    else:
        with _COND:
            _waiting += 1
        try:
            _LOCK.acquire()
        finally:
            with _COND:
                _waiting -= 1
                _COND.notify_all()
    _local.depth = _depth() + 1
    try:
        yield
    finally:
        _local.depth = _depth() - 1
        _LOCK.release()


@contextmanager
def background_hold() -> Iterator[None]:
    """Hold the lock for background work that yields to writers (see module doc)."""
    _LOCK.acquire()
    _local.depth = _depth() + 1
    try:
        yield
    finally:
        _local.depth = _depth() - 1
        _LOCK.release()


def holds_brightway_write(what: str) -> Callable[[F], F]:
    """Decorator: run the function while holding :func:`brightway_write`."""

    def deco(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*a, **k):
            with brightway_write(what):
                return fn(*a, **k)
        wrapper.__holds_brightway_write__ = what  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]
    return deco
