import { useEffect, useState } from 'react'
import { getBrightwayStatus, type BrightwayStatus } from '../api/client'

/** How often to ask again while a search index is unfinished. */
export const SEARCH_INDEX_POLL_MS = 3000

/**
 * The Brightway status while `enabled`: asked once, then every few seconds for
 * as long as some database has no complete search index (stops once none is
 * left). Null until the first answer, or when disabled.
 */
export function useSearchIndexStatus(enabled: boolean): BrightwayStatus | null {
  const [status, setStatus] = useState<BrightwayStatus | null>(null)
  useEffect(() => {
    if (!enabled) {
      setStatus(null)
      return
    }
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async () => {
      let next: BrightwayStatus | null = null
      try {
        next = await getBrightwayStatus()
      } catch {
        // A hint only: a failed request shows nothing and asks again.
      }
      if (stopped) return
      if (next) setStatus(next)
      // Ask again after a failed request, or while an index is pending or
      // building. A failed index is built again only at the next start or
      // project switch, so it does not keep us asking.
      if (!next || stillBuilding(next)) timer = setTimeout(tick, SEARCH_INDEX_POLL_MS)
    }
    void tick()
    return () => {
      stopped = true
      if (timer) clearTimeout(timer)
    }
  }, [enabled])
  return status
}

function stillBuilding(status: BrightwayStatus): boolean {
  return status.search_indexes.some((s) => s.state === 'pending' || s.state === 'building')
}
