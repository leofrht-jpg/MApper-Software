// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * pLCA Developer: the Base database dropdown offers only the databases the
 * backend says premise can transform. biosphere3 used to be listed and was
 * refused only after it was picked. The others are counted in one line, with
 * each name and its reason behind Details; with none usable the dropdown is
 * disabled and the line becomes a warning naming the supported range.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import * as client from '../src/api/client'
import type { PLCABaseVersion } from '../src/api/client'
import { PLCADeveloper } from '../src/pages/PLCADeveloper'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectStore } from '../src/stores/projectStore'

const SCENARIOS = {
  iams: ['remind'], ssps: ['SSP1-NPi'], ssps_by_iam: { remind: ['SSP1-NPi'] },
  years: [2025, 2030], key_configured: true, premise_version: '2.5.2',
  ecoinvent_versions: ['3.5', '3.10', '3.11', '3.12'],
}

const BIOSPHERE_MSG = "Cannot tell which ecoinvent version 'biosphere3' is: its name does not "
  + 'contain one (for example ecoinvent-3.12-cutoff) and it carries no version metadata. '
  + 'premise 2.5.2 supports ecoinvent 3.5 to 3.12.'
const EI13_MSG = "premise 2.5.2 does not support ecoinvent 3.13 (base database "
  + "'ecoinvent-3.13-cutoff'). It supports ecoinvent 3.5 to 3.12."

const ok = (name: string, version: string): PLCABaseVersion => ({
  base_db: name, version, source: 'name', supported: true, premise_version: '2.5.2', message: null,
})
const refused = (name: string, version: string | null, message: string): PLCABaseVersion => ({
  base_db: name, version, source: version ? 'name' : null, supported: false,
  premise_version: '2.5.2', message,
})

function seed(names: string[]) {
  useProjectStore.setState({
    currentProject: 'p',
    databases: names.map((name) => ({ name, is_prospective: false })),
  } as never)
  usePLCAStore.setState({
    scenarios: SCENARIOS, databases: [], isLoading: false, error: null, activeJob: null,
    fetchScenarios: vi.fn(async () => {}),
    fetchDatabases: vi.fn(async () => {}),
  } as never)
}

async function renderPage() {
  await act(async () => { render(<PLCADeveloper />) })
}

function baseSelect(): HTMLSelectElement {
  return screen.getByText('Base database').parentElement!.querySelector('select')!
}

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(client, 'getPLCABaseVersion').mockImplementation(async (name) => ok(name, '3.12'))
})
afterEach(() => { cleanup() })

describe('Base database dropdown', () => {
  it('offers only supported databases and names the others behind Details', async () => {
    seed(['biosphere3', 'ecoinvent-3.12-cutoff', 'ecoinvent-3.13-cutoff'])
    vi.spyOn(client, 'getPLCABaseCandidates').mockResolvedValue([
      ok('ecoinvent-3.12-cutoff', '3.12'),
      refused('biosphere3', null, BIOSPHERE_MSG),
      refused('ecoinvent-3.13-cutoff', '3.13', EI13_MSG),
    ])
    await renderPage()

    const select = baseSelect()
    expect(Array.from(select.options).map((o) => o.value)).toEqual(['ecoinvent-3.12-cutoff'])
    expect(select.value).toBe('ecoinvent-3.12-cutoff')
    expect(select).not.toBeDisabled()

    expect(screen.getByTestId('plca-hidden-count'))
      .toHaveTextContent('2 databases not listed: premise cannot use them as a base.')
    expect(screen.queryByTestId('plca-no-base')).toBeNull()

    const body = screen.getByTestId('plca-hidden-details-body')
    expect(body).not.toBeVisible()
    fireEvent.click(screen.getByTestId('plca-hidden-details-toggle'))
    expect(body).toBeVisible()
    expect(body).toHaveTextContent(`biosphere3: ${BIOSPHERE_MSG}`)
    expect(body).toHaveTextContent(`ecoinvent-3.13-cutoff: ${EI13_MSG}`)
  })

  it('shows no note when every database is usable', async () => {
    seed(['ecoinvent-3.12-cutoff'])
    vi.spyOn(client, 'getPLCABaseCandidates').mockResolvedValue([ok('ecoinvent-3.12-cutoff', '3.12')])
    await renderPage()
    expect(screen.queryByTestId('plca-hidden-bases')).toBeNull()
  })

  it('disables the dropdown and warns with the supported range when nothing is usable', async () => {
    seed(['biosphere3'])
    vi.spyOn(client, 'getPLCABaseCandidates').mockResolvedValue([
      refused('biosphere3', null, BIOSPHERE_MSG),
    ])
    await renderPage()

    const select = baseSelect()
    expect(select).toBeDisabled()
    expect(Array.from(select.options).map((o) => o.text)).toEqual(['(no database premise can use)'])
    expect(screen.getByTestId('plca-no-base')).toHaveTextContent(
      'No database in this project can be a premise base: premise 2.5.2 supports ecoinvent 3.5 to 3.12.',
    )
    expect(screen.queryByTestId('plca-hidden-count')).toBeNull()
    expect(screen.getByTestId('plca-hidden-details-body')).toHaveTextContent(`biosphere3: ${BIOSPHERE_MSG}`)
    expect(screen.getByRole('button', { name: /Generate/ })).toBeDisabled()
  })

  it('refetches when the project database list changes and moves off a vanished selection', async () => {
    seed(['biosphere3', 'ecoinvent-3.12-cutoff'])
    const spy = vi.spyOn(client, 'getPLCABaseCandidates').mockResolvedValue([
      ok('ecoinvent-3.12-cutoff', '3.12'),
      refused('biosphere3', null, BIOSPHERE_MSG),
    ])
    await renderPage()
    expect(baseSelect().value).toBe('ecoinvent-3.12-cutoff')

    spy.mockResolvedValue([
      ok('ecoinvent-3.10-cutoff', '3.10'),
      refused('biosphere3', null, BIOSPHERE_MSG),
    ])
    await act(async () => {
      useProjectStore.setState({
        databases: [
          { name: 'biosphere3', is_prospective: false },
          { name: 'ecoinvent-3.10-cutoff', is_prospective: false },
        ],
      } as never)
    })
    expect(spy).toHaveBeenCalledTimes(2)
    expect(Array.from(baseSelect().options).map((o) => o.value)).toEqual(['ecoinvent-3.10-cutoff'])
    expect(baseSelect().value).toBe('ecoinvent-3.10-cutoff')
  })
})
