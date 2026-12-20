# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Deleting a Brightway database safely, what refers to it, and a project backup.

Shared by the ecoinvent import routes ("Replace existing database") and the
Database Explorer's Delete database.

Why a database is deleted HERE and never overwritten by an import: bw2io's
``write_database`` overwrites by default, and with bw2data 3.6.6 the overwrite
of a database with more than 500 activities runs ``Database.delete`` inside its
own open transaction; the ``VACUUM`` in it raises "cannot VACUUM from within a
transaction", and the rollback does not bring the deleted rows back. Measured on
a copy of a real project on 2026-12-03: the database was left registered with 0
activities. So a replace deletes first, outside any transaction, checks the
database is really gone, and only then imports into a name that is free.
"""
from __future__ import annotations

import datetime
import json
import os
import tarfile
from pathlib import Path
from typing import Iterable

from mapper.core.brightway_lock import holds_brightway_write

BIOSPHERE = "biosphere3"


class DatabaseDeleteRefused(RuntimeError):
    """The database must not be deleted (biosphere3 while others use it)."""


def archetype_links(archetypes: Iterable, database: str) -> list[dict]:
    """``[{id, name, rows}]`` for every archetype with BOM rows linked to ``database``.

    Counts the archetype's own rows (an included child archetype is counted as
    itself). Sorted by name so the list reads the same every time."""
    from mapper.core.bom_engine import iter_all_materials

    out = []
    for arc in archetypes:
        rows = sum(
            1 for m in iter_all_materials(arc.bom)
            if m.ecoinvent_activity is not None and m.ecoinvent_activity.database == database
        )
        if rows:
            out.append({"id": arc.id, "name": arc.name, "rows": rows})
    return sorted(out, key=lambda e: (e["name"].lower(), e["id"]))


def derived_databases(database: str, project: str) -> list[str]:
    """Databases in the current project built from or depending on ``database``:
    premise databases registered with it as their base, and any database whose
    Brightway metadata lists it in ``depends``."""
    import bw2data

    from mapper.core import plca_storage

    found = {e.get("name") for e in plca_storage.load_registry(project) if e.get("base_db") == database}
    for name in bw2data.databases:
        if database in (bw2data.databases[name].get("depends") or []):
            found.add(name)
    found.discard(database)
    return sorted(n for n in found if n and n in bw2data.databases)


def other_databases(database: str) -> list[str]:
    import bw2data

    return sorted(n for n in bw2data.databases if n != database)


def check_deletable(database: str) -> None:
    """Raise ``DatabaseDeleteRefused`` when ``database`` must stay."""
    if database == BIOSPHERE:
        others = other_databases(database)
        if others:
            raise DatabaseDeleteRefused(
                f"'{BIOSPHERE}' cannot be deleted while other databases remain in this project "
                f"({', '.join(others)}): they link their emissions to it. Delete them first."
            )


@holds_brightway_write("database delete")
def delete_database(database: str) -> None:
    """Delete ``database`` outside any transaction and check it is gone.

    Raises ``KeyError`` when there is no such database, ``DatabaseDeleteRefused``
    for biosphere3 while others remain, and ``RuntimeError`` when a transaction
    is open or rows are left behind (nothing is reported as deleted that is not).
    """
    import bw2data
    from bw2data.backends.peewee import ActivityDataset, sqlite3_lci_db

    if database not in bw2data.databases:
        raise KeyError(database)
    check_deletable(database)
    if sqlite3_lci_db.db.in_transaction():
        raise RuntimeError(
            f"'{database}' was not deleted: a database transaction is open, and Brightway cannot "
            "delete a large database inside one without losing it."
        )
    del bw2data.databases[database]
    left = ActivityDataset.select().where(ActivityDataset.database == database).count()
    if database in bw2data.databases or left:
        raise RuntimeError(
            f"Deleting '{database}' did not complete ({left} activities are still stored). "
            "Nothing was imported."
        )


def backup_project(dest_dir: str | Path) -> Path:
    """Write the current project's directory to ``dest_dir`` as a ``.tar.gz``.

    Same archive as ``bw2io.backup_project_directory`` (which can only write to
    the home folder), so ``bw2io.restore_project_directory(path)`` restores it."""
    import bw2data
    from bw2data.utils import safe_filename

    project = bw2data.projects.current
    dest = Path(dest_dir).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    target = dest / f"brightway2-project-{safe_filename(project, add_hash=False)}-backup.{stamp}.tar.gz"
    dir_path = Path(bw2data.projects._base_data_dir) / safe_filename(project)
    with open(dir_path / ".project-name.json", "w", encoding="utf-8") as f:
        json.dump({"name": project}, f)
    tmp = target.with_name(target.name + ".part")
    with tarfile.open(tmp, "w:gz") as tar:
        tar.add(str(dir_path), arcname=safe_filename(project))
    os.replace(tmp, target)
    return target
