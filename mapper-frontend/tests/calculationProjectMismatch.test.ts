/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * A calculation refused because the backend is on another project makes the app
 * resync its project, and says why in plain text.
 *
 * The five calculation routes answer 409 `project_state_mismatch`. The impact
 * and AESA calls have their own fetch code, which threw the raw JSON answer and
 * never resynced, so the next attempt would have been refused as well.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'

import * as client from '../src/api/client'

const MESSAGE = "Project state mismatch: client expects 'A' but backend is on 'B'. Refresh the page or switch projects."
const MISMATCH = JSON.stringify({ detail: {
  error: 'project_state_mismatch', message: MESSAGE, expected_project: 'A', current_project: 'B',
} })

const CALLS: ReadonlyArray<readonly [string, string, () => Promise<unknown>]> = [
  ['calculateArchetypeLCA', '/lca/calculate-archetype', () => client.calculateArchetypeLCA('a', 'all', [['m']])],
  ['calculateMultiProductLCA', '/lca/calculate-multi-product', () => client.calculateMultiProductLCA({ items: [], methods: [['m']], scope: 'all' } as never)],
  ['startImpactCalculation', '/impact/calculate', () => client.startImpactCalculation({} as never)],
  ['startImpactScenarios', '/impact/calculate-scenarios', () => client.startImpactScenarios({} as never)],
  ['computeAESA', '/aesa/compute', () => client.computeAESA({} as never)],
]

const onMismatch = vi.fn()
let fetchSpy: ReturnType<typeof vi.fn>

function answer(status: number, body: string) {
  fetchSpy = vi.fn(async () => new Response(body, { status }))
  vi.stubGlobal('fetch', fetchSpy)
}
const failure = (call: () => Promise<unknown>) => call().then(() => { throw new Error('did not fail') }, (e: Error) => e)

beforeEach(() => { onMismatch.mockClear(); client.configureProjectGuard(() => 'A', onMismatch) })
afterEach(() => { client.configureProjectGuard(() => null, () => {}); vi.unstubAllGlobals() })

describe('a calculation refused for the wrong project', () => {
  for (const [name, path, call] of CALLS) {
    it(`${name} resyncs the project once and shows the message`, async () => {
      answer(409, MISMATCH)
      const e = await failure(call)
      expect(String(fetchSpy.mock.calls[0][0])).toMatch(new RegExp(`${path}$`))
      expect(onMismatch).toHaveBeenCalledTimes(1)
      expect(onMismatch).toHaveBeenCalledWith(MESSAGE)
      expect(e.message).toBe(MESSAGE)
    })

    it(`${name} does not resync on another 409`, async () => {
      answer(409, JSON.stringify({ detail: 'Something else is in the way' }))
      const e = await failure(call)
      expect(onMismatch).not.toHaveBeenCalled()
      expect(e.message).toContain('Something else is in the way')
    })
  }
})
