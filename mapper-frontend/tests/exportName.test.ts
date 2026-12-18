/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

// The frontend half of the export-name parity. The cases live in ONE fixture,
// mapper-backend/tests/fixtures/export_names.json, which the backend test
// (tests/test_export_names.py) reads too: the two helpers cannot drift apart.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { exportName, methodShort, methodShortFromKey, serverFilename, slug, stamp, templateName, MAX_NAME } from '../src/utils/exportName'

interface Fixture {
  now: string
  slug: { case: string; in: string; out: string }[]
  export_name: { case: string; args: Record<string, unknown>; out: string }[]
  template_name: { case: string; args: { artifact: string; subject: string; ext: string; demo?: boolean }; out: string }[]
  invalid_kinds: string[]
  method_short: { case: string; in: string[]; out: string | null }[]
}

const FIXTURE: Fixture = JSON.parse(
  readFileSync(resolve(__dirname, '../../mapper-backend/tests/fixtures/export_names.json'), 'utf-8'),
)
// No offset in the string: JavaScript reads it as LOCAL time, as Python does.
const NOW = new Date(FIXTURE.now)

const SHAPE = /^(DEMO_)?[A-Za-z][A-Za-z0-9-]*(_[A-Za-z0-9.+-]+)*(@\dx)?\.[a-z.]+$/

describe('shared fixture: slug', () => {
  it.each(FIXTURE.slug.map((c) => [c.case, c.in, c.out]))('%s', (_c, input, out) => {
    expect(slug(input)).toBe(out)
  })
  it('covers the cases the rule must handle', () => {
    const inputs = FIXTURE.slug.map((c) => c.in).join(' ')
    for (const ch of ['–', '“', '‘', 'Ł', 'Č', '東']) expect(inputs).toContain(ch)
  })
})

describe('shared fixture: exportName', () => {
  it.each(FIXTURE.export_name.map((c) => [c.case, c.args, c.out]))('%s', (_c, args, out) => {
    expect(exportName({ ...(args as never), now: NOW })).toBe(out)
  })
  it.each(FIXTURE.template_name.map((c) => [c.case, c.args, c.out]))('template: %s', (_c, a, out) => {
    expect(templateName(a.artifact, a.subject, a.ext, { demo: a.demo })).toBe(out)
  })
  it.each(FIXTURE.invalid_kinds)('refuses the kind %j', (kind) => {
    expect(() => exportName({ kind, subject: 'x', ext: 'xlsx' })).toThrow(/unknown export kind/)
  })
})

describe('properties of every fixture name', () => {
  const all = [...FIXTURE.export_name, ...FIXTURE.template_name].map((c) => c.out)
  it.each(all)('%s', (name) => {
    expect(name).toMatch(SHAPE)
    expect(name.length).toBeLessThanOrEqual(MAX_NAME)
    expect(/^[\x20-\x7e]+$/.test(name)).toBe(true)
    expect(name).not.toMatch(/[\\/:*?"<>|]/)
  })
})

describe('timestamp', () => {
  it('is local time, never the UTC date', () => {
    // 00:30 local on 18 December: toISOString would give the 17th in any
    // timezone east of UTC.
    expect(stamp(new Date(2026, 11, 18, 0, 30))).toBe('20261218-0030')
  })
})

describe('serverFilename', () => {
  const res = (cd: string | null) => ({ headers: new Headers(cd ? { 'Content-Disposition': cd } : {}) })
  it('prefers the RFC 5987 form', () => {
    expect(serverFilename(res(`attachment; filename="a_b.xlsx"; filename*=UTF-8''LCA_1m_V2-FH%2B3_20261218-1530.xlsx`), 'x'))
      .toBe('LCA_1m_V2-FH+3_20261218-1530.xlsx')
  })
  it('reads the quoted form', () => {
    expect(serverFilename(res('attachment; filename="DEMO_LCA_1m_X_20261218-1530.xlsx"'), 'x'))
      .toBe('DEMO_LCA_1m_X_20261218-1530.xlsx')
  })
  it('falls back without a header', () => {
    expect(serverFilename(res(null), 'fallback.xlsx')).toBe('fallback.xlsx')
  })
})

describe('shared fixture: methodShort', () => {
  it.each(FIXTURE.method_short.map((c) => [c.case, c.in, c.out]))('%s', (_c, input, out) => {
    expect(methodShort(input as string[])).toBe(out)
  })
  it('reads both key forms', () => {
    expect(methodShortFromKey(['EF v3.1', 'acidification', 'AE'].join('\u0000'))).toBe('acidification')
    expect(methodShortFromKey('EF v3.1|acidification|AE')).toBe('acidification')
  })
})
