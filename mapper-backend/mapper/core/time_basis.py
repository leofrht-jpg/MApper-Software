# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Vintage-aware time resolution for the fleet pipeline.

A BOM row in a fleet run resolves at one of two years:

* **calendar** -- the simulation year ``t``;
* **vintage** -- the cohort's birth year ``v = t - age``.

The rule (a methodology decision; see "Vintage-aware time resolution" in the
backend CLAUDE.md before changing it):

1. Stage default by scope: inflows -> vintage (``v == t``, so nothing moves),
   stock -> calendar, outflows -> vintage. A car born in 2030 and retired in
   2045 is treated at end of life with its 2030 composition.
2. ``BOMNode.time_basis`` overrides the default for that node's
   MaterialEvolution and global levers, inherited down the subtree, nearest
   ancestor wins. ``Parameter.time_basis`` overrides both wherever the
   parameter is referenced, so one expression can mix a calendar and a vintage
   parameter.
3. The background database always follows ``t``. Only foreground quantities
   move to ``v``; the caller rewrites links at the calendar year.

Both fleet engines (``dsm_lca_engine`` and ``material_flow_engine``) take their
vintage flats from :class:`TimeBasisResolver`, so they cannot disagree about
which year a row resolves at.

**The fast path is the default.** :meth:`TimeBasisResolver.in_play` is True
only when something that resolves at the vintage year can actually differ from
its calendar value (an evolution, a keyframed parameter, a keyframed lever).
Otherwise ``flat(t, v) == flat(t, t)`` for every age and the engines keep
their totals-based path untouched, which is what keeps every project without
such content byte-identical.
"""
from __future__ import annotations

from typing import Callable, Iterable, NamedTuple

from mapper.core.bom_engine import FlattenedMaterial, filter_roots_by_scope, resolve_quantity
from mapper.core.parameter_engine import ParameterEngine
from mapper.models.bom_schemas import Archetype, BOMNode
from mapper.models.dsm_schemas import YearResult
from mapper.models.parameter_schemas import ParameterTable

CALENDAR = "calendar"
VINTAGE = "vintage"

#: Rule 1. Inflows are vintage, which equals calendar at age 0.
STAGE_DEFAULT_BASIS: dict[str, str] = {
    "inflows": VINTAGE,
    "stock": CALENDAR,
    "outflows": VINTAGE,
}

#: Relative tolerance for "the by-age counts add up to the cohort total".
_AGE_SUM_RTOL = 1e-9


def stage_default_basis(scope: str) -> str:
    return STAGE_DEFAULT_BASIS[scope]


def counts_by_age(yr: YearResult, scope: str) -> dict[str, dict[int, float]]:
    """``{cohort: {age: count}}`` for one year and scope.

    Outflows are natural (and manual) outflows PLUS forced retirements: the
    DSM keeps forced retirements in their own by-age dict, and the cohort total
    the totals path reads (``yr.outflow``) includes both.
    """
    if scope == "stock":
        return yr.stock_by_age
    if scope == "outflows":
        merged: dict[str, dict[int, float]] = {}
        for src in (yr.outflow_by_age, yr.forced_retirement_by_age):
            for ck, ages in (src or {}).items():
                tgt = merged.setdefault(ck, {})
                for a, c in ages.items():
                    tgt[int(a)] = tgt.get(int(a), 0.0) + c
        return merged
    if scope == "inflows":
        return {ck: {0: c} for ck, c in yr.inflow.items()}
    raise ValueError(f"Unknown scope: {scope!r}")


class AgeSplit(NamedTuple):
    """One cohort's count in one year, split by vintage year.

    ``parts`` is ``[(count, vintage_year)]`` in ascending age. ``residual`` is
    the part of the cohort total the by-age dict does not account for (a result
    stored before forced retirements were tracked by age, for instance); the
    caller resolves it at the calendar year and says so.
    """
    parts: list[tuple[float, int]]
    residual: float


def split_by_vintage(yr: YearResult, scope: str, cohort_key: str, total: float) -> AgeSplit:
    ages = counts_by_age(yr, scope).get(cohort_key, {}) or {}
    parts = [(c, yr.year - int(a)) for a, c in sorted(ages.items()) if c > 0]
    residual = total - sum(c for c, _ in parts)
    if abs(residual) <= _AGE_SUM_RTOL * max(1.0, abs(total)):
        residual = 0.0
    return AgeSplit(parts, residual)


class VintageRow(NamedTuple):
    """A row whose resolution at the vintage year involves year-dependent
    content. ``reason`` names what varies (evolution, a parameter, a lever)."""
    stage: str
    name: str
    reason: str


class TimeBasisResolver:
    """Flattens one archetype stage-set at a ``(calendar, vintage)`` year pair.

    ``archetypes`` are the RAW archetypes (expressions unresolved, includes
    spliced). Values for expressions and levers come from, in order:
    ``parameter_table`` (resolved per scenario and year), or ``fixed_values``
    (a legacy pre-resolved engine, year-invariant), or nothing -- in which case
    every node's stored ``quantity`` is used as-is (the Material Flows caller
    hands over archetypes it has already resolved).

    ``apply_evolution(arc)`` says whether the calling engine applies
    MaterialEvolution at all for that archetype: the static fleet pipeline
    ignores it unless the archetype carries a global lever (a pre-existing
    rule this module must not change); the projected pipeline and Material
    Flows always apply it.

    ``levers_in_play`` is passed straight to ``resolve_quantity``: True exactly
    when a parameter table was threaded in, as in the pipelines.
    """

    def __init__(
        self,
        archetypes: dict[str, Archetype],
        *,
        parameter_table: ParameterTable | None = None,
        parameter_scenario: str | None = None,
        fixed_values: dict[str, float] | None = None,
        apply_evolution: Callable[[Archetype], bool] = lambda arc: True,
        levers_in_play: bool = False,
    ) -> None:
        self.archetypes = archetypes
        self._table = parameter_table
        self._scenario = parameter_scenario
        self._fixed = fixed_values
        self._apply_evolution = apply_evolution
        self._levers_in_play = levers_in_play
        self._engines: dict[int, ParameterEngine] = {}
        self._fixed_engine = ParameterEngine(fixed_values) if fixed_values is not None else None
        self._flats: dict[tuple[str, str, int, int], list[FlattenedMaterial]] = {}
        self._rows: dict[tuple[str, str], list[VintageRow]] = {}

    # ── parameters ──────────────────────────────────────────────────────────

    def _param_basis(self, name: str) -> str | None:
        if self._table is None:
            return None
        p = self._table.parameters.get(name)
        return p.time_basis if p is not None else None

    def _param_varies(self, name: str) -> bool:
        """Only a keyframed parameter can differ between two years."""
        if self._table is None:
            return False
        p = self._table.parameters.get(name)
        return bool(p is not None and p.keyframes)

    def _engine(self, year: int) -> ParameterEngine | None:
        """One resolved engine per year, built on first use and reused."""
        if self._table is None:
            return self._fixed_engine
        eng = self._engines.get(year)
        if eng is None:
            eng = ParameterEngine(self._table, scenario=self._scenario, year=year)
            self._engines[year] = eng
        return eng

    @staticmethod
    def _year(basis: str, t: int, v: int) -> int:
        return t if basis == CALENDAR else v

    # ── detection ───────────────────────────────────────────────────────────

    def vintage_rows(self, archetype_id: str, scope: str) -> list[VintageRow]:
        """Rows in ``scope`` whose resolution at the vintage year can differ
        from the calendar year. Empty means the totals path is exact."""
        key = (archetype_id, scope)
        if key in self._rows:
            return self._rows[key]
        arc = self.archetypes[archetype_id]
        evo = self._apply_evolution(arc)
        rows: list[VintageRow] = []

        def walk(node: BOMNode, inherited: str, stage_name: str) -> None:
            basis = node.time_basis or inherited
            reasons: list[str] = []
            if basis == VINTAGE and evo and node.evolution is not None \
                    and node.evolution.method != "fixed":
                reasons.append(f"{node.evolution.method} evolution")
            names: Iterable[str] = ()
            if self._table is not None:
                refs = ParameterEngine.find_references(node.quantity_expression)
                names = sorted(refs | set(node.global_levers or []))
            for n in names:
                if (self._param_basis(n) or basis) == VINTAGE and self._param_varies(n):
                    reasons.append(f"keyframed parameter '{n}'")
            if reasons:
                rows.append(VintageRow(stage_name, node.name, ", ".join(reasons)))
            for c in node.children or []:
                walk(c, basis, stage_name)

        default = stage_default_basis(scope)
        for root in filter_roots_by_scope(arc.bom, scope):
            walk(root, default, root.name)
        self._rows[key] = rows
        return rows

    def in_play(self, archetype_id: str, scope: str) -> bool:
        """True when this (archetype, scope) needs the by-age path. Inflows
        never do: every unit there is age 0, so ``v == t``."""
        if scope == "inflows":
            return False
        return bool(self.vintage_rows(archetype_id, scope))

    # ── flatten ─────────────────────────────────────────────────────────────

    def flatten(self, archetype_id: str, scope: str, t: int, v: int) -> list[FlattenedMaterial]:
        """The stage-filtered flat BOM with each node resolved at its own year.

        Mirrors ``flatten_bom_for_year``'s cascade exactly (each node's
        resolved quantity multiplies its parent's), with the year chosen per
        node: evolution and levers at the node's basis year, each referenced
        parameter at its own basis year (else the node's).
        """
        key = (archetype_id, scope, int(t), int(v))
        cached = self._flats.get(key)
        if cached is not None:
            return cached
        arc = self.archetypes[archetype_id]
        evo = self._apply_evolution(arc)
        out: list[FlattenedMaterial] = []
        default = stage_default_basis(scope)
        for root in filter_roots_by_scope(arc.bom, scope):
            self._walk(root, default, int(t), int(v), evo, 1.0, [], out)
        self._flats[key] = out
        return out

    def _base_quantity(self, node: BOMNode, basis: str, t: int, v: int) -> float:
        expr = node.quantity_expression
        if not expr:
            return float(node.quantity or 0.0)
        eng = self._engine(self._year(basis, t, v))
        if eng is None:
            # No value source: the caller resolved the archetypes already.
            return float(node.quantity or 0.0)
        extra: dict[str, float] = {}
        for name in ParameterEngine.find_references(expr):
            pb = self._param_basis(name)
            if pb is not None and pb != basis:
                other = self._engine(self._year(pb, t, v))
                if other is not None and name in other.params:
                    extra[name] = other.params[name]
        return float(eng.resolve(expr, extra_vars=extra or None))

    def _lever_values(self, node: BOMNode, basis: str, t: int, v: int) -> dict[str, float] | None:
        levers = node.global_levers
        if not levers:
            return None
        if self._table is None and self._fixed is None:
            return None
        out: dict[str, float] = {}
        for name in levers:
            eng = self._engine(self._year(self._param_basis(name) or basis, t, v))
            if eng is not None and name in eng.params:
                out[name] = eng.params[name]
        return out

    def _walk(
        self, node: BOMNode, inherited: str, t: int, v: int, evo: bool,
        parent_q: float, path: list[str], out: list[FlattenedMaterial],
    ) -> None:
        basis = node.time_basis or inherited
        year = self._year(basis, t, v)
        q = self._base_quantity(node, basis, t, v)
        ev = node.evolution if evo else None
        n = node if (q == node.quantity and ev is node.evolution) else node.model_copy(
            update={"quantity": q, "evolution": ev})
        effective = parent_q * resolve_quantity(
            n, year, self._lever_values(node, basis, t, v), self._levers_in_play)
        if node.node_type == "material":
            out.append(FlattenedMaterial(
                node_id=node.id or "",
                name=node.name,
                quantity=effective,
                unit=node.unit,
                ecoinvent_activity=node.ecoinvent_activity,
                path=path + [node.name],
                quantity_expression=node.quantity_expression,
                uncertainty=node.uncertainty,
            ))
            return
        for child in node.children or []:
            self._walk(child, basis, t, v, evo, effective, path + [node.name], out)


def subsystem_vintage_warnings(
    resolver: TimeBasisResolver, subsystem_name: str, archetype_ids: Iterable[str],
    scopes: Iterable[str],
) -> list[str]:
    """One warning per row a dependent subsystem must resolve at the CALENDAR
    year although the rule says vintage. Dependent subsystems track no ages
    (outflows are ``max(0, -dS)``), so there is no vintage to resolve at; the
    row is computed at ``t`` and this says so rather than doing it silently."""
    out: list[str] = []
    for aid in sorted(set(archetype_ids)):
        if aid not in resolver.archetypes:
            continue
        arc = resolver.archetypes[aid]
        for scope in scopes:
            if scope == "inflows":
                continue
            for row in resolver.vintage_rows(aid, scope):
                out.append(
                    f"Subsystem '{subsystem_name}': row '{row.name}' (stage "
                    f"'{row.stage}', archetype '{arc.name}') resolves at the vintage "
                    f"year by the time-basis rule ({row.reason}), but a dependent "
                    f"subsystem tracks no ages, so it is resolved at the calendar "
                    f"year instead."
                )
    return out
