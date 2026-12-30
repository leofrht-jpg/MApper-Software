/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * Error and warning texts the assistant may see.
 *
 * The backend's own texts can name ecoinvent activities (a link that was not
 * found, a solver error with an activity key). They are read here only to pick
 * one of the fixed texts below. They are never passed on, logged or attached
 * to an error.
 */
export type ErrorKind =
  | 'closed' | 'timeout' | 'invalid_id' | 'input' | 'not_demo' | 'project_changed' | 'project_busy'
  | 'not_found' | 'not_finished' | 'failed' | 'fleet_run_active'

/** An error whose message is safe to show. Any other error gets a general text. */
export class MapperError extends Error {
  constructor(readonly kind: ErrorKind, message: string) {
    super(message)
  }
}

export const inputError = (message: string) => new MapperError('input', message)

export const UNEXPECTED = 'The MApper connector had an internal error. Nothing was changed in MApper.'

const BY_CODE: Record<string, string> = {
  unlinked_materials: 'Some materials in scope have no linked activity, so MApper refused the calculation. get_archetype shows which rows; the user can link them in LCA Architect.',
  unit_mismatch: 'A material has a unit that does not fit the activity it is linked to, so MApper refused the calculation. The user can correct it in LCA Architect.',
  biosphere_link: 'A material is linked to an elementary flow instead of an activity, so MApper refused the calculation. The user can correct it in LCA Architect.',
  validation_failed: 'A product has rows with links that are not valid, so MApper refused the calculation. The user can correct them in LCA Architect.',
  prospective_db_mismatch: 'Most linked activities were not found in the prospective database, so MApper refused the calculation. The user can generate it again in pLCA Developer from the same base database.',
}

const BY_TEXT: [RegExp, string][] = [
  [/unlinked material|No linked materials in this scope/, BY_CODE.unlinked_materials!],
  [/No cohort mappings set/, 'The cohorts of this fleet system are not mapped to products yet. The user can map them in MApper.'],
  [/No prospective databases found/, 'MApper has no prospective databases for that scenario. Use list_scenarios.'],
  [/superstructure database/, 'That is a superstructure database, and MApper cannot calculate with it.'],
  [/different DSM system/, 'The AESA configuration belongs to another fleet system than this run.'],
  [/is scaffolded but not yet/, 'MApper cannot calculate with the boundary set of this AESA configuration yet.'],
  [/CO2e\/GHG basis/, 'The carbon budget of this AESA configuration needs a CO2 to CO2e conversion that is not set.'],
  [/applies to single-product runs/, 'This AESA configuration uses the functional unit "per year", which is only for a product result, not for a fleet run.'],
  [/divides a whole-life impact/, 'This AESA configuration uses the functional unit "per year". It needs a product result whose stages declared per year were all given the same number of years, more than one.'],
  [/already divides by the lifetime/, 'This AESA configuration uses the functional unit "per year", but the product already divides by its lifetime. The user can choose "as computed" in the configuration.'],
  [/include cycle|includes archetype id|includes nested deeper/, 'This product includes another product that is missing or that includes it back. The user can correct it in LCA Architect.'],
  [/^Parameter resolution failed/, 'A quantity of this product uses a parameter expression that MApper could not calculate. The user can check the parameters in MApper.'],
]

/** The fixed text for a refusal or failure, from its code or its wording. */
function known(code: unknown, text: unknown): string | undefined {
  if (typeof code === 'string' && Object.hasOwn(BY_CODE, code)) return BY_CODE[code]
  if (typeof text !== 'string') return undefined
  // An item of a comparison carries its refusal as text: "{'error': 'unit_mismatch', ...".
  const inner = /^\{'error': '(\w+)'/.exec(text)?.[1]
  if (inner && Object.hasOwn(BY_CODE, inner)) return BY_CODE[inner]
  return BY_TEXT.find(([re]) => re.test(text))?.[1]
}

export function explainItemError(text: unknown): string {
  return known(undefined, text) ?? 'MApper could not calculate this product. Its own error text is not shown here because it may name ecoinvent activities.'
}

export function explainHttpError(status: number, body: unknown): MapperError {
  const detail = isRecord(body) ? body.detail : undefined
  const code = isRecord(detail) ? detail.error : undefined
  const text = isRecord(detail) ? detail.message : detail

  if (status === 409 && code === 'project_busy') {
    const change = isRecord(detail) && detail.running === 'project_change'
    return new MapperError('project_busy', change
      ? 'MApper is changing the project right now. Wait until it is done, then try again.'
      : 'MApper is busy with another calculation or project change. Wait until it is done, then try again.')
  }
  if (status === 409 && code === 'project_state_mismatch') {
    return new MapperError('project_changed', PROJECT_CHANGED)
  }
  if (status === 409) return new MapperError('failed', 'MApper refused the request because of a conflict. Try again.')
  if (status === 425) return new MapperError('not_finished', 'The run is not finished yet.')
  const specific = known(code, text)
  if (specific) return new MapperError('failed', specific)
  if (status === 404) return new MapperError('not_found', 'MApper did not find that item in the open project. Use one of the list tools.')
  if (status === 422 || status === 400) {
    return new MapperError('failed', 'MApper refused the request because an input is not valid for this project. Its own text is not shown here because it may name ecoinvent activities.')
  }
  return new MapperError('failed', 'The calculation or request failed inside MApper. The user can find the details in MApper, under Settings, Logs.')
}

export const PROJECT_CHANGED = 'The project open in MApper changed during this request, so no numbers are given. Call get_status and start again.'

const WARNINGS: [RegExp, string][] = [
  [/^MApper has no year on record for/, 'MApper has no year on record for the prospective database, so the quantities are used as entered.'],
  [/not found in this project; computing against source databases/, 'The prospective database was not found, so the result is the static one.'],
  [/^Coverage of partial authored activities could not be checked/, 'MApper could not check which indicators the activities written by the user leave out.'],
  [/excluded from calculation/, 'Some parts of a dependent subsystem are not mapped to a product and are left out of the result.'],
  [/dependent subsystem tracks no ages/, 'Some materials of a dependent subsystem use the calendar year, because that subsystem has no ages.'],
  [/have no age in the simulation result/, 'Some units of the fleet have no recorded age and use the calendar year.'],
]
const HIDDEN_WARNING = 'MApper gave a warning whose text is not shown here because it may name ecoinvent activities. The user can run the same calculation in MApper to read it.'

/** The backend's warnings as fixed texts, each once. */
export function explainWarnings(raw: unknown): string[] {
  if (!Array.isArray(raw)) return []
  return [...new Set(raw.map((w) => WARNINGS.find(([re]) => re.test(String(w)))?.[1] ?? HIDDEN_WARNING))]
}

export function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}
