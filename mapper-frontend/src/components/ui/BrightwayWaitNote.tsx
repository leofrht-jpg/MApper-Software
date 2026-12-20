import { Hourglass } from 'lucide-react'
import { useBrightwayWait } from '../../hooks/useBrightwayWait'
import type { BrightwayOp } from '../../utils/brightwayWait'

/**
 * One line, shown only while `op` waits for another Brightway write (a pLCA
 * generation writing a year, an ecoinvent import). Non blocking: it adds no
 * click guard; the action's own button stays disabled by its caller.
 */
export function BrightwayWaitNote({ op, style }: { op: BrightwayOp | null; style?: React.CSSProperties }) {
  return <BrightwayWaitLine message={useBrightwayWait(op)} style={style} />
}

/** The line itself, for a caller that already polls with `useBrightwayWait`. */
export function BrightwayWaitLine({ message, style }: { message: string | null; style?: React.CSSProperties }) {
  if (!message) return null
  return (
    <div
      role="status"
      data-testid="brightway-wait-note"
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: 6,
        fontSize: 'var(--text-xs)',
        color: 'var(--text-secondary)',
        lineHeight: 1.4,
        ...style,
      }}
    >
      <Hourglass size={12} strokeWidth={1.5} style={{ flexShrink: 0, marginTop: 2 }} aria-hidden />
      <span>{message}</span>
    </div>
  )
}
