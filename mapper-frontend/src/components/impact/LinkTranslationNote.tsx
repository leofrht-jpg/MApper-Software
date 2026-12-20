/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { Diagnostic } from '../ui/Diagnostic'
import type { LinkFallback, LinkTranslationSummary } from '../../api/client'

const REASON: Record<LinkFallback['reason'], string> = {
  missing: 'not in the prospective database',
  ambiguous: 'several matches in the prospective database',
  unit_mismatch: 'the match has a different unit',
}

/** Totals over one or more prospective databases (one per year). */
export function linkFallbackTotals(summaries: LinkTranslationSummary[] | null | undefined) {
  const list = (summaries ?? []).filter((s) => s.fell_back > 0)
  if (list.length === 0) return null
  return {
    fellBack: list.reduce((n, s) => n + s.fell_back, 0),
    linked: list.reduce((n, s) => n + s.linked, 0),
    base: list.find((s) => s.base_database)?.base_database ?? 'the base database',
    list,
  }
}

/**
 * One line when some linked activities were not found in the prospective
 * database and stayed on the base: "12 of 40 linked activities fell back to
 * ecoinvent-3.12-cutoff; results static", with each activity and the reason
 * behind Details. Nothing when every link was found (by code or by name,
 * reference product and location: both are normal).
 */
export function LinkTranslationNote({
  summaries,
  testId = 'link-translation-note',
}: {
  summaries: LinkTranslationSummary[] | null | undefined
  testId?: string
}) {
  const totals = linkFallbackTotals(summaries)
  if (!totals) return null
  const several = totals.list.length > 1
  return (
    <Diagnostic
      code="prospective_links_fell_back"
      data-testid={testId}
      params={{ value: totals.fellBack, count: totals.linked, name: totals.base }}
      message={
        several
          ? `Across ${totals.list.length} prospective databases, these linked activities kept the base database, so their part of the result is static:`
          : `These linked activities kept the base database, so their part of the result is static:`
      }
    >
      <div data-testid={`${testId}-list`} style={{ marginTop: 4, display: 'flex', flexDirection: 'column', gap: 4 }}>
        {totals.list.map((s) => (
          <div key={s.database}>
            {several && <div style={{ fontWeight: 600 }}>{s.database}: {s.fell_back} of {s.linked}</div>}
            <ul style={{ margin: 0, paddingLeft: 16 }}>
              {s.fallbacks.map((f) => (
                <li key={`${f.database}/${f.code}`}>
                  {f.name || f.code}{f.location ? ` (${f.location})` : ''}: {REASON[f.reason] ?? f.reason}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </Diagnostic>
  )
}

/** A prospective run refused because its database does not match the base. */
export function ProspectiveMismatchNote({ message, base, testId = 'prospective-mismatch' }: {
  message: string
  base?: string | null
  testId?: string
}) {
  return (
    <Diagnostic
      code="prospective_db_mismatch"
      severity="error"
      data-testid={testId}
      params={{ name: base || 'its base database' }}
      message={message}
    />
  )
}
