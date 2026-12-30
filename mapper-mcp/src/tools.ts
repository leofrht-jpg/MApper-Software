/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/** The ten tools. None of them changes the project. */
import type { McpServer } from '@modelcontextprotocol/server'
import * as z from 'zod'
import {
  aesaAnswer, archetypeDetail, archetypeRow, configurationRow, list, methodTuples, NOT_RECORDED, parameterCase,
  productAnswer, projectBasis, type ProspectiveDatabase, prospectiveDatabases, text, texts,
} from './answers.ts'
import type { Request } from './api.ts'
import { explainItemError, inputError, isRecord, MapperError, UNEXPECTED } from './messages.ts'
import { inOpenProject, type OpenProject, openProject } from './project.ts'
import type { FleetRun, Session } from './session.ts'
import { type Amounts, checkAmounts, checkUsedAmounts, type CheckedProduct, stagesOf, yearsMeta } from './stages.ts'

type Rec = Record<string, unknown>

const READS = ' It makes no changes to the project.'
const NOT_SAVED = 'Results are not saved in MApper.'
const MAX_METHODS_LISTED = 25

const id = z.string().min(1).max(200)
const methods = z.array(z.array(z.string()).min(1)).min(1).max(25)
  .describe('Impact methods, each as the full method tuple returned by list_methods.')
const scope = z.enum(['all', 'inflows', 'stock', 'outflows']).default('all')
  .describe('Life cycle part: all, inflows (production), stock (use) or outflows (end of life).')
const stageAmounts = z.record(z.string(), z.number().nonnegative())
  .describe('An amount for every stage in scope, by stage name: normally 1 for a stage declared per unit, the number of years for a stage declared per year. get_archetype shows the stages and their basis.')
const parameterCaseInput = z.string().optional().describe('Parameter case from list_scenarios. Base when not given.')

/** The version of the running MApper, or that it could not be read. */
async function mapperVersion(request: Request): Promise<string> {
  const spec = await request('GET /openapi.json')
  return (isRecord(spec) && isRecord(spec.info) && text(spec.info.version)) || NOT_RECORDED
}

async function checkMethods(request: Request, wanted: string[][]): Promise<void> {
  const known = new Set(methodTuples(await request('GET /api/methods')).map((t) => JSON.stringify(t)))
  const missing = wanted.filter((m) => !known.has(JSON.stringify(m)))
  if (missing.length) throw inputError(`The open project has no method ${missing.map((m) => JSON.stringify(m)).join(', ')}. Use list_methods and copy the full method tuple.`)
}

async function parameterCases(request: Request): Promise<string[]> {
  const table = await request('GET /api/parameters/table')
  return ['Base', ...texts(isRecord(table) ? table.scenarios : [])]
}

async function checkParameterCases(request: Request, wanted: (string | undefined)[]): Promise<void> {
  const cases = await parameterCases(request)
  const missing = wanted.find((c) => c !== undefined && !cases.includes(c))
  if (missing !== undefined) throw inputError(`The open project has no parameter case "${missing}". Its cases are: ${cases.join(', ')}.`)
}

async function checkDatabase(request: Request, name: string | undefined): Promise<void> {
  if (name === undefined) return
  if (!prospectiveDatabases(await request('GET /api/plca/databases')).some((d) => d.name === name)) {
    throw inputError(`"${name}" is not a prospective database MApper can calculate with. Use one from list_scenarios, or leave it out for a static result.`)
  }
}

export function registerTools(server: McpServer, request: Request, session: Session): void {
  function tool<S extends z.ZodObject>(
    name: string, title: string, description: string, inputSchema: S, run: (input: z.output<S>) => Promise<Rec>,
  ): void {
    server.registerTool(name, {
      title,
      description,
      inputSchema: inputSchema as z.ZodObject,
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
    }, async (input: unknown) => {
      try {
        return { content: [{ type: 'text' as const, text: JSON.stringify(await run(input as z.output<S>)) }] }
      } catch (e) {
        // Only a MapperError carries a text written here. Anything else could
        // hold project contents, so neither its text nor the error is shown.
        if (!(e instanceof MapperError)) console.error(`mapper-mcp: ${name} failed (${e instanceof Error ? e.name : 'unknown error'})`)
        return { isError: true, content: [{ type: 'text' as const, text: e instanceof MapperError ? e.message : UNEXPECTED }] }
      }
    })
  }
  const inProject = <T>(work: (project: OpenProject) => Promise<T>) => inOpenProject(request, work)

  // ── reading ────────────────────────────────────────────────────────────────

  tool('get_status', 'MApper status',
    `Says whether MApper is open, its version, which project is open and whether that is the demo project.${READS}`,
    z.strictObject({}), async () => {
      try {
        await request('GET /api/health')
      } catch (e) {
        if (e instanceof MapperError && e.kind === 'closed') return { mapper_open: false, message: 'Open MApper first.' }
        throw e
      }
      const project = await openProject(request)
      return { mapper_open: true, mapper_version: await mapperVersion(request), ...projectBasis(project), demo_project: project.demo }
    })

  tool('list_archetypes', 'List products',
    `Lists the products (archetypes) of the open project with their stages, what one amount of each stage means, and how many materials are not linked.${READS}`,
    z.strictObject({}), () => inProject(async (project) => ({
      ...projectBasis(project),
      products: list(await request('GET /api/bom/archetypes')).map(archetypeRow),
    })))

  tool('get_archetype', 'Read a product',
    `Shows one product: its stages, materials, quantities and units, and which rows are not linked.${READS}`,
    z.strictObject({ archetype_id: id.describe('Product id from list_archetypes.') }),
    ({ archetype_id }) => inProject(async (project) => {
      const [archetype, all] = await Promise.all([
        request('GET /api/bom/archetypes/{id}', { id: archetype_id }), request('GET /api/bom/archetypes')])
      if (!isRecord(archetype)) throw new MapperError('not_found', 'MApper did not find that product.')
      const names = new Map(list(all).map((a) => [String(a.id), String(a.name)]))
      return { ...projectBasis(project), product: archetypeDetail(archetype, stagesOf(archetype), names) }
    }))

  tool('list_methods', 'Search impact methods',
    `Searches the impact assessment methods of the open project. Returns at most ${MAX_METHODS_LISTED} matches, each with its full method tuple.${READS}`,
    z.strictObject({ search: z.string().trim().min(2).max(200).describe('Words that must all appear in the method, for example "EF v3.1 climate change".') }),
    ({ search }) => inProject(async (project) => {
      const words = search.toLowerCase().split(/\s+/)
      const found = methodTuples(await request('GET /api/methods'))
        .filter((t) => { const name = t.join(' ').toLowerCase(); return words.every((w) => name.includes(w)) })
      return {
        ...projectBasis(project), matches: found.length, methods: found.slice(0, MAX_METHODS_LISTED),
        ...(found.length > MAX_METHODS_LISTED ? { note: `Only the first ${MAX_METHODS_LISTED} are listed. Use more words.` } : {}),
      }
    }))

  tool('list_scenarios', 'List scenarios',
    `Lists what a calculation can use: prospective databases, parameter cases, and fleet systems with their scenarios.${READS}`,
    z.strictObject({}), () => inProject(async (project) => {
      const [databases, cases, systems] = await Promise.all([
        request('GET /api/plca/databases'), parameterCases(request), request('GET /api/dsm/systems')])
      const usable = prospectiveDatabases(databases)
      const omitted = list(databases).length - usable.length
      return {
        ...projectBasis(project),
        prospective_databases: usable,
        ...(omitted ? { superstructure_databases_left_out: omitted } : {}),
        parameter_cases: cases,
        fleet_systems: await Promise.all(list(systems).map(async (s) => {
          const scenarios = await request('GET /api/dsm/systems/{id}/scenarios', { id: String(s.id) })
          const horizon = isRecord(s.time_horizon) ? s.time_horizon : {}
          return {
            id: text(s.id), name: text(s.name), first_year: horizon.start_year ?? null, last_year: horizon.end_year ?? null,
            scenarios: list(isRecord(scenarios) ? scenarios.scenarios : []).map((c) => ({ id: text(c.id), name: text(c.name), base: c.is_base === true })),
          }
        })),
      }
    }))

  // ── product calculations ───────────────────────────────────────────────────

  function remember(project: OpenProject, raw: Rec, product: CheckedProduct, used: Amounts): Rec {
    const { basis, rest } = productAnswer(raw, product.stages, used)
    const full = { ...projectBasis(project), ...basis }
    const result_id = session.addProduct({ project: project.name, raw, basis: full, stages: product.stages, amounts: used })
    return { result_id, basis: full, ...rest }
  }

  tool('calculate_product', 'Calculate a product',
    `Calculates the impact of one product with the impact methods you give, in total, per stage and per material. Every stage in scope needs an amount. ${NOT_SAVED}${READS}`,
    z.strictObject({
      archetype_id: id.describe('Product id from list_archetypes.'),
      methods, scope, stage_amounts: stageAmounts,
      included_stage_amounts: z.strictObject({ per_unit: z.number().nonnegative(), per_year: z.number().nonnegative() }).optional()
        .describe('Only for a product that includes another product with stages on a different basis: the amounts for those stages.'),
      parameter_case: parameterCaseInput,
      prospective_database: z.string().optional().describe('Database name from list_scenarios. Leave it out for a static result.'),
    }), (input) => inProject(async (project) => {
      const [product] = await Promise.all([
        checkAmounts(request, input.archetype_id, input.scope, input.stage_amounts, input.included_stage_amounts),
        checkMethods(request, input.methods),
        checkParameterCases(request, [input.parameter_case]),
        checkDatabase(request, input.prospective_database),
      ])
      const raw = await request('POST /api/lca/calculate-archetype', {
        project: project.name,
        body: {
          archetype_id: product.id, scope: input.scope, stage_amounts: product.amounts, methods: input.methods,
          parameter_scenario: input.parameter_case ?? null, compute_database: input.prospective_database ?? null,
          basis_amounts: input.included_stage_amounts ?? null,
        },
      })
      if (!isRecord(raw)) throw new Error('unexpected result')
      return remember(project, raw, product, checkUsedAmounts(product, raw.stage_amounts))
    }))

  tool('compare_products', 'Compare products',
    `Calculates two or more products, or one product under several parameter cases, side by side. Every stage in scope of every product needs an amount. ${NOT_SAVED}${READS}`,
    z.strictObject({
      products: z.array(z.strictObject({
        archetype_id: id.describe('Product id from list_archetypes.'), stage_amounts: stageAmounts, parameter_case: parameterCaseInput,
      })).min(2).max(10),
      methods, scope,
      prospective_database: z.string().optional().describe('Database name from list_scenarios, for all products. Leave it out for static results.'),
    }), (input) => inProject(async (project) => {
      const [products] = await Promise.all([
        Promise.all(input.products.map((p) => checkAmounts(request, p.archetype_id, input.scope, p.stage_amounts, undefined, true))),
        checkMethods(request, input.methods),
        checkParameterCases(request, input.products.map((p) => p.parameter_case)),
        checkDatabase(request, input.prospective_database),
      ])
      const raw = await request('POST /api/lca/calculate-multi-product', {
        project: project.name,
        body: {
          items: input.products.map((p) => ({
            type: 'archetype', archetype_id: p.archetype_id, stage_amounts: p.stage_amounts, parameter_scenario: p.parameter_case ?? null,
          })),
          methods: input.methods, scope: input.scope, compute_database: input.prospective_database ?? null,
        },
      })
      const items = isRecord(raw) ? list(raw.items) : []
      if (items.length !== products.length) throw new Error('unexpected result')
      // Every item first, so that no result is kept when one of them is refused.
      const used = items.map((item, i) => (isRecord(item.archetype_result) ? checkUsedAmounts(products[i]!, item.archetype_result.stage_amounts) : undefined))
      const sameAmounts = products.every((a) => products.every((b) => Object.entries(a.amounts)
        .every(([stage, v]) => !Object.hasOwn(b.amounts, stage) || b.amounts[stage] === v)))
      return {
        ...projectBasis(project),
        ...(sameAmounts ? {} : { do_not_compare: 'The products were calculated with different stage amounts, so their scores must not be compared.' }),
        products: items.map((item, i) => (isRecord(item.archetype_result)
          ? remember(project, item.archetype_result, products[i]!, used[i]!)
          : { product: products[i]!.name, parameter_case: parameterCase(input.products[i]!.parameter_case), error: explainItemError(item.error_message) })),
      }
    }))

  // ── fleet ──────────────────────────────────────────────────────────────────

  tool('calculate_fleet', 'Calculate a fleet',
    'Starts a fleet impact assessment and returns its run id at once; get_fleet_run gives the result. '
    + 'Until the run ends, the user cannot change project in MApper, and the MApper window has no Stop button for it: get_fleet_run can stop it. '
    + `Only one run at a time. The fleet is simulated for this run only; the saved simulation is not used or changed. ${NOT_SAVED}${READS}`,
    z.strictObject({
      system_id: id.describe('Fleet system id from list_scenarios.'),
      fleet_scenario_id: id.describe('Scenario id of that system from list_scenarios.'),
      methods, scope,
      first_year: z.number().int().optional(),
      last_year: z.number().int().optional(),
      parameter_case: parameterCaseInput,
      prospective: z.strictObject({ base_db: z.string(), iam: z.string(), ssp: z.string() }).optional()
        .describe('A prospective scenario: base_db, iam and ssp of databases in list_scenarios. Leave it out for a static background.'),
    }), (input) => inProject(async (project) => {
      if (input.first_year !== undefined && input.last_year !== undefined && input.first_year > input.last_year) {
        throw inputError('first_year must not be after last_year.')
      }
      const [systems, scenarios] = await Promise.all([
        request('GET /api/dsm/systems'), request('GET /api/dsm/systems/{id}/scenarios', { id: input.system_id }),
        checkMethods(request, input.methods), checkParameterCases(request, [input.parameter_case])])
      const system = list(systems).find((s) => s.id === input.system_id)
      const scenario = list(isRecord(scenarios) ? scenarios.scenarios : []).find((s) => s.id === input.fleet_scenario_id)
      if (!system || !scenario) throw inputError('That fleet system has no such scenario. Use list_scenarios.')
      let databases: ProspectiveDatabase[] = []
      if (input.prospective) {
        const { base_db, iam, ssp } = input.prospective
        databases = prospectiveDatabases(await request('GET /api/plca/databases'))
          .filter((d) => d.base_db === base_db && d.iam === iam && d.ssp === ssp)
        if (!databases.length) throw inputError('MApper has no prospective databases for that scenario. Use base_db, iam and ssp from list_scenarios.')
      }
      const horizon = isRecord(system.time_horizon) ? system.time_horizon : {}
      const basis = {
        ...projectBasis(project),
        fleet_system: text(system.name),
        fleet_scenario: text(scenario.name),
        scope: input.scope,
        methods: input.methods,
        first_year: input.first_year ?? horizon.start_year ?? null,
        last_year: input.last_year ?? horizon.end_year ?? null,
        stage_amounts: 'Not used in a fleet run: production is counted in the year of entry, use every year for all units in stock, end of life in the year of exit.',
        databases: databases.length
          ? databases.map(({ name, year }) => ({ name, year }))
          : 'static: each material uses the database it is linked to',
        ...(databases.length ? { years_between_databases: 'interpolated' } : {}),
        foreground_year: 'each year of the run',
        parameter_case: parameterCase(input.parameter_case),
      }
      const run = await session.startRun(project.name, basis, async () => {
        const started = await request('POST /api/impact/calculate', {
          project: project.name,
          body: {
            mode: input.prospective ? 'projected' : 'static',
            mfa_system_id: input.system_id,
            // Always sent: MApper then simulates for this run only. Without it
            // the route reads the saved simulation.
            dsm_scenario_id: input.fleet_scenario_id,
            scope: input.scope, methods: input.methods,
            year_start: input.first_year ?? null, year_end: input.last_year ?? null,
            parameter_set_id: input.parameter_case ?? null,
            scenario: input.prospective ?? null,
            ...(input.prospective ? { temporal_mode: 'interpolate' } : {}),
          },
        })
        if (!isRecord(started) || typeof started.task_id !== 'string') throw new Error('unexpected result')
        return started.task_id
      })
      return {
        run_id: run.id, state: 'running', basis,
        tell_the_user: 'The user cannot change project in MApper until this run ends. MApper has no Stop button for it; get_fleet_run with stop set to true stops it.',
      }
    }))

  /** A finished run's answer, or why there is none. Checks the run's project. */
  function finished(run: FleetRun, project: OpenProject): NonNullable<FleetRun['answer']> {
    if (run.project !== project.name) throw new MapperError('project_changed', `The fleet run "${run.id}" belongs to another project than the one open now, so no numbers are given.`)
    if (run.state === 'running') throw new MapperError('not_finished', `The fleet run "${run.id}" is still running.`)
    if (run.state === 'stopped') throw new MapperError('failed', `The fleet run "${run.id}" was stopped, so it has no result.`)
    if (!run.answer) throw new MapperError('failed', run.failure ?? 'The fleet run failed.')
    return run.answer
  }

  tool('get_fleet_run', 'Read or stop a fleet run',
    `Gives the result of a fleet run started with calculate_fleet, or says that it is still running, failed or was stopped. With stop set to true it stops the run. ${NOT_SAVED}${READS}`,
    z.strictObject({
      run_id: id.optional().describe('Run id from calculate_fleet. The latest run when not given.'),
      stop: z.boolean().default(false).describe('Stop the run if it is still running.'),
    }), async ({ run_id, stop }) => {
      const run = session.run(run_id)
      if (stop) {
        // Before the project check: a run must always be stoppable, and this gives no numbers.
        await session.stop(run)
        if (run.state === 'stopped') return { run_id: run.id, state: 'stopped' }
        if (run.state === 'running') return { run_id: run.id, state: 'stopping', message: 'MApper stops the run at its next calculation step.' }
      }
      return inProject(async (project) => {
        await session.refresh(run)
        if (run.state === 'running' && run.project === project.name) {
          return { run_id: run.id, state: 'running', message: 'Still running. Ask again in a while. The user cannot change project in MApper until it ends.' }
        }
        if (run.state === 'stopped') return { run_id: run.id, state: 'stopped' }
        const { recorded, rest } = finished(run, project)
        return { run_id: run.id, state: 'done', basis: { ...run.basis, ...recorded }, ...rest }
      })
    })

  // ── AESA ───────────────────────────────────────────────────────────────────

  tool('get_aesa', 'Absolute sustainability assessment',
    'Absolute environmental sustainability assessment (AESA). action "list" lists the saved sessions and configurations; "read" shows a saved session; '
    + '"calculate" uses a saved configuration with a fleet run or product result made in this conversation, given by its id. '
    + `${NOT_SAVED}${READS}`,
    z.strictObject({
      action: z.enum(['list', 'read', 'calculate']),
      session_id: id.optional().describe('For read: a saved session id.'),
      configuration_id: id.optional().describe('For calculate: a saved configuration id.'),
      result_id: id.optional().describe('For calculate: a run id from calculate_fleet or a result_id from calculate_product or compare_products.'),
      reference_year: z.number().int().optional().describe('For calculate with a static product result: the year whose carbon budget applies.'),
      years: z.array(z.number().int()).max(40).optional().describe('Years to show ratios for. The first and last year when not given.'),
    }), (input) => inProject(async (project) => {
      if (input.action === 'list') {
        const [sessions, configurations] = await Promise.all([request('GET /api/aesa/sessions'), request('GET /api/aesa/configurations')])
        return {
          ...projectBasis(project),
          sessions: list(sessions).map((s) => ({ id: text(s.id), name: text(s.name), saved_at: text(s.created_at) })),
          configurations: list(configurations).map(configurationRow),
        }
      }
      if (input.action === 'read') {
        if (!input.session_id) throw inputError('Give the session_id of a saved session.')
        const saved = await request('GET /api/aesa/sessions/{id}', { id: input.session_id })
        if (!isRecord(saved) || !isRecord(saved.result)) throw new Error('unexpected result')
        const snapshot = isRecord(saved.configuration_snapshot) ? saved.configuration_snapshot : {}
        const { recorded, rest } = aesaAnswer(saved.result, input.years)
        return {
          basis: {
            ...projectBasis(project),
            session: text(saved.name), saved_at: text(saved.created_at), configuration: configurationRow(snapshot),
            methods: list(snapshot.method_mapping).length ? list(snapshot.method_mapping).map((m) => texts(m.method_tuple)) : NOT_RECORDED,
            ...recorded,
            not_recorded: 'A saved session does not record the databases, parameter case, stage amounts, foreground year or MApper version of its impact result.',
          },
          ...rest,
        }
      }

      if (!input.configuration_id || !input.result_id) throw inputError('Give a configuration_id and a result_id.')
      const configuration = list(await request('GET /api/aesa/configurations')).find((c) => c.id === input.configuration_id)
      if (!configuration) throw inputError('The open project has no such AESA configuration. Use action "list".')
      let source: Rec
      let body: Rec
      const product = session.product(input.result_id)
      if (product) {
        if (product.project !== project.name) throw new MapperError('project_changed', 'That result belongs to another project than the one open now. Calculate it again.')
        const year = product.raw.foreground_year
        if (typeof year !== 'number' && input.reference_year === undefined) throw inputError('Give a reference_year: a static product result has no year, and the carbon budget depends on it.')
        source = { ...product.basis, methods: list(product.raw.results).map((r) => texts(r.method)), ...(typeof year === 'number' ? {} : { reference_year: input.reference_year }) }
        body = {
          single_product_stage_meta: yearsMeta(product.stages, product.amounts) ?? null,
          ...(typeof year === 'number'
            ? { single_product_basis: 'prospective', prospective_single_product: [{ year, result: product.raw }] }
            : { single_product_result: product.raw, reference_year: input.reference_year }),
        }
      } else {
        const run = session.run(input.result_id)
        await session.refresh(run)
        source = { ...run.basis, ...finished(run, project).recorded }
        body = { impact_task_id: run.taskId }
      }
      const [version, raw] = [await mapperVersion(request), await request('POST /api/aesa/compute', {
        project: project.name, body: { config_id: input.configuration_id, ...body },
      })]
      if (!isRecord(raw)) throw new Error('unexpected result')
      const { recorded, rest } = aesaAnswer(raw, input.years)
      return {
        basis: {
          ...projectBasis(project),
          configuration: configurationRow(configuration), ...recorded,
          mapper_version: version, calculated_at: new Date().toISOString(), impact_result: { id: input.result_id, ...source },
        },
        ...rest,
      }
    }))
}
