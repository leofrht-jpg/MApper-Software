/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * The packed desktop extension (.mcpb): what is in it, and that it starts. The
 * packed server always talks to port 8765, so no tool is called here.
 */
import { execFileSync, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Client } from '@modelcontextprotocol/client'
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio'
import { afterAll, beforeAll, expect, it } from 'vitest'

const root = fileURLToPath(new URL('..', import.meta.url))
const repo = path.dirname(path.resolve(root))
const read = (...parts: string[]) => readFileSync(path.join(...parts), 'utf8')
const mapperVersion = /^version = "(.+)"$/m.exec(read(repo, 'mapper-backend/pyproject.toml'))![1]!

let temp: string
let file: string
let printed: string
let unpacked: string
let manifest: any
beforeAll(() => {
  temp = mkdtempSync(path.join(os.tmpdir(), 'mapper-mcp-package-'))
  printed = execFileSync(process.execPath, [path.join(root, 'pack.mjs'), temp], { cwd: os.tmpdir(), encoding: 'utf8' })
  file = path.join(temp, `MApper-MCP_${mapperVersion}.mcpb`)
  // A space in the path, like Claude Desktop's own folder for extensions.
  unpacked = path.join(temp, 'Claude Extensions')
  execFileSync(process.execPath, [path.join(root, 'node_modules/@anthropic-ai/mcpb/dist/cli/cli.js'), 'unpack', file, unpacked])
  manifest = JSON.parse(read(unpacked, 'manifest.json'))
}, 60_000)
// Only the folder made above.
afterAll(() => rmSync(temp, { recursive: true, force: true }))

/** The command from the manifest, as an app fills it in. "node" is the Node of this test. */
const args = () => (manifest.server.mcp_config.args as string[]).map((a) => a.replace('${__dirname}', unpacked))

it('has the version of MApper everywhere', () => {
  const lock = JSON.parse(read(root, 'package-lock.json'))
  expect({
    package: JSON.parse(read(root, 'package.json')).version, lock: lock.version, lockRoot: lock.packages[''].version, manifest: manifest.version,
  }).toEqual({ package: mapperVersion, lock: mapperVersion, lockRoot: mapperVersion, manifest: mapperVersion })
})

it('says what it is and what it needs', () => {
  expect(manifest).toMatchObject({
    name: 'mapper-mcp', display_name: 'MApper (beta)', license: 'MPL-2.0',
    server: { type: 'node', entry_point: 'server/mapper-mcp.mjs', mcp_config: { command: 'node', args: ['${__dirname}/server/mapper-mcp.mjs'] } },
    compatibility: { platforms: ['darwin', 'win32'], runtimes: { node: '>=20.0.0' } },
  })
  expect(manifest).not.toHaveProperty('user_config')
  // Text that users see.
  expect(JSON.stringify([manifest.description, manifest.long_description, manifest.tools])).not.toMatch(/—|--/)
})

it('prints the size and SHA-256 of the file', () => {
  expect(printed).toContain(file)
  expect(printed).toContain(`${statSync(file).size} bytes`)
  expect(printed).toContain(createHash('sha256').update(readFileSync(file)).digest('hex'))
})

it('holds these files and nothing else', () => {
  const files = readdirSync(unpacked, { recursive: true, withFileTypes: true }).filter((f) => f.isFile())
    .map((f) => path.relative(unpacked, path.join(f.parentPath, f.name)).split(path.sep).join('/')).sort()
  expect(files).toEqual(['LICENSE', 'THIRD_PARTY_LICENSES.txt', 'icon.png', 'manifest.json', 'server/mapper-mcp.mjs'])
  const server = read(unpacked, 'server/mapper-mcp.mjs')
  expect(server).not.toContain('sourceMappingURL')
  for (const local of [repo, os.homedir(), os.tmpdir()]) {
    expect(server).not.toContain(local)
    expect(server).not.toContain(JSON.stringify(local).slice(1, -1))
  }
})

it('carries the licences of MApper and of every bundled package', () => {
  expect(read(unpacked, 'LICENSE')).toBe(read(repo, 'LICENSE'))
  const section = read(repo, 'THIRD_PARTY_LICENSES.md').split('(MCP server)')[1]!.split('\n---')[0]!
  const listed = [...section.matchAll(/^\| (\S+) \| ([\d.]+) \| (\S+) \|$/gm)].map(([, name, version, license]) => `${name} ${version} (${license})`)
  const texts = read(unpacked, 'THIRD_PARTY_LICENSES.txt')
  expect([...texts.matchAll(/^=+\n(.+)\n=+$/gm)].map((m) => m[1]).sort()).toEqual(listed.sort())
  for (const line of listed) {
    expect(texts).toContain(read(root, 'node_modules', line.split(' ')[0]!, 'LICENSE').trim())
  }
})

it('starts, reports the version of MApper and lists the ten tools of the manifest', async () => {
  const client = new Client({ name: 'test', version: '1' })
  await client.connect(new StdioClientTransport({ command: process.execPath, args: args() }))
  expect(client.getServerVersion()).toMatchObject({ name: 'mapper', version: mapperVersion })
  const names = (await client.listTools()).tools.map((t) => t.name)
  expect(names).toHaveLength(10)
  expect(manifest.tools.map((t: { name: string }) => t.name)).toEqual(names)
  await client.close()
})

it('exits when stdin closes', async () => {
  const child = spawn(process.execPath, args(), { stdio: ['pipe', 'pipe', 'pipe'] })
  let err = ''
  child.stderr.on('data', (d) => { err += d })
  const exit = new Promise<number | null>((r) => child.on('exit', (code) => r(code)))
  const answer = new Promise((r) => child.stdout.once('data', r))
  child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } })}\n`)
  await answer
  child.stdin.end()
  expect(await exit).toBe(0)
  expect(err).toBe('')
})
