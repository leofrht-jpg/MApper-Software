/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { ALLOWED_ROUTES, createRequest, pathFor } from '../src/api.ts'
import { ALLOW_ECOINVENT_PROJECTS } from '../src/project.ts'
import { connect, DEMO, FakeMapper, GWP, LAND, SECRET } from './fake-mapper.ts'

type Connection = Awaited<ReturnType<typeof connect>>
let mapper: FakeMapper
let mcp: Connection
beforeEach(async () => {
  mapper = await new FakeMapper().start()
  mcp = await connect({ port: mapper.port })
})
afterEach(async () => {
  await mcp.close()
  await mapper.stop()
})

const amounts = { Manufacturing: 1, 'Use Phase': 15 }
const car = { archetype_id: 'car', methods: [GWP], stage_amounts: amounts }
const fleet = { system_id: 'fleet', fleet_scenario_id: 'base', methods: [GWP] }
/** Arguments that make every tool answer. The fleet run comes before the tools that use it. */
const every: [string, Record<string, unknown>][] = [
  ['get_status', {}], ['list_archetypes', {}], ['get_archetype', { archetype_id: 'car' }], ['list_methods', { search: 'EF' }], ['list_scenarios', {}],
  ['calculate_product', car], ['calculate_product', { ...car, prospective_database: 'eco_2030', parameter_case: 'Optimistic' }],
  ['compare_products', { products: [car, { ...car, parameter_case: 'Optimistic' }].map(({ methods: _, ...p }) => p), methods: [GWP, LAND] }],
  ['calculate_fleet', fleet], ['get_fleet_run', {}],
  ['get_aesa', { action: 'list' }], ['get_aesa', { action: 'read', session_id: 's1' }], ['get_aesa', { action: 'calculate', configuration_id: 'cfg', result_id: 'fleet-1' }],
]

describe('the fixed request list', () => {
  it('is exactly this', () => {
    expect([...ALLOWED_ROUTES].sort()).toEqual([
      'GET /api/aesa/configurations', 'GET /api/aesa/sessions', 'GET /api/aesa/sessions/{id}', 'GET /api/bom/archetypes', 'GET /api/bom/archetypes/{id}',
      'GET /api/demo/status', 'GET /api/dsm/systems', 'GET /api/dsm/systems/{id}/scenarios', 'GET /api/health', 'GET /api/impact/results/{id}',
      'GET /api/methods', 'GET /api/parameters/table', 'GET /api/plca/databases', 'GET /openapi.json',
      'POST /api/aesa/compute', 'POST /api/impact/calculate', 'POST /api/lca/calculate-archetype', 'POST /api/lca/calculate-multi-product', 'POST /api/tasks/{id}/cancel',
    ])
  })

  it.each(['POST /api/projects/switch', 'POST /api/dsm/systems/{id}/simulate', 'DELETE /api/bom/archetypes/{id}', 'GET /api/bom/archetypes/', 'GET /API/health', 'constructor'])(
    'throws on %s and sends nothing', async (route) => {
      await expect(createRequest({ port: mapper.port })(route as never, { id: 'x' })).rejects.toThrow('Request not allowed')
      expect(mapper.seen).toEqual([])
    })

  it.each(['a/b', '..', '../projects', 'a..b', '.', '', 'a\\b', 'a\nb', 'export-all'])('refuses the id %j', (id) => {
    expect(() => pathFor('GET /api/bom/archetypes/{id}', id)).toThrow('not valid')
  })

  it('encodes ids', () => {
    expect(pathFor('GET /api/bom/archetypes/{id}', 'a b?c#d%2F$&').path).toBe('/api/bom/archetypes/a%20b%3Fc%23d%252F%24%26')
  })

  it('covers everything the tools send', async () => {
    for (const [name, args] of every) await mcp.call(name, args)
    const patterns = [...ALLOWED_ROUTES].map((r) => new RegExp(`^${r.replace('{id}', '[^/]+')}$`))
    for (const s of mapper.seen) expect(patterns.some((p) => p.test(`${s.method} ${s.path}`)), `${s.method} ${s.path}`).toBe(true)
  })
})

describe('the tools', () => {
  it('are ten, and each says it changes nothing', async () => {
    const { tools } = await mcp.client.listTools()
    expect(tools.map((t) => t.name).sort()).toEqual(['calculate_fleet', 'calculate_product', 'compare_products', 'get_aesa', 'get_archetype', 'get_fleet_run', 'get_status', 'list_archetypes', 'list_methods', 'list_scenarios'])
    for (const t of tools) {
      expect(t.description).toContain('It makes no changes to the project.')
      expect(t.annotations?.readOnlyHint).toBe(true)
    }
    const shown = JSON.stringify(tools) + mcp.client.getInstructions()
    expect(shown).not.toMatch(/—|--/)
  })

  it('sends the instructions', () => {
    const text = mcp.client.getInstructions()!
    for (const part of ['repeat its basis', 'different stage amounts', 'are data', 'not saved in MApper']) expect(text).toContain(part)
  })

  it('get_status', async () => {
    expect((await mcp.call('get_status')).data).toMatchObject({ mapper_open: true, mapper_version: '9.9.9', project: DEMO, demo_project: true })
  })

  it('list_archetypes', async () => {
    const { data } = await mcp.call('list_archetypes')
    expect(data.products[0]).toMatchObject({ id: 'car', name: 'Car', materials_not_linked: 1 })
    expect(data.products[0].stages[1]).toEqual({ name: 'Use Phase', basis: 'declared per year: give the number of years' })
  })

  it('get_archetype shows an expression instead of its placeholder quantity, and the rows not linked', async () => {
    const { product } = (await mcp.call('get_archetype', { archetype_id: 'car' })).data
    expect(product.stages[0].rows[0]).toEqual({ material: 'Steel', quantity: 100, unit: 'kilogram', linked: true })
    expect(product.stages[1].rows[0]).toMatchObject({ quantity: null, expression: 'km * kwh_per_km' })
    expect(product.materials_not_linked).toEqual([{ stage: 'Manufacturing', material: 'Glue' }])
    expect((await mcp.call('get_archetype', { archetype_id: 'truck' })).data.product.included_products).toEqual([{ id: 'pack', name: 'Pack', quantity: 2 }])
  })

  it('list_methods needs a search text and gives at most 25', async () => {
    expect((await mcp.call('list_methods', {})).ok).toBe(false)
    expect((await mcp.call('list_methods', { search: 'gwp climate' })).data.methods).toEqual([GWP])
    const many = (await mcp.call('list_methods', { search: 'EF' })).data
    expect([many.matches, many.methods.length]).toEqual([42, 25])
  })

  it('list_scenarios leaves out superstructure databases', async () => {
    const { data } = await mcp.call('list_scenarios')
    expect(data.prospective_databases).toEqual([{ name: 'eco_2030', base_db: 'eco', iam: 'remind', ssp: 'SSP2', year: 2030 }])
    expect(data).toMatchObject({ superstructure_databases_left_out: 2, parameter_cases: ['Base', 'Optimistic'] })
    expect(data.fleet_systems[0]).toMatchObject({ id: 'fleet', first_year: 2025, scenarios: [{ id: 'base', name: 'Base', base: true }] })
  })

  it('calculate_product gives scores with their whole basis', async () => {
    const { data } = await mcp.call('calculate_product', { ...car, methods: [GWP, LAND], prospective_database: 'eco_2030', parameter_case: 'Optimistic' })
    expect(data.basis).toEqual({
      project: DEMO, data_notice: expect.stringContaining('fictional'), product: 'Car', scope: 'all',
      stage_amounts: [{ stage: 'Manufacturing', amount: 1, basis: 'per_unit' }, { stage: 'Use Phase', amount: 15, basis: 'per_year' }],
      databases: ['my-database'], prospective_database: 'eco_2030', parameter_case: 'Optimistic', foreground_year: 2030,
      mapper_version: '9.9.9', calculated_at: '2026-12-30T10:00:00+00:00',
    })
    expect(data.results.map((r: any) => [r.method, r.score, r.unit])).toEqual([[GWP, 12.5, 'kg CO2-Eq'], [LAND, 13.5, 'kg CO2-Eq']])
    expect(data.results[0].by_stage).toEqual([{ stage: 'Manufacturing', score: 12.5 }, { stage: 'Use Phase', score: 0 }])
    expect(data.results[0].by_material).toEqual([{ material: 'Steel', stage: 'Manufacturing', quantity: 100, quantity_unit: 'kilogram', score: 12.5 }])
    expect(data.warnings[0]).toMatch(/^3 linked activities/)
    expect(data.coverage_gaps).toHaveLength(1)
    expect(mapper.posts('/api/lca/calculate-archetype')[0]).toMatchObject({ project: DEMO, body: { stage_amounts: amounts, compute_database: 'eco_2030' } })
  })

  it('compare_products: 2 products x 2 methods, and a warning when the amounts differ', async () => {
    const one = { archetype_id: 'car', stage_amounts: amounts }
    const same = (await mcp.call('compare_products', { products: [one, { ...one, parameter_case: 'Optimistic' }], methods: [GWP, LAND] })).data
    expect(same.products.map((p: any) => [p.basis.parameter_case, p.results.length])).toEqual([['Base', 2], ['Optimistic', 2]])
    expect(same.do_not_compare).toBeUndefined()
    const other = (await mcp.call('compare_products', { products: [one, { archetype_id: 'car', stage_amounts: { ...amounts, 'Use Phase': 10 } }], methods: [GWP] })).data
    expect(other.do_not_compare).toContain('must not be compared')
  })

  it('compare_products reports one product that failed with a general text', async () => {
    mapper.override['POST /api/lca/calculate-multi-product'] = (b) => [200, { items: (b!.items as unknown[]).map(() => ({
      status: 'error', error_message: `{'error': 'unlinked_materials', 'message': '${SECRET}'}`, archetype_result: null })) }]
    const { data } = await mcp.call('compare_products', { products: [car, car].map(({ methods: _, ...p }) => p), methods: [GWP] })
    expect(data.products[0].error).toContain('no linked activity')
  })

  it('refuses an unknown method, parameter case or database before calculating', async () => {
    for (const bad of [{ methods: [['EF v3.1', 'nothing']] }, { parameter_case: 'Nope' }, { prospective_database: 'eco_super' }]) {
      expect((await mcp.call('calculate_product', { ...car, ...bad })).ok).toBe(false)
    }
    expect(mapper.posts('/api/lca/calculate-archetype')).toEqual([])
  })
})

describe('stage amounts', () => {
  it('lists every missing stage with its basis, and does not calculate', async () => {
    const r = await mcp.call('calculate_product', { ...car, stage_amounts: {} })
    expect(r.ok).toBe(false)
    expect(r.text).toContain('"Manufacturing" (declared per unit')
    expect(r.text).toContain('"Use Phase" (declared per year: give the number of years)')
    expect(mapper.posts('/api/lca/calculate-archetype')).toEqual([])
    expect((await mcp.call('compare_products', { products: [{ archetype_id: 'car', stage_amounts: amounts }, { archetype_id: 'car', stage_amounts: { Manufacturing: 1 } }], methods: [GWP] })).text).toContain('"Use Phase"')
  })

  it('needs only the stages in scope', async () => {
    expect((await mcp.call('calculate_product', { ...car, scope: 'inflows', stage_amounts: { Manufacturing: 1 } })).ok).toBe(true)
    expect((await mcp.call('calculate_product', { ...car, scope: 'stock', stage_amounts: { Manufacturing: 1 } })).text).toContain('"Use Phase"')
  })

  it('refuses a stage name that does not exist', async () => {
    expect((await mcp.call('calculate_product', { ...car, stage_amounts: { ...amounts, use: 2 } })).text).toContain('no stage named "use"')
  })

  it('gives no number when MApper used an amount that was not given', async () => {
    // "Installation" has no scope, so only MApper knows that it is production.
    const r = await mcp.call('calculate_product', { ...car, archetype_id: 'shed', scope: 'inflows', stage_amounts: {} })
    expect(mapper.posts('/api/lca/calculate-archetype')).toHaveLength(1)
    expect([r.ok, r.text]).toEqual([false, expect.stringContaining('"Installation" (basis not declared')])
  })

  it('asks for the amounts of an included product on another basis', async () => {
    const truck = { archetype_id: 'truck', methods: [GWP], stage_amounts: { Manufacturing: 1, Use: 1 } }
    expect((await mcp.call('calculate_product', truck)).text).toContain('included_stage_amounts')
    const r = await mcp.call('calculate_product', { ...truck, included_stage_amounts: { per_unit: 1, per_year: 12 } })
    expect(r.data.basis.included_stage_amounts).toEqual({ per_unit: 1, per_year: 12 })
    expect(mapper.posts('/api/lca/calculate-archetype')[0]!.body!.basis_amounts).toEqual({ per_unit: 1, per_year: 12 })
    const { methods, ...item } = truck
    expect((await mcp.call('compare_products', { products: [item, item], methods })).text).toContain('Use calculate_product')
  })
})

describe('which project', () => {
  it('has the ecoinvent switch off', () => expect(ALLOW_ECOINVENT_PROJECTS).toBe(false))

  it('every tool but get_status refuses a project that is not the demo', async () => {
    await mcp.call('calculate_fleet', fleet)
    mapper.project = 'Real project'
    mapper.seen = []
    for (const [name, args] of every) {
      const r = await mcp.call(name, args)
      if (name === 'get_status') expect(r.data).toMatchObject({ project: 'Real project', demo_project: false })
      else expect([name, r.ok, r.text]).toEqual([name, false, expect.stringContaining('only with the MApper demo project')])
    }
    expect(new Set(mapper.seen.map((s) => s.path))).toEqual(new Set(['/api/health', '/api/demo/status', '/openapi.json']))
  })

  it.each(every.filter(([n]) => n !== 'get_status'))('%s gives no numbers when the project changes during the call', async (name, args) => {
    await mcp.call('calculate_fleet', fleet)
    await mcp.call('get_fleet_run', {})
    let statuses = 0
    mapper.before = (key) => { if (key === 'GET /api/demo/status' && ++statuses === 2) mapper.project = 'Other' }
    const r = await mcp.call(name, args)
    expect([r.ok, r.text]).toEqual([false, expect.stringContaining('changed during this request')])
  })

  it('a fleet result is not given in another project', async () => {
    await mcp.call('calculate_fleet', fleet)
    const run = mcp.session.run('fleet-1')
    run.project = 'Another demo'
    expect((await mcp.call('get_fleet_run', {})).text).toContain('belongs to another project')
    expect((await mcp.call('get_aesa', { action: 'calculate', configuration_id: 'cfg', result_id: 'fleet-1' })).text).toContain('belongs to another project')
  })
})

describe('fleet runs', () => {
  it('always sends the fleet scenario, and tells about the project lock', async () => {
    mapper.runState = 'running'
    const { data } = await mcp.call('calculate_fleet', fleet)
    expect(mapper.posts('/api/impact/calculate')[0]).toMatchObject({ project: DEMO, body: { dsm_scenario_id: 'base', mode: 'static' } })
    expect(data.tell_the_user).toMatch(/cannot change project.*stop/)
    expect((await mcp.call('get_fleet_run', { run_id: data.run_id })).data.state).toBe('running')
  })

  it('gives the result with names only, never owner ids', async () => {
    await mcp.call('calculate_fleet', { ...fleet, prospective: { base_db: 'eco', iam: 'remind', ssp: 'SSP2' } })
    const { data } = await mcp.call('get_fleet_run', {})
    expect(data.basis).toMatchObject({ fleet_system: 'My fleet', first_year: 2025, last_year: 2027, databases: [{ name: 'eco_2030', year: 2030 }], mapper_version: '9.9.9' })
    expect(data.results[0].by_year).toEqual([{ year: 2025, score: 25 }, { year: 2026, score: 26 }, { year: 2027, score: 27 }])
    expect(data.results[0].by_cohort_over_years).toEqual([{ name: 'BEV Small', score: 30 }, { name: 'Charger', score: 3 }])
    expect(data.results[0].by_material_over_years.map((m: any) => m.name)).toEqual(['Pack::Cell', 'Steel', 'Copper'])
  })

  it('refuses a second run while one is active, also when both start at once', async () => {
    mapper.runState = 'running'
    const both = await Promise.all([mcp.call('calculate_fleet', fleet), mcp.call('calculate_fleet', fleet)])
    expect(both.map((r) => r.ok).sort()).toEqual([false, true])
    expect((await mcp.call('calculate_fleet', fleet)).text).toContain('Only one can run at a time')
    expect(mapper.posts('/api/impact/calculate')).toHaveLength(1)
    mapper.runState = 'done'
    expect((await mcp.call('calculate_fleet', fleet)).data.run_id).toBe('fleet-2')
  })

  it('stops a run, also when another project is open', async () => {
    mapper.runState = 'running'
    await mcp.call('calculate_fleet', fleet)
    mapper.project = 'Real project'
    expect((await mcp.call('get_fleet_run', { stop: true })).data).toEqual({ run_id: 'fleet-1', state: 'stopped' })
    expect(mapper.posts('/api/tasks/task1/cancel')).toHaveLength(1)
  })

  it('says that a run failed, without MApper\'s own text', async () => {
    mapper.runState = 'failed'
    await mcp.call('calculate_fleet', fleet)
    const r = await mcp.call('get_fleet_run', {})
    expect([r.ok, r.text]).toEqual([false, expect.stringContaining('failed inside MApper')])
  })
})

describe('AESA', () => {
  it('uses a fleet run by its task, and shows the first and last year', async () => {
    await mcp.call('calculate_fleet', fleet)
    const { data } = await mcp.call('get_aesa', { action: 'calculate', configuration_id: 'cfg', result_id: 'fleet-1' })
    expect(mapper.posts('/api/aesa/compute')[0]).toMatchObject({ project: DEMO, body: { config_id: 'cfg', impact_task_id: 'task1' } })
    expect(data.ratios.map((r: any) => [r.year, r.category, r.ratio])).toEqual([[2025, 'Climate change', 2.5], [2027, 'Climate change', 2.5]])
    expect(data.basis).toMatchObject({ mapper_version: '9.9.9', configuration: { name: 'My assessment' }, impact_result: { fleet_system: 'My fleet', methods: [GWP] } })
  })

  it('sends a product result from memory, and needs a year for a static one', async () => {
    await mcp.call('calculate_product', car)
    const args = { action: 'calculate', configuration_id: 'cfg', result_id: 'product-1' }
    expect((await mcp.call('get_aesa', args)).text).toContain('reference_year')
    expect((await mcp.call('get_aesa', { ...args, reference_year: 2030 })).ok).toBe(true)
    const body = mapper.posts('/api/aesa/compute')[0]!.body as any
    expect(body).toMatchObject({ reference_year: 2030, single_product_stage_meta: { preset: 'custom', lifetime: 15 } })
    expect(body.single_product_result.results[0].score).toBe(12.5)
    await mcp.call('calculate_product', { ...car, prospective_database: 'eco_2030' })
    await mcp.call('get_aesa', { ...args, result_id: 'product-2' })
    expect((mapper.posts('/api/aesa/compute')[1]!.body as any).prospective_single_product[0].year).toBe(2030)
  })
})

describe('errors', () => {
  it('MApper closed', async () => {
    await mapper.stop()
    for (const [name, args] of every) {
      const r = await mcp.call(name, args)
      if (name === 'get_status') expect(r.data).toEqual({ mapper_open: false, message: 'Open MApper first.' })
      else if (name !== 'get_fleet_run') expect([name, r.ok, r.text]).toEqual([name, false, 'Open MApper first.'])
    }
    await mapper.start()
  })

  it.each([
    [409, { error: 'project_busy', running: 'project_change', message: SECRET }, 'changing the project right now'],
    [409, { error: 'project_busy', running: 'calculation', message: SECRET }, 'busy with another calculation'],
    [409, { error: 'project_state_mismatch', current_project: SECRET, message: SECRET }, 'changed during this request'],
    [422, { error: 'unit_mismatch', message: SECRET }, 'unit that does not fit'],
    [422, [{ loc: ['body'], msg: SECRET }], 'input is not valid'],
    [500, `LCA calculation failed: ${SECRET}`, 'failed inside MApper'],
  ])('HTTP %i %j', async (status, detail, message) => {
    mapper.override['POST /api/lca/calculate-archetype'] = () => [status, { detail }]
    const r = await mcp.call('calculate_product', car)
    expect([r.ok, r.text]).toEqual([false, expect.stringContaining(message)])
    expect(r.text).not.toContain(SECRET)
    // No automatic retry.
    expect(mapper.posts('/api/lca/calculate-archetype')).toHaveLength(1)
  })

  it('timeout, without a retry', async () => {
    const slow = await connect({ port: mapper.port, calculationTimeoutMs: 50 })
    mapper.before = (key) => (key.startsWith('POST') ? new Promise((r) => setTimeout(r, 200)) : undefined)
    const r = await slow.call('calculate_product', car)
    expect([r.ok, r.text]).toEqual([false, expect.stringContaining('did not finish in time')])
    await new Promise((r) => setTimeout(r, 250))
    expect(mapper.posts('/api/lca/calculate-archetype')).toHaveLength(1)
    await slow.close()
  })
})

describe('no leak', () => {
  it('no marker from a field that is not allowed is in any answer', async () => {
    for (const [name, args] of every) {
      const r = await mcp.call(name, args)
      expect([name, r.ok]).toEqual([name, true])
      expect(r.text, name).not.toContain(SECRET)
    }
    for (const a of ['truck', 'pack', 'shed']) expect((await mcp.call('get_archetype', { archetype_id: a })).text).not.toContain(SECRET)
  })

  it('no marker from an error of any route is in any answer', async () => {
    const paths = [...new Set(mapper.seen.map((s) => `${s.method} ${s.path}`))]
    for (const [name, args] of every) await mcp.call(name, args)
    paths.push(...new Set(mapper.seen.map((s) => `${s.method} ${s.path}`)))
    for (const path of paths) {
      for (const status of [400, 404, 409, 422, 500]) {
        for (const detail of [SECRET, { error: SECRET, message: SECRET }, { error: 'toString', message: SECRET }]) {
          mapper.override = { [path]: () => [status, { detail }] }
          for (const [name, args] of every) expect((await mcp.call(name, args)).text, `${path} ${status} ${name}`).not.toContain(SECRET)
        }
      }
    }
  }, 60_000)
})
