/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/**
 * The server against a real backend, on the demo project (synthetic data) in a
 * temporary folder. Needs a Python with MApper's dependencies: the `map` conda
 * environment, or the interpreter named in MAPPER_TEST_PYTHON.
 */
import { type ChildProcess, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Client } from '@modelcontextprotocol/client'
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio'
import { afterAll, beforeAll, expect, it } from 'vitest'
import { bundleForPort, DEMO, type Reply, toReply } from '../fake-mapper.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
let root: string
let port: number
let backend: ChildProcess | undefined
let script: string
let client: Client

async function freePort(): Promise<number> {
  const server = net.createServer()
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r))
  const found = (server.address() as net.AddressInfo).port
  await new Promise((r) => server.close(r))
  return found === 8000 || found === 8765 ? freePort() : found
}

/** The backend called directly, without the server under test. */
async function direct(method: string, url: string, body?: unknown): Promise<any> {
  const res = await fetch(`http://127.0.0.1:${port}/api${url}`, {
    method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new Error(`${method} ${url}: ${res.status} ${await res.text()}`)
  return res.json()
}

/** Path, time of change and content hash of every file under the Brightway and MApper folders. */
function files(): Record<string, string> {
  const out: Record<string, string> = {}
  for (const f of readdirSync(root, { recursive: true, withFileTypes: true })) {
    const full = path.join(f.parentPath, f.name)
    if (!f.isFile() || full.startsWith(path.join(root, 'logs'))) continue
    out[path.relative(root, full)] = `${statSync(full).mtimeMs} ${createHash('sha256').update(readFileSync(full)).digest('hex')}`
  }
  return out
}

const call = async (name: string, args: Record<string, unknown> = {}): Promise<Reply> => toReply(await client.callTool({ name, arguments: args }))
async function ok(name: string, args: Record<string, unknown> = {}): Promise<any> {
  const reply = await call(name, args)
  expect(reply.ok, `${name}: ${reply.text}`).toBe(true)
  return reply.data
}
async function poll<T>(get: () => Promise<T | undefined>): Promise<T> {
  for (;;) {
    const v = await get()
    if (v !== undefined) return v
    await new Promise((r) => setTimeout(r, 300))
  }
}

beforeAll(async () => {
  root = mkdtempSync(path.join(os.tmpdir(), 'mapper-mcp-e2e-'))
  for (const d of ['home', 'data', 'bw', 'logs']) mkdirSync(path.join(root, d))
  port = await freePort()
  let log = ''
  backend = spawn(process.env.MAPPER_TEST_PYTHON ?? 'python', [path.join(here, 'backend.py'), root, String(port)], {
    cwd: root,
    env: {
      ...process.env, HOME: path.join(root, 'home'), XDG_DATA_HOME: path.join(root, 'data'), XDG_CONFIG_HOME: path.join(root, 'data'), XDG_CACHE_HOME: path.join(root, 'data'),
      BRIGHTWAY2_DIR: path.join(root, 'bw'), MAPPER_LOG_DIR: path.join(root, 'logs'),
      PYTHONPATH: path.resolve(here, '../../../mapper-backend'), PYTHONDONTWRITEBYTECODE: '1',
    },
  })
  backend.stdout!.on('data', (d) => { log += d })
  backend.stderr!.on('data', (d) => { log += d })
  await poll(async () => {
    if (backend!.exitCode !== null) throw new Error(`The backend did not start:\n${log.slice(-3000)}`)
    return fetch(`http://127.0.0.1:${port}/api/health`).then((r) => r.ok || undefined, () => undefined)
  })
  await direct('POST', '/demo/load')
  script = await bundleForPort()
  client = new Client({ name: 'e2e', version: '1' })
  await client.connect(new StdioClientTransport({ command: process.execPath, args: [script, String(port)] }))
})

afterAll(async () => {
  await client?.close()
  if (backend && backend.exitCode === null) {
    const gone = new Promise((r) => backend!.on('exit', r))
    backend.kill()
    await gone
  }
  if (script) rmSync(script, { force: true })
  // Only the folder made above.
  if (root) rmSync(root, { recursive: true, force: true })
})

it('gives the numbers of direct backend calls, and changes no file', async () => {
  const configuration = await direct('POST', '/aesa/configurations', { name: 'E2E' })
  const stage_amounts = { Manufacturing: 1, 'Use Phase': 15 }

  // Direct calls first: Brightway writes its own caches on a first calculation.
  const { methods: found } = await ok('list_methods', { search: 'EF v3.1 climate GWP100' })
  const { methods: land } = await ok('list_methods', { search: 'EF v3.1 acidification' })
  const methods: string[][] = [found.find((m: string[]) => m[0] === 'EF v3.1' && m[1] === 'climate change') ?? found[0], land[0]]
  const product = await direct('POST', '/lca/calculate-archetype', { archetype_id: 'demo-bev', scope: 'all', methods, stage_amounts })
  const run = await direct('POST', '/impact/calculate', { mode: 'static', mfa_system_id: 'demo-fleet', dsm_scenario_id: 'base', scope: 'all', methods })
  const fleet = await poll(async () => {
    const res = await fetch(`http://127.0.0.1:${port}/api/impact/results/${run.task_id}`)
    return res.status === 425 ? undefined : res.json() as Promise<any>
  })
  const aesaFleet = await direct('POST', '/aesa/compute', { config_id: configuration.id, impact_task_id: run.task_id })
  const aesaProduct = await direct('POST', '/aesa/compute', { config_id: configuration.id, single_product_result: product, reference_year: 2030 })
  await direct('POST', '/aesa/sessions', { name: 'Saved', configuration_snapshot: configuration, result: aesaFleet })

  const before = files()
  expect(Object.keys(before).length).toBeGreaterThan(10)

  // Every tool.
  expect(await ok('get_status')).toMatchObject({ mapper_open: true, project: DEMO, demo_project: true })
  expect((await ok('list_archetypes')).products.map((p: any) => p.id).sort()).toEqual(['demo-bev', 'demo-icev'])
  expect((await ok('get_archetype', { archetype_id: 'demo-bev' })).product.materials_not_linked).toEqual([])
  expect((await ok('list_scenarios')).fleet_systems[0].scenarios[0].id).toBe('base')

  const missing = await call('calculate_product', { archetype_id: 'demo-bev', methods, stage_amounts: { Manufacturing: 1 } })
  expect([missing.ok, missing.text]).toEqual([false, expect.stringContaining('"Use Phase"')])

  const p = await ok('calculate_product', { archetype_id: 'demo-bev', methods, stage_amounts })
  expect(product.results[0].score).toBeGreaterThan(0)
  expect(p.results.map((r: any) => [r.method, r.score, r.unit])).toEqual(product.results.map((r: any) => [r.method, r.score, r.unit]))
  expect(Object.fromEntries(p.results[0].by_stage.map((s: any) => [s.stage, s.score]))).toEqual(product.stage_breakdown[0].by_stage)
  expect(p.basis.data_notice).toContain('fictional')

  const both = await ok('compare_products', { products: ['demo-bev', 'demo-icev'].map((archetype_id) => ({ archetype_id, stage_amounts })), methods })
  expect(both.products[0].results[0].score).toBe(product.results[0].score)
  expect(both.products[1].results[0].score).not.toBe(product.results[0].score)

  const { run_id } = await ok('calculate_fleet', { system_id: 'demo-fleet', fleet_scenario_id: 'base', methods })
  const f = await poll(async () => {
    const r = await ok('get_fleet_run', { run_id })
    return r.state === 'running' ? undefined : r
  })
  expect(fleet.results[0].summary.total_impact).toBeGreaterThan(0)
  expect(f.results.map((r: any) => r.by_year)).toEqual(fleet.results.map((r: any) => r.years.map((y: any) => ({ year: y.year, score: y.total_impact }))))

  const ratios = (r: any, years: number[]) => r.results.filter((x: any) => years.includes(x.year)).map((x: any) => [x.year, x.pb_name, x.sr, x.zone])
  const shown = (r: any) => r.ratios.map((x: any) => [x.year, x.category, x.ratio, x.zone])
  const a = await ok('get_aesa', { action: 'calculate', configuration_id: configuration.id, result_id: run_id, years: [2025, 2040] })
  expect(shown(a)).toEqual(ratios(aesaFleet, [2025, 2040]))
  expect(shown(a).length).toBeGreaterThan(0)
  const b = await ok('get_aesa', { action: 'calculate', configuration_id: configuration.id, result_id: p.result_id, reference_year: 2030 })
  expect(shown(b)).toEqual(ratios(aesaProduct, [2030]))
  expect(shown(b).length).toBeGreaterThan(0)
  const { sessions } = await ok('get_aesa', { action: 'list' })
  expect(shown(await ok('get_aesa', { action: 'read', session_id: sessions[0].id, years: [2025] }))).toEqual(ratios(aesaFleet, [2025]))

  // A run stopped, or already over: both are fine, and neither saves anything.
  await ok('calculate_fleet', { system_id: 'demo-fleet', fleet_scenario_id: 'base', methods })
  expect(['stopped', 'done']).toContain((await ok('get_fleet_run', { stop: true })).state)

  expect(files()).toEqual(before)
})
