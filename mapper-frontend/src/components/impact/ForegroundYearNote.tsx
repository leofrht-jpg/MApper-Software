/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { Diagnostic } from '../ui/Diagnostic'

/** What a result says about the year its archetype quantities were resolved at. */
export interface ForegroundYearInfo {
  archetype_name: string
  foreground_year?: number | null
  evolving_materials?: number | null
  compute_database?: string | null
}

const materials = (n: number) => `${n} material${n === 1 ? '' : 's'}`

/**
 * Next to a single-product result: the year the archetype's quantities were
 * resolved at, or one notice when the run had no year and some quantities
 * (learning rate, milestones, rebound) change over time. Nothing when no year
 * applies and nothing changes over time.
 */
export function ForegroundYearNote({ items, testId = 'foreground-year' }: {
  items: ForegroundYearInfo[]
  testId?: string
}) {
  const years = [...new Set(items.map((i) => i.foreground_year).filter((y): y is number => y != null))].sort((a, b) => a - b)
  const asEntered = items.filter((i) => i.foreground_year == null && (i.evolving_materials ?? 0) > 0)
  // A generated database that lost its registry entry: prospective, but no year.
  const yearless = asEntered.find((i) => (i.compute_database ?? '').includes('_premise_'))
  const total = asEntered.reduce((n, i) => n + (i.evolving_materials ?? 0), 0)
  const who = items.length === 1
    ? `This archetype has quantities that change over time (${materials(total)}).`
    : `Quantities change over time in ${asEntered.map((i) => `${i.archetype_name} (${materials(i.evolving_materials ?? 0)})`).join(', ')}.`

  return (
    <>
      {years.length > 0 && (
        <div data-testid={testId} style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
          Foreground quantities at {years.join(', ')}
        </div>
      )}
      {asEntered.length > 0 && (yearless ? (
        <Diagnostic
          code="foreground_year_unknown"
          data-testid={`${testId}-unknown`}
          message={`${who} MApper has no year on record for ${yearless.compute_database}, so the run uses the quantities as entered.`}
        />
      ) : (
        <Diagnostic
          code="foreground_as_entered"
          data-testid={`${testId}-as-entered`}
          params={{ value: materials(total), name: total === 1 ? 'changes' : 'change' }}
          message={`${who} A static run has no year, so it uses the quantities as entered. Run it in Prospective to apply them.`}
        />
      ))}
    </>
  )
}
