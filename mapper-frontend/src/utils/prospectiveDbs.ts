/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import type { ProspectiveDB } from '../api/client'

/** Tooltip on a superstructure (or year-less) premise database wherever a
 *  picker lists it disabled. One text for every picker. */
export const SUPERSTRUCTURE_DISABLED_TITLE = 'Superstructure databases are not year-resolvable for compute yet. Generate separate-mode databases for per-year comparison.'

/** True for a premise database a single-year compute can target: separate
 *  mode with a concrete year. premise reassigns every activity code in a
 *  superstructure export, so a BOM link never resolves into one and the run
 *  falls back to base ecoinvent. */
export function isYearResolvable(db: Pick<ProspectiveDB, 'mode' | 'year'>): boolean {
  return db.mode === 'separate' && typeof db.year === 'number'
}
