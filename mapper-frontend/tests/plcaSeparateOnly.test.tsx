// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * pLCA Developer generates Separate databases only, and the LCA Calculator's
 * compute selector lists an existing superstructure disabled.
 *
 * MApper computes one year per database; premise 2.5.2 resets every activity
 * code in a superstructure export, so on ecoinvent 3.12 (where the write
 * succeeds) a Single product run fell back to static ecoinvent for every row.
 * Superstructure support is planned for a later version; the backend keeps the mode for it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import * as client from '../src/api/client'
import type { DatabaseResponse, PLCABaseVersion } from '../src/api/client'
import { DatabaseSelector, buildDatabasePatterns } from '../src/components/lca/DatabaseSelector'
import { PLCADeveloper } from '../src/pages/PLCADeveloper'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectStore } from '../src/stores/projectStore'
import { SUPERSTRUCTURE_DISABLED_TITLE } from '../src/utils/prospectiveDbs'

const SCENARIOS = {
  iams: ['remind'], ssps: ['SSP1-NPi'], ssps_by_iam: { remind: ['SSP1-NPi'] },
  years: [2030, 2040], key_configured: true, premise_version: '2.5.2',
  ecoinvent_versions: ['3.5', '3.10', '3.11', '3.12'],
}
const ok = (name: string): PLCABaseVersion => ({
  base_db: name, version: '3.12', source: 'name', supported: true, premise_version: '2.5.2', message: null,
})

let start: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  vi.restoreAllMocks()
  useProjectStore.setState({
    currentProject: 'p',
    databases: [{ name: 'ecoinvent-3.12-cutoff', is_prospective: false }],
  } as never)
  usePLCAStore.setState({
    scenarios: SCENARIOS, databases: [], isLoading: false, error: null, activeJob: null,
    fetchScenarios: vi.fn(async () => {}),
    fetchDatabases: vi.fn(async () => {}),
  } as never)
  vi.spyOn(client, 'getPLCABaseVersion').mockImplementation(async (name) => ok(name))
  vi.spyOn(client, 'getPLCABaseCandidates').mockResolvedValue([ok('ecoinvent-3.12-cutoff')])
  start = vi.spyOn(client, 'startPLCAGeneration').mockResolvedValue({
    task_id: 't1', mode: 'separate', planned_names: ['x_2030'],
  } as never)
  vi.spyOn(client, 'connectToPLCATask').mockReturnValue({ close() {} } as never)
})
afterEach(() => { cleanup() })

describe('pLCA Developer generates Separate only', () => {
  it('renders no mode selector and no superstructure wording', async () => {
    await act(async () => { render(<PLCADeveloper />) })
    expect(screen.queryByText('Database mode')).toBeNull()
    expect(screen.queryByText(/Superstructure \(recommended\)/)).toBeNull()
    expect(screen.queryByText(/Separate databases/)).toBeNull()
    expect(screen.queryByText(/Generate superstructure/)).toBeNull()
  })

  it('generates from one year and sends mode separate', async () => {
    await act(async () => { render(<PLCADeveloper />) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: '2030' })) })
    const generate = screen.getByRole('button', { name: /Generate \(1 year\)/ })
    expect((generate as HTMLButtonElement).disabled).toBe(false)
    await act(async () => { fireEvent.click(generate) })
    expect(start).toHaveBeenCalledTimes(1)
    expect(start.mock.calls[0][0]).toMatchObject({
      base_db: 'ecoinvent-3.12-cutoff', iam: 'remind', ssp: 'SSP1-NPi', years: [2030], mode: 'separate',
    })
  })

  it('the store defaults to separate when no mode is given', async () => {
    await usePLCAStore.getState().generate({ baseDb: 'ei', iam: 'remind', ssp: 'SSP1-NPi', years: [2030] })
    expect(start.mock.calls[0][0]).toMatchObject({ mode: 'separate' })
  })
})

describe('LCA Calculator compute selector', () => {
  const meta = (m: Partial<NonNullable<DatabaseResponse['prospective_meta']>>) => ({
    base_db: 'ei', iam: 'remind', ssp: 'SSP1-NPi', ...m,
  })
  const DBS = [
    { name: 'ei', is_prospective: false },
    { name: 'ei_premise_remind_ssp1-npi_2030', is_prospective: true, prospective_meta: meta({ mode: 'separate', year: 2030 }) },
    { name: 'ei_premise_remind_ssp1-npi_superstructure_2030-2050', is_prospective: true,
      prospective_meta: meta({ mode: 'superstructure', year: null, years: [2030, 2040, 2050] }) },
  ] as DatabaseResponse[]

  it('keeps a superstructure out of the separate family and marks it', () => {
    const ps = buildDatabasePatterns(DBS)
    const sep = ps.find((p) => p.pattern === 'ei_premise_remind_ssp1-npi')!
    const sup = ps.find((p) => p.pattern === 'ei_premise_remind_ssp1-npi_superstructure_2030-2050')!
    expect(sep.availableYears).toEqual([2030])
    expect(sep.superstructure).toBeFalsy()
    expect(sup.superstructure).toBe(true)
  })

  it('lists it disabled with the shared tooltip', () => {
    render(<DatabaseSelector databases={DBS} value="ei" onChange={() => {}} />)
    const opt = screen.getByRole('option', { name: /superstructure/ }) as HTMLOptionElement
    expect(opt.disabled).toBe(true)
    expect(opt.title).toBe(SUPERSTRUCTURE_DISABLED_TITLE)
    expect((screen.getByRole('option', { name: 'REMIND SSP1-NPI' }) as HTMLOptionElement).disabled).toBe(false)
  })
})

describe('Impact Assessment fleet Projected: LCI scenarios', () => {
  it('a scenario made only of a superstructure is not offered', async () => {
    // @ts-expect-error recharts stub
    globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
    const { useDSMStore } = await import('../src/stores/dsmStore')
    useDSMStore.setState({
      activeSystem: {
        id: 'sys', name: 'Cars', time_horizon: { start_year: 2030, end_year: 2031 },
        dimensions: [{ name: 'f', display_name: 'Powertrain', labels: ['BEV'], is_age: false }],
      },
      systemState: { scenarios: [{ id: 'b', name: 'Base', is_base: true }], active_scenario_id: 'b' },
      cohortMappings: {}, fetchCohortMappings: async () => {},
    } as never)
    usePLCAStore.setState({
      databases: [
        { name: 'ei_premise_remind_ssp2_2030', base_db: 'ei', iam: 'remind', ssp: 'SSP2', year: 2030, years: [2030], mode: 'separate', created_at: 'x' },
        { name: 'ei_premise_remind_ssp1-npi_superstructure_2030-2050', base_db: 'ei', iam: 'remind', ssp: 'SSP1-NPi', year: null, years: [2030, 2040, 2050], mode: 'superstructure', created_at: 'x' },
      ],
      fetchDatabases: vi.fn(async () => {}),
    } as never)
    const { ProjectedImpactPanel } = await import('../src/components/impact/ProjectedImpactPanel')
    await act(async () => { render(<ProjectedImpactPanel />) })
    await act(async () => { fireEvent.click(screen.getByTestId('lci-scenarios-pick')) })
    const options = screen.getAllByRole('option').map((o) => o.textContent ?? '')
    expect(options.some((t) => /SSP2/.test(t))).toBe(true)
    expect(options.some((t) => /SSP1-NPi/i.test(t))).toBe(false)
  })
})
