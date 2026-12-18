/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * The ONE file-name rule for everything MApper exports, frontend side.
 *
 *   [DEMO_]<Kind>_<param>_<param>..._<Subject>_<YYYYMMDD-HHMM>.<ext>
 *
 * Mirror of `mapper-backend/mapper/core/export_names.py`. Both are checked
 * against one fixture, `mapper-backend/tests/fixtures/export_names.json`, so
 * the two cannot drift apart.
 *
 * Who names a file: the backend names every file it produces, and the
 * frontend reads that name with {@link serverFilename}. The frontend builds a
 * name itself only for files made in the browser (charts, the CSV activity
 * selection, slot data, renamed biosphere flows).
 */

export const MAX_FIELD = 40
export const MAX_NAME = 120

/** Kind codes. Charts use `FIG-<chart>`, templates `TPL-<artifact>`. */
export const KINDS: Record<string, string> = {
  LCA: 'Static LCA result (LCA Calculator, single product Static, fleet Static)',
  pLCA: 'Prospective LCA result (single product Prospective, fleet Projected)',
  'LCA-vs-pLCA': 'Static vs prospective in one file',
  Items: 'Multi-item comparison',
  Contrib: 'Contribution analysis, one year',
  Trajectory: 'Contribution analysis, multi-year',
  MC: 'Monte Carlo, single item or paired items',
  DSM: 'DSM simulation results, including subsystem results',
  Cohorts: 'DSM cohorts table',
  MFA: 'Material flows',
  AESA: 'AESA results',
  'AESA-config': 'AESA configuration (round trip)',
  BOM: 'Archetype BOMs, one or many (round trip)',
  Params: 'Parameter table (round trip)',
  Activities: 'Database Explorer selection',
  Authored: 'Authored database (round trip)',
  'Bio-renamed': 'Renamed biosphere flows after an import',
  Slot: 'DSM scenario slot data',
  Project: 'Project archive',
  Logs: 'Settings > Logs',
}

const PREFIXED_KIND = /^(FIG|TPL)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$/

// Letters NFKD leaves alone. Everything else with a base letter (é, å, č, ő)
// loses its combining mark in NFKD.
const EXTRA: Record<string, string> = {
  ø: 'o', Ø: 'O', æ: 'ae', Æ: 'AE', ß: 'ss', ł: 'l', Ł: 'L', đ: 'd', Đ: 'D',
  œ: 'oe', Œ: 'OE', þ: 'th', Þ: 'Th', ð: 'd', Ð: 'D', ı: 'i',
}

function isKind(kind: string): boolean {
  return Object.prototype.hasOwnProperty.call(KINDS, kind) || PREFIXED_KIND.test(kind)
}

function fold(text: string): string {
  const out: string[] = []
  for (const ch of (text || '').normalize('NFKD')) {
    if (/\p{M}/u.test(ch)) continue
    for (const c of EXTRA[ch] ?? ch) {
      if (c.charCodeAt(0) < 128) out.push(/[A-Za-z0-9.]/.test(c) ? c : '-')
      else if (/[\p{L}\p{N}]/u.test(c)) continue // no ASCII form (CJK): dropped
      else out.push('-') // dashes, quotes, spaces: a word break
    }
  }
  return out.join('').replace(/-+/g, '-').replace(/^[-.]+|[-.]+$/g, '')
}

/** At most `n` characters, cut on a `-` in the second half if any. */
function cut(s: string, n: number): string {
  if (s.length <= n) return s
  let head = s.slice(0, n)
  const i = head.lastIndexOf('-')
  if (i >= Math.floor(n / 2)) head = head.slice(0, i)
  return head.replace(/^[-.]+|[-.]+$/g, '')
}

/** User text as one ASCII file-name field: `[A-Za-z0-9.-]` only. */
export function slug(text: unknown, fallback = 'unnamed', maxLen = MAX_FIELD): string {
  const s = cut(fold(text == null ? '' : String(text)), maxLen)
  return s || fallback
}

const pad = (n: number) => String(n).padStart(2, '0')

/** `YYYYMMDD-HHMM` in LOCAL time (never `toISOString`, which is UTC). */
export function stamp(now: Date = new Date()): string {
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`
}

/** `2025-2050`; one year alone when start == end; null when unknown. */
export function span(start: unknown, end: unknown): string | null {
  const blank = (v: unknown) => v == null || v === ''
  if (blank(start) && blank(end)) return null
  if (blank(start) || blank(end) || String(start) === String(end)) return String(blank(start) ? end : start)
  return `${start}-${end}`
}

/** A method's category (`climate change`), the field a reader looks for. */
export function methodShort(method: readonly string[] | null | undefined): string | null {
  const m = (method ?? []).map(String)
  if (!m.length) return null
  return m.length >= 2 ? m[1] : m[0]
}

/** {@link methodShort} of a method key: NUL-joined (`utils/methodLabels`) or `|`-joined. */
export function methodShortFromKey(key: string | null | undefined): string | null {
  if (!key) return null
  return methodShort(key.includes('\u0000') ? key.split('\u0000') : key.split('|'))
}

export function methodCount(n: number | null | undefined): string | null {
  return n ? `${n}m` : null
}

export interface ExportNameArgs {
  kind: string
  subject: unknown
  params?: unknown[]
  /** Other subjects: `+N`. */
  extra?: number
  /** Subsystems: `+Nsub`. */
  extraSubs?: number
  ext: string
  demo?: boolean
  now?: Date
  timestamp?: boolean
  /** After the timestamp, before the extension (`@2x`). */
  suffix?: string
  fallback?: string
}

/** Build an export file name. See the module comment for the rule. */
export function exportName(a: ExportNameArgs): string {
  if (!isKind(a.kind)) throw new Error(`unknown export kind '${a.kind}'`)
  let ps = (a.params ?? [])
    .filter((p) => p != null && String(p) !== '')
    .map((p) => slug(p, ''))
    .filter(Boolean)
  let subj = slug(a.subject, slug(a.fallback ?? 'unnamed'))
  const tail = ((a.extra ?? 0) > 0 ? `+${a.extra}` : '') + ((a.extraSubs ?? 0) > 0 ? `+${a.extraSubs}sub` : '')
  const ts = a.timestamp === false ? null : stamp(a.now)
  const ext = a.ext.replace(/^\.+/, '')
  const build = () => {
    const fields = [a.kind, ...ps, subj + tail, ...(ts ? [ts] : [])]
    return (a.demo ? 'DEMO_' : '') + fields.join('_') + (a.suffix ?? '') + '.' + ext
  }
  let name = build()
  if (name.length > MAX_NAME) {
    const keep = Math.max(1, subj.length - (name.length - MAX_NAME))
    subj = cut(subj, keep) || subj.slice(0, keep)
    name = build()
  }
  while (name.length > MAX_NAME && ps.length) {
    let i = 0
    ps.forEach((p, k) => { if (p.length > ps[i].length) i = k })
    const keep = Math.max(1, ps[i].length - (name.length - MAX_NAME))
    ps = [...ps]
    ps[i] = cut(ps[i], keep) || ps[i].slice(0, keep)
    if (ps[i].length <= 1 && build().length > MAX_NAME) ps.splice(i, 1)
    name = build()
  }
  return name
}

/** `[DEMO_]TPL-<artifact>_<Subject>.<ext>`: blank templates, no timestamp. */
export function templateName(artifact: string, subject: unknown, ext: string, opts: { demo?: boolean } = {}): string {
  return exportName({
    kind: `TPL-${slug(artifact, 'template')}`, subject, ext, demo: opts.demo,
    timestamp: false, fallback: 'MApper',
  })
}

/**
 * The file name the server sent in `Content-Disposition`, or `fallback`.
 * Prefers the RFC 5987 `filename*=UTF-8''...` form, then `filename="..."`.
 * The ONE place the frontend reads a server name.
 */
export function serverFilename(res: Pick<Response, 'headers'>, fallback: string): string {
  const h = res.headers as Headers | undefined
  const cd = h?.get?.('Content-Disposition') || h?.get?.('content-disposition') || ''
  const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(cd)
  if (star) {
    try { return decodeURIComponent(star[1].trim()) } catch { /* malformed: try the plain form */ }
  }
  const quoted = /filename\s*=\s*"([^"]*)"/i.exec(cd)
  if (quoted && quoted[1]) return quoted[1]
  const bare = /filename\s*=\s*([^;"]+)/i.exec(cd)
  if (bare && bare[1].trim()) return bare[1].trim()
  return fallback
}
