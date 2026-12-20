# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A 30 s busy timeout for a Brightway project's database file (``lci/databases.db``).

bw2data 3.6.6 opens it with peewee's defaults: rollback journal (``DELETE``)
and a 5 s busy timeout. During a large write (a pLCA year, an ecoinvent
import) the writer holds the file EXCLUSIVE from its first cache spill until
commit, so a Database Explorer read waits, gives up after 5 s with "database
is locked", and is retried; the stream of retried readers in turn starves the
writer's lock. Measured on a copy (MApper-timing-tmp, ``readwrite_bench.py``,
3 runs each, medians): writing one prospective year took 37 s with no reads
and 1,027 s with the Explorer reading, a third of the reads failing; with a
30 s busy timeout, 52 s and no failed read.

WAL was measured too and not chosen: reads never waited (worst 2 s), but the
same write took 102 s, the ``-wal`` file grew to 1.3 GB per year written and to
13 GB after deleting a database (its VACUUM rewrites the whole file into the
log), and copies, exports, backups and read-only tools would have to account
for a second file.

The timeout is set on every connection bw2data opens for a project database,
also after a project switch, by wrapping
``bw2data.sqlite.SubstitutableDatabase._create_database``. The journal mode is
left as it is.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

BUSY_TIMEOUT_S = 30
_LCI_SUFFIX = ("lci", "databases.db")
_INSTALLED = False
_LOCK = threading.Lock()


def _is_lci(path: str) -> bool:
    return tuple(Path(str(path)).parts[-2:]) == _LCI_SUFFIX


def _apply(db) -> None:
    # sqlite3.connect(timeout=...) is SQLite's busy timeout for each new connection.
    db._timeout = BUSY_TIMEOUT_S


def install() -> None:
    """Apply the timeout to the current project database and to every one bw2data
    opens from now on (project switch). Idempotent."""
    global _INSTALLED
    with _LOCK:
        if _INSTALLED:
            return
        from bw2data import sqlite as bw_sqlite

        original = bw_sqlite.SubstitutableDatabase._create_database

        def _create_database(self):
            db = original(self)
            if _is_lci(self._filepath):
                _apply(db)
                db.close()  # the next query reconnects with the timeout
            return db

        bw_sqlite.SubstitutableDatabase._create_database = _create_database
        _INSTALLED = True
    try:
        from bw2data.backends.peewee import sqlite3_lci_db

        _apply(sqlite3_lci_db.db)
        sqlite3_lci_db.db.close()
    except Exception:
        logger.exception("Could not set the busy timeout of the Brightway project database")
