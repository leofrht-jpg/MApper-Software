/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { useEffect, useMemo, useState } from 'react'
import { Loader2, Sparkles, Trash2, Wand2 } from 'lucide-react'
import { Button } from '../components/ui/Button'
import { Badge } from '../components/ui/Badge'
import { CollapsibleCard } from '../components/ui/CollapsibleCard'
import { formatElapsed } from '../components/ui/ElapsedCounter'
import { ComputeProgress } from '../components/ui/ComputeProgress'
import { StopButton } from '../components/ui/StopButton'
import { confirmDialog, notify } from '../components/ui/dialogs'
import { DetailsToggle } from '../components/ui/DetailsToggle'
import { PremiseKeyManager } from '../components/PremiseKeyManager'
import { getPLCABaseCandidates, getPLCABaseVersion } from '../api/client'
import type { PLCABaseVersion, PLCAMode, ProspectiveDB } from '../api/client'
import { usePLCAStore } from '../stores/plcaStore'
import { useProjectStore } from '../stores/projectStore'
import { useCancellableTask } from '../hooks/useCancellableTask'

export function PLCADeveloper() {
  const { databases: projectDbs } = useProjectStore()
  const {
    scenarios,
    databases,
    activeJob,
    isLoading,
    error,
    fetchScenarios,
    fetchDatabases,
    generate,
    deleteDatabase,
    clearJob,
  } = usePLCAStore()

  const [baseDb, setBaseDb] = useState<string>('')
  const [iam, setIam] = useState<string>('')
  const [ssp, setSsp] = useState<string>('')
  const [years, setYears] = useState<number[]>([])
  const [mode, setMode] = useState<PLCAMode>('superstructure')
  const [submitError, setSubmitError] = useState<string | null>(null)
  // The base database's ecoinvent version and whether premise accepts it,
  // asked of the backend so an unsupported base is refused before starting.
  const [baseVersion, setBaseVersion] = useState<PLCABaseVersion | null>(null)
  const [dbListExpanded, setDbListExpanded] = useState(false)

  // Every non-prospective database with the backend's verdict on it; only the
  // supported ones are offered. Refetched when the project's database list
  // changes, so a freshly imported ecoinvent shows up. null until it answers;
  // if it fails, every non-prospective database is offered and the
  // per-selection check below still refuses an unusable one.
  const [candidates, setCandidates] = useState<PLCABaseVersion[] | null>(null)
  useEffect(() => {
    let stale = false
    getPLCABaseCandidates()
      .then((c) => { if (!stale) setCandidates(c) })
      .catch(() => { if (!stale) setCandidates(null) })
    return () => { stale = true }
  }, [projectDbs])
  const baseDbCandidates = useMemo(
    () => candidates
      ? candidates.filter((c) => c.supported).map((c) => c.base_db)
      : projectDbs.filter((d) => !d.is_prospective).map((d) => d.name),
    [candidates, projectDbs],
  )
  const hiddenCandidates = useMemo(
    () => (candidates ?? []).filter((c) => !c.supported),
    [candidates],
  )
  const noneSupported = candidates !== null && baseDbCandidates.length === 0

  useEffect(() => { fetchScenarios().catch(() => undefined) }, [fetchScenarios])
  useEffect(() => {
    // A reply for another base is ignored at render (base_db !== baseDb).
    if (!baseDb) return
    let stale = false
    getPLCABaseVersion(baseDb)
      .then((v) => { if (!stale) setBaseVersion(v) })
      .catch(() => { if (!stale) setBaseVersion(null) })
    return () => { stale = true }
  }, [baseDb])
  useEffect(() => { fetchDatabases().catch(() => undefined) }, [fetchDatabases])

  // Pathway labels for the scenarios premise 2.5 can download (the list itself
  // comes from the backend). REMIND has no Base pathway any more: NPi
  // (current national policies) is its nearest baseline.
  const SSP_LABELS: Record<string, string> = {
    'SSP1-NPi': 'SSP1-NPi (National Policies)',
    'SSP2-NPi': 'SSP2-NPi (National Policies)',
    'SSP2-NDC': 'SSP2-NDC (Nationally Determined)',
    'SSP1-PkBudg650': 'SSP1-PkBudg650 (1.5°C budget)',
    'SSP2-PkBudg650': 'SSP2-PkBudg650 (1.5°C budget)',
    'SSP1-PkBudg1000': 'SSP1-PkBudg1000 (2°C budget)',
    'SSP2-PkBudg1000': 'SSP2-PkBudg1000 (2°C budget)',
    'SSP3-rollBack': 'SSP3-rollBack (Policy rollback)',
    'SSP2-RCP19': 'SSP2-RCP19 (1.9 W/m²)',
    'SSP2-RCP26': 'SSP2-RCP26 (2.6 W/m²)',
    'SSP2-RCP45': 'SSP2-RCP45 (4.5 W/m²)',
  }

  const IAM_LABELS: Record<string, string> = {
    'remind': 'REMIND',
    'remind-eu': 'REMIND-EU',
    'image': 'IMAGE',
    'message': 'MESSAGE',
    'gcam': 'GCAM',
    'tiam-ucl': 'TIAM-UCL',
  }

  // Available SSPs filtered by selected IAM
  const availableSsps = useMemo(() => {
    if (!scenarios) return []
    if (iam && scenarios.ssps_by_iam?.[iam]) return scenarios.ssps_by_iam[iam]
    return scenarios.ssps
  }, [scenarios, iam])

  // Sensible defaults once options arrive.
  useEffect(() => {
    // Pick the first supported base, and move off a selection that is no
    // longer offered (deleted, or found unusable after a refresh).
    if (candidates === null && baseDb) return
    if (!baseDbCandidates.includes(baseDb)) setBaseDb(baseDbCandidates[0] ?? '')
  }, [baseDb, baseDbCandidates, candidates])
  useEffect(() => {
    if (scenarios && !iam) setIam(scenarios.iams[0] ?? '')
  }, [scenarios, iam])
  // Reset SSP when IAM changes or when SSP list updates
  useEffect(() => {
    if (!ssp || !availableSsps.includes(ssp)) {
      setSsp(availableSsps[0] ?? '')
    }
  }, [availableSsps, ssp])

  const toggleYear = (y: number) => {
    setYears((prev) => (prev.includes(y) ? prev.filter((v) => v !== y) : [...prev, y].sort((a, b) => a - b)))
  }

  const isGenerating = !!activeJob && !activeJob.done
  const keyConfigured = scenarios?.key_configured !== false
  const minYears = mode === 'superstructure' ? 2 : 1
  const baseRefused = baseVersion?.base_db === baseDb && baseVersion.supported === false
  const canSubmit = !isGenerating && keyConfigured && !baseRefused && !!baseDb && !!iam && !!ssp && years.length >= minYears

  const cancel = useCancellableTask()

  // Bind the hook's state machine to the store's activeJob so the StopButton
  // mirrors the real WS-driven lifecycle. begin() flips on first sight of a
  // running job; finish() flips back on done/error/cancelled. Guarded by
  // task_id so a fast switch to a new generation doesn't blink the old state.
  useEffect(() => {
    if (!activeJob) return
    if (!activeJob.done && !cancel.isCurrent(activeJob.taskId)) {
      cancel.begin(activeJob.taskId)
    } else if (activeJob.done && cancel.isCurrent(activeJob.taskId)) {
      cancel.finish(activeJob.taskId)
    }
  }, [activeJob, cancel])

  const handleGenerate = async () => {
    setSubmitError(null)
    try {
      await generate({ baseDb, iam, ssp, years, mode })
    } catch (e) {
      setSubmitError(e instanceof Error ? e.message : String(e))
    }
  }

  const handleDelete = async (name: string) => {
    if (!await confirmDialog({ title: `Delete prospective database "${name}"?`, destructive: true })) return
    try {
      await deleteDatabase(name)
    } catch (e) {
      notify(`Delete failed: ${e instanceof Error ? e.message : String(e)}`, { tone: 'error' })
    }
  }

  // Group registry by scenario (base_db / iam / ssp).
  const grouped = useMemo(() => {
    const map = new Map<string, typeof databases>()
    for (const d of databases) {
      const k = `${d.base_db} · ${d.iam.toUpperCase()} · ${d.ssp}`
      if (!map.has(k)) map.set(k, [])
      map.get(k)!.push(d)
    }
    const yearKey = (d: ProspectiveDB) =>
      d.year ?? (d.years && d.years.length ? d.years[0] : 0)
    for (const arr of map.values()) arr.sort((a, b) => yearKey(a) - yearKey(b))
    return Array.from(map.entries())
  }, [databases])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 'var(--space-5)', overflow: 'auto' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexShrink: 0 }}>
        <Sparkles size={18} strokeWidth={1.5} style={{ color: 'var(--mod-plca)' }} />
        <h1 style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color: 'var(--text-primary)', letterSpacing: 'var(--tracking-tight)' }}>
          pLCA Developer
        </h1>
      </div>

      {scenarios && !scenarios.key_configured && (
        <PremiseKeyManager
          variant="banner"
          onStatusChange={(configured) => { if (configured) void fetchScenarios() }}
        />
      )}

      {/* Generator form */}
      <section
        style={{
          padding: 'var(--space-4)',
          backgroundColor: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: 'var(--radius-lg)',
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-3)',
          flexShrink: 0,
        }}
      >
        <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--text-primary)' }}>
          Generate prospective database
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 1fr 1fr', gap: 'var(--space-3)' }}>
          <LabeledField label="Base database">
            <select
              value={baseDb}
              onChange={(e) => setBaseDb(e.target.value)}
              disabled={isGenerating || baseDbCandidates.length === 0}
              style={selectStyle}
            >
              {baseDbCandidates.length === 0 && (
                <option value="">{noneSupported && hiddenCandidates.length > 0 ? '(no database premise can use)' : '(no databases)'}</option>
              )}
              {baseDbCandidates.map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
          </LabeledField>
          <LabeledField label="IAM">
            <select value={iam} onChange={(e) => setIam(e.target.value)} disabled={isGenerating} style={selectStyle}>
              {(scenarios?.iams ?? []).map((v) => (
                <option key={v} value={v}>{IAM_LABELS[v] ?? v.toUpperCase()}</option>
              ))}
            </select>
          </LabeledField>
          <LabeledField label="SSP / Pathway">
            <select value={ssp} onChange={(e) => setSsp(e.target.value)} disabled={isGenerating} style={selectStyle}>
              {availableSsps.map((v) => (
                <option key={v} value={v}>{SSP_LABELS[v] ?? v}</option>
              ))}
            </select>
          </LabeledField>
        </div>

        {hiddenCandidates.length > 0 && (
          <div data-testid="plca-hidden-bases" style={{ marginTop: 'calc(-1 * var(--space-2))' }}>
            {noneSupported ? (
              <div role="status" data-testid="plca-no-base" style={{ fontSize: 'var(--text-xs)', color: 'var(--warning)' }}>
                No database in this project can be a premise base: premise {hiddenCandidates[0].premise_version} supports
                {' '}{ecoinventRange(scenarios?.ecoinvent_versions)}.
              </div>
            ) : (
              <div data-testid="plca-hidden-count" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                {hiddenCandidates.length} {hiddenCandidates.length === 1 ? 'database' : 'databases'} not listed: premise cannot use {hiddenCandidates.length === 1 ? 'it' : 'them'} as a base.
              </div>
            )}
            <DetailsToggle data-testid="plca-hidden-details">
              <ul style={{ margin: 0, paddingLeft: 16, fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', display: 'flex', flexDirection: 'column', gap: 4 }}>
                {hiddenCandidates.map((c) => (
                  <li key={c.base_db}>
                    <span style={{ color: 'var(--text-secondary)', fontWeight: 500 }}>{c.base_db}</span>: {c.message}
                  </li>
                ))}
              </ul>
            </DetailsToggle>
          </div>
        )}

        <div data-testid="plca-download-note" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 'calc(-1 * var(--space-2))' }}>
          Scenario files are downloaded on first use: this needs internet and the premise key.
        </div>

        {baseVersion && baseVersion.base_db === baseDb && (
          baseVersion.supported ? (
            <div data-testid="plca-base-version" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 'calc(-1 * var(--space-2))' }}>
              ecoinvent {baseVersion.version} (from its {baseVersion.source}), premise {baseVersion.premise_version}
            </div>
          ) : (
            <div role="alert" data-testid="plca-base-refused" style={{ padding: 'var(--space-2) var(--space-3)', backgroundColor: 'var(--danger-muted)', border: '1px solid var(--danger)', borderRadius: 'var(--radius-md)', fontSize: 'var(--text-xs)', color: 'var(--danger)' }}>
              {baseVersion.message}
            </div>
          )
        )}

        <div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginBottom: 6 }}>
            Database mode
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            {(['superstructure', 'separate'] as PLCAMode[]).map((m) => {
              const on = mode === m
              return (
                <button
                  key={m}
                  onClick={() => setMode(m)}
                  disabled={isGenerating}
                  style={{
                    padding: '6px 12px',
                    borderRadius: 'var(--radius-sm)',
                    fontSize: 'var(--text-xs)',
                    fontWeight: 500,
                    border: `1px solid ${on ? 'var(--mod-plca)' : 'var(--border-default)'}`,
                    backgroundColor: on ? 'var(--mod-plca)' : 'transparent',
                    color: on ? '#fff' : 'var(--text-primary)',
                    cursor: isGenerating ? 'not-allowed' : 'pointer',
                    transition: 'all var(--duration-fast)',
                  }}
                >
                  {m === 'superstructure' ? 'Superstructure (recommended)' : 'Separate databases'}
                </button>
              )
            })}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 6 }}>
            {mode === 'superstructure'
              ? 'Writes one unified database + scenario-difference file. ~6× less storage, requires ≥2 target years.'
              : 'Writes one full database per target year (legacy). Higher storage cost, independent BW2 databases.'}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginBottom: 6 }}>
            Target years ({years.length} selected{mode === 'superstructure' ? ', min 2' : ''})
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {(scenarios?.years ?? []).map((y) => {
              const on = years.includes(y)
              return (
                <button
                  key={y}
                  onClick={() => toggleYear(y)}
                  disabled={isGenerating}
                  style={{
                    padding: '4px 10px',
                    borderRadius: 'var(--radius-sm)',
                    fontSize: 'var(--text-xs)',
                    fontWeight: 500,
                    border: `1px solid ${on ? 'var(--mod-plca)' : 'var(--border-default)'}`,
                    backgroundColor: on ? 'var(--mod-plca)' : 'transparent',
                    color: on ? '#fff' : 'var(--text-primary)',
                    cursor: isGenerating ? 'not-allowed' : 'pointer',
                    transition: 'all var(--duration-fast)',
                  }}
                >
                  {y}
                </button>
              )
            })}
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-3)' }}>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
            Generated databases are written to the active bw2 project and share a single premise transformation pass.
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
            <StopButton taskId={cancel.taskId} state={cancel.state} onClick={cancel.requestStop} />
            {cancel.stopError && (
              <span role="alert" data-testid="stop-error" style={{ fontSize: 'var(--text-xs)', color: 'var(--danger)', maxWidth: 280 }}>
                {cancel.stopError}
              </span>
            )}
            <Button onClick={handleGenerate} disabled={!canSubmit} style={{ backgroundColor: 'var(--mod-plca)' }}>
              {isGenerating ? <Loader2 size={14} strokeWidth={1.5} className="plca-spin" /> : <Wand2 size={14} strokeWidth={1.5} />}
              {isGenerating
                ? 'Generating…'
                : mode === 'superstructure'
                  ? `Generate superstructure (${years.length} year${years.length === 1 ? '' : 's'})`
                  : `Generate (${years.length} year${years.length === 1 ? '' : 's'})`}
            </Button>
          </div>
        </div>

        {activeJob && (
          <JobProgress job={activeJob} onDismiss={clearJob} />
        )}

        {(submitError || error) && (
          <div style={{ padding: 'var(--space-2) var(--space-3)', backgroundColor: 'var(--danger-muted)', border: '1px solid var(--danger)', borderRadius: 'var(--radius-md)', fontSize: 'var(--text-xs)', color: 'var(--danger)' }}>
            {submitError || error}
          </div>
        )}
      </section>

      {/* Registry */}
      <CollapsibleCard
        expanded={dbListExpanded}
        onToggle={() => setDbListExpanded((v) => !v)}
        title="Prospective databases"
        summary={
          <span>
            <strong style={{ color: 'var(--text-primary)' }}>{databases.length}</strong> database{databases.length === 1 ? '' : 's'}
          </span>
        }
      >
        {isLoading && databases.length === 0 ? (
          <div style={{ padding: 'var(--space-6)', textAlign: 'center', color: 'var(--text-secondary)', fontSize: 'var(--text-sm)' }}>
            Loading…
          </div>
        ) : databases.length === 0 ? (
          <div style={{ padding: 'var(--space-6)', textAlign: 'center', color: 'var(--text-secondary)', fontSize: 'var(--text-sm)', border: '1px dashed var(--border-default)', borderRadius: 'var(--radius-lg)' }}>
            No prospective databases yet. Pick a base database, scenario, and years above.
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            {grouped.map(([groupKey, items]) => (
              <div key={groupKey} style={{ backgroundColor: 'var(--bg-surface)', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-lg)', overflow: 'hidden' }}>
                <div style={{ padding: 'var(--space-2) var(--space-3)', backgroundColor: 'var(--bg-elevated)', borderBottom: '1px solid var(--border-subtle)', fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--text-secondary)', display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
                  <Badge label="pLCA" variant="plca" />
                  {groupKey}
                </div>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-sm)' }}>
                  <thead>
                    <tr style={{ textAlign: 'left', color: 'var(--text-tertiary)', fontSize: 'var(--text-xs)', borderBottom: '1px solid var(--border-subtle)' }}>
                      <th style={thStyle}>Year</th>
                      <th style={thStyle}>Database name</th>
                      <th style={thStyle}>Created</th>
                      <th style={{ ...thStyle, textAlign: 'right' }}></th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((d) => {
                      const isSuper = d.mode === 'superstructure'
                      const yearLabel = isSuper
                        ? (d.years.length > 1 ? `${d.years[0]}–${d.years[d.years.length - 1]}` : String(d.years[0] ?? ''))
                        : String(d.year ?? '')
                      return (
                        <tr key={d.name} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                          <td style={tdStyle}>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                              <strong>{yearLabel}</strong>
                              {isSuper && (
                                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--mod-plca)', fontWeight: 500 }}>
                                  Superstructure · {d.years.length} scenarios
                                </span>
                              )}
                              {d.fallback && (
                                <span
                                  data-testid="plca-fallback-badge"
                                  title={
                                    'Superstructure generation failed, so premise wrote per-year ' +
                                    'databases instead. The content is the same — the fallback ' +
                                    'only changes how it was written — and per-year is the form ' +
                                    'Impact Assessment can actually compute against.'
                                  }
                                  style={{ fontSize: 'var(--text-xs)', color: 'var(--warning)', fontWeight: 500 }}
                                >
                                  From superstructure fallback
                                </span>
                              )}
                            </div>
                          </td>
                          <td style={{ ...tdStyle, fontFamily: 'var(--font-mono, monospace)', color: 'var(--text-secondary)' }}>{d.name}</td>
                          <td style={{ ...tdStyle, color: 'var(--text-tertiary)' }}>{formatDate(d.created_at)}</td>
                          <td style={{ ...tdStyle, textAlign: 'right' }}>
                            <Button variant="ghost" onClick={() => handleDelete(d.name)} title="Delete">
                              <Trash2 size={14} strokeWidth={1.5} />
                            </Button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            ))}
          </div>
        )}
      </CollapsibleCard>

      <style>{`@keyframes plca-spin { to { transform: rotate(360deg) } } .plca-spin { animation: plca-spin 1s linear infinite }`}</style>
    </div>
  )
}

function LabeledField({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>{label}</span>
      {children}
    </label>
  )
}

function JobProgress({ job, onDismiss }: { job: import('../stores/plcaStore').GenerationJob; onDismiss: () => void }) {
  const pct = Math.round(job.pct * 100)
  const finalMs = job.done ? Math.max(0, (job.completedAt ?? Date.now()) - job.startedAt) : null
  const statusColor = job.error
    ? 'var(--danger)'
    : job.cancelled
      ? 'var(--text-tertiary)'
      : job.done
        ? 'var(--success)'
        : 'var(--mod-plca)'
  const stateLabel = job.error
    ? `Error: ${job.error}`
    : job.cancelled
      ? 'Cancelled'
      : job.stage
  const tailLabel = job.done
    ? job.cancelled
      ? `cancelled after ${finalMs != null ? formatElapsed(finalMs) : '—'}`
      : `completed in ${finalMs != null ? formatElapsed(finalMs) : '—'}`
    : null
  // Patch 5AL — while running, the canonical <ComputeProgress> card owns the
  // live elapsed (M:SS via useElapsedSeconds) + determinate bar from job.pct.
  // The terminal state (done / error / cancelled, with "completed in X" +
  // Dismiss) is post-result metadata and stays here.
  if (!job.done) {
    return (
      <ComputeProgress
        active
        label={stateLabel}
        bar="determinate"
        pct={job.pct}
        statusColor={statusColor}
        data-testid="plca-job-progress"
      />
    )
  }
  return (
    <div style={{ padding: 'var(--space-3)', backgroundColor: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-md)', display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 'var(--text-xs)' }}>
        <span style={{ color: 'var(--text-primary)', fontWeight: 500 }}>
          {stateLabel}
        </span>
        <span style={{ color: 'var(--text-tertiary)', fontFamily: 'var(--font-mono)' }}>
          {tailLabel}
        </span>
      </div>
      <div style={{ height: 4, backgroundColor: 'var(--border-subtle)', borderRadius: 2, overflow: 'hidden' }}>
        <div style={{ height: '100%', width: `${pct}%`, backgroundColor: statusColor, transition: 'width var(--duration-normal)' }} />
      </div>
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
        <Button variant="ghost" onClick={onDismiss}>Dismiss</Button>
      </div>
    </div>
  )
}

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
  } catch {
    return iso
  }
}

const selectStyle: React.CSSProperties = {
  padding: '6px 8px',
  backgroundColor: 'var(--bg-surface)',
  border: '1px solid var(--border-default)',
  borderRadius: 'var(--radius-sm)',
  fontSize: 'var(--text-sm)',
  color: 'var(--text-primary)',
  cursor: 'pointer',
}

const thStyle: React.CSSProperties = {
  padding: '8px 12px',
  fontWeight: 500,
  textTransform: 'uppercase',
  letterSpacing: '0.04em',
}

const tdStyle: React.CSSProperties = {
  padding: '10px 12px',
}

/** "ecoinvent 3.5 to 3.12", from the versions the installed premise accepts. */
function ecoinventRange(versions: string[] | undefined): string {
  if (!versions || versions.length === 0) return 'no ecoinvent version (is premise installed?)'
  return versions.length === 1
    ? `ecoinvent ${versions[0]} only`
    : `ecoinvent ${versions[0]} to ${versions[versions.length - 1]}`
}
