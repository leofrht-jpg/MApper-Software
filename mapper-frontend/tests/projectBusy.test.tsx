/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * The backend refuses a project change while a calculation runs, and a
 * calculation while the project changes (409 `project_busy`). The window shows
 * the sentence and keeps its project and results: unlike
 * `project_state_mismatch`, this refusal must not start a re-sync.
 *
 * A failed SWITCH was shown nowhere: the click closed the menu, the only place
 * with an error line, and dropped the rejection.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, fireEvent, screen, waitFor } from '@testing-library/react'

import * as client from '../src/api/client'
import { ProjectSwitcher } from '../src/components/ProjectSwitcher'
import { useProjectStore } from '../src/stores/projectStore'

const RUNNING = 'A calculation is running (Monte Carlo). Wait for it to finish or stop it, then try again.'
const BUSY = JSON.stringify({ detail: { error: 'project_busy', message: RUNNING, running: 'calculation' } })
const PROJECTS = [{ name: 'A', is_current: true }, { name: 'B', is_current: false }]
const DATABASES = [{ name: 'db-of-A' }]

const onMismatch = vi.fn()
let refused: string[]

beforeEach(() => {
  refused = []
  onMismatch.mockClear()
  client.configureProjectGuard(() => 'A', onMismatch)
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    if (method === 'GET' && String(url).endsWith('/projects')) return new Response(JSON.stringify(PROJECTS))
    if (method === 'GET') return new Response('{}')
    refused.push(`${method} ${String(url).replace(/^.*\/api/, '')}`)
    return new Response(BUSY, { status: 409 })
  }))
  useProjectStore.setState({
    projects: PROJECTS as never, currentProject: 'A', databases: DATABASES as never, isLoading: false, pendingWrite: null,
  })
})
afterEach(() => { client.configureProjectGuard(() => null, () => {}); vi.unstubAllGlobals() })

const file = () => new File(['x'], 'p.tar.gz')
const failure = (call: () => Promise<unknown>) => call().then(() => { throw new Error('did not fail') }, (e: Error) => e)

const CALLS: ReadonlyArray<readonly [string, () => Promise<unknown>]> = [
  ['switchProject', () => client.switchProject('B')],
  ['createProject', () => client.createProject('C')],
  ['duplicateProject', () => client.duplicateProject('A', 'C')],
  ['renameProject', () => client.renameProject('A', 'C')],
  ['deleteProject', () => client.deleteProject('A')],
  ['exportProject', () => client.exportProject('B')],
  ['importProject', () => client.importProject(file())],
  ['loadDemoProject', () => client.loadDemoProject()],
  ['calculateArchetypeLCA', () => client.calculateArchetypeLCA('a', 'all', [['m']])],
  ['calculateMultiProductLCA', () => client.calculateMultiProductLCA({ items: [], methods: [['m']], scope: 'all' } as never)],
  ['startImpactCalculation', () => client.startImpactCalculation({} as never)],
  ['startImpactScenarios', () => client.startImpactScenarios({} as never)],
  ['computeAESA', () => client.computeAESA({} as never)],
  ['startMonteCarlo', () => client.startMonteCarlo({} as never)],
  ['computeSubsystem', () => client.computeSubsystem('s', 'sub')],
  ['importSubsystemCohortMapping', () => client.importSubsystemCohortMapping('s', 'sub', file())],
]

describe('the refusal in the client', () => {
  it.each(CALLS)('%s gives the sentence, not JSON, and does not re-sync the project', async (_name, call) => {
    const e = await failure(call)
    expect(e.message).toBe(RUNNING)
    expect(onMismatch).not.toHaveBeenCalled()
  })
})

describe('the refusal in the project switcher', () => {
  const stays = () => {
    const s = useProjectStore.getState()
    expect(s.currentProject).toBe('A')
    expect(s.databases).toEqual(DATABASES)
    expect(s.pendingWrite).toBeNull()
  }

  it('a refused switch is shown, and the project and its data stay', async () => {
    const { container } = render(<ProjectSwitcher />)
    fireEvent.click(container.querySelector('button')!)
    fireEvent.click(await screen.findByText('B'))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe(RUNNING)
    expect(refused).toEqual(['POST /projects/switch'])
    stays()
  })

  it('the message goes away on the next successful switch', async () => {
    const { container } = render(<ProjectSwitcher />)
    fireEvent.click(container.querySelector('button')!)
    fireEvent.click(await screen.findByText('B'))
    await screen.findByRole('alert')
    vi.stubGlobal('fetch', vi.fn(async (url: string) =>
      new Response(String(url).endsWith('/switch') ? JSON.stringify({ name: 'B', is_current: true }) : '[]')))
    fireEvent.click(screen.getByText('B'))
    await waitFor(() => expect(useProjectStore.getState().currentProject).toBe('B'))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a refused rename is shown in the open menu', async () => {
    const { container } = render(<ProjectSwitcher />)
    fireEvent.click(container.querySelector('button')!)
    fireEvent.click(await screen.findByTestId('project-rename-open'))
    fireEvent.change(screen.getByTestId('project-rename-input'), { target: { value: 'C' } })
    fireEvent.click(screen.getByTestId('project-rename-confirm'))
    expect((await screen.findByRole('alert')).textContent).toBe(RUNNING)
    stays()
  })
})
