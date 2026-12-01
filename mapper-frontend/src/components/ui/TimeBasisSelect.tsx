/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import type { TimeBasis } from '../../api/client'

/** The fleet time-basis rule's stage defaults, mirrored from the backend
 *  (`mapper/core/time_basis.py::STAGE_DEFAULT_BASIS`). Inflows are vintage,
 *  which equals calendar at age 0. */
export const STAGE_DEFAULT_BASIS: Record<'inflows' | 'stock' | 'outflows', TimeBasis> = {
  inflows: 'vintage',
  stock: 'calendar',
  outflows: 'vintage',
}

export const TIME_BASIS_HELP =
  'Fleet runs only. Calendar resolves at the simulation year; vintage at the year the unit ' +
  'was built (year minus age). Applies to evolution, global levers and parameters without a ' +
  'basis of their own, and is inherited by child rows. With nothing set, Manufacturing and ' +
  'End of Life use vintage and Use Phase / Maintenance use calendar. The background database ' +
  'always follows the calendar year.'

interface Props {
  value: TimeBasis | null | undefined
  /** What "Inherit" resolves to here, shown read-only in the Inherit option.
   *  null when it cannot be known from this row alone. */
  inherited: TimeBasis | null
  /** Text after "Inherit" when `inherited` is null. */
  inheritedNote?: string
  onChange: (next: TimeBasis | null) => void
  'data-testid'?: string
  title?: string
}

/** Calendar / Vintage / Inherit, with the effective basis shown when inherited. */
export function TimeBasisSelect({
  value, inherited, inheritedNote, onChange, 'data-testid': testId = 'time-basis-select', title,
}: Props) {
  const inheritLabel = inherited ? `Inherit (${inherited})` : `Inherit${inheritedNote ? ` (${inheritedNote})` : ''}`
  const effective = value ?? inherited
  return (
    <select
      data-testid={testId}
      data-effective={effective ?? ''}
      aria-label="Time basis"
      title={title ?? TIME_BASIS_HELP}
      value={value ?? ''}
      onChange={(e) => onChange((e.target.value || null) as TimeBasis | null)}
      style={{
        height: 22, padding: '0 6px', fontSize: 10,
        backgroundColor: 'transparent',
        border: `1px solid ${value ? 'var(--mod-plca)' : 'var(--border-default)'}`,
        borderRadius: 'var(--radius-sm)',
        color: value ? 'var(--mod-plca)' : 'var(--text-tertiary)',
        cursor: 'pointer', outline: 'none',
      }}
    >
      <option value="">{inheritLabel}</option>
      <option value="calendar">Calendar</option>
      <option value="vintage">Vintage</option>
    </select>
  )
}
