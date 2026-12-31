/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

/** Which project is open, and the rule that an answer belongs to exactly one. */
import type { Request } from './api.ts'
import { isRecord, MapperError, PROJECT_CHANGED } from './messages.ts'

/**
 * ecoinvent has not said whether results may go to an AI service. Until it
 * does, only the demo project (synthetic data) may be read. Change this in a
 * reviewed pull request; it is not a setting on purpose.
 */
export const ALLOW_ECOINVENT_PROJECTS: boolean = false

export interface OpenProject {
  name: string
  demo: boolean
}

export async function openProject(request: Request): Promise<OpenProject> {
  const status = await request('GET /api/demo/status')
  if (!isRecord(status) || typeof status.current_project !== 'string') {
    throw new MapperError('failed', 'MApper did not say which project is open. Restart MApper and try again.')
  }
  return { name: status.current_project, demo: status.is_demo_active === true }
}

export function refuseUnlessAllowed(project: OpenProject): void {
  if (project.demo || ALLOW_ECOINVENT_PROJECTS) return
  throw new MapperError('not_demo',
    'For now this connector works only with the MApper demo project. Other projects may hold ecoinvent data, '
    + 'and ecoinvent has not yet confirmed that results based on it may be sent to an AI service. '
    + 'The user can open the demo project in MApper.')
}

/**
 * Run `work` for the open project and give its answer only if the same project
 * is still open afterwards. MApper 0.6.0 refuses a project change during a
 * calculation; the check at the end covers older versions.
 */
export async function inOpenProject<T>(request: Request, work: (project: OpenProject) => Promise<T>): Promise<T> {
  const before = await openProject(request)
  refuseUnlessAllowed(before)
  const answer = await work(before)
  const after = await openProject(request)
  if (after.name !== before.name) throw new MapperError('project_changed', PROJECT_CHANGED)
  return answer
}
