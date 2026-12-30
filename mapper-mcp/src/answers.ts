/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * What an answer may contain. Every answer is built here field by field; a
 * backend response is never passed on. Left out on purpose: activity codes,
 * names and locations, exchanges, contribution trees, the list of link
 * fallbacks (only their number), and the backend's own texts.
 */
import { explainWarnings, isRecord } from './messages.ts'
import type { OpenProject } from './project.ts'
import { type Amounts, basisText, type Stage } from './stages.ts'

type Rec = Record<string, unknown>
export const list = (v: unknown): Rec[] => (Array.isArray(v) ? v.filter(isRecord) : [])
export const text = (v: unknown): string | null => (typeof v === 'string' ? v : null)
export const num = (v: unknown): number | null => (typeof v === 'number' ? v : null)
export const texts = (v: unknown): string[] => (Array.isArray(v) ? v.filter((s): s is string => typeof s === 'string') : [])
const methodKey = (v: unknown): string => JSON.stringify(texts(v))

export const NOT_RECORDED = 'not recorded'
const MATERIALS_SHOWN = 15

/** On every answer with numbers. */
export function projectBasis(project: OpenProject): Rec {
  return {
    project: project.name,
    ...(project.demo ? { data_notice: 'The data of the demo project is fictional. These results are not a valid assessment.' } : {}),
  }
}

// ── lists ────────────────────────────────────────────────────────────────────

export function archetypeRow(a: Rec): Rec {
  const basis = isRecord(a.stage_basis) ? a.stage_basis : {}
  const annual = isRecord(a.stage_annual) ? a.stage_annual : {}
  return {
    id: text(a.id),
    name: text(a.name),
    category: text(a.category),
    folder: text(a.folder),
    stages: texts(a.stages).map((name) => ({
      name, basis: basisText({ name, basis: text(basis[name]), scope: null, annual: annual[name] === true }),
    })),
    materials: num(a.material_count),
    materials_not_linked: num(a.unlinked_count),
    materials_changing_over_time: num(a.evolving_materials),
    included_products: num(a.includes_count),
  }
}

function materialRows(nodes: unknown, path: string[]): Rec[] {
  return list(nodes).flatMap((n): Rec[] => {
    // With an expression, the stored quantity is only a placeholder.
    const expression = text(n.quantity_expression)
    const own = { quantity: expression ? null : num(n.quantity), ...(expression ? { expression } : {}), unit: text(n.unit) }
    if (n.node_type !== 'material') {
      const name = text(n.name) ?? ''
      const factor = expression || n.quantity !== 1 ? [{ component: [...path, name].join(' / '), ...own }] : []
      return [...factor, ...materialRows(n.children, [...path, name])]
    }
    return [{
      material: text(n.name),
      ...(path.length ? { component: path.join(' / ') } : {}),
      ...own,
      linked: isRecord(n.ecoinvent_activity),
      ...(isRecord(n.evolution) && n.evolution.method !== 'fixed' ? { changes_over_time: true } : {}),
    }]
  })
}

export function archetypeDetail(a: Rec, stages: Stage[], names: Map<string, string>): Rec {
  const rows = list(a.bom).map((root, i) => ({
    stage: text(root.name),
    basis: basisText(stages[i]),
    counted_in: stages[i]?.scope ?? 'from the stage name',
    rows: [
      ...(root.quantity_expression || root.quantity !== 1 ? materialRows([{ ...root, children: [] }], []) : []),
      ...materialRows(root.children, []),
    ],
  }))
  return {
    id: text(a.id),
    name: text(a.name),
    category: text(a.category),
    note: 'Quantities are per parent component: a component quantity multiplies the materials in it.',
    stages: rows,
    materials_not_linked: rows.flatMap((s) => s.rows.filter((r) => r.linked === false).map((r) => ({ stage: s.stage, material: r.material }))),
    included_products: list(a.includes).map((inc) => ({
      id: text(inc.archetype_id),
      name: names.get(String(inc.archetype_id)) ?? 'missing',
      ...(text(inc.quantity_expression) ? { expression: text(inc.quantity_expression) } : { quantity: num(inc.quantity) }),
    })),
  }
}

export function methodTuples(families: unknown): string[][] {
  return list(families).flatMap((f) => list(f.categories).flatMap((c) => list(c.indicators).map((i) => texts(i.tuple))))
}

export interface ProspectiveDatabase { name: string; base_db: string; iam: string; ssp: string; year: number }

/** Without superstructure databases: a calculation refuses them. */
export function prospectiveDatabases(raw: unknown): ProspectiveDatabase[] {
  return list(raw)
    .filter((d) => d.mode !== 'superstructure' && typeof d.year === 'number')
    .map((d) => ({ name: String(d.name), base_db: String(d.base_db), iam: String(d.iam), ssp: String(d.ssp), year: d.year as number }))
}

// ── results ──────────────────────────────────────────────────────────────────

/** Only the number of links that stayed on the base database, never which. */
function linkWarnings(translation: unknown): string[] {
  const count = list(translation).reduce((n, t) => n + (num(t.fell_back) ?? 0), 0)
  return count ? [`${count} linked activities were not found in a prospective database and use the base database, so that part of the result is static.`] : []
}

function coverageGaps(raw: unknown, extra?: (g: Rec) => Rec): unknown {
  if (!Array.isArray(raw)) return NOT_RECORDED
  const seen = new Map<string, Rec>()
  for (const g of list(raw)) {
    const row = {
      method: texts(g.method),
      ...extra?.(g),
      reason: g.kind === 'not_declared'
        ? 'an activity written by the user is partial and not declared complete for this indicator'
        : 'an activity written by the user is partial and has no flow for this indicator, so its part is unknown, not zero',
    }
    seen.set(JSON.stringify(row), row)
  }
  return [...seen.values()]
}

export function parameterCase(name: string | undefined | null): string {
  return name || 'Base'
}

function foreground(result: Rec): Rec {
  const year = num(result.foreground_year)
  const evolving = num(result.evolving_materials)
  return {
    foreground_year: year,
    ...(year === null && evolving ? { foreground_note: `Quantities as entered: the run has no year, and ${evolving} materials change over time.` } : {}),
  }
}

/** One product result: its basis and its scores. */
export function productAnswer(result: Rec, stages: Stage[], amounts: Amounts): { basis: Rec; rest: Rec } {
  const breakdown = new Map(list(result.stage_breakdown).map((b) => [methodKey(b.method), b.by_stage]))
  return {
    basis: {
      product: text(result.archetype_name),
      scope: text(result.scope),
      stage_amounts: Object.entries(amounts).map(([stage, amount]) => ({
        stage, amount, basis: stages.find((s) => s.name === stage)?.basis ?? 'not declared',
      })),
      ...(isRecord(result.basis_amounts)
        ? { included_stage_amounts: { per_unit: num(result.basis_amounts.per_unit), per_year: num(result.basis_amounts.per_year) } } : {}),
      databases: Array.isArray(result.databases_used) ? texts(result.databases_used) : NOT_RECORDED,
      prospective_database: text(result.compute_database),
      parameter_case: parameterCase(text(result.parameter_scenario)),
      ...foreground(result),
      mapper_version: text(result.mapper_version) ?? NOT_RECORDED,
      calculated_at: text(result.computed_at) ?? NOT_RECORDED,
    },
    rest: {
      results: list(result.results).map((r) => {
        const by = breakdown.get(methodKey(r.method))
        const materials = list(r.contributions)
        const others = materials.slice(MATERIALS_SHOWN)
        return {
          method: texts(r.method),
          score: num(r.score),
          unit: text(r.unit),
          ...(isRecord(by) ? { by_stage: Object.entries(by).map(([stage, score]) => ({ stage, score: num(score) })) } : {}),
          by_material: materials.slice(0, MATERIALS_SHOWN).map((m) => ({
            material: text(m.name), stage: text(m.stage), quantity: num(m.quantity), quantity_unit: text(m.unit), score: num(m.impact),
          })),
          ...(others.length ? { other_materials: { count: others.length, score: others.reduce((s, m) => s + (num(m.impact) ?? 0), 0) } } : {}),
        }
      }),
      warnings: [...linkWarnings(result.link_translation), ...explainWarnings(result.warnings)],
      coverage_gaps: coverageGaps(result.coverage_gaps),
    },
  }
}

/** Sum the years of `impact_by_material` or `impact_by_cohort`, largest first. */
function totals(years: Rec[], field: string, systemId: string, label: (key: string) => string): Rec[] {
  const sums = new Map<string, number>()
  for (const y of years) {
    for (const [k, v] of Object.entries(isRecord(y[field]) ? y[field] : {})) sums.set(k, (sums.get(k) ?? 0) + (num(v) ?? 0))
  }
  // With subsystems every key starts with its owner's id, which is not a name.
  const owned = [...sums.keys()].some((k) => k.startsWith(`${systemId}::`))
  return [...sums].map(([k, score]) => ({ name: label(owned ? k.slice(k.indexOf('::') + 2) : k), score }))
    .sort((a, b) => Math.abs(b.score) - Math.abs(a.score))
}

export function fleetAnswer(result: Rec): { recorded: Rec; rest: Rec } {
  const meta = isRecord(result.meta) ? result.meta : {}
  const systemId = String(meta.mfa_system_id ?? '')
  return {
    recorded: {
      mapper_version: text(result.mapper_version) ?? NOT_RECORDED,
      calculated_at: text(result.computed_at) ?? NOT_RECORDED,
    },
    rest: {
      results: list(result.results).map((r) => {
        const years = list(r.years)
        const materials = totals(years, 'impact_by_material', systemId, (k) => k)
        const others = materials.slice(MATERIALS_SHOWN)
        return {
          method: texts(r.method),
          unit: text(r.unit),
          total_over_years: isRecord(r.summary) ? num(r.summary.total_impact) : null,
          by_year: years.map((y) => ({ year: num(y.year), score: num(y.total_impact) })),
          by_cohort_over_years: totals(years, 'impact_by_cohort', systemId, (k) => k.replaceAll('|', ' ')),
          by_material_over_years: materials.slice(0, MATERIALS_SHOWN),
          ...(others.length ? { other_materials: { count: others.length, score: others.reduce((s, m) => s + (m.score as number), 0) } } : {}),
          stages_counted: texts(r.stages_included),
        }
      }),
      warnings: [...linkWarnings(meta.link_translation), ...explainWarnings(meta.warnings)],
      coverage_gaps: coverageGaps(result.coverage_gaps),
    },
  }
}

// ── AESA ─────────────────────────────────────────────────────────────────────

export function configurationRow(c: Rec): Rec {
  return {
    id: text(c.id),
    name: text(c.name),
    fleet_system_id: text(c.mfa_system_id),
    boundary_set: text(c.boundary_set_id),
    functional_unit: c.impact_basis === 'per_year' ? 'per year' : 'as computed',
  }
}

const IMPACT_SOURCES: Record<string, string> = {
  single_product_static: 'one product, static background',
  single_product_prospective: 'one product, prospective background',
  fleet_static: 'fleet, static background',
  fleet_projected: 'fleet, prospective background',
}

/** Ratios for `years`, or for the first and last year; the zone counts cover every year. */
export function aesaAnswer(result: Rec, years?: number[]): { recorded: Rec; rest: Rec } {
  const rows = list(result.results)
  const all = [...new Set(rows.map((r) => num(r.year)).filter((y) => y !== null))].sort((a, b) => a - b)
  const shown = years?.length ? years : [...new Set([all[0], all.at(-1)])]
  return {
    recorded: {
      impact_source: IMPACT_SOURCES[String(result.impact_source)] ?? NOT_RECORDED,
      functional_unit: result.impact_basis === 'per_year' ? 'per year' : 'as computed',
      lifetime_years: num(result.lifetime_years),
    },
    rest: {
      years_available: all,
      ratio_note: 'A sustainability ratio above 1 exceeds the share of the planetary boundary. A null ratio means that no share is left, so the boundary is exceeded.',
      ratios: rows.filter((r) => shown.includes(num(r.year) ?? undefined)).map((r) => ({
        year: num(r.year),
        category: text(r.pb_name),
        ratio: num(r.sr),
        zone: text(r.zone),
        impact: num(r.impact),
        allowed_share: num(r.allocated_sos),
        unit: text(r.unit),
        sharing_principle: text(r.sharing_principle),
      })),
      zones_by_year: list(result.summary_by_year).map((s) => ({
        year: num(s.year), safe: num(s.safe), zone_of_uncertainty: num(s.zone_of_uncertainty), high_risk: num(s.high_risk), assessed: num(s.total_assessed),
      })),
      categories_without_a_method: texts(result.missing_categories),
      coverage_gaps: coverageGaps(result.coverage_gaps),
    },
  }
}
