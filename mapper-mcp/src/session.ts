/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/** What this server remembers between tool calls. Nothing is written to disk. */
import type { Request } from './api.ts'
import { fleetAnswer } from './answers.ts'
import { inputError, isRecord, MapperError } from './messages.ts'
import type { Amounts, Stage } from './stages.ts'

type Rec = Record<string, unknown>

export interface ProductResult {
  project: string
  /** The backend's own result, sent back to it for an AESA. Never shown. */
  raw: Rec
  basis: Rec
  stages: Stage[]
  amounts: Amounts
}

export interface FleetRun {
  id: string
  taskId: string
  project: string
  basis: Rec
  state: 'running' | 'done' | 'stopped' | 'failed'
  answer?: ReturnType<typeof fleetAnswer>
  failure?: string
}

const KEPT = 50

export class Session {
  private readonly products = new Map<string, ProductResult>()
  private readonly runs = new Map<string, FleetRun>()
  private productCount = 0
  private starting: Promise<string> | undefined
  private closing: Promise<void> | undefined

  constructor(private readonly request: Request) {}

  addProduct(result: ProductResult): string {
    const id = `product-${++this.productCount}`
    this.products.set(id, result)
    if (this.products.size > KEPT) this.products.delete(this.products.keys().next().value!)
    return id
  }

  product(id: string): ProductResult | undefined {
    return this.products.get(id)
  }

  run(id?: string): FleetRun {
    const run = id === undefined ? [...this.runs.values()].at(-1) : this.runs.get(id)
    if (!run) throw inputError(id === undefined ? 'No fleet run was started in this session. Use calculate_fleet.' : `There is no fleet run "${id}" in this session.`)
    return run
  }

  /** One run at a time: a running one blocks every project change in MApper. */
  async startRun(project: string, basis: Rec, post: () => Promise<string>): Promise<FleetRun> {
    if (this.closing) throw new MapperError('failed', 'The connector is closing.')
    const last = [...this.runs.values()].at(-1)
    if (this.starting) throw activeRun('the one being started now')
    // Reserved before the first await, so two calls at once cannot both pass.
    this.starting = (async () => {
      if (last) {
        await this.refresh(last)
        if (last.state === 'running') throw activeRun(`"${last.id}"`)
      }
      if (this.closing) throw new MapperError('failed', 'The connector is closing.')
      return post()
    })()
    try {
      const taskId = await this.starting
      const run: FleetRun = { id: `fleet-${this.runs.size + 1}`, taskId, project, basis, state: 'running' }
      this.runs.set(run.id, run)
      return run
    } finally {
      this.starting = undefined
    }
  }

  /** Ask MApper how the run is doing. */
  async refresh(run: FleetRun): Promise<void> {
    if (run.state !== 'running') return
    try {
      const result = await this.request('GET /api/impact/results/{id}', { id: run.taskId })
      if (!isRecord(result) || result.cancelled === true) run.state = 'stopped'
      else {
        run.answer = fleetAnswer(result)
        run.state = 'done'
      }
    } catch (e) {
      if (!(e instanceof MapperError)) throw e
      if (e.kind === 'not_finished') return
      if (e.kind === 'not_found') {
        run.state = 'failed'
        run.failure = 'MApper no longer knows this run. It was probably restarted. Start the run again.'
      } else if (e.kind === 'failed') {
        run.state = 'failed'
        run.failure = e.message
      } else throw e
    }
  }

  /** Stop a run this server started. A run that has just ended is left as it is. */
  async stop(run: FleetRun): Promise<void> {
    await this.refresh(run)
    if (run.state !== 'running') return
    await this.cancel(run.taskId)
    // It stops at the next calculation step. Wait a little, so the answer is final when it can be.
    for (let i = 0; i < 20 && run.state === 'running'; i++) {
      await new Promise((r) => setTimeout(r, 250))
      await this.refresh(run)
    }
  }

  private async cancel(taskId: string): Promise<void> {
    try {
      await this.request('POST /api/tasks/{id}/cancel', { id: taskId })
    } catch (e) {
      // Not found: the run ended in the meantime.
      if (!(e instanceof MapperError && e.kind === 'not_found')) throw e
    }
  }

  /**
   * Before the server ends: stop its own running fleet run, also one that is
   * being started right now. Runs started in the MApper window are not in
   * `runs`, so they are never touched.
   */
  close(): Promise<void> {
    this.closing ??= (async () => {
      const running = [...this.runs.values()].filter((r) => r.state === 'running').map((r) => r.taskId)
      const starting = await this.starting?.catch(() => undefined)
      if (starting && !running.includes(starting)) running.push(starting)
      await Promise.all(running.map((id) => this.cancel(id).catch(() => undefined)))
    })()
    return this.closing
  }
}

const activeRun = (which: string) => new MapperError('fleet_run_active',
  `A fleet run is already active: ${which}. Only one can run at a time. Wait for it with get_fleet_run, or stop it with get_fleet_run and stop set to true.`)
