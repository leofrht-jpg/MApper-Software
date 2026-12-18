/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * Names for files made IN THE BROWSER (charts, the CSV activity selection,
 * slot data, renamed biosphere flows). The backend names everything it
 * produces; these are the only files it never sees.
 *
 * Kept apart from `exportName.ts` so the pure rule has no store import (the
 * store imports the API client, which imports the rule).
 */

import { useProjectStore } from '../stores/projectStore'
import { exportName, type ExportNameArgs } from './exportName'

/** The demo project's name; matches `DEMO_PROJECT_NAME` in the backend. */
export const DEMO_PROJECT_NAME = 'MApper demo (synthetic data)'

export function currentProjectIsDemo(): boolean {
  return (useProjectStore.getState().currentProject ?? '').trim() === DEMO_PROJECT_NAME
}

/** {@link exportName} with the `DEMO_` field set from the current project. */
export function browserExportName(args: Omit<ExportNameArgs, 'demo'>): string {
  return exportName({ ...args, demo: currentProjectIsDemo() })
}
