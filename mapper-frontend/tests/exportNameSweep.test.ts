// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * No file name is written by hand under src.
 *
 * Every saved file is named by the shared rule: the backend's name for what
 * it produces (read with `serverFilename`), `exportName` / `templateName` /
 * `browserExportName` for what the browser makes. Before this there were six
 * patterns and six sanitisers, and a hand-built name was how `DEMO_` was lost.
 */

import fs from 'node:fs'
import path from 'node:path'

import { describe, expect, it } from 'vitest'

import { relPosix } from './helpers/relPosix'
import { stripComments } from './helpers/stripComments'

const SRC = path.resolve(__dirname, '../src')

// A literal ending in a file extension, with a stem: `x.xlsx`, `${a}_b.csv`.
const NAME_LITERAL = /[`'"][^`'"\n]*[A-Za-z0-9_})]\.(xlsx|xls|csv|txt|svg|png|pdf|jpg|jpeg|gz)[`'"]/g

/** The ONE allowed literal, and why. */
const ALLOWED: Record<string, string> = {
  // The backend's parse_label_file reads this basename back on upload, so the
  // name is part of the upload contract, not an export name.
  'components/dsm/DimensionsEditor.tsx': '_labels.csv',
}

function sourceFiles(dir: string): string[] {
  const out: string[] = []
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) out.push(...sourceFiles(p))
    else if (/\.(ts|tsx)$/.test(e.name)) out.push(p)
  }
  return out
}

export function handBuiltNames(rel: string, source: string): string[] {
  const s = stripComments(source)
  const hits: string[] = []
  for (const m of s.matchAll(NAME_LITERAL)) {
    if (ALLOWED[rel] && m[0].includes(ALLOWED[rel])) continue
    // An extension handed to the helper (`ext: 'mapperproj.tar.gz'`) is not a name.
    if (/ext:\s*$/.test(s.slice(Math.max(0, m.index! - 12), m.index))) continue
    const line = s.slice(0, m.index).split('\n').length
    hits.push(`${rel}:${line} ${m[0]}`)
  }
  return hits
}

describe('no hand-built export names under src', () => {
  it('no literal file name anywhere under src', () => {
    const hits = sourceFiles(SRC).flatMap((f) => handBuiltNames(relPosix(SRC, f), fs.readFileSync(f, 'utf8')))
    expect(hits, 'name files with exportName / templateName / browserExportName, or read the server name').toEqual([])
  })

  it('no file name is built from the UTC date', () => {
    const hits = sourceFiles(SRC)
      .filter((f) => /downloadBlob\([^)]*toISOString/.test(stripComments(fs.readFileSync(f, 'utf8'))))
      .map((f) => relPosix(SRC, f))
    expect(hits).toEqual([])
  })

  it('the scan really walks src', () => {
    const files = sourceFiles(SRC).map((f) => relPosix(SRC, f))
    expect(files.length).toBeGreaterThan(100)
    expect(files).toContain('api/client.ts')
  })

  it('catches the shapes it exists for', () => {
    expect(handBuiltNames('x.ts', "downloadBlob(b, 'parameters.xlsx')")).toHaveLength(1)
    expect(handBuiltNames('x.ts', 'downloadBlob(b, `${safe}_bom.xlsx`)')).toHaveLength(1)
    expect(handBuiltNames('x.ts', "exportName({ kind: 'BOM', subject: n, ext: 'xlsx' })")).toEqual([])
    expect(handBuiltNames('x.ts', "exportName({ kind: 'Project', subject: n, ext: 'mapperproj.tar.gz' })")).toEqual([])
  })
})
