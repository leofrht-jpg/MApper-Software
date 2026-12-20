// The waiting message shown while one of the user's own operations waits for
// the Brightway write lock (backend core/brightway_lock.py).
import type { BrightwayStatus } from '../api/client'

/** Operation kinds, as the backend names them on the lock (`what`). */
export type BrightwayOp =
  | 'project switch'
  | 'project create'
  | 'project copy'
  | 'project rename'
  | 'project delete'
  | 'project import'
  | 'database delete'

const SEARCH_INDEX = 'search index'

/**
 * The message for `op`, or null when `op` is not waiting. The background
 * search index gives way to user operations within a moment, so a wait on it
 * shows nothing.
 */
export function waitingMessage(status: BrightwayStatus | null, op: BrightwayOp | null): string | null {
  if (!status || !op) return null
  const holder = status.lock.holder
  if (!holder || holder.what === SEARCH_INDEX || holder.what === op) return null
  if (!status.lock.waiting.some((w) => w.what === op)) return null
  if (holder.what === 'pLCA generation' && holder.detail) {
    return `Waiting for the pLCA generation to finish ${holder.detail}. This will continue automatically.`
  }
  return `Waiting for ${holder.description} to finish. This will continue automatically.`
}

/** True when any database still has no complete search index. */
export function unfinishedSearchIndexes(status: BrightwayStatus | null): string[] {
  if (!status) return []
  return status.search_indexes
    .filter((s) => s.state === 'pending' || s.state === 'building' || s.state === 'failed')
    .map((s) => s.database)
}

/** The hint under "search all databases" while some indexes are unfinished. */
export function searchScanHint(databases: string[]): string | null {
  if (databases.length === 0) return null
  const which = databases.length === 1 ? databases[0] : `${databases.length} databases`
  return `Search indexes for ${which} are still being built. Results for them come from a slower scan until indexing finishes.`
}
