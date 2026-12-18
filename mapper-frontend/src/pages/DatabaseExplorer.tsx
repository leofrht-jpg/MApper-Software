/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Upload, X, Check, ArrowLeft, Download, BarChart3, ChevronDown, Filter, PenLine } from 'lucide-react'
import { SearchInput } from '../components/ui/SearchInput'
import { useVirtualizer } from '@tanstack/react-virtual'
import { FilterDropdown } from '../components/ui/FilterDropdown'
import { useProjectStore } from '../stores/projectStore'
import { useActivityStore } from '../stores/activityStore'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { DemoLoadButton } from '../components/DemoLoadButton'
import { ImportWizard } from '../components/ImportWizard'
import { DeleteDatabaseControl } from '../components/databases/DatabaseImpact'
import { BiosphereFlowPicker } from '../components/authored/BiosphereFlowPicker'
import { AuthoredActivityEditor } from '../components/authored/AuthoredActivityEditor'
import { downloadBlob } from '../utils/download'
import {
  AuthoredActivityActions, AuthoredDatabaseBar, NewAuthoredDatabaseModal, useAuthoredDatabases,
} from '../components/authored/AuthoredDatabaseControls'
import { AuthoredExcelButtons } from '../components/authored/AuthoredExcel'
import {
  type ActivityDetail,
  type ActivityExportDetail,
  type AuthoredActivity,
  type ActivitySortBy,
  type ActivitySummary,
  type DatabaseResponse,
  exportActivitySelection,
  getActivityExportDetails,
} from '../api/client'
import { browserExportName } from '../utils/browserExportName'

// ── Activity Detail Panel ─────────────────────────────────────────────────────

const EXCHANGE_TYPES = ['production', 'technosphere', 'biosphere'] as const

/** A biosphere flow's compartment, e.g. "air › urban air close to ground".
 *  Same-named flows (Nitrogen oxides has five) differ only by this, so it is
 *  shown wherever a flow is listed. Empty for technosphere activities. */
export function compartmentLabel(categories?: string[]): string {
  return categories && categories.length > 0 ? categories.join(' › ') : ''
}

/** Location for an activity, compartment for a biosphere flow. */
export function PlaceCell({ location, categories }: { location: string; categories?: string[] }) {
  const compartment = compartmentLabel(categories)
  if (compartment) {
    return (
      <span data-testid="compartment-cell" title={compartment}
        style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {compartment}
      </span>
    )
  }
  return location ? <Badge label={location} variant="default" /> : <span />
}

export function ActivityDetailPanel({
  detail,
  onBack,
  actions,
}: {
  detail: ActivityDetail
  onBack: () => void
  /** Extra controls under the header, e.g. Edit/Delete for an authored activity. */
  actions?: React.ReactNode
}) {
  const [tab, setTab] = useState<'exchanges' | 'metadata'>('exchanges')

  const byType = EXCHANGE_TYPES.reduce(
    (acc, t) => ({ ...acc, [t]: detail.exchanges.filter((e) => e.type === t) }),
    {} as Record<string, typeof detail.exchanges>,
  )

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', overflow: 'hidden' }}>
      {/* Back breadcrumb */}
      <button
        onClick={onBack}
        style={{
          display: 'flex', alignItems: 'center', gap: 6,
          padding: '8px var(--space-5)',
          background: 'none', border: 'none',
          borderBottom: '1px solid var(--border-subtle)',
          color: 'var(--text-secondary)', fontSize: 'var(--text-xs)',
          cursor: 'pointer', flexShrink: 0, textAlign: 'left',
        }}
        onMouseEnter={(e) => (e.currentTarget.style.color = 'var(--text-primary)')}
        onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--text-secondary)')}
      >
        <ArrowLeft size={12} /> Back to selection
      </button>

      {/* Header */}
      <div style={{ padding: 'var(--space-5)', borderBottom: '1px solid var(--border-subtle)', flexShrink: 0 }}>
        <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 600, color: 'var(--text-primary)', lineHeight: 'var(--leading-tight)' }}>
          {detail.name}
        </h2>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', marginTop: 4 }}>
          {detail.product !== detail.name ? detail.product : ''}
        </p>
        <div style={{ display: 'flex', gap: 6, marginTop: 8, flexWrap: 'wrap' }}>
          {detail.location && <Badge label={detail.location} variant="default" />}
          {compartmentLabel(detail.categories) && <Badge label={compartmentLabel(detail.categories)} variant="default" />}
          {detail.unit && <Badge label={detail.unit} variant="default" />}
          <Badge label={detail.database} variant="lca" />
        </div>
        {actions}
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', borderBottom: '1px solid var(--border-subtle)', flexShrink: 0 }}>
        {(['exchanges', 'metadata'] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            style={{
              padding: '0 var(--space-4)',
              height: 40,
              background: 'none',
              border: 'none',
              borderBottom: tab === t ? '2px solid var(--accent)' : '2px solid transparent',
              cursor: 'pointer',
              fontSize: 'var(--text-sm)',
              fontWeight: 500,
              color: tab === t ? 'var(--text-primary)' : 'var(--text-secondary)',
              textTransform: 'capitalize',
              transition: 'color var(--duration-fast) var(--ease-out)',
            }}
          >
            {t}
          </button>
        ))}
      </div>

      {/* Content */}
      <div style={{ flex: 1, overflow: 'auto' }}>
        {tab === 'exchanges' && (
          <div>
            {EXCHANGE_TYPES.map((type) => {
              const excs = byType[type] ?? []
              if (excs.length === 0) return null
              return (
                <div key={type}>
                  <div style={{
                    padding: '8px var(--space-4)',
                    fontSize: 'var(--text-xs)',
                    fontWeight: 600,
                    color: 'var(--text-secondary)',
                    textTransform: 'uppercase',
                    letterSpacing: 'var(--tracking-wide)',
                    backgroundColor: 'var(--bg-surface)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    position: 'sticky',
                    top: 0,
                    zIndex: 1,
                  }}>
                    {type}
                    <span style={{
                      display: 'inline-flex', alignItems: 'center',
                      height: 18, padding: '0 6px', borderRadius: 'var(--radius-full)',
                      fontSize: 'var(--text-xs)', fontWeight: 600,
                      backgroundColor: 'var(--bg-active)', color: 'var(--text-secondary)',
                    }}>
                      {excs.length}
                    </span>
                  </div>
                  {excs.map((exc, i) => (
                    <div
                      key={i}
                      style={{
                        display: 'grid',
                        gridTemplateColumns: '1fr auto auto',
                        padding: '8px var(--space-4)',
                        borderBottom: '1px solid var(--border-subtle)',
                        gap: 8,
                        fontSize: 'var(--text-sm)',
                      }}
                      onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--bg-hover)')}
                      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
                    >
                      <span
                        title={[exc.input_name, compartmentLabel(exc.input_categories) || exc.input_location].filter(Boolean).join(' · ')}
                        style={{ color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      >
                        {exc.input_name}
                        {(compartmentLabel(exc.input_categories) || exc.input_location) && (
                          <span data-testid="exchange-place" style={{ color: 'var(--text-secondary)', marginLeft: 6 }}>
                            {compartmentLabel(exc.input_categories) || exc.input_location}
                          </span>
                        )}
                      </span>
                      <span style={{ fontFamily: 'var(--font-mono)', fontVariantNumeric: 'tabular-nums', color: 'var(--text-primary)', textAlign: 'right' }}>
                        {exc.amount.toPrecision(4)}
                      </span>
                      <span style={{ color: 'var(--text-secondary)' }}>{exc.input_unit}</span>
                    </div>
                  ))}
                </div>
              )
            })}
          </div>
        )}
        {tab === 'metadata' && (
          <div style={{ padding: 'var(--space-4)' }}>
            {Object.entries(detail.metadata).map(([k, v]) => (
              <div key={k} style={{ display: 'flex', gap: 'var(--space-4)', padding: '6px 0', borderBottom: '1px solid var(--border-subtle)' }}>
                <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', fontWeight: 500, minWidth: 120, flexShrink: 0 }}>{k}</span>
                <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)', wordBreak: 'break-all' }}>{v}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

// ── Compare modal ─────────────────────────────────────────────────────────────

export function CompareModal({
  activities, onClose,
}: {
  activities: ActivitySummary[]
  onClose: () => void
}) {
  return (
    <div
      onClick={(e) => { if (e.target === e.currentTarget) onClose() }}
      style={{
        position: 'fixed', inset: 0, backgroundColor: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(8px)',
        display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 220,
      }}
    >
      <div style={{
        width: 'min(1100px, 95vw)', maxHeight: '85vh',
        backgroundColor: 'var(--bg-surface)', border: '1px solid var(--border-default)',
        borderRadius: 'var(--radius-xl)', boxShadow: 'var(--shadow-lg)',
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}>
        <div style={{
          padding: 'var(--space-4) var(--space-5)',
          borderBottom: '1px solid var(--border-subtle)',
          display: 'flex', justifyContent: 'space-between', alignItems: 'center',
        }}>
          <h3 style={{ fontSize: 'var(--text-lg)', fontWeight: 600, color: 'var(--text-primary)' }}>
            Compare {activities.length} activities
          </h3>
          <button onClick={onClose} style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'var(--text-secondary)' }}>
            <X size={18} />
          </button>
        </div>
        <div style={{ overflow: 'auto', flex: 1 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-sm)' }}>
            <thead>
              <tr style={{
                textAlign: 'left', color: 'var(--text-tertiary)',
                backgroundColor: 'var(--bg-elevated)',
                position: 'sticky', top: 0,
              }}>
                {['Attribute', ...activities.map((_, i) => `#${i + 1}`)].map((h) => (
                  <th key={h} style={{ padding: '8px 12px', fontWeight: 500, fontSize: 'var(--text-xs)', textTransform: 'uppercase', letterSpacing: '0.04em' }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {([
                ['Name', (a: ActivitySummary) => a.name],
                // A biosphere flow has no reference product: the backend sends ''
                // rather than the name, and a dash says so instead of a duplicate.
                ['Reference product', (a: ActivitySummary) => a.product || '—'],
                ['Location', (a: ActivitySummary) => a.location || '—'],
                ['Compartment', (a: ActivitySummary) => compartmentLabel(a.categories) || '—'],
                ['Unit', (a: ActivitySummary) => a.unit || '—'],
                ['Database', (a: ActivitySummary) => a.database],
                ['Code', (a: ActivitySummary) => a.code],
              ] as const).map(([label, get]) => (
                <tr key={label} style={{ borderTop: '1px solid var(--border-subtle)' }}>
                  <td style={{ padding: '10px 12px', color: 'var(--text-secondary)', fontWeight: 500, verticalAlign: 'top' }}>{label}</td>
                  {activities.map((a) => (
                    <td key={a.key} style={{ padding: '10px 12px', color: 'var(--text-primary)', verticalAlign: 'top', wordBreak: 'break-word' }}>
                      {get(a)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

// ── CSV export helper ─────────────────────────────────────────────────────────

const EXPORT_HEADERS = [
  'database', 'code', 'name', 'reference_product', 'location', 'unit',
  'classifications', 'comment', 'production_amount',
  'technosphere_count', 'biosphere_count', 'activity_type',
] as const

function groupCodesByDb(activities: ActivitySummary[]): Record<string, string[]> {
  const by: Record<string, string[]> = {}
  for (const a of activities) (by[a.database] ||= []).push(a.code)
  return by
}

async function exportSelectionCsv(activities: ActivitySummary[]): Promise<void> {
  if (!activities.length) return
  const byDb = groupCodesByDb(activities)
  const details: ActivityExportDetail[] = []
  for (const [db, codes] of Object.entries(byDb)) {
    details.push(...(await getActivityExportDetails(db, codes)))
  }
  // Preserve original selection order.
  const byKey = new Map(details.map((d) => [`${d.database}|${d.code}`, d]))
  const ordered = activities
    .map((a) => byKey.get(`${a.database}|${a.code}`))
    .filter((d): d is ActivityExportDetail => Boolean(d))

  const esc = (v: unknown) => {
    const s = String(v ?? '')
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const shrinkComment = (raw: string): string => {
    const collapsed = raw.replace(/\s+/g, ' ').trim()
    return collapsed.length > 500 ? collapsed.slice(0, 497) + '...' : collapsed
  }
  const rows = [
    EXPORT_HEADERS.join(','),
    ...ordered.map((d) =>
      [
        d.database, d.code, d.name, d.reference_product, d.location, d.unit,
        d.classifications, shrinkComment(d.comment), d.production_amount,
        d.technosphere_count, d.biosphere_count, d.activity_type,
      ].map(esc).join(','),
    ),
  ]
  const blob = new Blob([rows.join('\n')], { type: 'text/csv;charset=utf-8' })
  // Built in the browser, so named here. Several databases: first one, "+N".
  const dbs = [...new Set(ordered.map((d) => d.database))]
  downloadBlob(blob, browserExportName({
    kind: 'Activities', subject: dbs[0], extra: Math.max(0, dbs.length - 1), fallback: 'database', ext: 'csv',
  }))
}

async function exportSelectionXlsx(activities: ActivitySummary[]): Promise<void> {
  if (!activities.length) return
  const byDb = groupCodesByDb(activities)
  // The backend endpoint is per-database; cross-db selections yield one file per database.
  for (const [db, codes] of Object.entries(byDb)) {
    await exportActivitySelection(db, codes, 'xlsx')
  }
}

// ── Selection panel (right side, list mode) ───────────────────────────────────

function SelectionPanel({
  selected, onOpen, onRemove, onClear, onCompare,
  onExportCsv, onExportXlsx, exporting,
}: {
  selected: ActivitySummary[]
  onOpen: (a: ActivitySummary) => void
  onRemove: (key: string) => void
  onClear: () => void
  onCompare: () => void
  onExportCsv: () => void
  onExportXlsx: () => void
  exporting: null | 'csv' | 'xlsx'
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', overflow: 'hidden' }}>
      <div style={{
        padding: 'var(--space-4) var(--space-5)',
        borderBottom: '1px solid var(--border-subtle)',
        flexShrink: 0,
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--text-primary)' }}>
            Selected: {selected.length} {selected.length === 1 ? 'activity' : 'activities'}
          </h2>
          {selected.length > 0 && (
            <button
              onClick={onClear}
              style={{
                background: 'none', border: 'none',
                color: 'var(--text-secondary)', fontSize: 'var(--text-xs)',
                cursor: 'pointer', padding: 0,
              }}
            >
              Clear all
            </button>
          )}
        </div>
        {selected.length > 0 && (
          <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
            <Button
              variant="secondary"
              onClick={onCompare}
              disabled={selected.length < 2}
              title={selected.length < 2 ? 'Select at least 2 activities to compare' : 'Compare side-by-side'}
              style={{ height: 28, padding: '0 10px', fontSize: 'var(--text-xs)' }}
            >
              <BarChart3 size={12} /> Compare selected
            </Button>
            <Button
              variant="secondary"
              onClick={onExportCsv}
              disabled={exporting !== null}
              title="Export selected activities as CSV (comments truncated to 500 chars)"
              style={{ height: 28, padding: '0 10px', fontSize: 'var(--text-xs)' }}
            >
              <Download size={12} /> {exporting === 'csv' ? 'Exporting…' : 'Export CSV'}
            </Button>
            <Button
              variant="secondary"
              onClick={onExportXlsx}
              disabled={exporting !== null}
              title="Export selected activities as xlsx (full-length comments, formatted)"
              style={{ height: 28, padding: '0 10px', fontSize: 'var(--text-xs)' }}
            >
              <Download size={12} /> {exporting === 'xlsx' ? 'Exporting…' : 'Export xlsx'}
            </Button>
          </div>
        )}
      </div>

      <div style={{ flex: 1, overflow: 'auto' }}>
        {selected.length === 0 ? (
          <div style={{
            padding: 'var(--space-5)',
            color: 'var(--text-tertiary)', fontSize: 'var(--text-sm)',
            textAlign: 'center', lineHeight: 1.6,
          }}>
            Click an activity on the left to add it to the selection.
            <br />
            <span style={{ fontSize: 'var(--text-xs)' }}>
              Click to toggle · Shift-click for range<br />
              Double-click a row to view its detail
            </span>
          </div>
        ) : (
          selected.map((a) => (
            <div
              key={a.key}
              onClick={() => onOpen(a)}
              style={{
                display: 'grid',
                gridTemplateColumns: '1fr auto auto auto',
                gap: 8, alignItems: 'center',
                padding: '10px var(--space-5)',
                borderBottom: '1px solid var(--border-subtle)',
                cursor: 'pointer',
              }}
              onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--bg-hover)')}
              onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
              title="Click to view detail"
            >
              <div style={{ overflow: 'hidden' }}>
                <div title={a.name} style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {a.name}
                </div>
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 2 }}>
                  {a.database}
                </div>
              </div>
              <PlaceCell location={a.location} categories={a.categories} />
              {a.unit ? <Badge label={a.unit} variant="default" /> : <span />}
              <button
                onClick={(e) => { e.stopPropagation(); onRemove(a.key) }}
                title="Remove from selection"
                style={{
                  background: 'none', border: 'none', cursor: 'pointer',
                  color: 'var(--text-tertiary)', padding: 4, display: 'inline-flex',
                }}
                onMouseEnter={(e) => (e.currentTarget.style.color = 'var(--danger)')}
                onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--text-tertiary)')}
              >
                <X size={14} />
              </button>
            </div>
          ))
        )}
      </div>
    </div>
  )
}

// ── Database dropdown ─────────────────────────────────────────────────────────

function DatabaseDropdown({
  databases, selected, onSelect, authored,
}: {
  databases: DatabaseResponse[]
  selected: string | null
  onSelect: (name: string) => void
  /** Names of the project's authored databases, listed in their own section. */
  authored?: ReadonlySet<string>
}) {
  const [open, setOpen] = useState(false)
  const [hover, setHover] = useState<{ name: string; x: number; y: number } | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  const hoverTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const cancelHover = () => {
    if (hoverTimerRef.current) {
      clearTimeout(hoverTimerRef.current)
      hoverTimerRef.current = null
    }
  }

  useEffect(() => {
    if (!open) { cancelHover(); setHover(null) }
  }, [open])

  useEffect(() => () => cancelHover(), [])

  useEffect(() => {
    if (!open) return
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return
      setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDoc)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const { main, biosphere, mine } = useMemo(() => {
    const main: DatabaseResponse[] = []
    const biosphere: DatabaseResponse[] = []
    const mine: DatabaseResponse[] = []
    for (const db of databases) {
      if (authored?.has(db.name)) mine.push(db)
      else if (db.name === 'biosphere3' || db.name.startsWith('biosphere')) biosphere.push(db)
      else main.push(db)
    }
    return { main, biosphere, mine }
  }, [databases, authored])

  const selectedDb = databases.find((d) => d.name === selected) ?? null

  const renderItem = (db: DatabaseResponse) => {
    const isActive = db.name === selected
    return (
      <button
        key={db.name}
        onClick={() => { onSelect(db.name); setOpen(false) }}
        style={{
          display: 'flex', alignItems: 'center', gap: 10,
          width: '100%', padding: '8px 12px', border: 'none',
          background: isActive ? 'var(--accent-muted)' : 'transparent',
          color: 'var(--text-primary)', fontSize: 'var(--text-sm)',
          cursor: 'pointer', textAlign: 'left',
        }}
        onMouseEnter={(e) => {
          if (!isActive) e.currentTarget.style.background = 'var(--bg-hover)'
          const r = e.currentTarget.getBoundingClientRect()
          const pos = { name: db.name, x: r.right + 8, y: r.top + r.height / 2 }
          cancelHover()
          hoverTimerRef.current = setTimeout(() => setHover(pos), 400)
        }}
        onMouseLeave={(e) => {
          if (!isActive) e.currentTarget.style.background = 'transparent'
          cancelHover()
          setHover((h) => (h && h.name === db.name ? null : h))
        }}
      >
        {db.is_prospective && (() => {
          const meta = db.prospective_meta
          const isSuper = meta?.mode === 'superstructure'
          const yearLabel = isSuper
            ? (meta?.years && meta.years.length > 1 ? `${meta.years[0]}–${meta.years[meta.years.length - 1]}` : (meta?.years?.[0] ?? ''))
            : (meta?.year ?? '')
          const tip = `Prospective: ${meta?.iam?.toUpperCase() ?? ''} ${meta?.ssp ?? ''} ${yearLabel}${isSuper ? ` · superstructure (${meta?.years?.length ?? 0} scenarios)` : ''}`.trim()
          return (
            <span
              title={tip}
              style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', backgroundColor: 'var(--mod-plca)', flexShrink: 0 }}
            />
          )
        })()}
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}>
          {db.name}
        </span>
        {db.is_prospective && db.prospective_meta?.mode === 'superstructure' && (
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--mod-plca)', fontWeight: 500, flexShrink: 0 }}>
            Superstructure · {db.prospective_meta.years?.length ?? 0} scenarios
          </span>
        )}
        <span style={{ color: 'var(--text-tertiary)', fontSize: 'var(--text-xs)', fontVariantNumeric: 'tabular-nums', flexShrink: 0 }}>
          {db.records.toLocaleString()} activities
        </span>
      </button>
    )
  }

  return (
    <div ref={ref} style={{ position: 'relative', alignSelf: 'flex-start', flexShrink: 0 }}>
      <button
        onClick={() => setOpen((v) => !v)}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 8,
          height: 36, padding: '0 12px', minWidth: 260, maxWidth: 560,
          background: '#161b22', border: '1px solid #30363d',
          borderRadius: 'var(--radius-md)',
          color: '#e6edf3', fontSize: 'var(--text-sm)',
          cursor: 'pointer', textAlign: 'left',
        }}
      >
        {selectedDb?.is_prospective && (
          <span
            style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', backgroundColor: 'var(--mod-plca)', flexShrink: 0 }}
          />
        )}
        <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {selectedDb ? selectedDb.name : 'Select a database…'}
        </span>
        <ChevronDown size={14} style={{ flexShrink: 0, color: 'var(--text-secondary)' }} />
      </button>
      {open && (
        <div
          style={{
            position: 'absolute', top: 40, left: 0, zIndex: 20,
            minWidth: 360, maxWidth: 640, maxHeight: 420, overflow: 'auto',
            backgroundColor: '#161b22', border: '1px solid #30363d',
            borderRadius: 'var(--radius-md)', boxShadow: 'var(--shadow-lg)',
            display: 'flex', flexDirection: 'column',
          }}
        >
          {main.length > 0 && (
            <div style={{
              padding: '6px 12px', fontSize: 'var(--text-xs)',
              color: 'var(--text-tertiary)', textTransform: 'uppercase',
              letterSpacing: 'var(--tracking-wide)',
            }}>
              Technosphere
            </div>
          )}
          {main.map(renderItem)}
          {biosphere.length > 0 && main.length > 0 && (
            <div style={{ height: 1, background: '#30363d', margin: '4px 0' }} />
          )}
          {biosphere.length > 0 && (
            <>
              <div style={{
                padding: '6px 12px', fontSize: 'var(--text-xs)',
                color: 'var(--text-tertiary)', textTransform: 'uppercase',
                letterSpacing: 'var(--tracking-wide)',
              }}>
                Biosphere
              </div>
              {biosphere.map(renderItem)}
            </>
          )}
          {mine.length > 0 && (
            <>
              {(main.length > 0 || biosphere.length > 0) && (
                <div style={{ height: 1, background: '#30363d', margin: '4px 0' }} />
              )}
              <div data-testid="db-dropdown-authored" style={{
                padding: '6px 12px', fontSize: 'var(--text-xs)',
                color: 'var(--text-tertiary)', textTransform: 'uppercase',
                letterSpacing: 'var(--tracking-wide)',
              }}>
                Authored
              </div>
              {mine.map(renderItem)}
            </>
          )}
        </div>
      )}
      {open && hover && (
        <div
          style={{
            position: 'fixed',
            left: hover.x,
            top: hover.y,
            transform: 'translateY(-50%)',
            backgroundColor: '#1c2128',
            border: '1px solid #30363d',
            borderRadius: 'var(--radius-sm)',
            padding: '6px 10px',
            fontSize: 'var(--text-xs)',
            color: '#e6edf3',
            whiteSpace: 'nowrap',
            boxShadow: 'var(--shadow-lg)',
            zIndex: 100,
            pointerEvents: 'none',
            fontFamily: 'var(--font-mono)',
          }}
        >
          {hover.name}
        </div>
      )}
    </div>
  )
}

// ── Main DatabaseExplorer ─────────────────────────────────────────────────────

export function DatabaseExplorer() {
  const { databases, fetchDatabases } = useProjectStore()
  const {
    selectedDatabase, activities, totalActivities,
    selectedLocations, selectedUnits, sortBy, distinctValues, searchQuery,
    selectedKeys, selectedActivitiesByKey,
    selectedActivity, isLoading, isLoadingDetail,
    setDatabase, searchActivities, loadMore,
    setLocations, setUnits, setSortBy, clearFilters,
    toggleActivity, rangeSelect, removeFromSelection, clearSelection,
    openDetail, closeDetail,
  } = useActivityStore()

  const [searchInput, setSearchInput] = useState('')
  const [showImport, setShowImport] = useState(false)
  const [showCompare, setShowCompare] = useState(false)
  const [focusedIndex, setFocusedIndex] = useState(0)
  const [exporting, setExporting] = useState<null | 'csv' | 'xlsx'>(null)
  const { views: authoredViews, reload: reloadAuthored } = useAuthoredDatabases()
  const authoredNames = useMemo(() => new Set(authoredViews.map((v) => v.database.name)), [authoredViews])
  const authoredView = authoredViews.find((v) => v.database.name === selectedDatabase) ?? null
  const [showNewAuthored, setShowNewAuthored] = useState(false)
  // Editor target: an authored database, and the activity when editing one.
  const [editing, setEditing] = useState<{ database: string; activity?: AuthoredActivity } | null>(null)
  // Biosphere databases get a second view: flows grouped by substance, with
  // what each compartment does under a method family. Same test as the
  // database dropdown uses to put a database in its Biosphere section.
  const isBiosphereDb = !!selectedDatabase && (selectedDatabase === 'biosphere3' || selectedDatabase.startsWith('biosphere'))
  const [explorerView, setExplorerView] = useState<'list' | 'substance'>('list')
  const showSubstance = isBiosphereDb && explorerView === 'substance'
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const searchInputRef = useRef<HTMLInputElement>(null)
  const parentRef = useRef<HTMLDivElement>(null)

  // Initialize first database. Guard against databases becoming empty.
  useEffect(() => {
    if (databases.length > 0 && !selectedDatabase) {
      setDatabase(databases[0].name)
    }
  }, [databases, selectedDatabase, setDatabase])

  // Reset search input when the active database changes.
  useEffect(() => { setSearchInput(searchQuery) }, [selectedDatabase]) // eslint-disable-line react-hooks/exhaustive-deps

  // Rows are keyed by database + code (the row's `key`), never by position, so a
  // row keeps its identity while pages are appended and a replaced list cannot
  // inherit the previous list's per-index state.
  const getItemKey = useCallback((index: number) => activities[index]?.key ?? index, [activities])
  const rowVirtualizer = useVirtualizer({
    count: activities.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 40,
    getItemKey,
    overscan: 10,
  })

  // A new query (search, filter, sort or database) is a new list: back to the top, focus on
  // the first row. The old scroll offset belongs to rows that are gone; left alone it
  // is applied to the new, shorter list, and the visible rows no longer match it.
  const queryKey = [
    selectedDatabase, searchQuery, selectedLocations.join('\u0001'), selectedUnits.join('\u0001'), sortBy,
  ].join('\u0000')
  useEffect(() => {
    setFocusedIndex(0)
    if (parentRef.current) parentRef.current.scrollTop = 0
    rowVirtualizer.scrollToOffset(0)
  }, [queryKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const handleSearch = useCallback((value: string) => {
    setSearchInput(value)
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
    searchTimerRef.current = setTimeout(() => searchActivities(value), 300)
  }, [searchActivities])

  const clearSearch = useCallback(() => {
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
    setSearchInput('')
    searchActivities('')
    searchInputRef.current?.focus()
  }, [searchActivities])

  const handleScroll = useCallback(() => {
    const el = parentRef.current
    if (!el) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 200
    if (nearBottom && !isLoading) loadMore()
  }, [isLoading, loadMore])

  const handleRowClick = (act: ActivitySummary, index: number, e: React.MouseEvent) => {
    setFocusedIndex(index)
    if (e.shiftKey) {
      rangeSelect(act, index)
      return
    }
    // Plain click (including Cmd/Ctrl) always toggles selection.
    // Detail view opens on double-click (see handleRowDoubleClick).
    toggleActivity(act, index)
  }

  const handleRowDoubleClick = (act: ActivitySummary, index: number) => {
    setFocusedIndex(index)
    // Double-click always reveals detail. Ensure it's part of the selection too,
    // so the checkbox reflects state consistently.
    if (!selectedActivitiesByKey[act.key]) toggleActivity(act, index)
    openDetail(act.database, act.code)
  }

  // Keyboard nav: arrows to move focus, Enter toggles detail, Escape clears.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return
      if (activities.length === 0) return
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setFocusedIndex((i) => Math.min(i + 1, activities.length - 1))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setFocusedIndex((i) => Math.max(i - 1, 0))
      } else if (e.key === 'Enter') {
        e.preventDefault()
        const act = activities[focusedIndex]
        if (!act) return
        // Enter toggles selection (matches single-click). Detail opens via
        // double-click on a row, or by clicking a row in the right panel.
        toggleActivity(act, focusedIndex)
      } else if (e.key === 'Escape') {
        if (selectedActivity) {
          closeDetail()
        } else if (selectedKeys.length > 0) {
          clearSelection()
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [activities, focusedIndex, selectedActivity, selectedKeys.length, toggleActivity, closeDetail, clearSelection])

  // Keep the focused row visible when the focus moves. Only when the focus moves: this
  // used to also run whenever a page was appended (`activities.length` was a
  // dependency), which scrolled back to the focused row every time the next page
  // arrived, so the list jumped back while the user was scrolling on.
  useEffect(() => {
    if (activities.length === 0) return
    rowVirtualizer.scrollToIndex(focusedIndex, { align: 'auto' })
  }, [focusedIndex]) // eslint-disable-line react-hooks/exhaustive-deps

  // What narrows the list. Sorting changes the order, not the rows, so it counts in
  // the Filters badge but not in "matching".
  const isNarrowed = !!searchQuery || selectedLocations.length > 0 || selectedUnits.length > 0
  const filterCount =
    (searchQuery ? 1 : 0) +
    (selectedLocations.length ? 1 : 0) +
    (selectedUnits.length ? 1 : 0) +
    (sortBy !== 'name_asc' ? 1 : 0)

  const selectedActivities = useMemo(
    () => selectedKeys.map((k) => selectedActivitiesByKey[k]).filter(Boolean),
    [selectedKeys, selectedActivitiesByKey],
  )

  const handleExportCsv = async () => {
    if (exporting !== null) return
    setExporting('csv')
    try { await exportSelectionCsv(selectedActivities) }
    catch (e) { console.error('CSV export failed', e) }
    finally { setExporting(null) }
  }

  const handleExportXlsx = async () => {
    if (exporting !== null) return
    setExporting('xlsx')
    try { await exportSelectionXlsx(selectedActivities) }
    catch (e) { console.error('xlsx export failed', e) }
    finally { setExporting(null) }
  }

  const showDetail = selectedActivity !== null

  // After any authored change: the authored record, the database list (record
  // counts) and the activity table all move together.
  const refreshAuthored = async (select?: string) => {
    await Promise.all([reloadAuthored(), fetchDatabases()])
    const db = select ?? selectedDatabase
    if (db) setDatabase(db)
  }
  const authoredDetail = selectedActivity && authoredView && selectedActivity.database === authoredView.database.name
    ? authoredView.database.activities.find((a) => a.code === selectedActivity.code) ?? null
    : null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 'var(--space-5)' }}>

      {/* Page header */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>
        <div>
          <h1 style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color: 'var(--text-primary)', letterSpacing: 'var(--tracking-tight)' }}>
            Database Explorer
          </h1>
        </div>
        <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
        <AuthoredExcelButtons onImported={(name) => void refreshAuthored(name)} />
        <Button
          variant="secondary"
          data-testid="authored-new-db-open"
          onClick={() => setShowNewAuthored(true)}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
        >
          <PenLine size={14} strokeWidth={1.5} />
          New authored database
        </Button>
        <Button
          variant="primary"
          onClick={() => setShowImport(true)}
          style={{
            display: 'flex', alignItems: 'center', gap: 6,
            background: 'var(--mod-lca)', borderColor: 'var(--mod-lca)',
          }}
        >
          <Upload size={14} strokeWidth={1.5} />
          Import database
        </Button>
        </div>
      </div>

      {/* Database selector */}
      {databases.length > 0 && (
        <DatabaseDropdown
          databases={databases}
          selected={selectedDatabase}
          onSelect={setDatabase}
          authored={authoredNames}
        />
      )}
      {selectedDatabase && !authoredView && databases.some((d) => d.name === selectedDatabase) && (
        <DeleteDatabaseControl
          key={selectedDatabase}
          database={selectedDatabase}
          onDeleted={async () => {
            await fetchDatabases()
            const next = useProjectStore.getState().databases.find((d) => d.name !== selectedDatabase)
            if (next) setDatabase(next.name)
            else useActivityStore.getState().reset()
          }}
        />
      )}
      {authoredView && (
        <AuthoredDatabaseBar
          view={authoredView}
          onAddActivity={() => setEditing({ database: authoredView.database.name })}
          onChanged={() => void refreshAuthored()}
          onDeleted={async () => {
            await Promise.all([reloadAuthored(), fetchDatabases()])
            const next = databases.find((d) => d.name !== authoredView.database.name)
            if (next) setDatabase(next.name)
          }}
        />
      )}

      {/* Master-detail layout */}
      <div style={{ flex: 1, display: 'grid', gridTemplateColumns: '60% 40%', gap: 0, overflow: 'hidden', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-lg)' }}>

        {/* Left: Activity table + filters */}
        <div style={{ display: 'flex', flexDirection: 'column', borderRight: '1px solid var(--border-subtle)', overflow: 'hidden' }}>
          {isBiosphereDb && (
            <div data-testid="explorer-view-toggle" style={{ display: 'flex', gap: 4, padding: 'var(--space-2) var(--space-4)', borderBottom: '1px solid var(--border-subtle)', flexShrink: 0 }}>
              {(['list', 'substance'] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  data-testid={`explorer-view-${v}`}
                  aria-pressed={explorerView === v}
                  onClick={() => setExplorerView(v)}
                  style={{
                    padding: '4px 10px', fontSize: 'var(--text-xs)', cursor: 'pointer',
                    borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)',
                    background: explorerView === v ? 'var(--bg-active)' : 'transparent',
                    color: explorerView === v ? 'var(--text-primary)' : 'var(--text-secondary)',
                  }}
                >
                  {v === 'list' ? 'List' : 'Browse by substance'}
                </button>
              ))}
            </div>
          )}
          {/* Substance view: mounted only for biosphere databases, hidden (not
              unmounted) when the list is showing, so its search survives. */}
          {isBiosphereDb && (
            <div data-testid="explorer-substance-view" style={{ display: showSubstance ? 'flex' : 'none', flex: 1, overflow: 'hidden' }}>
              <BiosphereFlowPicker
                database={selectedDatabase}
                onSelect={(c) => openDetail(c.database, c.code)}
              />
            </div>
          )}
          <div data-testid="explorer-list-view" style={{ display: showSubstance ? 'none' : 'flex', flexDirection: 'column', flex: 1, overflow: 'hidden' }}>
          {/* Search bar */}
          <div style={{ padding: 'var(--space-3) var(--space-4)', borderBottom: '1px solid var(--border-subtle)', flexShrink: 0 }}>
            <SearchInput
              ref={searchInputRef}
              value={searchInput}
              onChange={handleSearch}
              onClear={clearSearch}
              placeholder="Search activities…"
            />

            {/* Filter row */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--text-tertiary)', fontSize: 'var(--text-xs)' }}>
                <Filter size={12} /> Filters{filterCount > 0 ? ` (${filterCount})` : ''}
              </span>
              <FilterDropdown
                label="Location"
                testId="db-location-filter"
                options={distinctValues.locations}
                selected={selectedLocations}
                onChange={setLocations}
                disabled={distinctValues.locations.length === 0}
              />
              <FilterDropdown
                label="Unit"
                testId="db-unit-filter"
                options={distinctValues.units}
                selected={selectedUnits}
                onChange={setUnits}
                disabled={distinctValues.units.length === 0}
              />
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
                Sort
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value as ActivitySortBy)}
                  style={{
                    height: 28, padding: '0 6px',
                    background: 'var(--bg-elevated)', border: '1px solid var(--border-default)',
                    borderRadius: 'var(--radius-md)', color: 'var(--text-primary)',
                    fontSize: 'var(--text-xs)', outline: 'none',
                  }}
                >
                  <option value="name_asc">Name (A→Z)</option>
                  <option value="name_desc">Name (Z→A)</option>
                  <option value="location_asc">Location (A→Z)</option>
                  <option value="unit_asc">Unit (A→Z)</option>
                  {searchInput && <option value="relevance">Relevance</option>}
                </select>
              </label>
              {filterCount > 0 && (
                <button
                  onClick={() => { setSearchInput(''); clearFilters() }}
                  style={{
                    background: 'none', border: 'none',
                    color: 'var(--accent)', fontSize: 'var(--text-xs)',
                    cursor: 'pointer', padding: 0,
                  }}
                >
                  Clear filters
                </button>
              )}
            </div>

            {/* Count indicator */}
            <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
              {`${totalActivities.toLocaleString()} ${isNarrowed ? 'matching ' : ''}${totalActivities === 1 ? 'activity' : 'activities'}`}
            </div>
          </div>

          {/* Table header */}
          <div style={{ display: 'grid', gridTemplateColumns: '24px 2fr 1fr 1fr', padding: '0 var(--space-4)', height: 36, alignItems: 'center', borderBottom: '1px solid var(--border-subtle)', flexShrink: 0, backgroundColor: 'var(--bg-surface)', gap: 8 }}>
            <span />
            {['Name', activities.some((a) => a.categories?.length) ? 'Location / compartment' : 'Location', 'Unit'].map((col) => (
              <span key={col} style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--text-secondary)', textTransform: 'uppercase', letterSpacing: 'var(--tracking-wide)' }}>{col}</span>
            ))}
          </div>

          {/* Virtualized rows */}
          <div ref={parentRef} onScroll={handleScroll} style={{ flex: 1, overflow: 'auto' }}>
            {isLoading && activities.length === 0 ? (
              <div>
                {Array.from({ length: 12 }).map((_, i) => (
                  <div key={i} style={{ display: 'grid', gridTemplateColumns: '2fr 1fr 1fr', padding: '0 var(--space-4)', height: 40, alignItems: 'center', borderBottom: '1px solid var(--border-subtle)', gap: 8 }}>
                    {[80, 50, 40].map((w, j) => (
                      <div key={j} style={{ height: 12, borderRadius: 'var(--radius-sm)', backgroundColor: 'var(--bg-hover)', animation: 'skeleton-pulse 1.5s ease-in-out infinite', width: `${w}%` }} />
                    ))}
                  </div>
                ))}
              </div>
            ) : activities.length === 0 ? (
              <EmptyState
                hasDatabases={databases.length > 0}
                hasFilters={filterCount > 0}
                onClearFilters={() => { setSearchInput(''); clearFilters() }}
                onImport={() => setShowImport(true)}
              />
            ) : (
              <div style={{ height: rowVirtualizer.getTotalSize(), position: 'relative' }}>
                {rowVirtualizer.getVirtualItems().map((virtualRow) => {
                  const act = activities[virtualRow.index]
                  if (!act) return null
                  const isSelected = !!selectedActivitiesByKey[act.key]
                  const isFocused = virtualRow.index === focusedIndex
                  const isDetailed = selectedActivity?.code === act.code && selectedActivity?.database === act.database
                  return (
                    <div
                      key={act.key}
                      data-testid="db-row"
                      data-activity-key={act.key}
                      onClick={(e) => handleRowClick(act, virtualRow.index, e)}
                      onDoubleClick={() => handleRowDoubleClick(act, virtualRow.index)}
                      style={{
                        position: 'absolute', top: virtualRow.start, left: 0, right: 0,
                        height: 40,
                        display: 'grid',
                        gridTemplateColumns: '24px 2fr 1fr 1fr',
                        padding: '0 var(--space-4)', alignItems: 'center', gap: 8,
                        borderBottom: '1px solid var(--border-subtle)',
                        backgroundColor: isDetailed
                          ? 'var(--bg-active)'
                          : isSelected
                            ? 'color-mix(in srgb, var(--accent) 8%, transparent)'
                            : isFocused ? 'var(--bg-hover)' : 'transparent',
                        borderLeft: isDetailed
                          ? '2px solid var(--accent)'
                          : isSelected ? '2px solid color-mix(in srgb, var(--accent) 60%, transparent)' : '2px solid transparent',
                        cursor: 'pointer',
                        userSelect: 'none',
                        transition: 'background var(--duration-fast) var(--ease-out)',
                      }}
                      onMouseEnter={(e) => {
                        if (!isSelected && !isDetailed && !isFocused) e.currentTarget.style.background = 'var(--bg-hover)'
                      }}
                      onMouseLeave={(e) => {
                        if (!isSelected && !isDetailed && !isFocused) e.currentTarget.style.background = 'transparent'
                      }}
                    >
                      <span style={{
                        width: 16, height: 16, borderRadius: 'var(--radius-xs)',
                        border: `1px solid ${isSelected ? 'var(--accent)' : 'var(--border-default)'}`,
                        backgroundColor: isSelected ? 'var(--accent)' : 'transparent',
                        display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                        flexShrink: 0,
                      }}>
                        {isSelected && <Check size={11} color="#fff" />}
                      </span>
                      <span title={act.name} style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{act.name}</span>
                      <PlaceCell location={act.location} categories={act.categories} />
                      {act.unit ? <Badge label={act.unit} variant="default" /> : <span />}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
          </div>
        </div>

        {/* Right: detail view OR selection list */}
        <div style={{ overflow: 'hidden', backgroundColor: 'var(--bg-surface)' }}>
          {isLoadingDetail ? (
            <div style={{ padding: 'var(--space-5)' }}>
              {[100, 60, 80, 40].map((w, i) => (
                <div key={i} style={{ height: 14, borderRadius: 'var(--radius-sm)', backgroundColor: 'var(--bg-hover)', animation: 'skeleton-pulse 1.5s ease-in-out infinite', width: `${w}%`, marginBottom: 12 }} />
              ))}
            </div>
          ) : showDetail && selectedActivity ? (
            <ActivityDetailPanel
              detail={selectedActivity}
              onBack={closeDetail}
              actions={authoredDetail && authoredView ? (
                <AuthoredActivityActions
                  database={authoredView.database.name}
                  activity={authoredDetail}
                  onEdit={() => setEditing({ database: authoredView.database.name, activity: authoredDetail })}
                  onDeleted={() => { closeDetail(); void refreshAuthored() }}
                />
              ) : undefined}
            />
          ) : (
            <SelectionPanel
              selected={selectedActivities}
              onOpen={(a) => openDetail(a.database, a.code)}
              onRemove={removeFromSelection}
              onClear={clearSelection}
              onCompare={() => setShowCompare(true)}
              onExportCsv={handleExportCsv}
              onExportXlsx={handleExportXlsx}
              exporting={exporting}
            />
          )}
        </div>
      </div>

      <style>{`
        @keyframes skeleton-pulse {
          0%, 100% { opacity: 1; }
          50%       { opacity: 0.4; }
        }
      `}</style>

      {showImport && <ImportWizard onClose={() => setShowImport(false)} />}
      {showNewAuthored && (
        <NewAuthoredDatabaseModal
          existing={databases.map((d) => d.name)}
          onCancel={() => setShowNewAuthored(false)}
          onCreated={(name) => { setShowNewAuthored(false); void refreshAuthored(name) }}
        />
      )}
      {editing && (
        <AuthoredActivityEditor
          database={editing.database}
          initial={editing.activity}
          onCancel={() => setEditing(null)}
          onSaved={async (a) => {
            const db = editing.database
            setEditing(null)
            await refreshAuthored(db)
            void openDetail(db, a.code)
          }}
        />
      )}
      {showCompare && selectedActivities.length >= 2 && (
        <CompareModal activities={selectedActivities} onClose={() => setShowCompare(false)} />
      )}
    </div>
  )
}

// ── Empty state ───────────────────────────────────────────────────────────────

function EmptyState({
  hasDatabases, hasFilters, onClearFilters, onImport,
}: {
  hasDatabases: boolean
  hasFilters: boolean
  onClearFilters: () => void
  onImport: () => void
}) {
  if (!hasDatabases) {
    return (
      <div style={{ padding: 'var(--space-6)', textAlign: 'center' }}>
        <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', marginBottom: 12 }}>
          No databases in this project yet.
        </div>
        <Button variant="primary" onClick={onImport} style={{ background: 'var(--mod-lca)', borderColor: 'var(--mod-lca)' }}>
          <Upload size={14} /> Import a database
        </Button>
        {/* Without an ecoinvent licence there is nothing to import, and this
            empty state is where a new user (or a JOSS reviewer) lands first.
            The demo gives them a runnable pipeline instead of a dead end. */}
        <div style={{ marginTop: 28, paddingTop: 20, borderTop: '1px solid var(--border-subtle)' }}>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 12 }}>
            No ecoinvent licence?
          </div>
          <DemoLoadButton />
        </div>
      </div>
    )
  }
  if (hasFilters) {
    return (
      <div style={{ padding: 'var(--space-6)', textAlign: 'center' }}>
        <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', marginBottom: 12 }}>
          No activities match the current filters. Try broadening your search.
        </div>
        <Button variant="secondary" onClick={onClearFilters}>
          Clear filters
        </Button>
      </div>
    )
  }
  return (
    <div style={{ padding: 'var(--space-6)', textAlign: 'center', color: 'var(--text-tertiary)', fontSize: 'var(--text-sm)' }}>
      This database is empty.
    </div>
  )
}
