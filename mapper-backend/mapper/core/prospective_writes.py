# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Faster Brightway writes for the prospective databases MApper generates.

premise writes each year through bw2data 3.6.6 ``Database.write``, which, per
database (measured on ecoinvent 3.11, MApper-premise-timing_Report_v2.md):

1. drops the three lci indexes and rebuilds them over EVERY activity and
   exchange in the project (``_efficient_write_many_data``), and runs its
   delete without them: a cost that grows with each database already in the
   project (54 s here with 5 prospective databases, more on a Windows laptop);
2. builds a Whoosh search index of the new database (``make_searchable``,
   about 50 s each), which only "search all databases" in the LCA Calculator
   uses.

premise has its own shortcut for this (``premise.brightway2._fast_sqlite_writes``)
but it imports ``bw2data.snowflake_ids``, which exists only in Brightway 2.5,
so it is off with MApper's bw2data.

:func:`lean_writes` changes neither premise nor what is written. While it is
active, a write of one of the NAMED databases keeps the lci indexes in place
(``indices=False``: rows are inserted into indexed tables, and nothing is
rebuilt project-wide) and skips the search index, marking the database
``searchable: False``. Writes of any other database behave as before. On exit
the lci indexes are ensured to exist (``CREATE INDEX IF NOT EXISTS``), also
when a write failed.

The search index is then built in the background (:func:`build_search_indexes`)
and only marked searchable when complete; until then search falls back to a
linear scan (``bw2_wrapper.search_all_activities``).
"""
from __future__ import annotations

import io
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable, Iterator

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
#: Database name -> per-write stage recorder, for writes currently made lean.
_ACTIVE: dict[str, "WriteStages"] = {}
_INSTALLED = False


class WriteStages:
    """Seconds per stage of one database write, filled in by the wrappers."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.started_at: float | None = None
        self.sqlite_write = 0.0
        self.index_rebuild = 0.0
        self.process = 0.0
        self.search_index_skipped = False
        self.total = 0.0
        #: Called with the database name when its write starts and ends.
        self.on_start: Callable[[str], None] | None = None
        self.on_end: Callable[[str], None] | None = None

    def line(self, export_preparation: float | None) -> str:
        prep = f"{export_preparation:.1f} s" if export_preparation is not None else "not measured"
        search = "skipped (built in the background)" if self.search_index_skipped else "built"
        return (
            f"pLCA write {self.name}: export preparation {prep}, SQLite write {self.sqlite_write:.1f} s, "
            f"index rebuild {self.index_rebuild:.1f} s, process {self.process:.1f} s, "
            f"search index {search}, total {self.total:.1f} s"
        )


def _call(hook: Callable[[str], None] | None, name: str) -> None:
    """Run a progress hook; only a cancellation may escape it."""
    if hook is None:
        return
    try:
        hook(name)
    except Exception as exc:
        if type(exc).__name__ == "CancelledOperation":
            raise
        logger.exception("pLCA: progress hook failed")


def _install() -> None:
    """Wrap bw2data's SQLite backend once. The wrappers only act on names in _ACTIVE."""
    global _INSTALLED
    with _LOCK:
        if _INSTALLED:
            return
        from bw2data import databases
        from bw2data.backends.peewee import SQLiteBackend

        orig_write = SQLiteBackend.write
        orig_ewmd = SQLiteBackend._efficient_write_many_data
        orig_add = SQLiteBackend._add_indices
        orig_search = SQLiteBackend.make_searchable
        orig_process = SQLiteBackend.process

        def write(self, data, process=True):
            st = _ACTIVE.get(self.name)
            if st is None:
                return orig_write(self, data, process=process)
            t0 = time.perf_counter()
            st.started_at = time.time()
            _call(st.on_start, self.name)
            try:
                return orig_write(self, data, process=process)
            finally:
                st.total = time.perf_counter() - t0
                _call(st.on_end, self.name)

        def efficient_write_many_data(self, data, indices=True):
            st = _ACTIVE.get(self.name)
            if st is None:
                return orig_ewmd(self, data, indices=indices)
            t0 = time.perf_counter()
            try:
                # Keep the indexes: no drop, no project-wide rebuild per database.
                return orig_ewmd(self, data, indices=False)
            finally:
                st.sqlite_write = time.perf_counter() - t0

        def add_indices(self):
            st = _ACTIVE.get(self.name)
            t0 = time.perf_counter()
            try:
                return orig_add(self)
            finally:
                if st is not None:
                    st.index_rebuild += time.perf_counter() - t0

        def make_searchable(self, reset=False):
            st = _ACTIVE.get(self.name)
            if st is None:
                return orig_search(self, reset=reset)
            # Not searchable yet: search falls back to a linear scan until the
            # background build marks it searchable.
            databases[self.name]["searchable"] = False
            databases[self.name][PENDING_KEY] = True
            databases.flush()
            st.search_index_skipped = True

        def process(self, *a, **k):
            st = _ACTIVE.get(self.name)
            t0 = time.perf_counter()
            try:
                return orig_process(self, *a, **k)
            finally:
                if st is not None:
                    st.process = time.perf_counter() - t0

        SQLiteBackend.write = write
        SQLiteBackend._efficient_write_many_data = efficient_write_many_data
        SQLiteBackend._add_indices = add_indices
        SQLiteBackend.make_searchable = make_searchable
        SQLiteBackend.process = process
        _INSTALLED = True


def ensure_lci_indexes() -> float:
    """Create the three lci indexes if any is missing. Returns seconds taken."""
    t0 = time.perf_counter()
    # IF NOT EXISTS: instant when present; rebuilds only what a failed write
    # (in this or an older version) left dropped.
    _create_indexes()
    return time.perf_counter() - t0


def _create_indexes() -> None:
    from bw2data.backends.peewee import sqlite3_lci_db

    with sqlite3_lci_db.transaction():
        sqlite3_lci_db.execute_sql('CREATE UNIQUE INDEX IF NOT EXISTS "activitydataset_key" ON "activitydataset" ("database", "code")')
        sqlite3_lci_db.execute_sql('CREATE INDEX IF NOT EXISTS "exchangedataset_input" ON "exchangedataset" ("input_database", "input_code")')
        sqlite3_lci_db.execute_sql('CREATE INDEX IF NOT EXISTS "exchangedataset_output" ON "exchangedataset" ("output_database", "output_code")')


@contextmanager
def lean_writes(
    names: Iterable[str],
    on_start: Callable[[str], None] | None = None,
    on_end: Callable[[str], None] | None = None,
) -> Iterator[dict[str, WriteStages]]:
    """Make writes of ``names`` lean while the block runs; yields their stage records.
    ``on_start`` / ``on_end`` are called with each name as its write starts and ends."""
    _install()
    stages = {n: WriteStages(n) for n in names}
    for st in stages.values():
        st.on_start, st.on_end = on_start, on_end
    with _LOCK:
        busy = set(stages) & set(_ACTIVE)
        if busy:
            raise RuntimeError(f"already being written: {sorted(busy)}")
        _ACTIVE.update(stages)
    try:
        yield stages
    finally:
        with _LOCK:
            for n in stages:
                _ACTIVE.pop(n, None)
        # Only when something was written; otherwise the lci file is not touched.
        # No `return` here: it would swallow an exception raised in the block.
        if any(st.started_at is not None for st in stages.values()):
            try:
                secs = ensure_lci_indexes()
                if secs > 1:
                    logger.info("pLCA: lci indexes were missing and were rebuilt in %.1f s", secs)
            except Exception:
                logger.exception("pLCA: could not ensure the lci indexes")


def is_searchable(name: str) -> bool:
    """True unless the database is explicitly marked not searchable."""
    from bw2data import databases

    return databases.get(name, {}).get("searchable", True) is not False


#: Set on a database whose search index MApper still has to build. Cleared only
#: when a full index is committed, so a build cut short (app quit, error) is
#: found again by :func:`resume_search_indexes`.
PENDING_KEY = "mapper_search_index_pending"


def _index_path(filename: str) -> Path:
    from bw2data.search import IndexManager

    return Path(IndexManager(filename).path)


def _fresh_index(filename: str):
    """Remove any index folder of ``filename`` and create an empty index; return it."""
    import shutil

    from bw2data.search.schema import bw2_schema
    from whoosh import index

    path = _index_path(filename)
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return index.create_in(str(path), bw2_schema)


#: Check for a waiting writer, a deleted database or a project switch every
#: this many activities while indexing.
CHECK_EVERY = 500
#: Test hook: called after each document is added (default: nothing).
_after_document: Callable[[str, int], None] | None = None


def _index_one(project: str, name: str, current: Callable[[], str]) -> str:
    """Build one database's Whoosh index under the Brightway lock.

    Returns "done", "already", "yielded" (a writer asked for the lock; retry),
    "gone" (the database no longer exists), "switched" (another project is
    current) or "failed". The database is marked searchable only after a full,
    committed index; any other outcome leaves it unsearchable, so search keeps
    scanning it and a later request builds it again.
    """
    import bw2data
    from bw2data.search import IndexManager

    from mapper.core.brightway_lock import background_hold, writer_waiting

    with background_hold(name):
        if current() != project:
            return "switched"
        if name not in bw2data.databases:
            return "gone"
        if is_searchable(name) and not bw2data.databases[name].get(PENDING_KEY):
            return "already"
        db = bw2data.Database(name)
        _set_state(project, name, "building", done=0, total=len(db))
        im = IndexManager(db.filename)
        ix = _fresh_index(db.filename)  # never builds on top of a half-built index
        writer = ix.writer()
        outcome = None
        try:
            for i, ds in enumerate(db):
                writer.add_document(**im._format_dataset(ds))
                _progress(project, name, i + 1)
                if _after_document is not None:
                    _after_document(name, i)
                if (i + 1) % CHECK_EVERY == 0:
                    if current() != project:
                        outcome = "switched"
                    elif name not in bw2data.databases:
                        outcome = "gone"
                    elif writer_waiting():
                        outcome = "yielded"
                    if outcome:
                        break
            if outcome is None and (current() != project or name not in bw2data.databases):
                outcome = "switched" if current() != project else "gone"
        except Exception:
            writer.cancel()
            ix.close()
            if name not in bw2data.databases:
                return "gone"
            logger.exception("pLCA: search index of %s failed; search scans it instead", name)
            return "failed"
        if outcome is not None:
            writer.cancel()
            ix.close()
            return outcome
        writer.commit()
        ix.close()
        meta = bw2data.databases[name]
        meta["searchable"] = True
        meta.pop(PENDING_KEY, None)
        bw2data.databases.flush()
        return "done"


# ── search index state, for the UI ─────────────────────────────────────────────
#: (project, database) -> {"state": "building" | "ready" | "failed", "done", "total"}.
#: In memory: after a restart an unfinished database is "pending" again (its
#: PENDING_KEY mark) and is built again.
_STATES: dict[tuple[str, str], dict] = {}
_SLOCK = threading.Lock()


def _set_state(project: str, name: str, state: str | None, **extra) -> None:
    with _SLOCK:
        if state is None:
            _STATES.pop((project, name), None)
        else:
            _STATES[(project, name)] = {"state": state, **extra}


def _progress(project: str, name: str, done: int) -> None:
    entry = _STATES.get((project, name))
    if entry is not None:
        entry["done"] = done


def search_index_states() -> list[dict]:
    """Search index state of each database of the current project that MApper
    indexes in the background: "pending", "building" (with done/total),
    "ready" (finished in this session) or "failed" (search scans it; built again
    at the next start or project switch)."""
    import bw2data

    try:
        project = bw2data.projects.current
        pending = set(pending_search_indexes())
    except Exception:
        return []
    with _SLOCK:
        known = {n: dict(e) for (p, n), e in _STATES.items() if p == project}
    out = []
    for name in sorted(pending | set(known)):
        e = known.get(name)
        if e is None or (name in pending and e["state"] == "ready"):
            e = {"state": "pending"}
        elif name not in pending and e["state"] != "ready":
            continue  # deleted, or finished in a way the mark already shows
        row = {"database": name, "state": e["state"]}
        if e["state"] == "building":
            row["done"], row["total"] = e.get("done", 0), e.get("total")
        out.append(row)
    return out


def build_search_indexes(
    project: str,
    names: Iterable[str],
    current_project: Callable[[], str] | None = None,
) -> list[str]:
    """Build the Whoosh index of each named database, in order; return those done.

    Yields to any Brightway writer (core/brightway_lock) and retries afterwards.
    Stops at a project switch; skips a database that was deleted.
    """
    import bw2data

    from mapper.core.brightway_lock import wait_until_no_writer_waits

    current = current_project or (lambda: bw2data.projects.current)
    done = []
    for name in names:
        while True:
            t0 = time.perf_counter()
            outcome = _index_one(project, name, current)
            if outcome != "yielded":
                break
            logger.info("pLCA: search index of %s paused for a database write; will retry", name)
            _set_state(project, name, "pending")
            wait_until_no_writer_waits()
        _set_state(project, name, {"done": "ready", "failed": "failed"}.get(outcome))
        if outcome == "done":
            done.append(name)
            logger.info("pLCA: search index of %s built in %.1f s (background)", name, time.perf_counter() - t0)
        elif outcome == "switched":
            logger.info("pLCA: project switched; search index of %s not built", name)
            break
        elif outcome == "gone":
            logger.info("pLCA: %s was deleted; its search index was not built", name)
    return done


# ── one background worker, one queue ────────────────────────────────────────
_QUEUE: list[tuple[str, str]] = []
_QLOCK = threading.Lock()
_IDLE = threading.Event()
_IDLE.set()
_WORKER: threading.Thread | None = None


def _worker() -> None:
    global _WORKER
    while True:
        with _QLOCK:
            if not _QUEUE:
                _WORKER = None
                _IDLE.set()
                return
            project, name = _QUEUE.pop(0)
        try:
            build_search_indexes(project, [name])
        except Exception:
            logger.exception("pLCA: background search index build failed")


def build_search_indexes_in_background(project: str, names: Iterable[str]) -> None:
    """Queue the databases for indexing by the single background worker."""
    global _WORKER
    with _QLOCK:
        for name in names:
            if (project, name) not in _QUEUE:
                _QUEUE.append((project, name))
        if _QUEUE:
            _IDLE.clear()
        if _WORKER is None and _QUEUE:
            _WORKER = threading.Thread(target=_worker, name="plca-search-index", daemon=True)
            _WORKER.start()


def pending_search_indexes() -> list[str]:
    """Databases of the current project whose search index MApper has not finished."""
    import bw2data

    return sorted(n for n, meta in bw2data.databases.items() if meta.get(PENDING_KEY))


def resume_search_indexes() -> list[str]:
    """Queue every unfinished search index of the current project (at startup and
    after a project switch). Returns the names queued."""
    import bw2data

    try:
        project = bw2data.projects.current
        names = pending_search_indexes()
    except Exception:
        logger.exception("pLCA: could not list unfinished search indexes")
        return []
    if names:
        logger.info("pLCA: resuming the search index of %s", ", ".join(names))
        build_search_indexes_in_background(project, names)
    return names


def wait_until_idle(timeout: float | None = None) -> bool:
    """True once the background worker has nothing left to do."""
    return _IDLE.wait(timeout)


class LogLines(io.TextIOBase):
    """A text stream that sends each line written to it to ``log`` with a timestamp.

    Used to forward premise's and bw2data's progress output to mapper.log.
    Progress bars redraw with carriage returns: those updates are logged at most
    every ``bar_interval`` seconds, full lines always. ``fileno()`` returns the
    original stream's descriptor (or os.devnull's when there is none, as in a
    windowed frozen app), because pyprind calls ``sys.stdout.fileno()``.
    """

    def __init__(self, log: Callable[[str], None], original=None, bar_interval: float = 30.0) -> None:
        super().__init__()
        self._log = log
        self._original = original
        self._bar_interval = bar_interval
        self._buf = ""
        self._last_bar: float | None = None
        self._devnull = None

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        self._buf += s
        while True:
            nl = self._buf.find("\n")
            cr = self._buf.find("\r")
            if nl < 0 and cr < 0:
                break
            if nl >= 0 and (cr < 0 or nl < cr):
                line, self._buf = self._buf[:nl], self._buf[nl + 1:]
                if line.strip():
                    self._log(line.strip())
            else:
                line, self._buf = self._buf[:cr], self._buf[cr + 1:]
                now = time.monotonic()
                if line.strip() and (self._last_bar is None or now - self._last_bar >= self._bar_interval):
                    self._last_bar = now
                    self._log(line.strip())
        return len(s)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        if self._original is not None:
            try:
                return self._original.fileno()
            except (OSError, ValueError, AttributeError, io.UnsupportedOperation):
                pass
        if self._devnull is None:
            self._devnull = open(os.devnull, "w")
        return self._devnull.fileno()

    def close_devnull(self) -> None:
        if self._devnull is not None:
            self._devnull.close()
            self._devnull = None


def project_size(project_dir: str | Path | None) -> tuple[int, int | None]:
    """(number of databases in the current project, bytes of its lci SQLite file)."""
    import bw2data

    n = len(bw2data.databases)
    if project_dir is None:
        return n, None
    f = Path(project_dir) / "lci" / "databases.db"
    return n, (f.stat().st_size if f.is_file() else None)
