// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * Single product > Projected: a superstructure (year-less) database is listed
 * but cannot be selected.
 *
 * premise reassigns every activity code in a superstructure export, so a run
 * against one fell back to base ecoinvent for every row and the chart said
 * "No data for the selected method" (a student on Windows 0.5.3,
 * ecoinvent-3.12-cutoff_premise_remind_ssp1-npi_superstructure_2030-2050).
 */

import { describe, it, expect, beforeEach, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { SingleProductProjectedPanel } from '../src/components/impact/SingleProductProjectedPanel'
import { useBOMStore } from '../src/stores/bomStore'
import { useParameterStore } from '../src/stores/parameterStore'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectSettingsStore } from '../src/stores/projectSettingsStore'
import { useSingleProductImpactStore } from '../src/stores/singleProductImpactStore'
import { SUPERSTRUCTURE_DISABLED_TITLE } from '../src/utils/prospectiveDbs'

const GWP = ['EF v3.1', 'climate change', 'GWP100']
vi.mock('../src/api/client', async () => {
  const actual = await vi.importActual<typeof import('../src/api/client')>('../src/api/client')
  return {
    ...actual,
    getMethods: vi.fn(async () => [{ family: 'EF v3.1', categories: [{ category: 'climate change', indicators: [{ indicator: 'GWP100', tuple: GWP }] }] }]),
  }
})

const ARC = {
  id: 'ev9', name: 'EV9', folder: null, material_count: 2, unlinked_count: 0,
  stages: ['Manufacturing'], stage_annual: {}, stage_basis: { Manufacturing: 'per_unit' },
  stage_ids: {}, validation_error_rows: 0,
} as never

const SUP = 'ei_premise_remind_ssp1-npi_superstructure_2030-2050'
const DBS = [
  { name: 'db2030', base_db: 'ei', iam: 'remind', ssp: 'SSP1-NPi', year: 2030, years: [2030], mode: 'separate', created_at: 'x' },
  { name: 'db2040', base_db: 'ei', iam: 'remind', ssp: 'SSP1-NPi', year: 2040, years: [2040], mode: 'separate', created_at: 'x' },
  { name: SUP, base_db: 'ei', iam: 'remind', ssp: 'SSP1-NPi', year: null, years: [2030, 2040, 2050], mode: 'superstructure', created_at: 'x' },
]
const GROUP = 'ei|remind|SSP1-NPi'

const box = (name: string) => screen.getByTestId(`single-product-projected-db-${name}`) as HTMLInputElement
const counter = () => screen.getByText((_, el) => el?.tagName === 'SPAN' && /^· \d+\/\d+$/.test(el.textContent?.trim() ?? '')).textContent!.trim()
const savedDbs = () => useSingleProductImpactStore.getState().projectedConfigByArc.ev9?.selectedDbs ?? []

beforeEach(() => {
  // @ts-expect-error stub
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  useSingleProductImpactStore.getState().reset()
  useBOMStore.setState({ archetypes: [ARC] } as never)
  useProjectSettingsStore.setState({ settings: { use_phase_basis: 'one_year' } } as never)
  useParameterStore.setState({ table: { parameters: {}, scenarios: [] }, selectedScenarios: [] } as never)
  usePLCAStore.setState({ databases: DBS, fetchDatabases: async () => {} } as never)
})

describe('a superstructure database in the LCI scenarios picker', () => {
  it('is listed disabled, with the shared tooltip, and the counter leaves it out', () => {
    render(<SingleProductProjectedPanel archetypeId="ev9" />)
    expect(box(SUP).disabled).toBe(true)
    expect(box(SUP).closest('label')!.getAttribute('title')).toBe(SUPERSTRUCTURE_DISABLED_TITLE)
    expect(box('db2030').disabled).toBe(false)
    expect(counter()).toBe('· 0/2')
  })

  it('cannot be ticked, directly or through All years', async () => {
    render(<SingleProductProjectedPanel archetypeId="ev9" />)
    await act(async () => { fireEvent.click(box(SUP)) })
    expect(box(SUP).checked).toBe(false)
    await act(async () => { fireEvent.click(screen.getByTestId(`single-product-projected-traj-all-${GROUP}`)) })
    expect(box('db2030').checked).toBe(true)
    expect(box('db2040').checked).toBe(true)
    expect(box(SUP).checked).toBe(false)
    expect(savedDbs()).not.toContain(SUP)
    expect(counter()).toBe('· 2/2')
  })

  it('is dropped from a selection saved before the guard existed', async () => {
    const store = useSingleProductImpactStore.getState()
    store.setProjectedConfigForArc('ev9', { scope: 'all', selectedMethods: [GWP], selectedDbs: [SUP, 'db2030'] })
    store.setProjectedCustomized('ev9', true)
    render(<SingleProductProjectedPanel archetypeId="ev9" />)
    expect(box(SUP).checked).toBe(false)
    expect(box('db2030').checked).toBe(true)
    expect(counter()).toBe('· 1/2')
    // The next edit saves the cleaned selection, never the superstructure.
    await act(async () => { fireEvent.click(box('db2040')) })
    expect(savedDbs()).toEqual(['db2030', 'db2040'])
  })
})
