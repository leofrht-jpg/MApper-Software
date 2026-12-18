/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, act, within, waitFor } from '@testing-library/react'
import { ImportWizard } from '../src/components/ImportWizard'
import { DeleteDatabaseControl } from '../src/components/databases/DatabaseImpact'
import { DialogHost, __resetDialogsForTests } from '../src/components/ui/dialogs'
import { CodedHttpError, type DatabaseReferences } from '../src/api/client'
import { renamedFlowsCsv } from '../src/utils/renamedFlowsCsv'

// An ecoinvent import never overwrites an existing database silently (the overwrite
// wiped a database on bw2data 3.6.6): the start is refused with `database_exists`, and
// Replace asks first, naming the database, the archetypes linked to it (rows each) and
// the databases derived from it, with "Back up the project first" on by default.

type Cb = { onMessage: (m: Record<string, unknown>) => void }

const REFS: DatabaseReferences = {
  database: 'ecoinvent-3.10-cutoff',
  archetypes: [{ id: 'a1', name: 'FH vehicle', rows: 60 }, { id: 'a2', name: 'Charger', rows: 8 }],
  derived: ['ecoinvent-3.10-cutoff_premise_remind_ssp2-base_2030'],
  deletable: true,
  refusal: null,
}

const m = vi.hoisted(() => ({
  start: vi.fn(),
  summary: vi.fn(),
  refs: vi.fn(),
  del: vi.fn(),
  download: vi.fn(),
  sockets: [] as unknown[],
}))

vi.mock('../src/api/client', async () => {
  const actual = await vi.importActual<typeof import('../src/api/client')>('../src/api/client')
  return {
    ...actual,
    browseEcoinventFolder: vi.fn(async (p: string) => ({ valid: true, spold_count: 3, path: p, message: 'ok' })),
    startEcoinventLocalImport: m.start,
    getEcoinventImportSummary: m.summary,
    getTaskState: vi.fn(async () => null),
    getDatabaseReferences: m.refs,
    deleteDatabase: m.del,
    connectToTask: vi.fn((_p: string, onMessage: Cb['onMessage']) => {
      const s = { onMessage, readyState: 1, close: vi.fn() }
      m.sockets.push(s)
      return s as unknown as WebSocket
    }),
  }
})
vi.mock('../src/utils/download', () => ({ downloadBlob: m.download }))
vi.mock('../src/stores/projectStore', () => {
  const state = { fetchDatabases: vi.fn(), currentProject: 'p', databases: [] }
  const useProjectStore = Object.assign(() => state, { getState: () => state, subscribe: () => () => {} })
  return { useProjectStore }
})

const sock = () => m.sockets[m.sockets.length - 1] as Cb

async function startImport() {
  render(<><ImportWizard onClose={() => {}} /><DialogHost /></>)
  fireEvent.click(screen.getAllByText('Import from local files')[0])
  fireEvent.change(screen.getByPlaceholderText(/datasets$/), { target: { value: '/x/ecoinvent 3.10_cutoff_ecoSpold02/datasets' } })
  await act(async () => { fireEvent.click(screen.getByText('Verify')) })
  await act(async () => { fireEvent.click(screen.getByText('Continue')) })
  await act(async () => { fireEvent.click(screen.getByText(/^Import 3 datasets$/)) })
}

const exists = () => new CodedHttpError(409, 'database_exists', 'A database named ... already exists', { ...REFS })

describe('import: an existing database is never overwritten silently', () => {
  beforeEach(() => {
    __resetDialogsForTests()
    m.start.mockReset(); m.summary.mockReset(); m.download.mockReset(); m.sockets.length = 0
    m.summary.mockRejectedValue(new Error('no summary'))
  })
  afterEach(() => cleanup())

  it('a refused start shows the existing name and offers Replace; nothing else starts', async () => {
    m.start.mockRejectedValueOnce(exists())
    await startImport()
    const panel = screen.getByTestId('import-database-exists')
    expect(panel.textContent).toContain('Database ecoinvent-3.10-cutoff already exists')
    expect(m.start).toHaveBeenCalledTimes(1)
    expect(m.start.mock.calls[0][2]).toBeUndefined()           // the first attempt never asks to replace
    expect(m.sockets).toHaveLength(0)
  })

  it('Replace confirms with the database, its archetypes (rows each), derived databases, and a backup on by default', async () => {
    m.start.mockRejectedValueOnce(exists()).mockResolvedValueOnce({ task_id: 't2', status: 'started' })
    await startImport()
    await act(async () => { fireEvent.click(screen.getByTestId('import-replace')) })
    const dialog = screen.getByRole('alertdialog')
    expect(dialog.textContent).toContain('Replace ecoinvent-3.10-cutoff?')
    expect(dialog.textContent).toContain('FH vehicle: 60 rows')
    expect(dialog.textContent).toContain('Charger: 8 rows')
    expect(dialog.textContent).toContain('2 archetypes with 68 BOM rows')
    expect(dialog.textContent).toContain('ecoinvent-3.10-cutoff_premise_remind_ssp2-base_2030')
    expect(dialog.textContent).toContain('A backup is recommended')
    expect((within(dialog).getByTestId('replace-backup') as HTMLInputElement).checked).toBe(true)
    fireEvent.change(within(dialog).getByTestId('replace-backup-dir'), { target: { value: '/Volumes/Backup' } })
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Replace existing database' })) })
    expect(m.start).toHaveBeenCalledTimes(2)
    expect(m.start.mock.calls[1][2]).toEqual({ replaceExisting: true, backupDir: '/Volumes/Backup' })
  })

  it('unticking the backup sends no backup folder; cancelling sends nothing', async () => {
    m.start.mockRejectedValueOnce(exists()).mockRejectedValueOnce(exists()).mockResolvedValueOnce({ task_id: 't', status: 'started' })
    await startImport()
    await act(async () => { fireEvent.click(screen.getByTestId('import-replace')) })
    await act(async () => { fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' })) })
    expect(m.start).toHaveBeenCalledTimes(1)

    await act(async () => { fireEvent.click(screen.getByTestId('import-replace')) })
    const dialog = screen.getByRole('alertdialog')
    fireEvent.click(within(dialog).getByTestId('replace-backup'))
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Replace existing database' })) })
    expect(m.start.mock.calls[1][2]).toEqual({ replaceExisting: true, backupDir: null })
  })

  it('a replace that fails after its delete says so, keyed on the result code', async () => {
    m.start.mockRejectedValueOnce(exists()).mockResolvedValueOnce({ task_id: 't2', status: 'started' })
    const msg = "The existing database 'ecoinvent-3.10-cutoff' was deleted, and the import then failed: disk full. " +
      "The project no longer has 'ecoinvent-3.10-cutoff'. The backup made before the delete is /b/x.tar.gz; restore it with bw2io.restore_project_directory."
    m.summary.mockResolvedValue({ error: 'import_failed_after_delete', message: msg, backup: '/b/x.tar.gz' })
    await startImport()
    await act(async () => { fireEvent.click(screen.getByTestId('import-replace')) })
    await act(async () => { fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Replace existing database' })) })
    await act(async () => { sock().onMessage({ step: 'error', progress: 0.5, message: msg, error: msg }) })
    await waitFor(() => expect(screen.getByTestId('import-error').textContent).toContain('ecoinvent-3.10-cutoff was deleted and the import failed'))
    expect(screen.getByTestId('import-error').textContent).toContain('/b/x.tar.gz')
  })

  it('the done step reports flows matched despite a new name, with a downloadable list', async () => {
    m.start.mockResolvedValueOnce({ task_id: 't', status: 'started' })
    m.summary.mockResolvedValue({
      coverage_checked: true, flows_added: 81, exchanges_found: 10, dropped_by_design: 0, exchanges_linked: 10,
      exchanges_dropped: 0, exchanges_stored: 10, warning: '', message: '81 flows added.', flows_renamed: 2,
      renamed_flows: [
        { code: 'c1', categories: ['air'], name_in_project: '2-Propanol', unit_in_project: 'kilogram', name_in_release: 'Isopropanol', unit_in_release: 'kilogram' },
        { code: 'c2', categories: ['water', 'ocean'], name_in_project: 'Manganese-55', unit_in_project: 'kilo Becquerel', name_in_release: 'Manganese', unit_in_release: 'kilogram' },
      ],
    })
    await startImport()
    await act(async () => { sock().onMessage({ step: 'done', progress: 1, message: 'imported' }) })
    await waitFor(() => expect(screen.getByTestId('import-renamed-flows').textContent).toContain('2 flows matched by UUID'))
    fireEvent.click(screen.getByTestId('import-renamed-flows-download'))
    expect(m.download).toHaveBeenCalledTimes(1)
    const [blob, name] = m.download.mock.calls[0]
    expect(name).toMatch(/^Bio-renamed_[A-Za-z0-9.-]+_\d{8}-\d{4}\.csv$/)
    const text = await (blob as Blob).text()
    expect(text).toContain('"2-Propanol","kilogram","Isopropanol"')
    expect(text).toContain('"water / ocean","Manganese-55","kilo Becquerel","Manganese","kilogram"')
  })
})

describe('renamedFlowsCsv', () => {
  it('quotes every cell and doubles quotes inside one', () => {
    const csv = renamedFlowsCsv([{ code: 'x', categories: ['air'], name_in_project: 'A "b"', unit_in_project: 'kg',
      name_in_release: 'C', unit_in_release: 'kg' }])
    expect(csv.split('\n')[1]).toBe('"x","air","A ""b""","kg","C","kg"')
  })
})

describe('Delete database', () => {
  beforeEach(() => { __resetDialogsForTests(); m.refs.mockReset(); m.del.mockReset() })
  afterEach(() => cleanup())

  const mount = (onDeleted = vi.fn()) => {
    render(<><DeleteDatabaseControl database="ecoinvent-3.10-cutoff" onDeleted={onDeleted} /><DialogHost /></>)
    return onDeleted
  }

  it('confirms with the archetype links and derived databases, then deletes', async () => {
    m.refs.mockResolvedValue(REFS)
    m.del.mockResolvedValue({ deleted: 'ecoinvent-3.10-cutoff' })
    const onDeleted = mount()
    await act(async () => { fireEvent.click(screen.getByTestId('database-delete')) })
    const dialog = screen.getByRole('alertdialog')
    expect(dialog.textContent).toContain('Delete ecoinvent-3.10-cutoff?')
    expect(dialog.textContent).toContain('FH vehicle: 60 rows')
    expect(dialog.textContent).toContain('ecoinvent-3.10-cutoff_premise_remind_ssp2-base_2030')
    expect(m.del).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Delete database' })) })
    expect(m.del).toHaveBeenCalledWith('ecoinvent-3.10-cutoff')
    expect(onDeleted).toHaveBeenCalled()
  })

  it('cancel deletes nothing', async () => {
    m.refs.mockResolvedValue(REFS)
    const onDeleted = mount()
    await act(async () => { fireEvent.click(screen.getByTestId('database-delete')) })
    await act(async () => { fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' })) })
    expect(m.del).not.toHaveBeenCalled()
    expect(onDeleted).not.toHaveBeenCalled()
  })

  it('biosphere3 with other databases left: refused before any dialog, the reason one click away', async () => {
    m.refs.mockResolvedValue({ ...REFS, database: 'biosphere3', archetypes: [], derived: [], deletable: false,
      refusal: "'biosphere3' cannot be deleted while other databases remain in this project (ecoinvent-3.10-cutoff)" })
    mount()
    await act(async () => { fireEvent.click(screen.getByTestId('database-delete')) })
    expect(screen.queryByRole('alertdialog')).toBeNull()
    const err = screen.getByTestId('database-delete-error')
    expect(err.textContent).toContain('ecoinvent-3.10-cutoff was not deleted')
    expect(m.del).not.toHaveBeenCalled()
  })

  it('a refusal from the delete itself is shown by its code', async () => {
    m.refs.mockResolvedValue(REFS)
    m.del.mockRejectedValue(new CodedHttpError(409, 'database_delete_refused', "'x' is an authored database", {}))
    mount()
    await act(async () => { fireEvent.click(screen.getByTestId('database-delete')) })
    await act(async () => { fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete database' })) })
    expect(screen.getByTestId('database-delete-error').textContent).toContain('was not deleted')
  })
})

describe('wiring', () => {
  const src = (p: string) => readFileSync(resolve(__dirname, '..', 'src', p), 'utf8')
  it('the Database Explorer offers Delete database for every non-authored database', () => {
    const s = src('pages/DatabaseExplorer.tsx')
    expect(s).toMatch(/selectedDatabase && !authoredView[^\n]*\n\s*<DeleteDatabaseControl/)
  })
})
