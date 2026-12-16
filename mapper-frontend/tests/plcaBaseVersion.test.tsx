// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * pLCA Developer: the base database's ecoinvent version is checked before
 * anything starts. 0.5.1 sent every base to premise as 3.10 and a 3.12 base
 * failed at run time with "'NoneType' object is not callable". Now the page
 * asks the backend, shows the version, and refuses an unsupported base with
 * the backend's sentence (Generate disabled). A refused POST shows `detail`,
 * not the raw JSON.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen } from '@testing-library/react'

import * as client from '../src/api/client'
import { PLCADeveloper } from '../src/pages/PLCADeveloper'
import { usePLCAStore } from '../src/stores/plcaStore'
import { useProjectStore } from '../src/stores/projectStore'

const SCENARIOS = {
  iams: ['remind'], ssps: ['SSP1-NPi'], ssps_by_iam: { remind: ['SSP1-NPi'] },
  years: [2025, 2030], key_configured: true, premise_version: '2.5.2',
  ecoinvent_versions: ['3.10', '3.11', '3.12'],
}

function seed(baseDb: string) {
  useProjectStore.setState({
    currentProject: 'p',
    databases: [{ name: baseDb, is_prospective: false }],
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

beforeEach(() => { vi.restoreAllMocks() })
afterEach(() => { cleanup() })

describe('base database version', () => {
  it('shows the detected version for a supported base', async () => {
    seed('ecoinvent-3.12-cutoff')
    const spy = vi.spyOn(client, 'getPLCABaseVersion').mockResolvedValue({
      base_db: 'ecoinvent-3.12-cutoff', version: '3.12', source: 'name',
      supported: true, premise_version: '2.5.2', message: null,
    })
    await renderPage()
    expect(spy).toHaveBeenCalledWith('ecoinvent-3.12-cutoff')
    expect(screen.getByTestId('plca-base-version'))
      .toHaveTextContent('ecoinvent 3.12 (from its name), premise 2.5.2')
    expect(screen.queryByTestId('plca-base-refused')).toBeNull()
    expect(screen.getByTestId('plca-download-note')).toHaveTextContent(
      'Scenario files are downloaded on first use: this needs internet and the premise key.',
    )
  })

  it('offers exactly the pathways the backend lists for the IAM', async () => {
    seed('ecoinvent-3.12-cutoff')
    vi.spyOn(client, 'getPLCABaseVersion').mockResolvedValue({
      base_db: 'ecoinvent-3.12-cutoff', version: '3.12', source: 'name',
      supported: true, premise_version: '2.5.2', message: null,
    })
    await renderPage()
    const sspSelect = screen.getByDisplayValue(/SSP1-NPi/) as HTMLSelectElement
    expect(Array.from(sspSelect.options).map((o) => o.value)).toEqual(['SSP1-NPi'])
  })

  it('refuses an unsupported base before starting, with the backend sentence', async () => {
    seed('ecoinvent-3.13-cutoff')
    const message = 'premise 2.5.2 does not support ecoinvent 3.13 (base database '
      + "'ecoinvent-3.13-cutoff'). It supports ecoinvent 3.5 to 3.12."
    vi.spyOn(client, 'getPLCABaseVersion').mockResolvedValue({
      base_db: 'ecoinvent-3.13-cutoff', version: '3.13', source: 'name',
      supported: false, premise_version: '2.5.2', message,
    })
    await renderPage()
    expect(screen.getByTestId('plca-base-refused')).toHaveTextContent(message)
    const generate = screen.getByRole('button', { name: /Generate/ })
    expect(generate).toBeDisabled()
  })
})

describe('a refused start shows the sentence, not JSON', () => {
  it('throws the detail string', async () => {
    const detail = 'premise 2.5.2 does not support ecoinvent 3.13.'
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail }), { status: 400 }),
    )
    await expect(client.startPLCAGeneration({
      base_db: 'ecoinvent-3.13-cutoff', iam: 'remind', ssp: 'SSP1-NPi', years: [2025, 2030],
    })).rejects.toThrow(new Error(detail))
  })

  it('keeps the status and body when there is no detail string', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('boom', { status: 500 }))
    await expect(client.startPLCAGeneration({
      base_db: 'x', iam: 'remind', ssp: 'SSP1-NPi', years: [2025],
    })).rejects.toThrow('POST /plca/generate failed: 500 boom')
  })
})
