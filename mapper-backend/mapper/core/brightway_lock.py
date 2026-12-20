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

- :func:`lock_state` says who holds the lock (``what`` and an optional
  ``detail``, e.g. "pLCA generation", "writing 2035") and who waits, for the UI
  (``GET /api/brightway/status``). A writer that has to wait can pass
  ``on_wait`` to report it (a task's progress line).

Lock order: ``api/heavy.compute_lock`` may be held when this one is taken, never
the other way round.
"""
from __future__ import annotations

import functools
import itertools
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, TypeVar

F = TypeVar("F", bound=Callable)

_LOCK = threading.RLock()
_COND = threading.Condition()  # guards _waiters and _holder
_waiters: dict[int, dict] = {}
_holder: dict | None = None
_ids = itertools.count(1)
_local = threading.local()

#: What the background search index build reports as ``what``.
SEARCH_INDEX = "search index"


def _depth() -> int:
    return getattr(_local, "depth", 0)


def held_by_me() -> bool:
    """True when the current thread holds the lock (as a writer or in the background)."""
    return _depth() > 0


def writer_waiting() -> bool:
    """True when a writer is waiting for the lock."""
    with _COND:
        return bool(_waiters)


def wait_until_no_writer_waits(timeout: float | None = None) -> bool:
    """Block until no writer is waiting (or ``timeout``). Returns True if none waits."""
    with _COND:
        return _COND.wait_for(lambda: not _waiters, timeout=timeout)


def wait_until_waiting(what: str, timeout: float) -> bool:
    """Block until an operation of kind ``what`` waits for the lock (or ``timeout``)."""
    with _COND:
        return _COND.wait_for(lambda: any(w["what"] == what for w in _waiters.values()), timeout=timeout)


def _snapshot(entry: dict | None, now: float) -> dict | None:
    if entry is None:
        return None
    return {"what": entry["what"], "detail": entry.get("detail"),
            "description": describe(entry), "seconds": round(now - entry["since"], 1)}


#: Plain descriptions of what holds the Brightway write lock, for a waiting
#: message ("Waiting for the ecoinvent import to finish").
LOCK_HOLDERS = {
    "pLCA generation": "the pLCA generation",
    "ecoinvent import": "the ecoinvent import",
    "database delete": "a database delete",
    "authored database write": "an authored database save",
    "authored database delete": "an authored database delete",
    "demo database write": "the demo project setup",
    "project switch": "a project switch",
    "project create": "a project creation",
    "project copy": "a project copy",
    "project rename": "a project rename",
    "project delete": "a project delete",
    "project import": "a project import",
    "project export": "a project export",
    "LCIA method install": "an LCIA method install",
    "search index": "a search index build",
}


def describe(entry: dict | None) -> str:
    """A plain description of a holder or waiter ("the pLCA generation")."""
    return LOCK_HOLDERS.get((entry or {}).get("what") or "", "another database operation")


def lock_state() -> dict:
    """Who holds the Brightway write lock and who waits for it. Cheap: no I/O."""
    now = time.monotonic()
    with _COND:
        return {
            "holder": _snapshot(_holder, now),
            "waiting": [_snapshot(w, now) for w in sorted(_waiters.values(), key=lambda w: w["since"])],
        }


def set_detail(detail: str | None) -> None:
    """Update the detail of the lock this thread holds ("writing 2035")."""
    if not held_by_me():
        return
    with _COND:
        if _holder is not None and _holder.get("thread") == threading.get_ident():
            _holder["detail"] = detail


def _acquired(what: str, detail: str | None) -> None:
    global _holder
    if _depth() == 0:
        with _COND:
            _holder = {"what": what, "detail": detail, "since": time.monotonic(),
                       "thread": threading.get_ident()}
    _local.depth = _depth() + 1


def _released() -> None:
    global _holder
    _local.depth = _depth() - 1
    if _depth() == 0:
        with _COND:
            _holder = None
    _LOCK.release()


@contextmanager
def brightway_write(
    what: str = "",
    detail: str | None = None,
    on_wait: Callable[[dict | None], None] | None = None,
) -> Iterator[None]:
    """Hold the lock for a Brightway write. A background index build yields to it.

    When the lock is busy, ``on_wait`` (if given) is called once with the
    holder (``lock_state()["holder"]``) before blocking.
    """
    if held_by_me():  # re-entrant: no need to announce a wait
        _LOCK.acquire()
    elif not _LOCK.acquire(blocking=False):
        wid = next(_ids)
        with _COND:
            _waiters[wid] = {"what": what, "detail": detail, "since": time.monotonic()}
            _COND.notify_all()
        try:
            if on_wait is not None:
                try:
                    on_wait(lock_state()["holder"])
                except Exception as exc:
                    if type(exc).__name__ == "CancelledOperation":
                        raise
            _LOCK.acquire()
        finally:
            with _COND:
                _waiters.pop(wid, None)
                _COND.notify_all()
    _acquired(what, detail)
    try:
        yield
    finally:
        _released()


@contextmanager
def background_hold(detail: str | None = None) -> Iterator[None]:
    """Hold the lock for background work that yields to writers (see module doc)."""
    _LOCK.acquire()
    _acquired(SEARCH_INDEX, detail)
    try:
        yield
    finally:
        _released()


def holds_brightway_write(
    what: str,
    on_wait: Callable[[tuple, dict | None], None] | None = None,
) -> Callable[[F], F]:
    """Decorator: run the function while holding :func:`brightway_write`.
    ``on_wait(args, holder)`` reports a wait (e.g. on a task passed as ``args[0]``)."""

    def deco(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*a, **k):
            report = (lambda holder: on_wait(a, holder)) if on_wait else None
            with brightway_write(what, on_wait=report):
                return fn(*a, **k)
        wrapper.__holds_brightway_write__ = what  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]
    return deco
