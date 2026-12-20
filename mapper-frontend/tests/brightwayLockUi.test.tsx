// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * What the UI shows of the Brightway write lock and the background search
 * indexes (GET /brightway/status):
 * - a waiting message near an action whose request waits for another write;
 * - the pLCA generation's stages with their elapsed time, and a note while the
 *   new databases' search indexes are built;
 * - a hint under "search all databases" while some index is unfinished.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen } from '@testing-library/react'

import * as client from '../src/api/client'
import type { BrightwayStatus, PLCAStage } from '../src/api/client'
import { BrightwayWaitNote } from '../src/components/ui/BrightwayWaitNote'
import { GenerationStages, formatStageSeconds } from '../src/components/plca/GenerationStages'
import { WAIT_FIRST_CHECK_MS, WAIT_POLL_MS } from '../src/hooks/useBrightwayWait'
import { PLCADeveloper, SEARCH_INDEX_NOTE } from '../src/pages/PLCADeveloper'
import { ProjectSwitcher } from '../src/components/ProjectSwitcher'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectStore } from '../src/stores/projectStore'
import { searchScanHint, unfinishedSearchIndexes, waitingMessage } from '../src/utils/brightwayWait'

const entry = (what: string, description: string, detail: string | null = null) =>
  ({ what, description, detail, seconds: 3 })

const status = (over: Partial<BrightwayStatus['lock']> = {}, indexes: BrightwayStatus['search_indexes'] = []): BrightwayStatus => ({
  lock: { holder: null, waiting: [], ...over },
  search_indexes: indexes,
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('waitingMessage', () => {
  it('names the year a pLCA generation is writing', () => {
    const s = status({
      holder: entry('pLCA generation', 'the pLCA generation', 'writing 2035'),
      waiting: [entry('project switch', 'a project switch')],
    })
    expect(waitingMessage(s, 'project switch')).toBe(
      'Waiting for the pLCA generation to finish writing 2035. This will continue automatically.',
    )
  })

  it('uses the plain description for any other holder', () => {
    const s = status({
      holder: entry('ecoinvent import', 'the ecoinvent import'),
      waiting: [entry('database delete', 'a database delete')],
    })
    expect(waitingMessage(s, 'database delete')).toBe(
      'Waiting for the ecoinvent import to finish. This will continue automatically.',
    )
  })

  it('says nothing when the operation is not waiting, or waits only for a search index', () => {
    const busy = status({ holder: entry('pLCA generation', 'the pLCA generation', 'writing 2035') })
    expect(waitingMessage(busy, 'project switch')).toBeNull()
    const index = status({
      holder: entry('search index', 'a search index build', 'db_2030'),
      waiting: [entry('project switch', 'a project switch')],
    })
    expect(waitingMessage(index, 'project switch')).toBeNull()
    expect(waitingMessage(null, 'project switch')).toBeNull()
    expect(waitingMessage(busy, null)).toBeNull()
  })
})

describe('<BrightwayWaitNote>', () => {
  beforeEach(() => { vi.useFakeTimers() })

  it('appears once the operation waits, and asks at most once a second', async () => {
    const get = vi.spyOn(client, 'getBrightwayStatus').mockResolvedValue(status({
      holder: entry('pLCA generation', 'the pLCA generation', 'writing 2035'),
      waiting: [entry('project switch', 'a project switch')],
    }))
    render(<BrightwayWaitNote op="project switch" />)
    expect(get).not.toHaveBeenCalled()
    await act(async () => { await vi.advanceTimersByTimeAsync(WAIT_FIRST_CHECK_MS) })
    expect(get).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('brightway-wait-note').textContent).toBe(
      'Waiting for the pLCA generation to finish writing 2035. This will continue automatically.',
    )
    await act(async () => { await vi.advanceTimersByTimeAsync(WAIT_POLL_MS - 1) })
    expect(get).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(1) })
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('shows nothing and asks nothing while no operation runs', async () => {
    const get = vi.spyOn(client, 'getBrightwayStatus').mockResolvedValue(status())
    render(<BrightwayWaitNote op={null} />)
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(get).not.toHaveBeenCalled()
    expect(screen.queryByTestId('brightway-wait-note')).toBeNull()
  })

  it('stops asking when the operation ends', async () => {
    const get = vi.spyOn(client, 'getBrightwayStatus').mockResolvedValue(status())
    const { rerender } = render(<BrightwayWaitNote op="database delete" />)
    await act(async () => { await vi.advanceTimersByTimeAsync(WAIT_FIRST_CHECK_MS) })
    rerender(<BrightwayWaitNote op={null} />)
    const calls = get.mock.calls.length
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(get.mock.calls.length).toBe(calls)
  })
})

describe('<GenerationStages>', () => {
  const stages: PLCAStage[] = [
    { label: 'Setup', seconds: 112, done: true },
    { label: 'Calculations (all years)', seconds: 1119, done: true },
    { label: 'Preparing 2030', seconds: 21.4, done: true },
    { label: 'Writing 2030', seconds: 41.6, done: true },
    { label: 'Done', seconds: 0, done: true },
  ]

  it('lists every stage with its time, Done without one', () => {
    render(<GenerationStages stages={stages} stagesAt={Date.now()} running={false} />)
    const rows = screen.getAllByTestId('plca-stage').map((li) => li.textContent)
    expect(rows).toEqual([
      'Setup1 min 52 s', 'Calculations (all years)18 min 39 s', 'Preparing 203021 s', 'Writing 203042 s', 'Done',
    ])
  })

  it('counts the running stage up from what the backend last sent', async () => {
    vi.useFakeTimers()
    const now = Date.now()
    render(
      <GenerationStages
        stages={[{ label: 'Setup', seconds: 5, done: true }, { label: 'Writing 2035', seconds: 10, done: false }]}
        stagesAt={now}
        running
      />,
    )
    await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
    expect(screen.getAllByTestId('plca-stage')[1].textContent).toBe('Writing 203513 s')
  })

  it('formats seconds, minutes and hours', () => {
    expect(formatStageSeconds(9.6)).toBe('10 s')
    expect(formatStageSeconds(185)).toBe('3 min 05 s')
    expect(formatStageSeconds(3720)).toBe('1 h 02 min')
  })
})

describe('search index hints', () => {
  it('names one database, counts several, and says nothing when all are ready', () => {
    expect(searchScanHint(['db_2030'])).toBe(
      'Search indexes for db_2030 are still being built. Results for them come from a slower scan until indexing finishes.',
    )
    expect(searchScanHint(['a', 'b'])).toMatch(/^Search indexes for 2 databases are still being built\./)
    expect(searchScanHint([])).toBeNull()
    expect(unfinishedSearchIndexes(status({}, [
      { database: 'a', state: 'pending' }, { database: 'b', state: 'building', done: 5, total: 10 },
      { database: 'c', state: 'ready' }, { database: 'd', state: 'failed' },
    ]))).toEqual(['a', 'b', 'd'])
  })

  it('pLCA Developer shows the note after done while the new indexes build, then drops it', async () => {
    useProjectStore.setState({ currentProject: 'p', databases: [] } as never)
    usePLCAStore.setState({
      scenarios: {
        iams: ['remind'], ssps: ['SSP1-NPi'], ssps_by_iam: { remind: ['SSP1-NPi'] }, years: [2030],
        key_configured: true, premise_version: '2.5.2', ecoinvent_versions: ['3.12'],
      },
      databases: [], isLoading: false, error: null,
      fetchScenarios: vi.fn(async () => {}), fetchDatabases: vi.fn(async () => {}),
      activeJob: {
        taskId: 't', baseDb: 'b', iam: 'remind', ssp: 'SSP1-NPi', years: [2030], mode: 'separate',
        plannedNames: ['x_2030'], stage: 'Done', pct: 1, done: true, error: null, cancelled: false,
        written: ['x_2030'], startedAt: 0, completedAt: 1000,
        stages: [{ label: 'Writing 2030', seconds: 40, done: true }, { label: 'Done', seconds: 0, done: true }],
        stagesAt: 0,
      },
    } as never)
    vi.spyOn(client, 'getPLCABaseCandidates').mockResolvedValue([])
    const get = vi.spyOn(client, 'getBrightwayStatus')
      .mockResolvedValueOnce(status({}, [{ database: 'x_2030', state: 'building', done: 10, total: 100 }]))
      .mockResolvedValue(status({}, [{ database: 'x_2030', state: 'ready' }]))
    vi.useFakeTimers()
    await act(async () => { render(<PLCADeveloper />) })
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(screen.getByTestId('plca-search-index-note').textContent).toBe(SEARCH_INDEX_NOTE)
    expect(screen.getAllByTestId('plca-stage').map((li) => li.textContent)).toEqual(['Writing 203040 s', 'Done'])
    await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
    expect(get).toHaveBeenCalledTimes(2)
    expect(screen.queryByTestId('plca-search-index-note')).toBeNull()
  })
})

describe('project operations', () => {
  it('the project switcher shows the message while its own operation waits', async () => {
    vi.useFakeTimers()
    useProjectStore.setState({
      currentProject: 'p', projects: [{ name: 'p', is_current: true }], pendingWrite: 'project switch',
    } as never)
    vi.spyOn(client, 'getBrightwayStatus').mockResolvedValue(status({
      holder: entry('pLCA generation', 'the pLCA generation', 'writing 2035'),
      waiting: [entry('project switch', 'a project switch')],
    }))
    render(<ProjectSwitcher />)
    await act(async () => { await vi.advanceTimersByTimeAsync(WAIT_FIRST_CHECK_MS) })
    expect(screen.getByTestId('brightway-wait-note').textContent).toMatch(/finish writing 2035/)
    await act(async () => { useProjectStore.setState({ pendingWrite: null } as never) })
    expect(screen.queryByTestId('brightway-wait-note')).toBeNull()
  })

  it('every project action marks its operation while its request runs', async () => {
    const deferred = () => { let r!: (v: unknown) => void; const p = new Promise((res) => { r = res }); return { p, r } }
    const cases: Array<[string, () => Promise<void>, keyof typeof client, string]> = [
      ['project switch', () => useProjectStore.getState().switchProject('q'), 'switchProject', 'project switch'],
      ['project create', () => useProjectStore.getState().createProject('q'), 'createProject', 'project create'],
      ['project copy', () => useProjectStore.getState().duplicateProject('p', 'q'), 'duplicateProject', 'project copy'],
      ['project rename', () => useProjectStore.getState().renameProject('p', 'q'), 'renameProject', 'project rename'],
      ['project delete', () => useProjectStore.getState().deleteProject('p'), 'deleteProject', 'project delete'],
      ['project import', () => useProjectStore.getState().importProject(new File(['x'], 'p.tar.gz')), 'importProject', 'project import'],
    ]
    vi.spyOn(client, 'getProjects').mockResolvedValue([])
    vi.spyOn(client, 'getDatabases').mockResolvedValue([])
    for (const [, run, fn, op] of cases) {
      const d = deferred()
      vi.spyOn(client, fn as never).mockReturnValue(d.p.then(() => ({ name: 'q', is_current: true, current_project: 'q' })) as never)
      const running = run()
      expect(useProjectStore.getState().pendingWrite).toBe(op)
      d.r(undefined)
      await running
      expect(useProjectStore.getState().pendingWrite).toBeNull()
    }
  })
})

describe('pLCA store', () => {
  it('keeps the stages each progress frame carries', async () => {
    let onMessage: ((m: client.PLCAProgressMessage) => void) | null = null
    vi.spyOn(client, 'startPLCAGeneration').mockResolvedValue({ task_id: 't', mode: 'separate', planned_names: ['x_2030'] } as never)
    vi.spyOn(client, 'connectToPLCATask').mockImplementation(((_id: string, cb: (m: client.PLCAProgressMessage) => void) => {
      onMessage = cb
      return { close() {} }
    }) as never)
    usePLCAStore.setState({ activeJob: null } as never)
    await usePLCAStore.getState().generate({ baseDb: 'b', iam: 'remind', ssp: 'SSP1-NPi', years: [2030] })
    const stages = [{ label: 'Setup', seconds: 2, done: true }, { label: 'Calculations (all years)', seconds: 1, done: false }]
    act(() => { onMessage!({ type: 'progress', stage: 'Calculations (all years)', pct: 0.2, stages }) })
    expect(usePLCAStore.getState().activeJob!.stages).toEqual(stages)
    act(() => { onMessage!({ type: 'progress', stage: 'Calculations (all years)', pct: 0.3 }) })
    expect(usePLCAStore.getState().activeJob!.stages).toEqual(stages) // a frame without stages keeps them
  })
})
