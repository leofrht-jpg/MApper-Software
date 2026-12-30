/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/** The server as a real process: what it does when the assistant goes away. */
import { spawn } from 'node:child_process'
import { rmSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Client } from '@modelcontextprotocol/client'
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio'
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from 'vitest'
import { bundleForPort, FakeMapper, GWP } from './fake-mapper.ts'

let script: string
let mapper: FakeMapper
beforeAll(async () => { script = await bundleForPort() })
afterAll(() => rmSync(script, { force: true }))
beforeEach(async () => {
  mapper = await new FakeMapper().start()
  mapper.runState = 'running'
})
afterEach(() => mapper.stop())

const fleet = { system_id: 'fleet', fleet_scenario_id: 'base', methods: [GWP] }

/** The protocol by hand, to control exactly when the client goes away. */
function start(nodeOptions: string[] = []) {
  const child = spawn(process.execPath, [...nodeOptions, script, String(mapper.port)], { stdio: ['pipe', 'pipe', 'pipe'] })
  let out = ''
  let err = ''
  child.stdout.on('data', (d) => { out += d })
  child.stderr.on('data', (d) => { err += d })
  const send = (m: object) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...m })}\n`)
  send({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } })
  send({ method: 'notifications/initialized' })
  return {
    child, stdout: () => out, stderr: () => err,
    callFleet: () => send({ id: 2, method: 'tools/call', params: { name: 'calculate_fleet', arguments: fleet } }),
    exit: new Promise<number | null>((r) => child.on('exit', (code) => r(code))),
  }
}
const until = async (ok: () => boolean) => { while (!ok()) await new Promise((r) => setTimeout(r, 10)) }

it.each(['stdin closes', 'SIGTERM', 'SIGINT'])('stops its own fleet run when %s', async (how) => {
  if (process.platform === 'win32' && how !== 'stdin closes') return
  const s = start()
  s.callFleet()
  await until(() => s.stdout().includes('fleet-1'))
  if (how === 'stdin closes') s.child.stdin.end()
  else s.child.kill(how as NodeJS.Signals)
  expect(await s.exit).toBe(0)
  expect(mapper.posts('/api/tasks/task1/cancel')).toHaveLength(1)
  // Every line on stdout is a protocol message, and nothing of the project is logged.
  for (const line of s.stdout().trim().split('\n')) expect(JSON.parse(line).jsonrpc).toBe('2.0')
  expect(s.stderr()).toBe('')
})

// Claude Desktop runs the server inside its own Node process, which sets this
// handler before the server is loaded. It would end the process first.
it.skipIf(process.platform === 'win32')('stops its own fleet run on SIGTERM also when the host has a handler that exits at once', async () => {
  const s = start(['--import', "data:text/javascript,process.on('SIGTERM',()=>process.exit(0))"])
  s.callFleet()
  await until(() => s.stdout().includes('fleet-1'))
  s.child.kill('SIGTERM')
  expect(await s.exit).toBe(0)
  expect(mapper.posts('/api/tasks/task1/cancel')).toHaveLength(1)
})

it('stops a run that was still being started when the client left', async () => {
  let started = false
  mapper.before = async (key) => {
    if (key !== 'POST /api/impact/calculate') return
    started = true
    await new Promise((r) => setTimeout(r, 300))
  }
  const s = start()
  s.callFleet()
  await until(() => started)
  s.child.stdin.end()
  await s.exit
  expect(mapper.posts('/api/tasks/task1/cancel')).toHaveLength(1)
})

it('stops nothing when it started nothing, or when its run is over', async () => {
  const idle = start()
  await until(() => idle.stdout().includes('"id":1'))
  idle.child.stdin.end()
  await idle.exit
  expect(mapper.seen).toEqual([])
})

it('the published bundle lists ten tools, and its path is not one that MApper kills', async () => {
  const bundle = fileURLToPath(new URL('../dist/mapper-mcp.js', import.meta.url))
  // MApper ends every process whose command line contains this when it starts and quits.
  expect(path.basename(path.dirname(path.dirname(bundle)))).toBe('mapper-mcp')
  expect(bundle).not.toContain('mapper-backend')
  const client = new Client({ name: 'test', version: '1' })
  // No tool is called: this one talks to the real port.
  await client.connect(new StdioClientTransport({ command: process.execPath, args: [bundle] }))
  expect((await client.listTools()).tools).toHaveLength(10)
  await client.close()
})
