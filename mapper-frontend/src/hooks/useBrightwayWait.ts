import { useEffect, useState } from 'react'
import { getBrightwayStatus } from '../api/client'
import { waitingMessage, type BrightwayOp } from '../utils/brightwayWait'

/** First look after this long: most operations finish before it. */
export const WAIT_FIRST_CHECK_MS = 1000
/** Then at most once a second. */
export const WAIT_POLL_MS = 1000

/**
 * While `op` runs (non-null), asks the backend once a second whether it waits
 * for another Brightway write, and returns the message to show, or null.
 * Stops asking as soon as `op` is null.
 */
export function useBrightwayWait(op: BrightwayOp | null): string | null {
  const [message, setMessage] = useState<string | null>(null)
  useEffect(() => {
    if (!op) {
      setMessage(null)
      return
    }
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async () => {
      try {
        const status = await getBrightwayStatus()
        if (!stopped) setMessage(waitingMessage(status, op))
      } catch {
        // The status is a hint; a failed request shows nothing.
      }
      if (!stopped) timer = setTimeout(tick, WAIT_POLL_MS)
    }
    timer = setTimeout(tick, WAIT_FIRST_CHECK_MS)
    return () => {
      stopped = true
      if (timer) clearTimeout(timer)
      setMessage(null)
    }
  }, [op])
  return message
}
