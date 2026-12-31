/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * Builds the desktop extension for Claude Desktop: MApper-MCP_<version>.mcpb.
 *
 *   node pack.mjs [output folder]     (default: dist)
 *
 * The version is MApper's own (mapper-backend/pyproject.toml).
 */
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const here = import.meta.dirname
const repo = path.dirname(here)
const readJson = (file) => JSON.parse(readFileSync(path.join(here, file), 'utf8'))

const { version } = readJson('package.json')
const mapper = /^version = "(.+)"$/m.exec(readFileSync(path.join(repo, 'mapper-backend/pyproject.toml'), 'utf8'))?.[1]
if (version !== mapper) throw new Error(`mapper-mcp/package.json has version ${version}, but MApper has ${mapper}.`)

const { metafile } = await import('./build.mjs')

/** Name, version and licence text of every package in the bundle. */
function thirdPartyLicences() {
  const folders = new Set(Object.keys(metafile.inputs).flatMap((f) => /^.*node_modules\/(?:@[^/]+\/)?[^/]+/.exec(f)?.[0] ?? []))
  const line = '='.repeat(72)
  return [...folders].sort().map((folder) => {
    const pkg = readJson(path.join(folder, 'package.json'))
    // Fails when a package has no such file: then its licence must be added by hand.
    const licence = readFileSync(path.join(here, folder, 'LICENSE'), 'utf8').trim()
    return `${line}\n${pkg.name} ${pkg.version} (${pkg.license})\n${line}\n\n${licence}\n`
  }).join('\n')
}

const outDir = path.resolve(process.argv[2] ?? path.join(here, 'dist'))
const out = path.join(outDir, `MApper-MCP_${version}.mcpb`)
const mcpb = (...args) => execFileSync(process.execPath, [path.join(here, 'node_modules/@anthropic-ai/mcpb/dist/cli/cli.js'), ...args], { stdio: 'inherit' })

// Only what is copied here gets into the file.
const stage = mkdtempSync(path.join(os.tmpdir(), 'mapper-mcpb-'))
try {
  mkdirSync(path.join(stage, 'server'))
  copyFileSync(path.join(here, 'dist/mapper-mcp.js'), path.join(stage, 'server/mapper-mcp.mjs'))
  copyFileSync(path.join(repo, 'LICENSE'), path.join(stage, 'LICENSE'))
  copyFileSync(path.join(repo, 'mapper-tauri/icons/icon.png'), path.join(stage, 'icon.png'))
  writeFileSync(path.join(stage, 'THIRD_PARTY_LICENSES.txt'), thirdPartyLicences())
  writeFileSync(path.join(stage, 'manifest.json'), `${JSON.stringify({ ...readJson('manifest.json'), version }, null, 2)}\n`)
  mcpb('validate', path.join(stage, 'manifest.json'))
  mkdirSync(outDir, { recursive: true })
  mcpb('pack', stage, out)
} finally {
  rmSync(stage, { recursive: true, force: true })
}

console.log(`\n${out}\n${statSync(out).size} bytes\nSHA-256 ${createHash('sha256').update(readFileSync(out)).digest('hex')}`)
