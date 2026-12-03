/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { confirmDialog } from '../ui/dialogs'
import type { DatabaseReferences } from '../../api/client'
import { ReplaceConfirmBody, type ReplaceChoice } from './DatabaseImpact'

/** The folder a backup goes to unless the user types another. The backend expands `~`. */
export const DEFAULT_BACKUP_DIR = '~/Downloads'

/** Ask, with the affected archetypes and derived databases listed, before replacing an
 * existing database. Resolves to the choice, or null when the user cancels. */
export async function confirmReplace(refs: DatabaseReferences): Promise<ReplaceChoice | null> {
  let choice: ReplaceChoice = { backup: true, backupDir: DEFAULT_BACKUP_DIR }
  const ok = await confirmDialog({
    title: `Replace ${refs.database}?`,
    body: <ReplaceConfirmBody refs={refs} initial={choice} onChange={(c) => { choice = c }} />,
    confirmLabel: 'Replace existing database',
    destructive: true,
  })
  return ok ? choice : null
}
