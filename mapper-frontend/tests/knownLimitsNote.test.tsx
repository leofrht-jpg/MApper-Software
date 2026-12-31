/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { KnownLimitsNote } from '../src/components/impact/KnownLimitsNote'
import { MethodPicker } from '../src/components/MethodPicker'
import * as client from '../src/api/client'
import { useProjectStore } from '../src/stores/projectStore'

/** The backend decides which notice applies (core/known_limits.py); the UI only
 *  shows it: one line, the text, the indicators and the databases in Details. */
const EF_CARC = ['EF v3.1', 'human toxicity: carcinogenic', 'CTUh']
const EF_GW = ['EF v3.1', 'climate change', 'GWP100']
const RE_GW = ['ReCiPe', 'climate change', 'GWP1000']
const OLDER: client.KnownLimit = { code: 'older_lcia_factors', message: 'Made for ecoinvent 3.9.', methods: [EF_CARC], databases: [] }
const BIOGENIC: client.KnownLimit = { code: 'biogenic_co2_not_credited', message: 'Uptake not credited.', methods: [RE_GW], databases: [] }
const COKE = (db: string, methods = [EF_CARC]): client.KnownLimit => ({ code: 'coke_error_ecoinvent_310', message: 'Coke error.', methods, databases: [db] })
const family = (name: string, tuple: string[]) => ({ family: name, categories: [{ category: tuple[1], indicators: [{ indicator: tuple[2], unit: 'x', tuple }] }] })

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(client, 'getMethods').mockResolvedValue([family('EF v3.1', EF_GW), family('ReCiPe', RE_GW)] as never)
})
afterEach(cleanup)

const codes = () => [...document.querySelectorAll('[data-code]')].map((e) => e.getAttribute('data-code'))

describe('<KnownLimitsNote>', () => {
  it('shows nothing without notices, and for a result from before they were recorded', () => {
    const { container, rerender } = render(<KnownLimitsNote limits={[]} />)
    expect(container.innerHTML).toBe('')
    rerender(<KnownLimitsNote limits={null} />)
    expect(container.innerHTML).toBe('')
  })

  it('one line, with the text, the indicators and the databases in Details', () => {
    render(<KnownLimitsNote limits={[COKE('ei-3.10')]} testId="n" />)
    expect(screen.getByTestId('n-coke_error_ecoinvent_310-summary').textContent).toMatch(/coke error/)
    const body = screen.getByTestId('n-coke_error_ecoinvent_310-details-body')
    expect(body.style.display).toBe('none')
    fireEvent.click(screen.getByTestId('n-coke_error_ecoinvent_310-details-toggle'))
    expect(body.style.display).toBe('block')
    expect(body.textContent).toContain('Coke error.')
    expect(body.textContent).toContain('human toxicity: carcinogenic')
    expect(body.textContent).toContain('ei-3.10')
  })

  it('several results with the same notice make one line, with every indicator and database', () => {
    render(<KnownLimitsNote limits={[COKE('a'), COKE('b', [RE_GW]), COKE('a')]} testId="n" />)
    expect(codes()).toEqual(['coke_error_ecoinvent_310'])
    const text = screen.getByTestId('n-coke_error_ecoinvent_310-details-body').textContent!
    expect(text).toContain('a, b')
    expect(text).toContain('human toxicity: carcinogenic')
    expect(text).toContain('climate change')
  })
})

describe('beside the family in <MethodPicker>', () => {
  it('shows the notices of the selected family only', async () => {
    vi.spyOn(client, 'getKnownLimits').mockResolvedValue([OLDER, BIOGENIC])
    render(<MethodPicker onChange={() => {}} />)
    await waitFor(() => expect(codes()).toEqual(['older_lcia_factors']))
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'ReCiPe' } })
    expect(codes()).toEqual(['biogenic_co2_not_credited'])
  })

  it('the picker works while the check runs and when it fails', async () => {
    vi.spyOn(client, 'getKnownLimits').mockRejectedValue(new Error('no'))
    render(<MethodPicker onChange={() => {}} />)
    await waitFor(() => expect(screen.getByRole('combobox')).toHaveProperty('value', 'EF v3.1'))
    expect(codes()).toEqual([])
  })

  it('asks again when the methods or the databases change', async () => {
    const get = vi.spyOn(client, 'getKnownLimits').mockResolvedValue([])
    render(<MethodPicker onChange={() => {}} />)
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1))
    get.mockResolvedValue([OLDER])
    act(() => { window.dispatchEvent(new CustomEvent('lcia-library-changed')) })
    await waitFor(() => expect(codes()).toEqual(['older_lcia_factors']))
    get.mockResolvedValue([])
    act(() => { useProjectStore.setState({ databases: [] }) })
    await waitFor(() => expect(codes()).toEqual([]))
  })
})

describe('every result surface shows the recorded notices', () => {
  it.each([
    ['components/impact/SingleProductStaticPanel.tsx', 'activeResult.known_limits'],
    ['components/impact/SingleProductProjectedPanel.tsx', 'activeRun.result.known_limits'],
    ['components/impact/MultiProductLCA.tsx', 'it.archetype_result ?? it.activity_result)?.known_limits'],
    ['components/impact/ProjectedImpactPanel.tsx', 'sc.result.known_limits'],
    ['components/dsm/DSMImpactPanel.tsx', 'limits={displayLimits}'],
    ['pages/LCACalculator.tsx', 'r.known_limits'],
    ['pages/AESADashboard.tsx', 'result?.known_limits'],
  ])('%s', async (file, expression) => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const source = readFileSync(resolve(__dirname, '..', 'src', file), 'utf8')
    expect(source).toContain('<KnownLimitsNote')
    expect(source).toContain(expression)
  })
})
