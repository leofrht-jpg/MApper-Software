/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/** The only way this server talks to MApper: one request function, a fixed list. */
import http from 'node:http'
import { explainHttpError, MapperError, type ErrorKind } from './messages.ts'

/**
 * Every method and path pair the server may send. Never add:
 * - POST /projects/switch: it creates a project on a misspelled name;
 * - POST /dsm/systems/{id}/simulate: it overwrites the saved results;
 * - a calculation route that does not check X-Mapper-Project (Monte Carlo,
 *   contribution analysis, stock simulation) before that route checks it.
 */
const ROUTES = [
  'GET /api/health',
  'GET /api/demo/status',
  'GET /api/bom/archetypes',
  'GET /api/bom/archetypes/{id}',
  'GET /api/methods',
  'GET /api/plca/databases',
  'GET /api/parameters/table',
  'GET /api/dsm/systems',
  'GET /api/dsm/systems/{id}/scenarios',
  'GET /api/impact/results/{id}',
  'GET /api/aesa/configurations',
  'GET /api/aesa/sessions',
  'GET /api/aesa/sessions/{id}',
  'GET /openapi.json',
  'POST /api/lca/calculate-archetype',
  'POST /api/lca/calculate-multi-product',
  'POST /api/impact/calculate',
  'POST /api/aesa/compute',
  'POST /api/tasks/{id}/cancel',
] as const
export type Route = (typeof ROUTES)[number]
export const ALLOWED_ROUTES: ReadonlySet<string> = new Set(ROUTES)

/** Ids that would reach another route: GET /bom/archetypes/export-all. */
const RESERVED_IDS = new Set(['export-all'])

export interface RequestOptions {
  id?: string
  body?: unknown
  /** Sent as X-Mapper-Project: MApper refuses a calculation on another project. */
  project?: string
}

export type Request = (route: Route, options?: RequestOptions) => Promise<unknown>

export interface ApiOptions {
  port?: number
  readTimeoutMs?: number
  calculationTimeoutMs?: number
}

export function pathFor(route: string, id?: string): { method: string; path: string } {
  if (!ALLOWED_ROUTES.has(route)) throw new Error(`Request not allowed: ${route}`)
  const [method, template] = route.split(' ') as [string, string]
  if (!template.includes('{id}')) {
    if (id !== undefined) throw new Error(`${route} takes no id`)
    return { method, path: template }
  }
  if (!id || id === '.' || id.includes('..') || /[/\\\u0000-\u001f]/.test(id) || RESERVED_IDS.has(id)) {
    throw new MapperError('invalid_id', 'That id is not valid. Use an id returned by one of the list tools.')
  }
  return { method, path: template.replace('{id}', () => encodeURIComponent(id)) }
}

export function createRequest(options: ApiOptions = {}): Request {
  const { port = 8765, readTimeoutMs = 60_000, calculationTimeoutMs = 30 * 60_000 } = options

  return async (route, { id, body, project } = {}) => {
    const { method, path } = pathFor(route, id)
    const calculates = method === 'POST' && !path.endsWith('/cancel')
    const headers: Record<string, string> = { Accept: 'application/json' }
    const payload = body === undefined ? undefined : Buffer.from(JSON.stringify(body))
    if (payload) {
      headers['Content-Type'] = 'application/json'
      headers['Content-Length'] = String(payload.length)
    }
    // A header holds Latin-1 only. For any other name the check before and after
    // the calculation (project.ts) is the one that counts.
    if (project !== undefined && /^[\x20-\x7e\xa0-\xff]*$/.test(project)) headers['X-Mapper-Project'] = project

    // node:http and not fetch: fetch gives up after five minutes without a
    // response, and a calculation can take longer.
    const { status, text } = await send(
      { host: '127.0.0.1', port, method, path, headers, agent: false }, payload,
      calculates ? calculationTimeoutMs : readTimeoutMs, calculates)
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      parsed = undefined
    }
    if (status !== 200) throw explainHttpError(status, parsed)
    if (parsed === undefined) {
      throw new MapperError('failed', 'The program on MApper\'s port gave an answer that is not from MApper.')
    }
    return parsed
  }
}

function send(
  options: http.RequestOptions, payload: Buffer | undefined, timeoutMs: number, calculates: boolean,
): Promise<{ status: number; text: string }> {
  return new Promise((resolve, reject) => {
    const fail = (kind: ErrorKind, message: string) => {
      clearTimeout(timer)
      reject(new MapperError(kind, message))
      req.destroy()
    }
    const lost = (err: NodeJS.ErrnoException) => {
      if (err.code === 'ECONNREFUSED') fail('closed', 'Open MApper first.')
      else fail('closed', 'MApper closed or stopped answering during the request. Open MApper first, then try again.')
    }
    const req = http.request(options, (res) => {
      const chunks: Buffer[] = []
      res.on('data', (c: Buffer) => chunks.push(c))
      res.on('error', lost)
      res.on('end', () => {
        clearTimeout(timer)
        resolve({ status: res.statusCode ?? 0, text: Buffer.concat(chunks).toString('utf8') })
      })
    })
    const timer = setTimeout(() => fail('timeout', calculates
      ? 'MApper did not finish in time. The calculation may still be running in MApper. It was not started again.'
      : 'MApper did not answer in time. It may be busy; try again later.'), timeoutMs)
    req.on('error', lost)
    req.end(payload)
  })
}
