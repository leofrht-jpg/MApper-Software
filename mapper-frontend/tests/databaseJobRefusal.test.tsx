/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * The buttons that start a database job (pLCA generation, ecoinvent import, LCIA
 * install) show both refusals about the project as a sentence:
 * `project_busy` (a project change is running; no re-sync) and
 * `project_state_mismatch` (another project is open; the window re-syncs).
 *
 * Only `fetch` is a fake, so the real client reads the real answer. pLCA
 * generation showed the raw JSON, and the custom upload "[object Object]".
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import * as client from '../src/api/client'
import { ImportWizard } from '../src/components/ImportWizard'
import { ProjectSwitcher } from '../src/components/ProjectSwitcher'
import { MethodLibrary } from '../src/components/impact/MethodLibrary'
import { PLCADeveloper } from '../src/pages/PLCADeveloper'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectStore } from '../src/stores/projectStore'

const REFUSALS = {
  project_busy: {
    message: 'A project change is running. Wait for it to finish, then try again.', resync: 0,
    detail: { running: 'project_change' },
  },
  project_state_mismatch: {
    message: "Project state mismatch: client expects 'A' but backend is on 'B'. Refresh the page or switch projects.", resync: 1,
    detail: { expected_project: 'A', current_project: 'B' },
  },
} as const
type Refusal = keyof typeof REFUSALS

const METHOD = {
  id: 'iw', name: 'IMPACT World+', description: '', source: 'downloadable', installed: false, available_variants: ['3.10'],
}
const PREVIEW = {
  file_name: 'w.xlsx', sha256: 'a', ecoinvent_version: '3.10', master_data_file_name: 'e.xml', master_data_sha256: 'b',
  tag: '[t]', method_id: 'x', skip_reasons: {}, skipped_flows: [],
  totals: { factors: 1, linked: 1, skipped: 0, skipped_used_by_project: 0, methods: 1 },
  families: [{ family: 'F', installs_as: 'F [t]', factors: 1, linked: 1, methods: [{
    method: ['F', 'c', 'i'], installs_as: ['F [t]', 'c', 'i'], unit: 'kg', factors: 1, linked: 1,
    skipped: {}, skipped_used_by_project: 0, already_installed: false }] }],
}
const OK: Record<string, unknown> = {
  '/databases': [],
  '/plca/databases': [],
  '/impact/methods/library': { detected_ecoinvent_version: '3.10', supported_ecoinvent_versions: ['3.10'], methods: [METHOD] },
  '/impact/methods/ecoinvent-file/preview': PREVIEW,
  '/ecoinvent/browse-folder': { valid: true, spold_count: 3, path: '/x/datasets', message: 'ok' },
  '/ecoinvent/validate': { valid: true, versions: ['3.10'], message: 'ok' },
  '/plca/base-candidates': [{ base_db: 'ei', version: '3.10', source: 'name', supported: true, premise_version: '2.5.2', message: null }],
  '/plca/base-version': { base_db: 'ei', version: '3.10', source: 'name', supported: true, premise_version: '2.5.2', message: null },
}
const STARTS = ['/plca/generate', '/ecoinvent/import', '/ecoinvent/import-local', '/impact/methods/install',
  '/impact/methods/install-custom', '/impact/methods/ecoinvent-file/install']

const onMismatch = vi.fn()
let refusal: Refusal
let sent: string[]

beforeEach(() => {
  sent = []
  onMismatch.mockClear()
  client.configureProjectGuard(() => 'A', onMismatch)
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = String(url).replace(/^.*\/api/, '').replace(/\?.*$/, '')
    if (!STARTS.includes(path)) return new Response(JSON.stringify(OK[path] ?? {}))
    sent.push(path)
    const { message, detail } = REFUSALS[refusal]
    return new Response(JSON.stringify({ detail: { error: refusal, message, ...detail } }), { status: 409 })
  }))
  useProjectStore.setState({ currentProject: 'A', databases: [{ name: 'ei', is_prospective: false }] } as never)
  usePLCAStore.setState({
    scenarios: { iams: ['remind'], ssps: ['SSP1-NPi'], ssps_by_iam: { remind: ['SSP1-NPi'] }, years: [2025, 2030],
      key_configured: true, premise_version: '2.5.2', ecoinvent_versions: ['3.10'] },
    databases: [], isLoading: false, error: null, activeJob: null,
    fetchScenarios: vi.fn(async () => {}), fetchDatabases: vi.fn(async () => {}),
  } as never)
})
afterEach(() => { cleanup(); client.configureProjectGuard(() => null, () => {}); vi.unstubAllGlobals() })

const file = (name: string) => new File(['x'], name)
const click = async (el: Element) => { await act(async () => { fireEvent.click(el) }) }
const change = (el: Element, value: string) => fireEvent.change(el, { target: { value } })
const choose = (el: Element, f: File) => fireEvent.change(el, { target: { files: [f] } })

/** Each start button, pressed the way a user gets to it. */
const BUTTONS: Record<string, () => Promise<void>> = {
  '/plca/generate': async () => {
    await act(async () => { render(<PLCADeveloper />) })
    const generate = screen.getByRole('button', { name: /Generate/ })
    if ((generate as HTMLButtonElement).disabled) fireEvent.click(screen.getByText('2030')) // no year chosen yet
    await waitFor(() => expect(generate).toBeEnabled())
    await click(generate)
  },
  '/ecoinvent/import': async () => {
    render(<ImportWizard onClose={() => {}} />)
    await click(screen.getAllByText('Log in with ecoinvent account')[0])
    change(document.querySelector('input:not([type="password"])')!, 'u')
    change(document.querySelector('input[type="password"]')!, 'p')
    await click(screen.getByText('Validate & Continue'))
    await click(await screen.findByRole('button', { name: /^Import ecoinvent/ }))
  },
  '/ecoinvent/import-local': async () => {
    render(<ImportWizard onClose={() => {}} />)
    await click(screen.getAllByText('Import from local files')[0])
    change(screen.getByPlaceholderText(/datasets$/), '/x/ecoinvent 3.10_cutoff_ecoSpold02/datasets')
    await click(screen.getByText('Verify'))
    await click(screen.getByText('Continue'))
    await click(screen.getByRole('button', { name: /^Import/ }))
  },
  '/impact/methods/install': async () => {
    render(<MethodLibrary onClose={() => {}} />)
    await click(await screen.findByRole('button', { name: /^Install$/ }))
  },
  '/impact/methods/install-custom': async () => {
    render(<MethodLibrary onClose={() => {}} />)
    await click(await screen.findByTestId('method-library-tab-custom'))
    choose(document.querySelector('input[accept=".xlsx,.xls"]')!, file('m.xlsx'))
    change(screen.getByPlaceholderText('MyLab, Climate change, GWP100'), 'L, c')
    change(screen.getByPlaceholderText('kg CO2-eq'), 'kg')
    await click(screen.getByRole('button', { name: 'Import method' }))
  },
  '/impact/methods/ecoinvent-file/install': async () => {
    render(<MethodLibrary onClose={() => {}} />)
    await click(await screen.findByTestId('method-library-tab-ecoinvent'))
    choose(screen.getByTestId('ecoinvent-file-workbook'), file('w.xlsx'))
    choose(screen.getByTestId('ecoinvent-file-master'), file('e.xml'))
    await click(screen.getByTestId('ecoinvent-file-preview'))
    await click(await screen.findByTestId('ecoinvent-family-check-F'))
    await click(screen.getByTestId('ecoinvent-file-install'))
  },
}

const CASES = STARTS.flatMap((path) => (Object.keys(REFUSALS) as Refusal[]).map((r) => [path, r] as const))

describe('a start button shows why the job did not start', () => {
  it.each(CASES)('%s, %s', async (path, r) => {
    refusal = r
    await BUTTONS[path]()
    expect(sent).toEqual([path])
    expect(await screen.findByText((text) => text.includes(REFUSALS[r].message))).toBeVisible()
    const shown = document.body.textContent ?? ''
    for (const raw of ['[object Object]', '"detail"', '"error"', r, '409']) expect(shown).not.toContain(raw)
    expect(onMismatch).toHaveBeenCalledTimes(REFUSALS[r].resync)
  })
})

describe('a switch refused because of a database job', () => {
  it('shows the sentence that names the job', async () => {
    const message = 'pLCA generation is running. Wait for it to finish or stop it, then try again.'
    const projects = [{ name: 'A', is_current: true }, { name: 'B', is_current: false }]
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => (init?.method === 'POST'
      ? new Response(JSON.stringify({ detail: { error: 'project_busy', running: 'database_job', message } }), { status: 409 })
      : new Response(JSON.stringify(String(url).endsWith('/projects') ? projects : [])))))
    useProjectStore.setState({ projects: projects as never })
    const { container } = render(<ProjectSwitcher />)
    fireEvent.click(container.querySelector('button')!)
    fireEvent.click(await screen.findByText('B'))
    expect((await screen.findByRole('alert')).textContent).toBe(message)
    expect(onMismatch).not.toHaveBeenCalled()
  })
})
