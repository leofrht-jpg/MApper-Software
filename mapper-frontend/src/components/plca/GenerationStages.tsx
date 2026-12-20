import { useElapsedSeconds } from '../../hooks/useElapsedSeconds'
import type { PLCAStage } from '../../api/client'

/** "42 s", "3 min 05 s", "1 h 02 min". */
export function formatStageSeconds(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')} min`
}

/**
 * The generation's stages with the time each took, the running one counting
 * up, so a user can see where the time goes (setup, the calculations for all
 * years, then preparing and writing each year).
 */
export function GenerationStages({
  stages,
  stagesAt,
  running,
}: {
  stages: PLCAStage[]
  /** Date.now() when `stages` arrived. */
  stagesAt: number
  running: boolean
}) {
  useElapsedSeconds(running) // re-render once a second while running
  if (stages.length === 0) return null
  const since = running ? (Date.now() - stagesAt) / 1000 : 0
  return (
    <ol
      data-testid="plca-stages"
      style={{
        listStyle: 'none', margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 2,
        fontSize: 'var(--text-xs)',
      }}
    >
      {stages.map((st, i) => {
        const live = !st.done && running && i === stages.length - 1
        const seconds = live ? st.seconds + since : st.seconds
        return (
          <li
            key={`${i}-${st.label}`}
            data-testid="plca-stage"
            style={{ display: 'flex', justifyContent: 'space-between', gap: 12, color: live ? 'var(--text-primary)' : 'var(--text-secondary)' }}
          >
            <span style={{ fontWeight: live ? 500 : 400 }}>{st.label}</span>
            {st.label !== 'Done' && (
              <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-tertiary)' }}>
                {formatStageSeconds(seconds)}
              </span>
            )}
          </li>
        )
      })}
    </ol>
  )
}
