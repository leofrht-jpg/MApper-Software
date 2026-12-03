/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import type { RenamedFlow } from '../api/client'

/** The flows matched by UUID despite a different name or unit, as a CSV a reader can keep. */
export function renamedFlowsCsv(rows: RenamedFlow[]): string {
  const cell = (v: unknown) => `"${String(v ?? '').replace(/"/g, '""')}"`
  const head = ['code', 'categories', 'name in project', 'unit in project', 'name in release', 'unit in release']
  return [head.map(cell).join(','), ...rows.map((r) => [
    r.code, r.categories.join(' / '), r.name_in_project, r.unit_in_project, r.name_in_release, r.unit_in_release,
  ].map(cell).join(','))].join('\n') + '\n'
}
