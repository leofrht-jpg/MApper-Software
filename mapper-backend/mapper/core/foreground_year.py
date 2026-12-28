# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""The year a single-product run resolves its foreground at. One rule.

Every single-product path (static, prospective, multi-item, contribution
analysis, Monte Carlo, pedigree coverage) asks :func:`foreground_year` and
passes the answer to its demand builder, which uses it for MaterialEvolution
AND keyframed parameters. A path that decides for itself is how the learning
rate came to be ignored everywhere except the fleet.

* a prospective database: that database's year, from the pLCA registry, never
  parsed out of its name;
* otherwise the year the user chose, if the path has one;
* otherwise ``None``: the quantities as entered. A static run has no year, so
  it must not invent one.

The fleet pipelines do not come through here: they have a simulation year.
"""
from __future__ import annotations

from typing import Iterable, NamedTuple

from mapper.core.bom_engine import iter_all_materials
from mapper.models.bom_schemas import BOMNode


class ForegroundYear(NamedTuple):
    year: int | None
    #: Set when a prospective database has no usable year in the registry.
    warning: str | None = None


def foreground_year(
    project: str, compute_database: str | None, chosen: int | None = None,
) -> ForegroundYear:
    from mapper.core import plca_storage

    entry = plca_storage.get_metadata(project, compute_database) if compute_database else None
    if entry is not None:
        try:
            return ForegroundYear(int(entry.get("year")))
        except (TypeError, ValueError):
            pass
    if chosen is not None:
        return ForegroundYear(int(chosen))
    # "_premise_" marks a generated database the registry has lost. The name
    # says it is prospective; it is not trusted for the year.
    if entry is not None or "_premise_" in (compute_database or ""):
        return ForegroundYear(None, (
            f"MApper has no year on record for {compute_database}, so the archetype's "
            "quantities are used as entered. Learning rates, milestones, rebound and "
            "keyframed parameters are not applied."
        ))
    return ForegroundYear(None)


def count_evolving(roots: Iterable[BOMNode]) -> int:
    """Materials whose quantity changes over time (learning rate, milestones, rebound)."""
    return sum(1 for m in iter_all_materials(list(roots))
               if m.evolution is not None and m.evolution.method != "fixed")


def foreground_text(year: int | None, evolving: int | None) -> str:
    """The "Foreground quantities" cell of an export."""
    if year is not None:
        return f"at {year}"
    if evolving is None:
        return "not recorded"
    if evolving:
        s = "" if evolving == 1 else "s"
        return (f"as entered (the run has no year; {evolving} material{s} "
                f"change{'s' if evolving == 1 else ''} over time)")
    return "as entered"
