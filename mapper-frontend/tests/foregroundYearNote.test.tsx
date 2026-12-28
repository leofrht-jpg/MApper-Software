/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * A single-product result says which year its archetype quantities were
 * resolved at, or, when the run had no year and some of them change over time,
 * shows one notice. Checked on the component and on every screen that mounts it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { calculateArchetypeLCA, type ArchetypeLCACalculateResult, type MonteCarloMultiResult, type MonteCarloResult } from '../src/api/client'
import { ForegroundYearNote } from '../src/components/impact/ForegroundYearNote'
import { MultiProductLCA } from '../src/components/impact/MultiProductLCA'
import { SingleProductProjectedPanel } from '../src/components/impact/SingleProductProjectedPanel'
import { SingleProductStaticPanel } from '../src/components/impact/SingleProductStaticPanel'
import { MonteCarloPage } from '../src/pages/MonteCarlo'
import { useBOMStore } from '../src/stores/bomStore'
import { useMonteCarloStore } from '../src/stores/monteCarloStore'
import { useMultiProductLCAStore } from '../src/stores/multiProductLCAStore'
import { useParameterStore } from '../src/stores/parameterStore'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectSettingsStore } from '../src/stores/projectSettingsStore'
import { useSingleProductImpactStore } from '../src/stores/singleProductImpactStore'

const GWP = ['EF v3.1', 'climate change', 'GWP100']
vi.mock('../src/api/client', async () => {
  const actual = await vi.importActual<typeof import('../src/api/client')>('../src/api/client')
  return {
    ...actual,
    getMethods: vi.fn(async () => [{ family: 'EF v3.1', categories: [{ category: 'climate change', indicators: [{ indicator: 'GWP100', tuple: GWP }] }] }]),
    calculateArchetypeLCA: vi.fn(),
    getPedigreeCoverage: vi.fn().mockRejectedValue(new Error('not used')),
  }
})

const res = (over: Partial<ArchetypeLCACalculateResult> = {}): ArchetypeLCACalculateResult => ({
  archetype_id: 'a1', archetype_name: 'Bike', scope: 'all', amount: 1, stage_amounts: {},
  stages_included: ['Manufacturing'], elapsed_seconds: 1, compute_database: null, warnings: [],
  results: [{ method: GWP, method_label: 'GWP100', score: 10, unit: 'kg', contributions: [] }],
  foreground_year: null, evolving_materials: 3, ...over,
})

beforeEach(() => {
  // @ts-expect-error jsdom stub
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  useSingleProductImpactStore.getState().reset()
  useMultiProductLCAStore.getState().reset()
  useBOMStore.setState({ archetypes: [{
    id: 'a1', name: 'Bike', folder: null, material_count: 3, unlinked_count: 0, stages: ['Manufacturing'],
    stage_annual: {}, stage_basis: { Manufacturing: 'per_unit' }, stage_ids: {}, validation_error_rows: 0,
  }] } as never)
  useProjectSettingsStore.setState({ settings: { use_phase_basis: 'one_year' } } as never)
  useParameterStore.setState({ table: { parameters: {}, scenarios: [] }, selectedScenarios: [] } as never)
  usePLCAStore.setState({ databases: [
    { name: 'db2040', base_db: 'ei', iam: 'remind', ssp: 'SSP1-NPi', year: 2040, years: [2040], mode: 'separate', created_at: 'x' },
  ], fetchDatabases: async () => {} } as never)
})
afterEach(cleanup)

const PRO = 'ei_premise_remind_SSP1-NPi_2040'

describe('a result from before learning rates were applied', () => {
  const evolves = (n: number | undefined) => useBOMStore.setState({
    archetypes: useBOMStore.getState().archetypes.map((a) => ({ ...a, evolving_materials: n })) } as never)
  // A result stored before the fix has neither field.
  const old = (over: Partial<ArchetypeLCACalculateResult> = {}) => {
    const r = res({ compute_database: PRO, ...over })
    delete r.evolving_materials
    delete r.foreground_year
    return r
  }
  const shown = () => document.querySelectorAll('[data-code="result_predates_evolution_fix"]').length

  it('shows one notice for a prospective run of an archetype that changes over time', () => {
    evolves(2)
    render(<ForegroundYearNote items={[old(), old()]} />)
    expect(shown()).toBe(1)
    expect(document.body.textContent).toContain('earlier version that did not apply learning rates, milestones or rebound')
  })

  it.each([
    ['the archetype has none', 0, old()],
    ['the run had no year', 2, old({ compute_database: null })],
    ['the run was static, with a named database', 2, old({ compute_database: 'ei' })],
    ['the result records them', 2, res({ compute_database: PRO, foreground_year: 2040, evolving_materials: 2 })],
    ['the result records that there are none', 2, res({ compute_database: PRO, foreground_year: 2040, evolving_materials: 0 })],
    ['the archetype is gone', 2, old({ archetype_id: 'deleted' })],
  ])('says nothing when %s', (_why, n, item) => {
    evolves(n)
    render(<ForegroundYearNote items={[item]} />)
    expect(shown()).toBe(0)
  })

  it('a static contribution result for a chosen year is one of them', () => {
    evolves(2)
    render(<ForegroundYearNote items={[{ archetype_id: 'a1', archetype_name: 'Bike', compute_database: 'ei', chosen_year: 2040 }]} />)
    expect(shown()).toBe(1)
  })
})

describe('ForegroundYearNote', () => {
  it('names the year when one was applied, with no warning', () => {
    render(<ForegroundYearNote items={[res({ foreground_year: 2040 })]} />)
    expect(screen.getByTestId('foreground-year').textContent).toBe('Foreground quantities at 2040')
    expect(screen.queryByTestId('foreground-year-as-entered')).toBeNull()
  })

  it('shows one notice for a static run with quantities that change over time', () => {
    const { container } = render(<ForegroundYearNote items={[res()]} />)
    expect(screen.getByTestId('foreground-year-as-entered-summary').textContent)
      .toContain('3 materials change over time; a static run uses the quantities as entered')
    expect(container.textContent).toContain(
      'This archetype has quantities that change over time (3 materials). A static run has no year, so it uses the quantities as entered. Run it in Prospective to apply them.')
    expect(screen.queryByTestId('foreground-year')).toBeNull()
  })

  it('one notice for several items, naming only the ones concerned', () => {
    const { container } = render(<ForegroundYearNote items={[
      res({ evolving_materials: 1 }), res({ archetype_name: 'Tram', evolving_materials: 0 }), res({ archetype_name: 'Bus', evolving_materials: 2 }),
    ]} />)
    expect(container.querySelectorAll('[data-code="foreground_as_entered"]')).toHaveLength(1)
    expect(container.textContent).toContain('Quantities change over time in Bike (1 material), Bus (2 materials).')
    expect(container.textContent).not.toContain('Tram')
  })

  it('does not call a prospective run static when its database has no year on record', () => {
    const { container } = render(<ForegroundYearNote items={[res({ compute_database: 'ei_premise_remind_ssp2_2040' })]} />)
    expect(container.querySelector('[data-code="foreground_year_unknown"]')).not.toBeNull()
    expect(container.textContent).not.toContain('static run')
  })

  it('says nothing when nothing changes over time, or for a result from before the field', () => {
    const { container } = render(<ForegroundYearNote items={[
      res({ evolving_materials: 0 }), res({ evolving_materials: undefined, foreground_year: undefined })]} />)
    expect(container.textContent).toBe('')
  })
})

describe('the screens that show a single-product result', () => {
  it('Static', async () => {
    vi.mocked(calculateArchetypeLCA).mockResolvedValue(res())
    render(<SingleProductStaticPanel archetypeId="a1" />)
    const btn = await screen.findByTestId('single-product-static-calculate')
    await waitFor(() => expect(btn).not.toBeDisabled(), { timeout: 4000 })
    fireEvent.click(btn)
    expect(await screen.findByTestId('single-product-static-foreground-as-entered')).toBeInTheDocument()
  })

  it('Prospective', async () => {
    vi.mocked(calculateArchetypeLCA).mockResolvedValue(res({ foreground_year: 2040, compute_database: 'db2040' }))
    const store = useSingleProductImpactStore.getState()
    store.setProjectedConfigForArc('a1', { scope: 'all', selectedMethods: [GWP], selectedDbs: ['db2040'] })
    store.setProjectedCustomized('a1', true)
    render(<SingleProductProjectedPanel archetypeId="a1" />)
    const btn = screen.getByTestId('single-product-projected-calculate')
    await waitFor(() => expect(btn).not.toBeDisabled(), { timeout: 4000 })
    fireEvent.click(btn)
    expect((await screen.findByTestId('single-product-projected-foreground')).textContent).toBe('Foreground quantities at 2040')
  })

  it('Multi-item comparison', async () => {
    const item = (r: ArchetypeLCACalculateResult) => ({
      type: 'archetype', item_id: r.archetype_id, label: r.archetype_name, status: 'success', archetype_result: r })
    useMultiProductLCAStore.setState({
      selectedItems: [{ type: 'archetype', archetype_id: 'a1', display_name: 'Bike' }, { type: 'archetype', archetype_id: 'a2', display_name: 'Tram' }],
      multiResult: { items: [item(res()), item(res({ archetype_id: 'a2', archetype_name: 'Tram', evolving_materials: 0 }))],
        success_count: 2, error_count: 0, elapsed_seconds: 0.1 },
      multiLoading: false, multiError: null, multiByCase: null, multiCaseOrder: [], multiVintageCoords: {},
    } as never)
    render(<MultiProductLCA onNavigate={() => {}} />)
    expect((await screen.findByTestId('multi-product-foreground-as-entered')).textContent).toContain('Bike (3 materials)')
  })

  const dist = [{ method: GWP, method_label: 'GWP100', unit: 'kg', deterministic: 10, median: 10, mean: 10,
    p2_5: 9, p25: 9.5, p75: 10.5, p97_5: 11, gsd2: 1.1, n_iterations: 10, seed: 1, samples: [9, 10, 11] }]
  const run = { scope: 'all' as const, n_iterations: 10, seed: 1, elapsed_seconds: 1, parameter_scenario: null, warnings: [] }
  const handoff = { methods: [GWP], scope: 'all' as const, stageAmounts: {}, parameterScenario: null, computeDatabase: null }

  it.each([[null, 'mc-foreground-as-entered'], [2040, 'mc-foreground']])('Monte Carlo, year %s', (year, testId) => {
    useMonteCarloStore.setState({
      multiHandoff: null, multiResult: null, handoff: { ...handoff, archetypeId: 'a1', archetypeName: 'Bike', basisAmounts: null },
      result: { ...run, archetype_id: 'a1', archetype_name: 'Bike', compute_database: year ? 'db2040' : null, distributions: dist,
        contributors: [], rows_with_uncertainty: 0, rows_inherited: 0, parameters_with_uncertainty: 0,
        foreground_year: year, evolving_materials: 3 } as unknown as MonteCarloResult,
    } as never)
    render(<MonteCarloPage />)
    expect(screen.getByTestId(testId)).toBeInTheDocument()
  })

  it.each([[null, 'mc-multi-foreground-as-entered'], [2040, 'mc-multi-foreground']])('Monte Carlo paired, year %s', (year, testId) => {
    useMonteCarloStore.setState({
      handoff: null, result: null,
      multiHandoff: { ...handoff, items: [{ archetypeId: 'a1', archetypeName: 'Bike' }] },
      multiResult: { ...run, compute_database: year ? 'db2040' : null, foreground_year: year, differences: [],
        items: [{ archetype_id: 'a1', archetype_name: 'Bike', distributions: dist, evolving_materials: 3 }] } as unknown as MonteCarloMultiResult,
    } as never)
    render(<MonteCarloPage />)
    expect(screen.getByTestId(testId)).toBeInTheDocument()
  })
})
