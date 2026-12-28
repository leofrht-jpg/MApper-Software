/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/* eslint-disable @typescript-eslint/no-explicit-any */
/**
 * The LCA Calculator's score uses the selected database, and the result says
 * which one. The page used to send none, so a page set to a 2040 scenario
 * showed the static score while its contribution tree was right.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import * as client from '../src/api/client'
import { DialogHost } from '../src/components/ui/dialogs'
import { LCACalculator } from '../src/pages/LCACalculator'
import { useBOMStore } from '../src/stores/bomStore'
import { useSessionStateStore } from '../src/stores/sessionStateStore'

const GWP = ['EF v3.1', 'climate change', 'GWP100']
const PATTERN = 'ei_premise_remind_SSP2-NPi'
const pro = (year: number) => ({
  name: `${PATTERN}_${year}`, records: 90, modified: null, is_prospective: true,
  prospective_meta: { base_db: 'ei', iam: 'remind', ssp: 'SSP2-NPi', year, mode: 'separate' as const },
})
// The small helper database comes FIRST, as in a real project.
const DBS = [
  { name: 'biosphere3', records: 500, modified: null, is_prospective: false },
  { name: 'helper-tailpipe', records: 12, modified: null, is_prospective: false },
  { name: 'ei-small', records: 60, modified: null, is_prospective: false },
  { name: 'ei', records: 100, modified: null, is_prospective: false },
  pro(2030), pro(2040),
]
const ARC = {
  id: 'a1', name: 'Bike', folder: null, material_count: 1, unlinked_count: 0, stages: ['Manufacturing'],
  stage_annual: {}, stage_basis: { Manufacturing: 'per_unit' }, stage_ids: {}, validation_error_rows: 0,
}
const ACT = { key: 'ei|c1', code: 'c1', name: 'steel', product: 'steel', location: 'GLO', unit: 'kg', database: 'ei' }
const results = [{ method: GWP, method_label: 'GWP100', score: 10, unit: 'kg', contributions: [] }]

let arcSpy: any
let actSpy: any
beforeEach(() => {
  vi.restoreAllMocks()
  // @ts-expect-error stub
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  vi.spyOn(client, 'getDatabases').mockResolvedValue(DBS as any)
  vi.spyOn(client, 'getActivities').mockResolvedValue({ items: [ACT], total: 1 } as any)
  vi.spyOn(client, 'searchAllActivities').mockResolvedValue([ACT] as any)
  vi.spyOn(client, 'getMethods').mockResolvedValue([{ family: 'EF v3.1', categories: [{ category: 'climate change', indicators: [{ indicator: 'GWP100', tuple: GWP }] }] }] as any)
  arcSpy = vi.spyOn(client, 'calculateArchetypeLCA').mockImplementation(async (id: any, scope: any, _m: any, o: any = {}) => ({
    archetype_id: id, archetype_name: 'Bike', scope, amount: 1, stage_amounts: {}, stages_included: ['Manufacturing'],
    elapsed_seconds: 1, compute_database: o.computeDatabase ?? null, warnings: [], results,
    foreground_year: null, evolving_materials: 0,
  } as any))
  actSpy = vi.spyOn(client, 'calculateActivityLCA').mockImplementation(async (_a: any, _m: any, o: any = {}) => ({
    results, elapsed_seconds: 1, compute_database: o.computeDatabase ?? null, warnings: [], link_translation: [],
  } as any))
  useBOMStore.setState({ archetypes: [ARC], folders: [], fetchArchetypes: vi.fn() } as any)
})
afterEach(cleanup)

type Kind = 'archetype' | 'activity'
const set = (k: string, v: unknown) => useSessionStateStore.getState().setValue(`lcaCalculator.${k}`, v)

async function page(kind: Kind, pattern?: string, year?: number, act_: any = ACT) {
  set('fuMode', kind)
  if (kind === 'archetype') set('selectedArchetypes', [ARC])
  else set('actDemand', [{ act: act_, amount: 3 }])
  if (pattern) set('computePattern', pattern)
  if (year) set('computeYear', year)
  const u = render(<><LCACalculator /><DialogHost /></>)
  await waitFor(() => expect((calcButton(u.container) as HTMLButtonElement).disabled).toBe(false))
  await waitFor(() => expect(optionValues(u.container)).toContain('ei'))
  return u
}
const optionValues = (c: HTMLElement) => Array.from(c.querySelectorAll('option')).map((o) => o.value)
const calcButton = (c: HTMLElement) => Array.from(c.querySelectorAll('button')).find((b) => /^Calculate/.test((b.textContent ?? '').trim()))!
const calculate = async (c: HTMLElement) => { await act(async () => { fireEvent.click(calcButton(c)) }) }
const sent = (kind: Kind) => (kind === 'archetype' ? arcSpy.mock.calls.at(-1)[3] : actSpy.mock.calls.at(-1)[2]).computeDatabase
const line = () => screen.getByTestId('lca-result-database').textContent

describe.each<Kind>(['archetype', 'activity'])('%s score', (kind) => {
  it.each([['ei', undefined, 'ei'], [PATTERN, 2030, `${PATTERN}_2030`], [PATTERN, 2040, `${PATTERN}_2040`]])(
    'is asked for in the selected database (%s, %s)', async (pattern, year, want) => {
      const { container } = await page(kind, pattern, year)
      await calculate(container)
      expect(sent(kind)).toBe(want)
    })

  it('the result names its database and year', async () => {
    const { container } = await page(kind, PATTERN, 2040)
    await calculate(container)
    expect(line()).toBe('Calculated with REMIND SSP2-NPI · 2040')
    expect(screen.queryByTestId('lca-selection-changed')).toBeNull()
  })

  it('after a change of year, the old score says it is not for the new selection', async () => {
    const { container } = await page(kind, PATTERN, 2030)
    await calculate(container)
    await act(async () => { set('computeYear', 2040) })
    expect(line()).toBe('Calculated with REMIND SSP2-NPI · 2030')
    expect(screen.getByTestId('lca-selection-changed').textContent).toContain('REMIND SSP2-NPI · 2030')
    await calculate(container)
    expect(line()).toBe('Calculated with REMIND SSP2-NPI · 2040')
    expect(screen.queryByTestId('lca-selection-changed')).toBeNull()
  })

  it('in multi-year mode, the score says which year it is for', async () => {
    const { container } = await page(kind, PATTERN, 2030)
    await calculate(container)
    await act(async () => { set('yearMode', 'multi') })
    expect(line()).toContain('This score is for 2030')
  })
})

describe.each<Kind>(['archetype', 'activity'])('%s score, nothing selected', (kind) => {
  it('is calculated as linked, not in the largest or first database', async () => {
    // 'ei' is the larger static database; the product is linked to 'ei-small'.
    const { container } = await page(kind)
    await calculate(container)
    expect(sent(kind)).toBeNull()
  })
})

describe('as linked', () => {
  it('names the databases really used, in the result and the Configuration summary', async () => {
    actSpy.mockResolvedValueOnce({ results, elapsed_seconds: 1, compute_database: null, databases_used: ['ei-small', `${PATTERN}_2030`], warnings: [], link_translation: [] })
    const { container } = await page('activity')
    await calculate(container)
    expect(line()).toBe('Calculated as linked, in ei-small, REMIND SSP2-NPI · 2030')
    fireEvent.click(screen.getByText('Configuration'))
    expect(container.textContent).toContain('as linked · EF v3.1')
  })

  it('offers no year and no multi-year run', async () => {
    const { container } = await page('archetype')
    expect(container.textContent).toContain('Select a prospective database to choose a year.')
    const multi = Array.from(container.querySelectorAll('button')).filter((b) => b.textContent === 'multi').at(-1) as HTMLButtonElement
    expect(multi.disabled).toBe(true)
  })

  it('the tree gets no database either, so it agrees with the score', async () => {
    const tree = vi.spyOn(client, 'runContributionAnalysis').mockImplementation(() => new Promise(() => {}))
    const { container } = await page('archetype')
    await calculate(container)
    await act(async () => { fireEvent.click(Array.from(container.querySelectorAll('button')).find((b) => /Build supply chain tree/i.test(b.textContent ?? ''))!) })
    expect(tree.mock.calls[0][0]).toMatchObject({ compute_database: null, year: null })
  })

  it.each([[null, 'ei', 'as linked', 'ei'], ['ei', null, 'with ei', 'as linked']])(
    'switching from %s to %s marks the old score', async (from, to, was, now) => {
      const { container } = await page('archetype', from ?? undefined)
      await calculate(container)
      expect(screen.queryByTestId('lca-selection-changed')).toBeNull()
      await act(async () => { set('computePattern', to) })
      const note = screen.getByTestId('lca-selection-changed').textContent
      expect(note).toContain(`Calculated ${was}, not with the current selection`)
      expect(note).toContain(`calculated ${was}. The selection is now ${now}.`)
    })

  it('picking an activity does not select its database', async () => {
    const { container } = await page('activity', undefined, undefined, { ...ACT, key: 'x', database: `${PATTERN}_2030` })
    await calculate(container)
    expect(sent('activity')).toBeNull()
  })

  it('a selection whose database is gone goes back to as linked', async () => {
    const { container } = await page('archetype', 'deleted-db')
    await calculate(container)
    expect(sent('archetype')).toBeNull()
  })
})

const summary = (o: object) => ({ database: 'ei', base_database: null, linked: 12, by_code: 0, by_attributes: 12, fell_back: 0, fallbacks: [], ...o })
it.each<[string, any, string | undefined, number | undefined, string]>([
  ['static', { compute_database: 'ei', databases_used: ['ei'], link_translation: [summary({ moved_from: { 'ei-small': 12 } })] }, 'ei', undefined,
    'Calculated with ei. 12 linked activities were taken from ei instead of ei-small'],
  ['static, one', { compute_database: 'ei', databases_used: ['ei'], link_translation: [summary({ moved_from: { [`${PATTERN}_2030`]: 1 } })] }, 'ei', undefined,
    'Calculated with ei. 1 linked activity was taken from ei instead of REMIND SSP2-NPI · 2030'],
  ['prospective from its base', { compute_database: `${PATTERN}_2040`, databases_used: [`${PATTERN}_2040`], link_translation: [summary({ database: `${PATTERN}_2040`, base_database: 'ei', moved_from: { ei: 12 } })] }, PATTERN, 2040,
    'Calculated with REMIND SSP2-NPI · 2040'],
  ['prospective, activity of another year', { compute_database: `${PATTERN}_2040`, databases_used: [`${PATTERN}_2030`], link_translation: [] }, PATTERN, 2040,
    'Calculated with REMIND SSP2-NPI · 2040; linked activities kept in their own database: REMIND SSP2-NPI · 2030'],
])('says which activities were moved (%s)', async (_n, res, pattern, year, want) => {
  actSpy.mockResolvedValueOnce({ results, elapsed_seconds: 1, warnings: [], ...res })
  const { container } = await page('activity', pattern, year)
  await calculate(container)
  expect(line()).toBe(want)
})

it('gives no count over several archetypes, which can share an activity', async () => {
  useBOMStore.setState({ archetypes: [ARC, { ...ARC, id: 'a2', name: 'Cart' }] } as any)
  arcSpy.mockImplementation(async (id: any) => ({
    archetype_id: id, archetype_name: id, scope: 'all', amount: 1, stage_amounts: {}, stages_included: [], elapsed_seconds: 1,
    compute_database: 'ei', databases_used: ['ei'], warnings: [], results, evolving_materials: 0,
    link_translation: [summary({ moved_from: { 'ei-small': 12 } })],
  }))
  set('selectedArchetypes', [ARC, { ...ARC, id: 'a2', name: 'Cart' }])
  set('computePattern', 'ei'); set('fuMode', 'archetype')
  const { container } = render(<><LCACalculator /><DialogHost /></>)
  await waitFor(() => expect((calcButton(container) as HTMLButtonElement).disabled).toBe(false))
  await calculate(container)
  expect(line()).toBe('Calculated with ei. Linked activities were taken from ei instead of ei-small')
})

it('a refusal shows the reason of the server', async () => {
  arcSpy.mockRejectedValueOnce(new Error('The database helper-tailpipe does not hold 5 of 5 linked activities.'))
  const { container } = await page('archetype', 'helper-tailpipe')
  await calculate(container)
  expect(container.textContent).toContain('does not hold 5 of 5 linked activities')
})

it.each([[null, 'static'], ['ei', 'prospective']])('links that stayed in their own database are told (%s base)', async (base, kind) => {
  const db = kind === 'static' ? 'ei' : `${PATTERN}_2030`
  arcSpy.mockResolvedValueOnce({
    archetype_id: 'a1', archetype_name: 'Bike', scope: 'all', amount: 1, stage_amounts: {}, stages_included: [],
    elapsed_seconds: 1, compute_database: db, warnings: [], results, evolving_materials: 0,
    link_translation: [{ database: db, base_database: base, linked: 9, by_code: 8, by_attributes: 0, fell_back: 1,
      fallbacks: [{ database: 'helper-tailpipe', code: 'z', name: 'exhaust', location: 'GLO', reason: 'missing' }] }],
  })
  const { container } = await page('archetype', kind === 'static' ? 'ei' : PATTERN, kind === 'static' ? undefined : 2030)
  await calculate(container)
  if (kind === 'static') {
    expect(line()).toBe('Calculated with ei; 1 linked activity is not in it and kept its own database')
    expect(screen.queryByTestId('lca-calculator-links')).toBeNull()
  } else {
    expect(screen.getByTestId('lca-calculator-links')).toBeInTheDocument()
  }
})

it.each([[undefined, 1], [2, 0]])('a contribution tree from before the fix says so (evolving_materials %s)', async (evolving, want) => {
  useBOMStore.setState({ archetypes: [{ ...ARC, evolving_materials: 2 }] } as any)
  vi.spyOn(client, 'runContributionAnalysis').mockResolvedValue({
    result_type: 'single_product', target_type: 'archetype', target_label: 'Bike', method: GWP, method_unit: 'kg', score: 10,
    scope: 'all', year: 2040, compute_database: `${PATTERN}_2040`, evolving_materials: evolving,
    top_technosphere: { items: [], rest_amount: 0, rest_percentage: 0 }, top_biosphere: [],
    supply_chain_sankey: { nodes: [], links: [] },
    supply_chain_tree: { name: 'x', key: 'x', amount: 1, unit: 'kg', impact: 10, percentage: 100, children: [], location: '', database: 'ei' },
    by_stage: [], cutoff: 0.01, max_depth: 3, warnings: [], link_translation: [],
  } as any)
  const { container } = await page('archetype', PATTERN, 2040)
  await calculate(container)
  await act(async () => { fireEvent.click(Array.from(container.querySelectorAll('button')).find((b) => /Build supply chain tree/i.test(b.textContent ?? ''))!) })
  await waitFor(() => expect(container.textContent).toContain('Contribution analysis'))
  expect(container.querySelectorAll('[data-code="result_predates_evolution_fix"]')).toHaveLength(want)
})
