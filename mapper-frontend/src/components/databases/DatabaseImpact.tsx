/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { useState } from 'react'
import { Trash2 } from 'lucide-react'
import { Button } from '../ui/Button'
import { Diagnostic } from '../ui/Diagnostic'
import { BrightwayWaitNote } from '../ui/BrightwayWaitNote'
import { confirmDialog } from '../ui/dialogs'
import {
  CodedHttpError,
  deleteDatabase,
  getDatabaseReferences,
  type DatabaseReferences,
} from '../../api/client'

const listStyle = {
  margin: '4px 0 0', paddingLeft: 18, maxHeight: 160, overflowY: 'auto' as const,
  fontSize: 'var(--text-xs)', color: 'var(--text-secondary)',
}

/** What deleting or replacing a database affects: the archetypes whose BOM rows link to
 * it (rows per archetype) and the databases derived from it. Shared by Delete database and
 * the import's Replace, so both warn about the same things. */
export function DatabaseImpactList({ refs }: { refs: DatabaseReferences }) {
  const rows = refs.archetypes.reduce((n, a) => n + a.rows, 0)
  return (
    <div data-testid="database-impact" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', fontSize: 'var(--text-sm)' }}>
      {refs.archetypes.length > 0 ? (
        <div>
          <div data-testid="database-impact-archetypes">
            {refs.archetypes.length} archetype{refs.archetypes.length === 1 ? '' : 's'} with {rows} BOM row{rows === 1 ? '' : 's'} linked to it:
          </div>
          <ul style={listStyle}>
            {refs.archetypes.map((a) => (
              <li key={a.id}>{a.name}: {a.rows} row{a.rows === 1 ? '' : 's'}</li>
            ))}
          </ul>
        </div>
      ) : (
        <div data-testid="database-impact-archetypes">No archetype links to it.</div>
      )}
      {refs.derived.length > 0 && (
        <div>
          <div data-testid="database-impact-derived">
            {refs.derived.length} database{refs.derived.length === 1 ? '' : 's'} derived from it:
          </div>
          <ul style={listStyle}>
            {refs.derived.map((d) => <li key={d} style={{ fontFamily: 'var(--font-mono)' }}>{d}</li>)}
          </ul>
        </div>
      )}
    </div>
  )
}

export interface ReplaceChoice {
  backup: boolean
  backupDir: string
}

/** The body of the Replace confirmation: what is affected, a backup recommendation, and the
 * "Back up the project first" option, on by default, with the folder it writes to. */
export function ReplaceConfirmBody({ refs, initial, onChange }: {
  refs: DatabaseReferences
  initial: ReplaceChoice
  onChange: (c: ReplaceChoice) => void
}) {
  const [choice, setChoice] = useState<ReplaceChoice>(initial)
  const update = (next: ReplaceChoice) => { setChoice(next); onChange(next) }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      <div style={{ fontSize: 'var(--text-sm)' }}>
        The database is deleted first, then imported again from the release. A backup is recommended.
      </div>
      <DatabaseImpactList refs={refs} />
      <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-sm)' }}>
        <input
          type="checkbox"
          data-testid="replace-backup"
          checked={choice.backup}
          onChange={(e) => update({ ...choice, backup: e.target.checked })}
        />
        Back up the project first
      </label>
      <div style={{ display: choice.backup ? 'block' : 'none' }}>
        <label htmlFor="replace-backup-dir" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
          Backup folder
        </label>
        <input
          id="replace-backup-dir"
          data-testid="replace-backup-dir"
          type="text"
          value={choice.backupDir}
          onChange={(e) => update({ ...choice, backupDir: e.target.value })}
          style={{
            width: '100%', height: 32, padding: '0 10px', marginTop: 4,
            backgroundColor: 'var(--bg-elevated)', border: '1px solid var(--border-default)',
            borderRadius: 'var(--radius-md)', color: 'var(--text-primary)',
            fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)',
          }}
        />
      </div>
    </div>
  )
}


/** Delete database, for any database including the base ecoinvent one. biosphere3 only when
 * it is the last database; an authored database keeps its own Delete. */
export function DeleteDatabaseControl({ database, onDeleted }: { database: string; onDeleted: () => void }) {
  const [busy, setBusy] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [refusal, setRefusal] = useState<{ code: string; message: string } | null>(null)

  const onDelete = async () => {
    setRefusal(null)
    setBusy(true)
    try {
      const refs = await getDatabaseReferences(database)
      if (refs.deletable === false) {
        setRefusal({ code: 'database_delete_refused', message: refs.refusal || `${database} cannot be deleted now.` })
        return
      }
      const ok = await confirmDialog({
        title: `Delete ${database}?`,
        body: (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <DatabaseImpactList refs={refs} />
            <div style={{ fontSize: 'var(--text-sm)' }}>
              This cannot be undone. Archetype rows linked to it stop resolving until it is imported again.
            </div>
          </div>
        ),
        confirmLabel: 'Delete database',
        destructive: true,
      })
      if (!ok) return
      setDeleting(true)
      await deleteDatabase(database)
      onDeleted()
    } catch (e) {
      if (e instanceof CodedHttpError) setRefusal({ code: e.code, message: e.message })
      else setRefusal({ code: 'database_delete_failed', message: e instanceof Error && e.message ? e.message : `Deleting ${database} failed.` })
    } finally {
      setBusy(false)
      setDeleting(false)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', alignItems: 'flex-start' }}>
      <Button variant="danger" size="sm" onClick={() => void onDelete()} disabled={busy} data-testid="database-delete">
        <Trash2 size={14} /> Delete database
      </Button>
      <BrightwayWaitNote op={deleting ? 'database delete' : null} />
      {refusal && (
        <Diagnostic
          code={refusal.code}
          severity="error"
          message={refusal.message}
          params={{ name: database }}
          data-testid="database-delete-error"
        />
      )}
    </div>
  )
}
