/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * Stage amounts. The backend uses 1 for every stage that is not given, so a use
 * phase declared per year would count one year. Every stage in scope must have
 * an amount here, and the amounts MApper says it used are checked afterwards.
 */
import type { Request } from './api.ts'
import { inputError, isRecord } from './messages.ts'

export type Scope = 'all' | 'inflows' | 'stock' | 'outflows'

export interface Stage {
  name: string
  basis: string | null
  scope: string | null
  annual: boolean
}

export type Amounts = Record<string, number>
/** Amounts for the stages of included products whose basis differs from the stage they sit in. */
export type IncludedAmounts = { per_unit: number; per_year: number }

export function stagesOf(archetype: unknown): Stage[] {
  const bom = isRecord(archetype) && Array.isArray(archetype.bom) ? archetype.bom : []
  return bom.filter(isRecord).map((root) => ({
    name: String(root.name),
    basis: root.basis === 'per_unit' || root.basis === 'per_year' ? root.basis : null,
    scope: typeof root.scope === 'string' ? root.scope : null,
    annual: root.is_annual === true,
  }))
}

export function basisText(stage: Stage | undefined): string {
  if (!stage) return 'comes from an included product'
  if (stage.basis === 'per_unit') return 'declared per unit: the whole-life amount of one product, normally 1'
  if (stage.basis === 'per_year') return 'declared per year: give the number of years'
  return stage.annual
    ? 'basis not declared, but the fleet counts it every year, so it is probably one year: ask the user'
    : 'basis not declared: ask the user what the quantities stand for'
}

function missingError(product: string, missing: string[], stages: Stage[]) {
  const list = missing.map((name) => `"${name}" (${basisText(stages.find((s) => s.name === name))})`).join('; ')
  return inputError(`Give an amount for every stage in scope of "${product}". Missing: ${list}. No number is given, because MApper would silently use 1.`)
}

export interface CheckedProduct {
  id: string
  name: string
  stages: Stage[]
  amounts: Amounts
}

/** Checks before the calculation: every stage known to be in scope has an amount. */
export async function checkAmounts(
  request: Request, id: string, scope: Scope, amounts: Amounts, included?: IncludedAmounts, comparing = false,
): Promise<CheckedProduct> {
  const archetype = await request('GET /api/bom/archetypes/{id}', { id })
  const name = isRecord(archetype) ? String(archetype.name) : id
  const stages = stagesOf(archetype)
  const inside = (s: Stage) => scope === 'all' || s.scope === scope
  const missing = stages.filter((s) => inside(s) && !Object.hasOwn(amounts, s.name)).map((s) => s.name)
  if (missing.length) throw missingError(name, missing, stages)

  const nested = await includedStages(request, archetype)
  if (!nested.length) refuseUnknown(name, amounts, stages.map((s) => s.name))

  // The rows of an included product sit inside a stage of this one and take its
  // amount. That is wrong when the two are declared on a different basis.
  const allExplicit = stages.every((s) => s.scope)
  const differs = nested.some((n) => {
    if (!n.basis || (scope !== 'all' && n.scope && n.scope !== scope)) return false
    if (!n.scope || !allExplicit) return true
    const host = stages.find((s) => s.scope === n.scope)
    return host !== undefined && host.basis !== n.basis
  })
  if (differs && comparing) {
    throw inputError(`"${name}" includes another product whose stages may be declared on a different basis, and a comparison cannot give them their own amount. Use calculate_product for each product instead.`)
  }
  if (differs && !included) {
    throw inputError(`"${name}" includes another product whose stages may be declared on a different basis. Also give included_stage_amounts: per_unit (normally 1) and per_year (the number of years).`)
  }
  return { id, name, stages, amounts }
}

/** Checks after it: MApper used exactly the amounts that were given. */
export function checkUsedAmounts(product: CheckedProduct, used: unknown): Amounts {
  const entries = isRecord(used) ? Object.entries(used) : []
  const missing = entries.map(([k]) => k).filter((k) => !Object.hasOwn(product.amounts, k))
  if (missing.length || !entries.length) {
    throw missingError(product.name, missing.length ? missing : product.stages.map((s) => s.name), product.stages)
  }
  refuseUnknown(product.name, product.amounts, [...entries.map(([k]) => k), ...product.stages.map((s) => s.name)])
  for (const [k, v] of entries) {
    if (v !== product.amounts[k]) throw inputError(`MApper did not use the amount given for the stage "${k}", so no number is given.`)
  }
  return Object.fromEntries(entries.map(([k]) => [k, product.amounts[k]!]))
}

function refuseUnknown(product: string, amounts: Amounts, known: string[]): void {
  const unknown = Object.keys(amounts).filter((k) => !known.includes(k))
  if (!unknown.length) return
  throw inputError(`"${product}" has no stage named ${unknown.map((u) => `"${u}"`).join(', ')}. Its stages are: ${known.map((k) => `"${k}"`).join(', ')}.`)
}

async function includedStages(request: Request, archetype: unknown, seen = new Set<string>()): Promise<Stage[]> {
  const includes = isRecord(archetype) && Array.isArray(archetype.includes) ? archetype.includes : []
  const out: Stage[] = []
  for (const inc of includes.filter(isRecord)) {
    const id = String(inc.archetype_id)
    if (seen.has(id)) continue
    seen.add(id)
    const child = await request('GET /api/bom/archetypes/{id}', { id })
    out.push(...stagesOf(child), ...await includedStages(request, child, seen))
  }
  return out
}

/**
 * The years an AESA configuration on the functional unit "per year" divides by:
 * the amount given to every stage declared per year, when it is one number.
 */
export function yearsMeta(stages: Stage[], amounts: Amounts): Record<string, unknown> | undefined {
  const years = new Set(stages.filter((s) => s.basis === 'per_year' && Object.hasOwn(amounts, s.name)).map((s) => amounts[s.name]!))
  if (years.size !== 1) return undefined
  const [n] = years
  return n === 1 ? { preset: '1year', amounts } : { preset: 'custom', lifetime: n, amounts }
}
