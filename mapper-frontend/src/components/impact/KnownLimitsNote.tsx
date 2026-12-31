/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { useEffect, useState } from 'react'
import { getKnownLimits, type KnownLimit } from '../../api/client'
import { useProjectStore } from '../../stores/projectStore'
import { displayMethod, methodKey } from '../../utils/methodLabels'
import { Diagnostic } from '../ui/Diagnostic'

/** One notice per code, with the union of its indicators and databases. */
function merged(limits: KnownLimit[]): KnownLimit[] {
  const byCode = new Map<string, KnownLimit>()
  for (const n of limits) {
    const have = byCode.get(n.code)
    byCode.set(n.code, {
      ...n,
      methods: [...new Map([...(have?.methods ?? []), ...n.methods].map((m) => [methodKey(m), m])).values()],
      databases: [...new Set([...(have?.databases ?? []), ...n.databases])],
    })
  }
  return [...byCode.values()]
}

/**
 * Known limits of the methods and databases behind a selection or a result: one
 * line each. The backend decides which apply (core/known_limits.py); this only
 * shows them. Nothing for a result from before they were recorded.
 */
export function KnownLimitsNote({ limits, testId = 'known-limits' }: {
  limits: KnownLimit[] | null | undefined
  testId?: string
}) {
  if (!limits?.length) return null
  return (
    <div data-testid={testId} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {merged(limits).map((n) => (
        <Diagnostic key={n.code} code={n.code} message={n.message} data-testid={`${testId}-${n.code}`}>
          <ul style={{ margin: '4px 0 0', paddingLeft: 16 }}>
            {n.methods.map((m) => <li key={methodKey(m)}>{displayMethod(m).slice(1).join(', ')}</li>)}
          </ul>
          {n.databases.length > 0 && <div style={{ marginTop: 4 }}>Databases: {n.databases.join(', ')}</div>}
        </Diagnostic>
      ))}
    </div>
  )
}

/** The notices of one method family in the open project. Asked for beside the
 *  method list, never before it, so the picker does not wait for the check. */
export function MethodFamilyNotes({ family }: { family: string }) {
  const [limits, setLimits] = useState<KnownLimit[]>([])
  const databases = useProjectStore((s) => s.databases)

  useEffect(() => {
    let stale = false
    const load = async () => {
      try {
        const found = await getKnownLimits()
        if (!stale) setLimits(found)
      } catch {
        // The notices are extra information: without them the picker still works.
      }
    }
    void load()
    window.addEventListener('lcia-library-changed', load)
    return () => {
      stale = true
      window.removeEventListener('lcia-library-changed', load)
    }
  }, [databases])

  return (
    <KnownLimitsNote
      testId="method-family-limits"
      limits={limits
        .map((n) => ({ ...n, methods: n.methods.filter((m) => m[0] === family) }))
        .filter((n) => n.methods.length > 0)}
    />
  )
}
