/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { X, Download, Trash2, Upload, AlertTriangle, CheckCircle2, ExternalLink, Eye, Loader2 } from 'lucide-react'
import { Button } from '../ui/Button'
import { DetailsToggle } from '../ui/DetailsToggle'
import { Diagnostic } from '../ui/Diagnostic'
import { InfoButton } from '../ui/InfoButton'
import { ABOUT_MORE_POINTER, methodAbout } from './methodAbout'
import { ElapsedCounter } from '../ui/ElapsedCounter'
import {
  cancelTask,
  connectToLcaInstallTask,
  getLcaMethodLibrary,
  installEcoinventLciaFile,
  installLcaMethod,
  isProjectRefusal,
  previewEcoinventLciaFile,
  uninstallLcaMethod,
  uploadCustomLcaMethod,
  type EcoinventFileInstallReport,
  type EcoinventFileMethodPreview,
  type EcoinventFilePreview,
  type LCIAInstallMessage,
  type LCIAInstallReport,
  type LCIALibraryResponse,
  type LCIAMethodInfo,
} from '../../api/client'
import { StopButton } from '../ui/StopButton'
import { confirmDialog, isDialogOpen } from '../ui/dialogs'
import { useBackdropDismiss } from '../ui/useBackdropDismiss'
import { IDENTIFIER_INPUT_PROPS } from '../ui/identifierInput'
import { displayMethod, methodKey } from '../../utils/methodLabels'

interface MethodLibraryProps {
  onClose: () => void
}

interface InstallProgress {
  method_id: string
  task_id: string
  stage: string
  pct: number
  done: boolean
  error: string | null
  /** Refused because of the open project: nothing failed, so the message is shown in full. */
  refused?: boolean
  cancelled: boolean
  stopping: boolean
  warnings: string[]
  method_tuples: string[][]
  report: LCIAInstallReport | EcoinventFileInstallReport | null
  startedAt: number
}

/** The library installers' report (bw2io families), as opposed to the ecoinvent file's. */
const libraryReport = (r: InstallProgress['report']): LCIAInstallReport | null =>
  r && 'cfs_found' in r ? r : null

const labelCol: React.CSSProperties = {
  fontSize: 'var(--text-xs)',
  fontWeight: 600,
  color: 'var(--text-secondary)',
  textTransform: 'uppercase',
  letterSpacing: 'var(--tracking-wide)',
  display: 'block',
  marginBottom: 6,
}

const inputStyle: React.CSSProperties = {
  width: '100%',
  height: 36,
  padding: '0 12px',
  backgroundColor: 'var(--bg-elevated)',
  border: '1px solid var(--border-default)',
  borderRadius: 'var(--radius-md)',
  color: 'var(--text-primary)',
  fontSize: 'var(--text-sm)',
  outline: 'none',
}

type TabKey = 'library' | 'ecoinvent' | 'custom'

const TAB_LABEL: Record<TabKey, string> = {
  library: 'Library',
  ecoinvent: 'Install from ecoinvent LCIA file',
  custom: 'Upload Custom (.xlsx)',
}

const ECOINVENT_TASK = '__ecoinvent_file__'

export function MethodLibrary({ onClose }: MethodLibraryProps) {
  const backdrop = useBackdropDismiss(onClose)
  const [tab, setTab] = useState<TabKey>('library')
  const [library, setLibrary] = useState<LCIALibraryResponse | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [tasks, setTasks] = useState<Record<string, InstallProgress>>({})
  const [versionPickerFor, setVersionPickerFor] = useState<string | null>(null)
  const socketsRef = useRef<Record<string, WebSocket>>({})

  const reload = async () => {
    try {
      const data = await getLcaMethodLibrary()
      setLibrary(data)
      setLoadError(null)
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : 'Failed to load library')
    }
  }

  useEffect(() => {
    reload()
    const handleKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || isDialogOpen()) return
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return
      onClose()
    }
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('keydown', handleKey)
      Object.values(socketsRef.current).forEach((ws) => { try { ws.close() } catch { /* ignore */ } })
    }
  }, [onClose])

  const attachSocket = (methodIdOrCustom: string, taskId: string) => {
    setTasks((prev) => ({
      ...prev,
      [methodIdOrCustom]: {
        method_id: methodIdOrCustom,
        task_id: taskId,
        stage: 'queued',
        pct: 0,
        done: false,
        error: null,
        cancelled: false,
        stopping: false,
        warnings: [],
        method_tuples: [],
        report: null,
        startedAt: Date.now(),
      },
    }))
    const ws = connectToLcaInstallTask(
      taskId,
      (msg: LCIAInstallMessage) => {
        setTasks((prev) => {
          const t = prev[methodIdOrCustom]
          if (!t) return prev
          if (msg.type === 'progress') {
            return { ...prev, [methodIdOrCustom]: { ...t, stage: msg.stage, pct: msg.pct } }
          }
          if (msg.type === 'done') {
            // Tell the rest of the app that the method list changed.
            window.dispatchEvent(new CustomEvent('lcia-library-changed'))
            void reload()
            return {
              ...prev,
              [methodIdOrCustom]: {
                ...t, done: true, pct: 1, stage: 'done',
                method_tuples: msg.method_tuples, warnings: msg.warnings, report: msg.report ?? null,
              },
            }
          }
          if (msg.type === 'cancelled') {
            return {
              ...prev,
              [methodIdOrCustom]: {
                ...t, done: true, cancelled: true, stage: 'cancelled',
              },
            }
          }
          // error
          return { ...prev, [methodIdOrCustom]: { ...t, done: true, error: msg.error } }
        })
      },
      () => {
        setTasks((prev) => {
          const t = prev[methodIdOrCustom]
          if (!t || t.done) return prev
          return { ...prev, [methodIdOrCustom]: { ...t, done: true, error: 'WebSocket error' } }
        })
      },
    )
    socketsRef.current[methodIdOrCustom] = ws
  }

  const handleInstall = async (method: LCIAMethodInfo, eiVersion?: string) => {
    setVersionPickerFor(null)
    try {
      const res = await installLcaMethod(method.id, eiVersion)
      attachSocket(method.id, res.task_id)
    } catch (e) {
      setTasks((prev) => ({
        ...prev,
        [method.id]: {
          method_id: method.id, task_id: '', stage: 'error', pct: 0,
          done: true, error: e instanceof Error ? e.message : 'Install failed', refused: isProjectRefusal(e),
          cancelled: false, stopping: false,
          warnings: [], method_tuples: [], report: null, startedAt: Date.now(),
        },
      }))
    }
  }

  // POST cancel for an in-flight install. The terminal state arrives via the
  // WS ``cancelled`` frame; we only flip ``stopping`` here to disable the
  // button. 404 means the worker beat us — mark cancelled locally.
  const handleCancel = async (taskKey: string) => {
    const t = tasks[taskKey]
    if (!t || t.done || !t.task_id) return
    setTasks((prev) => {
      const cur = prev[taskKey]
      if (!cur) return prev
      return { ...prev, [taskKey]: { ...cur, stopping: true } }
    })
    const result = await cancelTask(t.task_id).catch(() => null)
    if (result === null) {
      setTasks((prev) => {
        const cur = prev[taskKey]
        if (!cur || cur.done) return prev
        return { ...prev, [taskKey]: { ...cur, done: true, cancelled: true, stage: 'cancelled' } }
      })
    }
  }

  const handleUninstall = async (method: LCIAMethodInfo) => {
    // A copied project keeps the methods but has no install record: list what the
    // tag finds, and remove exactly those only after the user has seen them.
    const byTag = !!method.found_by_tag
    if (!await confirmDialog({
      title: `Uninstall ${method.name}?`,
      body: byTag ? (
        <div data-testid="uninstall-by-tag-list">
          <div>This project has no install record for it, so these methods were found by their tag. They are removed from the current Brightway2 project:</div>
          <ul style={{ margin: '6px 0 0', paddingLeft: 18, maxHeight: 180, overflowY: 'auto', fontSize: 'var(--text-xs)' }}>
            {(method.tagged_methods ?? []).map((t) => <li key={t.join('|')}>{t.join(' / ')}</li>)}
          </ul>
        </div>
      ) : 'This removes its methods from the current Brightway2 project.',
      confirmLabel: 'Uninstall',
      destructive: true,
    })) return
    try {
      await (byTag ? uninstallLcaMethod(method.id, { byTag: true }) : uninstallLcaMethod(method.id))
      // The install report and its warnings describe an install that no longer exists.
      try { socketsRef.current[method.id]?.close() } catch { /* ignore */ }
      delete socketsRef.current[method.id]
      setTasks((prev) => {
        if (!(method.id in prev)) return prev
        const next = { ...prev }
        delete next[method.id]
        return next
      })
      window.dispatchEvent(new CustomEvent('lcia-library-changed'))
      await reload()
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : 'Uninstall failed')
    }
  }

  const downloadableMethods = useMemo(
    () => (library?.methods ?? []).filter((m) => m.source !== 'bundled'),
    [library],
  )
  const bundledMethods = useMemo(
    () => (library?.methods ?? []).filter((m) => m.source === 'bundled'),
    [library],
  )

  return (
    <div
      style={{
        position: 'fixed', inset: 0,
        backgroundColor: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(8px)',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        zIndex: 200,
      }}
      {...backdrop}
    >
      <div style={{
        backgroundColor: 'var(--bg-surface)',
        border: '1px solid var(--border-default)',
        borderRadius: 'var(--radius-xl)',
        width: 860, maxHeight: '92vh', display: 'flex', flexDirection: 'column',
        boxShadow: 'var(--shadow-lg)',
      }}>
        <div style={{
          padding: 'var(--space-5) var(--space-6)',
          borderBottom: '1px solid var(--border-subtle)',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        }}>
          <div>
            <h3 style={{ fontSize: 'var(--text-lg)', fontWeight: 600, color: 'var(--text-primary)' }}>
              LCIA Method Library
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginTop: 2 }}>
              Install additional impact assessment methods into the current Brightway2 project.
              {library?.detected_ecoinvent_version && (
                <> Detected ecoinvent <strong>{library.detected_ecoinvent_version}</strong>.</>
              )}
            </p>
          </div>
          <button onClick={onClose} style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'var(--text-secondary)', padding: 4, borderRadius: 'var(--radius-sm)', display: 'flex' }}>
            <X size={16} />
          </button>
        </div>

        <div role="tablist" style={{ display: 'flex', gap: 'var(--space-1)', padding: '0 var(--space-6)', borderBottom: '1px solid var(--border-subtle)', flexShrink: 0 }}>
          {(['library', 'ecoinvent', 'custom'] as TabKey[]).map((k) => {
            const active = tab === k
            return (
              <Button
                key={k}
                variant="ghost"
                role="tab"
                aria-selected={active}
                data-testid={`method-library-tab-${k}`}
                onClick={() => setTab(k)}
                style={{
                  borderRadius: 0, border: 'none',
                  borderBottom: active ? '2px solid var(--mod-lca)' : '2px solid transparent',
                  padding: 'var(--space-2) var(--space-3)', height: 'auto',
                  fontSize: 'var(--text-sm)', fontWeight: active ? 600 : 500,
                  color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                  marginBottom: -1,
                }}
              >
                {TAB_LABEL[k]}
              </Button>
            )
          })}
        </div>

        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 'var(--space-6)' }}>
          {loadError && (
            <div style={{ padding: 'var(--space-3)', border: '1px solid var(--danger)', borderRadius: 'var(--radius-md)', color: 'var(--danger)', marginBottom: 'var(--space-4)', fontSize: 'var(--text-sm)' }}>
              {loadError}
            </div>
          )}

          {tab === 'library' && (
            <>
              <Section title="Downloadable methods" subtitle="One-click install. Most download from Zenodo / PyPI and need internet; entries marked Offline install from the software already on this computer.">
                {downloadableMethods.length === 0 && <EmptyRow text="None available." />}
                {downloadableMethods.map((m) => (
                  <MethodRow
                    key={m.id}
                    method={m}
                    task={tasks[m.id]}
                    supportedEi={library?.supported_ecoinvent_versions ?? []}
                    detectedEi={library?.detected_ecoinvent_version ?? null}
                    versionPickerOpen={versionPickerFor === m.id}
                    onTogglePicker={() => setVersionPickerFor((v) => v === m.id ? null : m.id)}
                    onInstall={(ei) => handleInstall(m, ei)}
                    onUninstall={() => handleUninstall(m)}
                    onCancel={() => handleCancel(m.id)}
                  />
                ))}
              </Section>

              <Section title="Bundled with ecoinvent / Brightway2" subtitle="Already registered in this project.">
                {bundledMethods.length === 0 && <EmptyRow text="No bundled methods detected." />}
                {bundledMethods.map((m) => (
                  <BundledRow key={m.id} method={m} />
                ))}
              </Section>
            </>
          )}

          <div style={{ display: tab === 'ecoinvent' ? 'block' : 'none' }}>
            <EcoinventLciaFilePanel
              projectVersion={library?.detected_ecoinvent_version ?? null}
              supportedVersions={library?.supported_ecoinvent_versions ?? []}
              task={tasks[ECOINVENT_TASK]}
              onCancel={() => handleCancel(ECOINVENT_TASK)}
              onInstall={async (file, masterData, methods, version) => {
                try {
                  const res = await installEcoinventLciaFile(file, masterData, methods, version)
                  attachSocket(ECOINVENT_TASK, res.task_id)
                } catch (e) {
                  const msg = e instanceof Error ? e.message : String(e)
                  setTasks((prev) => ({
                    ...prev,
                    [ECOINVENT_TASK]: {
                      method_id: ECOINVENT_TASK, task_id: '', stage: 'error', pct: 0,
                      done: true, error: msg.trim() || 'The install failed and the server gave no reason.', refused: isProjectRefusal(e),
                      cancelled: false, stopping: false,
                      warnings: [], method_tuples: [], report: null, startedAt: Date.now(),
                    },
                  }))
                }
              }}
            />
          </div>

          {tab === 'custom' && (
            <CustomUploadPanel
              task={tasks['__custom__']}
              onCancel={() => handleCancel('__custom__')}
              onSubmit={async (file, name_tuple, description, unit) => {
                try {
                  const res = await uploadCustomLcaMethod(file, name_tuple, description, unit)
                  attachSocket('__custom__', res.task_id)
                } catch (e) {
                  setTasks((prev) => ({
                    ...prev,
                    __custom__: {
                      method_id: '__custom__', task_id: '', stage: 'error', pct: 0,
                      done: true, error: e instanceof Error ? e.message : 'Upload failed',
                      cancelled: false, stopping: false,
                      warnings: [], method_tuples: [], report: null, startedAt: Date.now(),
                    },
                  }))
                }
              }}
            />
          )}
        </div>

        <div style={{ padding: 'var(--space-4) var(--space-6)', borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'flex-end' }}>
          <Button variant="ghost" onClick={onClose}>Close</Button>
        </div>
      </div>
    </div>
  )
}

function Section({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <div style={{ marginBottom: 'var(--space-6)' }}>
      <div style={{ marginBottom: 'var(--space-3)' }}>
        <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--text-primary)' }}>{title}</div>
        {subtitle && <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginTop: 2 }}>{subtitle}</div>}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>{children}</div>
    </div>
  )
}

function EmptyRow({ text }: { text: string }) {
  return (
    <div style={{ padding: 'var(--space-3)', fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)', fontStyle: 'italic' }}>
      {text}
    </div>
  )
}

const oneLine: React.CSSProperties = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }

/** The one line a warning box shows while collapsed: the skipped share when the install report has it. */
function warningSummary(task: InstallProgress): string {
  const eco = task.report && !('cfs_found' in task.report) ? task.report : null
  if (eco && eco.factors > 0 && eco.skipped > 0) {
    return `${(100 * eco.skipped / eco.factors).toFixed(1)}% of factors skipped`
  }
  const r = libraryReport(task.report)
  if (r && r.cfs_found > 0 && r.cfs_skipped > 0) {
    return `${(100 * r.cfs_skipped / r.cfs_found).toFixed(1)}% of factors skipped`
  }
  const n = task.warnings.length
  return `${n} warning${n === 1 ? '' : 's'}`
}

function BundledRow({ method }: { method: LCIAMethodInfo }) {
  return (
    <div data-testid={`method-row-${method.id}`} style={{
      border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-md)',
      padding: 'var(--space-3) var(--space-4)',
      display: 'flex', flexDirection: 'column', gap: 'var(--space-2)',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-3)' }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ fontSize: 'var(--text-sm)', fontWeight: 500, color: 'var(--text-primary)', ...oneLine }}>{method.name}</div>
          {method.description && (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginTop: 2, ...oneLine }}>{method.description}</div>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--success, #10b981)', fontSize: 'var(--text-xs)', fontWeight: 600 }}>
          <CheckCircle2 size={14} /> Installed
        </div>
      </div>
      {(method.category_count != null || method.factor_source) && (
        <DetailsToggle data-testid={`method-details-${method.id}`}>
          {method.category_count != null && (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
              {method.category_count} indicator{method.category_count === 1 ? '' : 's'}
            </div>
          )}
          {method.factor_source && (
            <div data-testid={`factor-source-${method.id}`} style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 2, lineHeight: 1.5 }}>
              {method.factor_source}
            </div>
          )}
        </DetailsToggle>
      )}
    </div>
  )
}

interface MethodRowProps {
  method: LCIAMethodInfo
  task: InstallProgress | undefined
  supportedEi: string[]
  detectedEi: string | null
  versionPickerOpen: boolean
  onTogglePicker: () => void
  onInstall: (ei?: string) => void
  onUninstall: () => void
  onCancel: () => void
}

function MethodRow({ method, task, supportedEi, detectedEi, versionPickerOpen, onTogglePicker, onInstall, onUninstall, onCancel }: MethodRowProps) {
  const isInstalling = !!task && !task.done
  const hasError = !!task?.error
  const isDone = !!task?.done && !task.error
  const needsEiPick = method.available_variants && method.available_variants.length > 0
  // Long help goes behind the (i); the entry's Details keeps only the source, the count and the report.
  const about = methodAbout(method)
  const hasAbout = !!(method.long_description || method.factor_source || method.notes || method.offline
    || method.installer || method.size_mb != null || method.available_variants)

  const installClick = () => {
    if (!needsEiPick) { onInstall(); return }
    if (detectedEi && method.available_variants?.includes(detectedEi)) { onInstall(detectedEi); return }
    onTogglePicker()
  }

  return (
    <div data-testid={`method-row-${method.id}`} style={{
      border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-md)',
      padding: 'var(--space-4)',
      display: 'flex', flexDirection: 'column', gap: 'var(--space-3)',
    }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-4)' }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--text-primary)', ...oneLine }}>{method.name}</div>
            {hasAbout && (
              <InfoButton label={`About ${method.name}`} data-testid={`method-info-${method.id}`}>
                <div data-testid={`method-about-${method.id}`} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {about.full ? (
                    <>
                      {method.long_description && <div>{method.long_description}</div>}
                      {method.factor_source && <div data-testid={`factor-source-${method.id}`}>{method.factor_source}</div>}
                      {method.notes && <div style={{ fontStyle: 'italic' }}>{method.notes}</div>}
                    </>
                  ) : (
                    <>
                      {about.lead && <div data-testid={`method-about-lead-${method.id}`}>{about.lead}</div>}
                      {about.note && <div style={{ fontStyle: 'italic' }}>{about.note}</div>}
                      <div data-testid={`method-about-pointer-${method.id}`}>{ABOUT_MORE_POINTER}</div>
                    </>
                  )}
                  <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', color: 'var(--text-tertiary)' }}>
                    {/* Said once: the note already starts with "Offline" when there is one. */}
                    {method.offline && !method.notes
                      ? <span>Offline: installs from the installed software</span>
                      : !method.offline && method.installer && <span>Installer: {method.installer}</span>}
                    {method.size_mb != null && <span>~{method.size_mb.toFixed(1)} MB</span>}
                    {method.available_variants && <span>ei versions: {method.available_variants.join(', ')}</span>}
                  </div>
                </div>
              </InfoButton>
            )}
          </div>
          {method.description && (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginTop: 4, ...oneLine }}>
              {method.description}
            </div>
          )}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, alignItems: 'flex-end' }}>
          {method.installed ? (
            <>
              <div data-testid={`installed-${method.id}`} style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--success, #10b981)', fontSize: 'var(--text-xs)', fontWeight: 600 }}>
                <CheckCircle2 size={14} /> Installed
              </div>
              {method.removable !== false && (
                <Button variant="danger" size="sm" onClick={onUninstall}>
                  <Trash2 size={14} /> Uninstall
                </Button>
              )}
            </>
          ) : isInstalling ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
              <Loader2 size={14} className="animate-spin" /> {task!.stage}
              <ElapsedCounter
                startedAt={task!.startedAt}
                style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-tertiary)', marginLeft: 4 }}
              />
              <StopButton
                taskId={task!.task_id || null}
                state={task!.stopping ? 'stopping' : 'running'}
                onClick={onCancel}
              />
            </div>
          ) : (
            <>
              <div data-testid={`not-installed-${method.id}`} style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--text-tertiary)' }}>
                Not installed
              </div>
              <Button variant="primary" onClick={installClick} style={{ backgroundColor: 'var(--mod-lca)' }}>
                <Download size={14} /> Install
              </Button>
            </>
          )}
          {needsEiPick && versionPickerOpen && !method.installed && !isInstalling && (
            <div style={{
              display: 'flex', gap: 6, padding: 'var(--space-2)',
              backgroundColor: 'var(--bg-elevated)', borderRadius: 'var(--radius-md)',
              border: '1px solid var(--border-default)',
            }}>
              {(method.available_variants ?? supportedEi).map((v) => (
                <button
                  key={v}
                  onClick={() => onInstall(v)}
                  style={{
                    padding: '4px 10px', fontSize: 'var(--text-xs)',
                    backgroundColor: 'var(--bg-surface)', color: 'var(--text-primary)',
                    border: '1px solid var(--border-default)', borderRadius: 'var(--radius-sm)',
                    cursor: 'pointer', fontWeight: 500,
                  }}
                >
                  ei {v}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {isInstalling && (
        <div>
          <div style={{ height: 4, backgroundColor: 'var(--bg-elevated)', borderRadius: 2, overflow: 'hidden' }}>
            <div style={{ height: '100%', width: `${Math.round(task!.pct * 100)}%`, backgroundColor: 'var(--mod-lca)', transition: 'width 0.2s' }} />
          </div>
        </div>
      )}

      {hasError && (
        <Diagnostic
          code={task!.refused ? null : 'method_install_failed'}
          severity="error"
          message={task!.error ?? ''}
          data-testid={`install-error-${method.id}`}
        />
      )}

      {task?.cancelled && (
        <div style={{
          padding: 'var(--space-2) var(--space-3)',
          fontSize: 'var(--text-xs)', color: 'var(--text-secondary)',
          backgroundColor: 'var(--bg-elevated)',
          border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)',
        }}>
          Install cancelled.
        </div>
      )}

      {isDone && task!.warnings.length > 0 && (
        <Diagnostic
          code="method_install_warnings"
          severity="warning"
          params={{ value: warningSummary(task!) }}
          message={task!.warnings.join('\n')}
          data-testid={`install-warnings-${method.id}`}
        />
      )}

      <DetailsToggle data-testid={`method-details-${method.id}`}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 'var(--text-xs)', lineHeight: 1.5 }}>
          {method.source_url && (
            <a href={method.source_url} target="_blank" rel="noreferrer"
               style={{ color: 'var(--text-tertiary)', display: 'inline-flex', alignItems: 'center', gap: 4 }} title="Source">
              <ExternalLink size={12} /> Source
            </a>
          )}
          {method.category_count != null && (
            <div style={{ color: 'var(--text-secondary)' }}>
              {method.category_count} indicator{method.category_count === 1 ? '' : 's'}
            </div>
          )}
          {/* A long (i) text is condensed there; the rest of it is here, word for word. */}
          {!about.full && about.moreDescription && (
            <div data-testid={`method-more-${method.id}`} style={{ color: 'var(--text-secondary)' }}>{about.moreDescription}</div>
          )}
          {!about.full && about.moreSource && (
            <div data-testid={`factor-source-${method.id}`} style={{ color: 'var(--text-tertiary)' }}>{about.moreSource}</div>
          )}
          {isDone && libraryReport(task!.report) && (() => {
            const r = libraryReport(task!.report)!
            return (
              <div data-testid={`install-report-${method.id}`} style={{ color: 'var(--text-secondary)' }}>
                {r.methods_registered} method{r.methods_registered === 1 ? '' : 's'} registered ·{' '}
                {r.cfs_found.toLocaleString()} characterisation factors found ·{' '}
                {r.cfs_linked.toLocaleString()} linked ·{' '}
                {r.cfs_skipped.toLocaleString()} skipped
              </div>
            )
          })()}
        </div>
      </DetailsToggle>
    </div>
  )
}

interface CustomUploadPanelProps {
  task: InstallProgress | undefined
  onSubmit: (file: File, name_tuple: string[], description: string, unit: string) => Promise<void>
  onCancel: () => void
}

function CustomUploadPanel({ task, onSubmit, onCancel }: CustomUploadPanelProps) {
  const [file, setFile] = useState<File | null>(null)
  const [nameTuple, setNameTuple] = useState('MyLab, Climate change, GWP100')
  const [description, setDescription] = useState('')
  const [unit, setUnit] = useState('')
  const [localError, setLocalError] = useState<string | null>(null)

  const isRunning = !!task && !task.done
  const isDone = !!task?.done && !task.error
  const hasError = !!task?.error

  const handleSubmit = async () => {
    setLocalError(null)
    if (!file) { setLocalError('Choose an .xlsx file.'); return }
    const parts = nameTuple.split(',').map((s) => s.trim()).filter(Boolean)
    if (parts.length === 0) { setLocalError('Name must be at least one segment.'); return }
    if (!unit.trim()) { setLocalError('Unit is required (e.g. "kg CO2-eq").'); return }
    await onSubmit(file, parts, description, unit.trim())
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      <div style={{
        padding: 'var(--space-3)', backgroundColor: 'var(--bg-elevated)',
        border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-md)',
        fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', lineHeight: 1.6,
      }}>
        Upload a single-sheet Excel file that follows the
        {' '}
        <code style={{ fontFamily: 'monospace' }}>bw2io.ExcelLCIAImporter</code>
        {' '}
        format. The file lists characterisation factors (biosphere flow name, category, subcategory, amount).
        The method <em>name</em>, <em>description</em>, and <em>unit</em> are not read from the file. Enter them below.
      </div>

      <div>
        <label style={labelCol}>File (.xlsx)</label>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <label style={{
            display: 'inline-flex', alignItems: 'center', gap: 8,
            padding: '6px 14px', borderRadius: 'var(--radius-md)',
            border: '1px solid var(--border-default)', cursor: 'pointer',
            fontSize: 'var(--text-sm)', backgroundColor: 'var(--bg-elevated)',
          }}>
            <Upload size={14} />
            Choose file
            <input
              type="file"
              accept=".xlsx,.xls"
              style={{ display: 'none' }}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
            {file ? file.name : 'No file chosen'}
          </span>
        </div>
      </div>

      <div>
        <label style={labelCol}>Method name (comma-separated, becomes a tuple)</label>
        <input {...IDENTIFIER_INPUT_PROPS} type="text" value={nameTuple} onChange={(e) => setNameTuple(e.target.value)} style={inputStyle}
               placeholder="MyLab, Climate change, GWP100" />
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 4 }}>
          Will be registered as <code>("MyLab", "Climate change", "GWP100")</code> in Brightway2.
        </div>
      </div>

      <div>
        <label style={labelCol}>Description</label>
        <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} style={inputStyle}
               placeholder="(optional)" />
      </div>

      <div>
        <label style={labelCol}>Unit</label>
        <input {...IDENTIFIER_INPUT_PROPS} type="text" value={unit} onChange={(e) => setUnit(e.target.value)} style={inputStyle}
               placeholder="kg CO2-eq" />
      </div>

      {localError && (
        <div style={{ fontSize: 'var(--text-sm)', color: 'var(--danger)' }}>{localError}</div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <Button variant="primary" onClick={handleSubmit} disabled={isRunning} style={{ backgroundColor: 'var(--mod-lca)' }}>
          {isRunning ? <><Loader2 size={14} className="animate-spin" style={{ marginRight: 6 }} /> {task!.stage}</> : <><Upload size={14} style={{ marginRight: 6 }} /> Import method</>}
        </Button>
        {isRunning && (
          <>
            <ElapsedCounter
              startedAt={task!.startedAt}
              style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-tertiary)', fontSize: 'var(--text-xs)' }}
            />
            <StopButton
              taskId={task!.task_id || null}
              state={task!.stopping ? 'stopping' : 'running'}
              onClick={onCancel}
            />
          </>
        )}
      </div>

      {isRunning && (
        <div style={{ height: 4, backgroundColor: 'var(--bg-elevated)', borderRadius: 2, overflow: 'hidden' }}>
          <div style={{ height: '100%', width: `${Math.round(task!.pct * 100)}%`, backgroundColor: 'var(--mod-lca)', transition: 'width 0.2s' }} />
        </div>
      )}

      {hasError && (
        <div style={{
          padding: 'var(--space-3)', backgroundColor: 'rgba(239,68,68,0.08)',
          border: '1px solid var(--danger)', borderRadius: 'var(--radius-md)',
          color: 'var(--danger)', fontSize: 'var(--text-sm)',
          display: 'flex', alignItems: 'flex-start', gap: 8,
        }}>
          <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
          <span style={{ whiteSpace: 'pre-wrap' }}>{task!.error}</span>
        </div>
      )}

      {isDone && (
        <div style={{
          padding: 'var(--space-3)',
          backgroundColor: 'rgba(16,185,129,0.08)',
          border: '1px solid var(--success, #10b981)', borderRadius: 'var(--radius-md)',
          color: 'var(--success, #10b981)', fontSize: 'var(--text-sm)',
        }}>
          <div style={{ fontWeight: 600, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 6 }}>
            <CheckCircle2 size={14} /> Imported {task!.method_tuples.length} method{task!.method_tuples.length === 1 ? '' : 's'}
          </div>
          {task!.warnings.length > 0 && (
            <ul style={{ margin: '6px 0 0', paddingLeft: 16, color: 'var(--warning, #f59e0b)' }}>
              {task!.warnings.map((w, i) => <li key={i}>{w}</li>)}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

// ── Install from an ecoinvent LCIA implementation file ──────────────────────

/** Install from ecoinvent's own "LCIA Implementation" workbook.
 *
 *  The user supplies the workbook and the release's ElementaryExchanges.xml.
 *  The backend (#266) links every factor by flow UUID and reports, writing
 *  nothing, what an install would do; this panel shows that report, lets the
 *  user pick methods, and installs them under the family tag the backend adds
 *  (`[ecoinvent 3.10 LCIA]`), next to every other method. Nothing is
 *  overwritten: a method already registered under its tagged name cannot be
 *  selected, and the backend refuses it anyway.
 *
 *  Every rule lives in the backend. This panel restates none: versions,
 *  linking, skip reasons and the tagged names all come from the preview.
 */

/** Short names for the backend's skip reason codes; the full sentence is in `skip_reasons`. */
const REASON_SHORT: Record<string, string> = {
  not_in_biosphere3: 'not in biosphere3',
  biosphere3_compartment_differs: 'other compartment',
  conflicting_duplicate: 'conflicting duplicate',
}
const reasonShort = (code: string) => REASON_SHORT[code] ?? code

const FILES_HELP =
  'Both files come from the same ecoinvent release download. The workbook is "LCIA Implementation <version>.xlsx". ' +
  'The master data is MasterData/ElementaryExchanges.xml in the release folder. Each factor is linked by the ' +
  'flow\'s UUID, so the master data must be the same release as the workbook and the project.'

const NAMES_HELP =
  'Each method is installed under its own name with the release tag added to the family, so it sits next to the ' +
  'bundled methods and never replaces one. Uninstall removes exactly what was installed.'

const small: React.CSSProperties = { fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }
const mono: React.CSSProperties = { fontFamily: 'var(--font-mono)' }

interface EcoinventPanelProps {
  /** The project's ecoinvent release, from the library. null when it cannot be told. */
  projectVersion: string | null
  supportedVersions: string[]
  task: InstallProgress | undefined
  onInstall: (file: File, masterData: File, methods: string[][], ecoinventVersion: string | null) => Promise<void>
  onCancel: () => void
}

function FilePick({ label, accept, file, onChange, testId }: {
  label: string; accept: string; file: File | null; onChange: (f: File | null) => void; testId: string
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <label style={{
        display: 'inline-flex', alignItems: 'center', gap: 8, padding: '6px 14px',
        borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)', cursor: 'pointer',
        fontSize: 'var(--text-sm)', backgroundColor: 'var(--bg-elevated)', whiteSpace: 'nowrap',
      }}>
        <Upload size={14} /> {label}
        <input
          data-testid={testId}
          type="file"
          accept={accept}
          style={{ display: 'none' }}
          onChange={(e) => onChange(e.target.files?.[0] ?? null)}
        />
      </label>
      <span style={{ ...small, color: 'var(--text-tertiary)' }} data-testid={`${testId}-name`}>
        {file ? file.name : 'No file chosen'}
      </span>
    </div>
  )
}

function skippedText(row: EcoinventFileMethodPreview): string {
  const parts = Object.entries(row.skipped).filter(([, n]) => n > 0)
  return parts.map(([code, n]) => `${n.toLocaleString()} ${reasonShort(code)}`).join(', ')
}

function EcoinventLciaFilePanel({ projectVersion, supportedVersions, task, onInstall, onCancel }: EcoinventPanelProps) {
  const [file, setFile] = useState<File | null>(null)
  const [masterData, setMasterData] = useState<File | null>(null)
  const [version, setVersion] = useState<string>('')
  const [previewing, setPreviewing] = useState(false)
  const [previewStartedAt, setPreviewStartedAt] = useState(0)
  const [preview, setPreview] = useState<EcoinventFilePreview | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())

  const isRunning = !!task && !task.done
  const isDone = !!task?.done && !task.error && !task.cancelled
  const report = task?.report && !('cfs_found' in task.report) ? task.report as EcoinventFileInstallReport : null
  // Tagged tuples this session's install registered: shown as installed without a second preview.
  const justInstalled = useMemo(
    () => new Set(isDone ? (task?.method_tuples ?? []).map(methodKey) : []),
    [isDone, task?.method_tuples],
  )
  const isInstalled = (row: EcoinventFileMethodPreview) =>
    row.already_installed || justInstalled.has(methodKey(row.installs_as))
  const selectable = (row: EcoinventFileMethodPreview) => !isInstalled(row) && row.linked > 0

  const chosenVersion = projectVersion ?? (version || null)

  const runPreview = async () => {
    setLocalError(null)
    setRefusal(null)
    if (!file || !masterData) { setLocalError('Choose the LCIA workbook and ElementaryExchanges.xml.'); return }
    if (!projectVersion && !version) { setLocalError('Choose the project\'s ecoinvent release.'); return }
    setPreview(null)
    setSelected(new Set())
    setPreviewing(true)
    setPreviewStartedAt(Date.now())
    try {
      setPreview(await previewEcoinventLciaFile(file, masterData, chosenVersion))
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setRefusal(msg.trim() || 'The preview failed and the server gave no reason.')
    } finally {
      setPreviewing(false)
    }
  }

  const toggle = (row: EcoinventFileMethodPreview) => {
    const k = methodKey(row.method)
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(k)) next.delete(k)
      else next.add(k)
      return next
    })
  }

  const toggleFamily = (rows: EcoinventFileMethodPreview[], on: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev)
      for (const r of rows) {
        if (!selectable(r)) continue
        const k = methodKey(r.method)
        if (on) next.add(k)
        else next.delete(k)
      }
      return next
    })
  }

  const selectedRows = preview
    ? preview.families.flatMap((f) => f.methods).filter((r) => selected.has(methodKey(r.method)) && selectable(r))
    : []

  const install = async () => {
    if (!file || !masterData || selectedRows.length === 0) return
    await onInstall(file, masterData, selectedRows.map((r) => r.method), chosenVersion)
    setSelected(new Set())
  }

  return (
    <div data-testid="ecoinvent-file-panel" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, ...small }}>
        Install methods from ecoinvent&apos;s own LCIA implementation file, linked to this project by flow UUID.
        <InfoButton label="About the two files" data-testid="ecoinvent-file-help">{FILES_HELP}</InfoButton>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
        <FilePick label="LCIA workbook (.xlsx)" accept=".xlsx" file={file} testId="ecoinvent-file-workbook"
                  onChange={(f) => { setFile(f); setPreview(null); setRefusal(null) }} />
        <FilePick label="ElementaryExchanges.xml" accept=".xml" file={masterData} testId="ecoinvent-file-master"
                  onChange={(f) => { setMasterData(f); setPreview(null); setRefusal(null) }} />
        <div style={small} data-testid="ecoinvent-file-project-version">
          {projectVersion
            ? <>Project: ecoinvent <strong>{projectVersion}</strong></>
            : (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                Project&apos;s ecoinvent release (not detected):
                <select
                  data-testid="ecoinvent-file-version"
                  value={version}
                  onChange={(e) => setVersion(e.target.value)}
                  style={{ height: 26, fontSize: 'var(--text-xs)', backgroundColor: 'var(--bg-elevated)', color: 'var(--text-primary)', border: '1px solid var(--border-default)', borderRadius: 'var(--radius-sm)' }}
                >
                  <option value="">Choose</option>
                  {supportedVersions.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </label>
            )}
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <Button variant="secondary" onClick={runPreview} disabled={previewing || isRunning} data-testid="ecoinvent-file-preview">
          {previewing ? <Loader2 size={14} className="animate-spin" /> : <Eye size={14} />} Preview
        </Button>
        {previewing && (
          <ElapsedCounter startedAt={previewStartedAt} style={{ ...mono, ...small, color: 'var(--text-tertiary)' }} />
        )}
      </div>

      {localError && <div data-testid="ecoinvent-file-local-error" style={{ fontSize: 'var(--text-sm)', color: 'var(--danger)' }}>{localError}</div>}

      {refusal && (
        <Diagnostic
          code="lcia_file_refused"
          severity="error"
          params={{ value: refusal }}
          message={refusal}
          data-testid="ecoinvent-file-refusal"
        />
      )}

      {preview && (
        <div data-testid="ecoinvent-file-preview-result" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <div style={small} data-testid="ecoinvent-file-versions">
            File: ecoinvent <strong>{preview.ecoinvent_version}</strong> · project: ecoinvent{' '}
            <strong>{projectVersion ?? chosenVersion}</strong> · master data {preview.master_data_file_name}
          </div>
          <div style={small} data-testid="ecoinvent-file-totals">
            {preview.totals.methods.toLocaleString()} methods · {preview.totals.factors.toLocaleString()} factors ·{' '}
            {preview.totals.linked.toLocaleString()} linked · {preview.totals.skipped.toLocaleString()} skipped
            {' '}({preview.totals.skipped_used_by_project.toLocaleString()} of the skipped flows used in this project)
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, ...small }}>
            Installs as <span style={mono} data-testid="ecoinvent-file-tag">{`<family> ${preview.tag}`}</span>
            <InfoButton label="About the installed names" data-testid="ecoinvent-file-names-help">{NAMES_HELP}</InfoButton>
            <InfoButton label="About the skip reasons" data-testid="ecoinvent-file-reasons-help">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {Object.entries(preview.skip_reasons).map(([code, text]) => (
                  <div key={code}><strong>{reasonShort(code)}</strong>: {text}</div>
                ))}
              </div>
            </InfoButton>
          </div>

          {preview.families.map((fam) => {
            const pickable = fam.methods.filter(selectable)
            const nSel = fam.methods.filter((r) => selected.has(methodKey(r.method)) && selectable(r)).length
            const allOn = pickable.length > 0 && nSel === pickable.length
            return (
              <div key={fam.family} data-testid={`ecoinvent-family-${fam.family}`} style={{
                border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-md)', padding: 'var(--space-3)',
              }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-sm)', fontWeight: 600 }}>
                  <input
                    type="checkbox"
                    data-testid={`ecoinvent-family-check-${fam.family}`}
                    checked={allOn}
                    disabled={pickable.length === 0 || isRunning}
                    onChange={(e) => toggleFamily(fam.methods, e.target.checked)}
                  />
                  <span>{fam.family}</span>
                  <span style={{ ...small, fontWeight: 400 }}>
                    {nSel} of {fam.methods.length} selected · {fam.linked.toLocaleString()} of {fam.factors.toLocaleString()} factors linked
                  </span>
                </label>
                <div style={{ ...small, color: 'var(--text-tertiary)', marginLeft: 24 }}>
                  as <span style={mono}>{fam.installs_as}</span>
                </div>
                <DetailsToggle label="Methods" data-testid={`ecoinvent-family-methods-${fam.family}`}>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 4 }}>
                    {fam.methods.map((row) => {
                      const k = methodKey(row.method)
                      const installed = isInstalled(row)
                      const skipped = skippedText(row)
                      return (
                        <label key={k} data-testid={`ecoinvent-method-${k}`} style={{
                          display: 'grid', gridTemplateColumns: '18px 1fr auto', gap: 8, alignItems: 'baseline',
                          fontSize: 'var(--text-xs)', color: 'var(--text-primary)',
                        }}>
                          <input
                            type="checkbox"
                            data-testid={`ecoinvent-method-check-${k}`}
                            checked={selected.has(k) && selectable(row)}
                            disabled={!selectable(row) || isRunning}
                            onChange={() => toggle(row)}
                          />
                          <span title={row.installs_as.join(' › ')}>
                            {displayMethod(row.method).slice(1).join(' / ')}
                            <span style={{ color: 'var(--text-tertiary)' }}> · {row.unit}</span>
                          </span>
                          <span style={{ ...mono, color: 'var(--text-secondary)', textAlign: 'right' }} data-testid={`ecoinvent-method-counts-${k}`}>
                            {row.linked.toLocaleString()} / {row.factors.toLocaleString()} linked
                            {skipped && <> · skipped {skipped}</>}
                            {row.skipped_used_by_project > 0 && <> · {row.skipped_used_by_project} used here</>}
                            {installed && <span data-testid={`ecoinvent-method-installed-${k}`} style={{ color: 'var(--success, #10b981)' }}> · Already installed</span>}
                            {!installed && row.linked === 0 && <span style={{ color: 'var(--warning)' }}> · nothing links</span>}
                          </span>
                        </label>
                      )
                    })}
                  </div>
                </DetailsToggle>
              </div>
            )
          })}

          {preview.skipped_flows.length > 0 && (
            <DetailsToggle label={`Skipped flows (${preview.skipped_flows.length.toLocaleString()})`} data-testid="ecoinvent-file-skipped-flows">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 2, marginTop: 4, maxHeight: 240, overflow: 'auto' }}>
                {preview.skipped_flows.map((f) => (
                  <div key={`${f.reason}|${f.uuid}|${f.name}|${f.compartment}|${f.subcompartment}`} style={{ ...small, ...mono }}>
                    {f.name} ({f.compartment} / {f.subcompartment}) · {reasonShort(f.reason)}{f.used_by_project ? ' · used here' : ''}
                  </div>
                ))}
              </div>
            </DetailsToggle>
          )}

          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <Button
              variant="primary"
              onClick={install}
              disabled={selectedRows.length === 0 || isRunning}
              data-testid="ecoinvent-file-install"
              style={{ backgroundColor: 'var(--mod-lca)' }}
            >
              {isRunning ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />}
              {isRunning ? task!.stage : `Install ${selectedRows.length} selected`}
            </Button>
            {isRunning && (
              <>
                <ElapsedCounter startedAt={task!.startedAt} style={{ ...mono, ...small, color: 'var(--text-tertiary)' }} />
                <StopButton taskId={task!.task_id || null} state={task!.stopping ? 'stopping' : 'running'} onClick={onCancel} />
              </>
            )}
          </div>
          {isRunning && (
            <div style={{ height: 4, backgroundColor: 'var(--bg-elevated)', borderRadius: 2, overflow: 'hidden' }}>
              <div style={{ height: '100%', width: `${Math.round(task!.pct * 100)}%`, backgroundColor: 'var(--mod-lca)', transition: 'width 0.2s' }} />
            </div>
          )}
        </div>
      )}

      {task?.error && (
        <Diagnostic code={task.refused ? null : 'method_install_failed'} severity="error" message={task.error} data-testid="ecoinvent-file-install-error" />
      )}
      {task?.cancelled && <div style={small}>Install cancelled. Nothing was installed.</div>}
      {isDone && (
        <div data-testid="ecoinvent-file-report" style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', color: 'var(--success, #10b981)' }}>
          <CheckCircle2 size={14} />
          Installed {task!.method_tuples.length} method{task!.method_tuples.length === 1 ? '' : 's'}
          {report && <span style={{ ...small }}> · {report.factors.toLocaleString()} factors · {report.linked.toLocaleString()} linked · {report.skipped.toLocaleString()} skipped</span>}
        </div>
      )}
      {isDone && task!.warnings.length > 0 && (
        <Diagnostic
          code="method_install_warnings"
          severity="warning"
          params={{ value: report && report.factors > 0 ? `${(100 * report.skipped / report.factors).toFixed(1)}% of factors skipped` : `${task!.warnings.length} warning${task!.warnings.length === 1 ? '' : 's'}` }}
          message={task!.warnings.join('\n')}
          data-testid="ecoinvent-file-install-warnings"
        />
      )}
    </div>
  )
}
