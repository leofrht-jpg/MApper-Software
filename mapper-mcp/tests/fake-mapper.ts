/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/** A fake MApper: canned answers, a record of every request, and a few switches. */
import http from 'node:http'
import type { AddressInfo } from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Client, InMemoryTransport } from '@modelcontextprotocol/client'
import { build } from 'esbuild'
import { type ApiOptions, createRequest } from '../src/api.ts'
import { createServer } from '../src/server.ts'
import { Session } from '../src/session.ts'

type Rec = Record<string, unknown>
/** In every field that an answer must not contain. */
export const SECRET = 'SECRET-MARKER'
export const DEMO = 'MApper demo (synthetic data)'
export const GWP = ['EF v3.1', 'climate change', 'GWP100']
export const LAND = ['EF v3.1', 'land use', 'soil quality index']

const link = { database: `${SECRET}-db`, code: `${SECRET}-code`, name: `${SECRET}-activity`, location: `${SECRET}-loc`, reference_product: `${SECRET}-product`, unit: `${SECRET}-unit` }
const material = (name: string, quantity: number, extra: Rec = {}) => ({
  id: `${SECRET}-node`, name, node_type: 'material', quantity, unit: 'kilogram', ecoinvent_activity: link, description: `${SECRET}-note`,
  validation_message: `${SECRET}-validation`, ...extra,
})
const stage = (name: string, basis: string | null, scope: string | null, children: unknown[]) =>
  ({ id: `${SECRET}-node`, name, node_type: 'component', quantity: 1, unit: 'unit', basis, scope, is_annual: scope === 'stock', children })

export const archetypes: Record<string, Rec> = {
  car: {
    id: 'car', name: 'Car', category: 'Vehicles', folder: null, description: `${SECRET}-description`, includes: [],
    validation_report: { issues: [{ message: `${SECRET}-issue` }] },
    bom: [
      stage('Manufacturing', 'per_unit', 'inflows', [material('Steel', 100), material('Glue', 1, { ecoinvent_activity: null })]),
      stage('Use Phase', 'per_year', 'stock', [material('Electricity', 1, { quantity_expression: 'km * kwh_per_km' })]),
    ],
  },
  // Includes a pack whose use stage is per year, inside a stage declared per unit.
  truck: {
    id: 'truck', name: 'Truck', includes: [{ archetype_id: 'pack', quantity: 2 }],
    bom: [stage('Manufacturing', 'per_unit', 'inflows', [material('Steel', 1)]), stage('Use', 'per_unit', 'stock', [material('Diesel', 1)])],
  },
  pack: { id: 'pack', name: 'Pack', includes: [], bom: [stage('Pack use', 'per_year', 'stock', [material('Losses', 1)])] },
  // A stage without a scope: only MApper can tell which part of the life cycle it is in.
  shed: { id: 'shed', name: 'Shed', includes: [], bom: [stage('Installation', null, null, [material('Wood', 1)])] },
}

const gaps = [{ method: GWP, kind: 'not_reached', database: `${SECRET}-db`, code: `${SECRET}-code`, activity_name: `${SECRET}-activity`, scope_note: `${SECRET}-note` }]
const translation = [{ database: 'x', base_database: 'y', linked: 9, fell_back: 3, fallbacks: [{ ...link, reason: 'missing' }], moved_from: { [`${SECRET}-db`]: 1 } }]
const warnings = [`'${SECRET}-activity' {GLO} was not found`, `MApper has no year on record for ${SECRET}`]
const uncertainty = [{ activity_name: `${SECRET}-activity`, flow_name: `${SECRET}-flow` }]

function productResult(body: Rec): Rec {
  const id = String(body.archetype_id)
  const given = (body.stage_amounts ?? {}) as Record<string, number>
  // Like the backend: 1 for every stage in scope that is not given.
  const roots = (archetypes[id]!.bom as Rec[]).filter((r) => body.scope === 'all' || (r.scope ?? 'inflows') === body.scope)
  const stage_amounts = Object.fromEntries(roots.map((r) => [String(r.name), given[String(r.name)] ?? 1]))
  return {
    archetype_id: id, archetype_name: archetypes[id]!.name, scope: body.scope, stage_amounts, stages_included: Object.keys(stage_amounts),
    results: (body.methods as string[][]).map((method, i) => ({
      method, method_label: `${SECRET}-label`, score: 12.5 + i, unit: 'kg CO2-Eq',
      contributions: [{ name: 'Steel', stage: 'Manufacturing', component: `${SECRET}-component`, quantity: 100, unit: 'kilogram', impact: 12.5, percentage: 100, activity: link }],
    })),
    stage_breakdown: body.scope === 'all' ? (body.methods as string[][]).map((method) => ({ method, by_stage: { Manufacturing: 12.5, 'Use Phase': 0 } })) : null,
    databases_used: ['my-database'], compute_database: body.compute_database, parameter_scenario: body.parameter_scenario,
    basis_amounts: body.basis_amounts, foreground_year: body.compute_database ? 2030 : null, evolving_materials: 1,
    mapper_version: '9.9.9', computed_at: '2026-12-30T10:00:00+00:00', warnings, link_translation: translation, coverage_gaps: gaps,
    authored_uncertainty: uncertainty, data_fingerprint: { x: `${SECRET}-fingerprint` }, bom_hashes: { a: `${SECRET}-hash` }, parameter_table_hash: `${SECRET}-hash`,
  }
}

export const aesaResult = {
  config_id: 'cfg', impact_source: 'fleet_static', impact_basis: 'as_computed', lifetime_years: null,
  results: [2025, 2026, 2027].map((year) => ({
    year, pb_id: `${SECRET}-pb`, pb_name: 'Climate change', ef_indicator: `${SECRET}-indicator`, impact: 5, allocated_sos: 2, sr: 2.5, zone: 'high_risk',
    unit: 'kg', sharing_principle: 'EpC', impact_by_cohort: { [`${SECRET}-cohort`]: 5 }, method_label: `${SECRET}-label`,
  })),
  summary_by_year: [{ year: 2025, safe: 0, zone_of_uncertainty: 0, high_risk: 1, total_assessed: 1 }],
  missing_categories: ['Land use'], coverage_gaps: gaps, cases: [{ definition: [`${SECRET}-definition`] }], compute_metrics: { x: `${SECRET}-metric` },
}

const config = {
  id: 'cfg', name: 'My assessment', mfa_system_id: 'fleet', boundary_set_id: 'Sala2020_EF', impact_basis: 'as_computed',
  sharing: { description: `${SECRET}-sharing` }, method_mapping: [{ method_tuple: GWP, pb_id: `${SECRET}-pb` }],
}

export interface Seen { method: string; path: string; project: string | undefined; body: Rec | undefined }

export class FakeMapper {
  project = DEMO
  seen: Seen[] = []
  runState: 'running' | 'done' | 'stopped' | 'failed' = 'done'
  /** An answer to use instead of the canned one, by "METHOD path". */
  override: Record<string, (body: Rec | undefined) => [number, unknown]> = {}
  /** Called before a request is answered, for a change in the middle of a call. */
  before: (key: string) => void | Promise<void> = () => {}
  private runs = 0
  private server = http.createServer((req, res) => {
    const chunks: Buffer[] = []
    req.on('data', (c: Buffer) => chunks.push(c))
    req.on('end', async () => {
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) as Rec : undefined
      const key = `${req.method} ${req.url}`
      this.seen.push({ method: req.method!, path: req.url!, project: req.headers['x-mapper-project'] as string | undefined, body })
      await this.before(key)
      const [status, answer] = this.override[key]?.(body) ?? this.answer(key, body)
      res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(answer))
    })
  })

  async start(): Promise<this> {
    await new Promise<void>((r) => this.server.listen(0, '127.0.0.1', r))
    return this
  }

  get port(): number {
    return (this.server.address() as AddressInfo).port
  }

  async stop(): Promise<void> {
    this.server.closeAllConnections()
    await new Promise((r) => this.server.close(r))
  }

  posts(path: string): Seen[] {
    return this.seen.filter((s) => s.method === 'POST' && s.path === path)
  }

  private answer(key: string, body?: Rec): [number, unknown] {
    const arc = /^GET \/api\/bom\/archetypes\/(.+)$/.exec(key)?.[1]
    if (arc) return archetypes[arc] ? [200, archetypes[arc]] : [404, { detail: `${SECRET} not found` }]
    if (key.startsWith('GET /api/impact/results/')) {
      if (this.runState === 'running') return [425, { detail: 'Task not finished yet' }]
      if (this.runState === 'stopped') return [200, { cancelled: true, task_id: 'x' }]
      if (this.runState === 'failed') return [500, { detail: `Can't find key ('${SECRET}-db', '${SECRET}-code')` }]
      return [200, this.fleetResult()]
    }
    if (/^POST \/api\/tasks\/.+\/cancel$/.test(key)) {
      if (this.runState === 'running') this.runState = 'stopped'
      return [200, { cancelled: true }]
    }
    switch (key) {
      case 'GET /api/health': return [200, { status: 'ok' }]
      case 'GET /openapi.json': return [200, { info: { version: '9.9.9', title: SECRET } }]
      case 'GET /api/demo/status': return [200, { current_project: this.project, is_demo_active: this.project === DEMO, demo_database: `${SECRET}-db` }]
      case 'GET /api/bom/archetypes': return [200, Object.values(archetypes).map((a) => ({
        id: a.id, name: a.name, description: `${SECRET}-description`, category: a.category ?? null, folder: null, material_count: 3, unlinked_count: 1,
        stages: (a.bom as Rec[]).map((s) => s.name), stage_basis: Object.fromEntries((a.bom as Rec[]).map((s) => [s.name, s.basis])),
        stage_ids: { a: `${SECRET}-node` }, stage_annual: {}, includes_count: (a.includes as unknown[]).length, evolving_materials: 1,
      }))]
      case 'GET /api/methods': return [200, [{ family: 'EF v3.1', categories: [
        { category: 'climate change', indicators: [{ indicator: 'GWP100', tuple: GWP }] },
        { category: 'land use', indicators: [{ indicator: 'soil', tuple: LAND }] },
        { category: 'many', indicators: Array.from({ length: 40 }, (_, i) => ({ indicator: `i${i}`, tuple: ['EF v3.1', 'many', `i${i}`] })) },
      ] }]]
      case 'GET /api/plca/databases': return [200, [
        { name: 'eco_2030', base_db: 'eco', iam: 'remind', ssp: 'SSP2', year: 2030, years: [2030], mode: 'separate', sdf_path: `${SECRET}-path`, created_at: 'x' },
        { name: 'eco_super_2040', base_db: 'eco', iam: 'remind', ssp: 'SSP2', year: 2040, years: [2040], mode: 'superstructure', created_at: 'x' },
        { name: 'eco_super', base_db: 'eco', iam: 'remind', ssp: 'SSP2', year: null, years: [2030, 2040], mode: 'superstructure', sdf_path: `${SECRET}-path`, created_at: 'x' },
      ]]
      case 'GET /api/parameters/table': return [200, { scenarios: ['Optimistic'], parameters: { km: { description: `${SECRET}-parameter`, base_value: 1 } } }]
      case 'GET /api/dsm/systems': return [200, [{ id: 'fleet', name: 'My fleet', description: `${SECRET}-description`, time_horizon: { start_year: 2025, end_year: 2027 } }]]
      case 'GET /api/dsm/systems/fleet/scenarios': return [200, { active_scenario_id: 'base', scenarios: [{ id: 'base', name: 'Base', is_base: true, description: `${SECRET}-description`, inflows: [{ x: `${SECRET}-inflow` }] }] }]
      case 'GET /api/aesa/configurations': return [200, [config]]
      case 'GET /api/aesa/sessions': return [200, [{ id: 's1', name: 'Saved', created_at: '2026-12-01', configuration_snapshot: config, result: aesaResult }]]
      case 'GET /api/aesa/sessions/s1': return [200, { id: 's1', name: 'Saved', created_at: '2026-12-01', configuration_snapshot: config, result: aesaResult, upstream_ia_task_id: `${SECRET}-task` }]
      case 'POST /api/lca/calculate-archetype': return [200, productResult(body!)]
      case 'POST /api/lca/calculate-multi-product': return [200, { items: (body!.items as Rec[]).map((item) => ({
        type: 'archetype', item_id: item.archetype_id, label: `${SECRET}-label`, status: 'success', error_message: null,
        archetype_result: productResult({ ...body, ...item }),
      })) }]
      case 'POST /api/impact/calculate': return [200, { task_id: `task${++this.runs}` }]
      case 'POST /api/aesa/compute': return [200, aesaResult]
    }
    return [404, { detail: `${SECRET} no route` }]
  }

  private fleetResult(): Rec {
    const years = [2025, 2026, 2027].map((year) => ({
      year, total_impact: year - 2000, unit: 'kg', count_by_cohort: { [`${SECRET}-count`]: 1 },
      impact_by_cohort: { 'fleet::BEV|Small': 10, [`sub-${SECRET}::Charger`]: 1 },
      impact_by_material: { 'fleet::Steel': 4, 'fleet::Pack::Cell': 6, [`sub-${SECRET}::Copper`]: 1 },
    }))
    return {
      task_id: `${SECRET}-task`, mapper_version: '9.9.9', computed_at: '2026-12-30T10:00:00+00:00', coverage_gaps: gaps, authored_uncertainty: uncertainty,
      data_fingerprint: { x: SECRET }, bom_hashes: { a: SECRET },
      meta: { mfa_system_id: 'fleet', scope: 'all', base_db: `${SECRET}-db`, warnings, link_translation: translation, year_to_database: { 2025: `${SECRET}-db` } },
      results: [{ mfa_system_id: 'fleet', method: GWP, method_label: `${SECRET}-label`, unit: 'kg CO2-Eq', scope: 'all', stages_included: ['Manufacturing'], years, summary: { total_impact: 78 } }],
    }
  }
}

export interface Reply { ok: boolean; text: string; data: any }

export function toReply(result: unknown): Reply {
  const r = result as { isError?: boolean; content: { text: string }[] }
  const text = r.content.map((c) => c.text).join('\n')
  return { ok: !r.isError, text, data: r.isError ? undefined : JSON.parse(text) }
}

/** A client connected to a server in this process. */
export async function connect(options: ApiOptions) {
  const request = createRequest(options)
  const session = new Session(request)
  const server = createServer(request, session)
  const client = new Client({ name: 'test', version: '1' })
  const [a, b] = InMemoryTransport.createLinkedPair()
  await Promise.all([server.connect(b), client.connect(a)])
  return {
    client, session,
    call: async (name: string, args: Rec = {}): Promise<Reply> => toReply(await client.callTool({ name, arguments: args })),
    close: () => client.close(),
  }
}

/** The server as one file, on a port given on the command line. */
export async function bundleForPort(): Promise<string> {
  const outfile = path.join(os.tmpdir(), `mapper-mcp-test-${process.pid}-${Date.now()}.mjs`)
  await build({
    entryPoints: [fileURLToPath(new URL('./server-on-port.ts', import.meta.url))], outfile, bundle: true, platform: 'node', format: 'esm', target: 'node20', logLevel: 'error',
    banner: { js: "import { createRequire as __createRequire } from 'node:module'; const require = __createRequire(import.meta.url);" },
  })
  return outfile
}
