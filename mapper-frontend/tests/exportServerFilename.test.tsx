/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { exportAESA, exportImpact, exportSubsystemDSM } from '../src/api/client'

// The export download helpers must PREFER the backend's Content-Disposition
// filename over the client-built fallback — the server name carries the
// contributing subsystem (e.g. AESA passes []). This is the JS half of the
// cross-origin fix: the backend now exposes the header (CORS expose_headers),
// so the browser can read it here. Assert the anchor's `download` = server name.

let lastAnchor: { download: string; href: string; click: () => void }

function makeFetchMock(contentDisposition: string | null) {
  return vi.fn().mockResolvedValue({
    ok: true,
    headers: { get: (h: string) => (h.toLowerCase() === 'content-disposition' ? contentDisposition : null) },
    blob: async () => new Blob(['x']),
  })
}

beforeEach(() => {
  lastAnchor = { download: '', href: '', click: () => {} }
  vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
    if (tag === 'a') {
      // The shared download helper also marks and hides its anchor.
      lastAnchor = { download: '', href: '', click: vi.fn(), setAttribute: vi.fn(), style: {} } as never
      return lastAnchor as unknown as HTMLElement
    }
    return document.createElementNS('http://www.w3.org/1999/xhtml', tag) as HTMLElement
  }) as typeof document.createElement)
  vi.spyOn(document.body, 'appendChild').mockImplementation((n) => n as never)
  vi.spyOn(document.body, 'removeChild').mockImplementation((n) => n as never)
  ;(globalThis as any).URL.createObjectURL = vi.fn(() => 'blob:fake')
  ;(globalThis as any).URL.revokeObjectURL = vi.fn()
})

afterEach(() => vi.restoreAllMocks())

const SERVER_NAME = 'AESA_2030_Car-Fleet+1sub_20261218-1530.xlsx'

describe('export downloads prefer the server Content-Disposition filename', () => {
  it('exportAESA uses the server name when the header is present', async () => {
    ;(globalThis as any).fetch = makeFetchMock(`attachment; filename="${SERVER_NAME}"`)
    await exportAESA({} as any, { results: [] } as any)
    // The server name (with the subsystem count) is the file's name.
    expect(lastAnchor.download).toBe(SERVER_NAME)
  })

  it('exportAESA falls back to a name of the same pattern when the header is absent', async () => {
    // The pre-fix cross-origin state: header hidden → null → fallback used.
    ;(globalThis as any).fetch = makeFetchMock(null)
    await exportAESA({} as never, { results: [] } as never, null, 'Car Fleet')
    expect(lastAnchor.download).toMatch(/^AESA_Car-Fleet_\d{8}-\d{4}\.xlsx$/)
  })

  it('reads the RFC 5987 form, which carries the exact name', async () => {
    ;(globalThis as any).fetch = makeFetchMock(
      `attachment; filename="DEMO_LCA_1m_X_20261218-1530.xlsx"; filename*=UTF-8''DEMO_LCA_1m_X%2B2_20261218-1530.xlsx`,
    )
    await exportImpact({ result: {} as never })
    expect(lastAnchor.download).toBe('DEMO_LCA_1m_X+2_20261218-1530.xlsx')
  })

  it('exportImpact uses the server name when the header is present', async () => {
    const name = 'Car_Fleet+Fueling_Infrastructure_pLCA.xlsx'
    ;(globalThis as any).fetch = makeFetchMock(`attachment; filename="${name}"`)
    await exportImpact({ result: {} as any })
    expect(lastAnchor.download).toBe(name)
  })

  it('exportSubsystemDSM (new surface) uses the server name when present', async () => {
    const name = 'Car_Fleet+Fueling_Infrastructure_DSM.xlsx'
    ;(globalThis as any).fetch = makeFetchMock(`attachment; filename="${name}"`)
    await exportSubsystemDSM('sys1', 'sub1', 'combined')
    expect(lastAnchor.download).toBe(name)
  })
})
