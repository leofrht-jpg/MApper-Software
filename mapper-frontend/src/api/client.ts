/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { recordComputation } from '../stores/carbonStore'
import { exportName, serverFilename, templateName } from '../utils/exportName'
import { downloadBlob } from '../utils/download'

// Backend origin. Standalone web dev defaults to localhost:8000 (unchanged —
// `npm run dev` sets no env). The packaged desktop (Tauri) build sets
// VITE_API_BASE to the sidecar origin (http://127.0.0.1:8765) at build time, so
// the same code drives both. WS base is derived by swapping the scheme.
// `__API_ORIGIN_DEFAULT__` is baked in per build mode by vite.config.ts —
// :8765 for `--mode desktop` (the sidecar serves the SPA same-origin), :8000
// for dev. It replaces a hardcoded dev-origin fallback that made a desktop
// build with no VITE_API_BASE silently ship pointing at the dev port: the build
// succeeded, and the packaged app then called a port nothing was listening on,
// so every request failed and the UI came up empty. VITE_API_BASE still wins
// when set.
const API_ORIGIN = (import.meta.env.VITE_API_BASE ?? __API_ORIGIN_DEFAULT__).replace(/\/$/, '')
const API_BASE = `${API_ORIGIN}/api`
const WS_BASE = `${API_ORIGIN.replace(/^http/, 'ws')}/api`

// ── Phase 0 ──────────────────────────────────────────────────────────────────

export interface HealthResponse {
  status: string
  brightway2_version: string
  current_project: string
}

export interface ProjectResponse {
  name: string
  is_current: boolean
}

export interface DatabaseResponse {
  name: string
  records: number
  modified: string | null
  is_prospective?: boolean
  prospective_meta?: {
    base_db?: string
    iam?: string
    ssp?: string
    year?: number | null
    years?: number[]
    mode?: 'separate' | 'superstructure'
    sdf_path?: string | null
    created_at?: string
  } | null
}

// ── Phase 1A: Activities ──────────────────────────────────────────────────────

export interface ActivitySummary {
  key: string
  code: string
  name: string
  location: string
  unit: string
  product: string
  database: string
  /** Biosphere flows only: the compartment. Empty/absent for technosphere. */
  categories?: string[]
}

export interface ActivityPage {
  items: ActivitySummary[]
  total: number
  offset: number
  limit: number
}

export interface ActivityDistinctValues {
  locations: string[]
  units: string[]
}

export type ActivitySortBy = 'name_asc' | 'name_desc' | 'location_asc' | 'unit_asc' | 'relevance'

export interface ActivityExportDetail {
  database: string
  code: string
  name: string
  reference_product: string
  location: string
  unit: string
  classifications: string
  comment: string
  production_amount: number
  technosphere_count: number
  biosphere_count: number
  activity_type: string
}

export interface ExchangeDetail {
  input_key: string
  input_name: string
  input_location: string
  input_categories?: string[]
  input_unit: string
  input_database: string
  amount: number
  type: string
}

export interface ActivityDetail {
  key: string
  code: string
  name: string
  location: string
  unit: string
  product: string
  database: string
  categories?: string[]
  exchanges: ExchangeDetail[]
  metadata: Record<string, string>
}

export interface MethodIndicator {
  indicator: string
  tuple: string[]
}

export interface MethodCategory {
  category: string
  indicators: MethodIndicator[]
}

export interface MethodFamily {
  family: string
  categories: MethodCategory[]
}

// ── Phase 1B: Ecoinvent ───────────────────────────────────────────────────────

export interface ValidateCredentialsResponse {
  valid: boolean
  versions: string[]
  message: string
}

export interface TaskStartedResponse {
  task_id: string
  status: string
}

export interface TaskProgressMessage {
  step: string
  progress: number
  /** The last progress line. */
  message: string
  /** Why the task failed; only present on a failed task. */
  error?: string
}

/** A task as GET /tasks/{id} returns it: the progress payload plus its status. */
export interface TaskState extends TaskProgressMessage {
  task_id: string
  status: 'pending' | 'running' | 'done' | 'error' | 'cancelled'
}

/** Poll a task's state; null when the backend does not know the id (it restarted, or it never existed). */
export async function getTaskState(taskId: string): Promise<TaskState | null> {
  const res = await fetch(`${API_BASE}/tasks/${encodeURIComponent(taskId)}`, _withProjectHeader())
  if (res.status === 404) return null
  if (!res.ok) throw new HttpError(res.status, await res.text())
  return res.json()
}

// ── Phase 1C: LCA ─────────────────────────────────────────────────────────────

export interface LCAResult {
  task_id: string
  method: string[]
  functional_unit_name: string
  functional_unit_amount: number
  score: number
  unit: string
  calculated_at: string
}

export interface ContributionItem {
  activity_name: string
  activity_key: string
  location: string
  amount: number
  unit: string
  percentage: number
}

export interface ContributionsResponse {
  items: ContributionItem[]
  rest_amount: number
  rest_percentage: number
}

export interface SankeyNode {
  id: string
  name: string
  location: string
}

export interface SankeyLink {
  source: string
  target: string
  value: number
}

export interface SankeyData {
  nodes: SankeyNode[]
  links: SankeyLink[]
  /** Total nodes the cycle-safe BFS discovered (pre-truncation). */
  total_nodes_discovered?: number
  /** True when ``total_nodes_discovered > max_nodes`` and the response was
   *  pruned (best-first by edge value from the root). */
  truncated?: boolean
}

// ── Phase 2A: DSM ─────────────────────────────────────────────────────────────

export interface TimeHorizon {
  start_year: number
  end_year: number
}

export interface DimensionDef {
  name: string
  display_name: string
  labels: string[]
  is_age?: boolean
}

export interface SystemDefinition {
  id?: string | null
  name: string
  description?: string | null
  time_horizon: TimeHorizon
  dimensions: DimensionDef[]
  created_at?: string | null
  unit_name?: string
}

export interface SystemSummary {
  id: string
  name: string
  description: string | null
  time_horizon: TimeHorizon
  dimension_count: number
  cohort_count: number
  created_at: string
}

export interface CustomSurvivalPoint {
  age: number
  survival_rate: number
}

export interface SurvivalConfig {
  dimension_filters: Record<string, string>
  method: 'weibull' | 'custom'
  weibull_shape?: number | null
  weibull_scale?: number | null
  custom_curve?: CustomSurvivalPoint[] | null
}

export interface InflowData {
  year: number
  counts: Record<string, number>
}

export type DSMMode = 'manual' | 'survival_inflow' | 'survival_stock'

export interface ModeConfig {
  dimension_filters: Record<string, string>
  mode: DSMMode
}

export interface StockTargetData {
  year: number
  counts: Record<string, number>
}

export interface OutflowData {
  year: number
  counts: Record<string, number>
  cohort_age_counts: Record<string, number>
}

export type ScalingTarget = 'inflows' | 'stock_targets' | 'outflows'

export interface DSMScalingRule {
  id: string
  dimension_filters: Record<string, string>
  applies_to: ScalingTarget
  expression: string
  description?: string | null
}

export interface DSMScalingRuleList {
  rules: DSMScalingRule[]
}

export interface DSMScenario {
  id: string
  name: string
  description?: string | null
  is_base: boolean
  initial_stock?: Record<string, number> | null
  inflows?: InflowData[] | null
  stock_targets?: StockTargetData[] | null
  outflows?: OutflowData[] | null
  mode_configs?: ModeConfig[] | null
  scaling_rules?: DSMScalingRule[] | null
  created_at?: string | null
  updated_at?: string | null
}

export interface DSMSystemState {
  system_id: string
  survival_configs: SurvivalConfig[]
  integer_units: boolean
  scenarios: DSMScenario[]
  active_scenario_id: string | null
}

export interface ScenarioList {
  scenarios: DSMScenario[]
  active_scenario_id: string | null
}

export interface ScenarioCreateBody {
  id?: string
  name: string
  description?: string | null
  copy_from?: string | null
}

export interface ScenarioUpdateBody {
  name?: string | null
  description?: string | null
  clear_slots?: string[]
}

export interface YearResult {
  year: number
  stock: Record<string, number>
  stock_by_age: Record<string, Record<string, number>>
  inflow: Record<string, number>
  outflow: Record<string, number>
  outflow_by_age: Record<string, Record<string, number>>
  natural_outflow: Record<string, number>
  forced_retirement: Record<string, number>
  forced_retirement_by_age: Record<string, Record<string, number>>
  manual_outflow: Record<string, number>
}

export interface SimulationSummary {
  total_stock_start: number
  total_stock_end: number
  total_inflows: number
  total_outflows: number
  warnings: string[]
}

export interface SimulationResult {
  system_id: string
  years: YearResult[]
  summary: SimulationSummary
  compute_metrics?: ComputeMetrics | null
}

export interface MultiScenarioSimulationResult {
  system_id: string
  scenarios: Record<string, SimulationResult>
  warnings: string[]
}

export interface StockUploadResult {
  rows_parsed: number
  cohorts_found: number
  total_items: number
}

export interface InflowUploadResult {
  years_parsed: number
  rows_parsed: number
  total_inflows: number
}

export interface StockTargetUploadResult {
  years_parsed: number
  rows_parsed: number
  total_targets: number
}

export interface OutflowUploadResult {
  years_parsed: number
  rows_parsed: number
  total_outflows: number
  cohort_specific: boolean
}

export interface SurvivalPreviewPoint {
  age: number
  survival_rate: number
  hazard_rate: number
}

// ── Phase 2B: BOM / Archetype / DSM × LCA ────────────────────────────────────

export interface EcoinventLink {
  database: string
  code: string
  name: string
  location?: string
  unit?: string
  reference_product?: string
}

export interface QuantityMilestone {
  year: number
  quantity: number
}

export interface MaterialEvolution {
  method: 'fixed' | 'learning_rate' | 'rebound_effect' | 'milestones'
  learning_rate?: number | null
  rebound_rate?: number | null
  milestones?: QuantityMilestone[] | null
  base_year: number
  applies_to_stages?: string[] | null
}

/** Which year a fleet run resolves a row or parameter at: the simulation
 *  year (calendar) or the unit's build year (vintage). */
export type TimeBasis = 'calendar' | 'vintage'

export interface BOMNode {
  id?: string | null
  name: string
  node_type: 'component' | 'material'
  quantity: number
  quantity_expression?: string | null
  unit: string
  scope?: 'inflows' | 'stock' | 'outflows' | null
  is_annual?: boolean
  children?: BOMNode[] | null
  ecoinvent_activity?: EcoinventLink | null
  evolution?: MaterialEvolution | null
  // Opt-in named global levers (parameter names, e.g. "p_bp") that multiply
  // this node's per-year quantity after the MaterialEvolution factor (Phase 3).
  global_levers?: string[] | null
  /** Per-row Monte Carlo pedigree. null → unscored, contributing no foreground
   *  variance. Never set on a row with a quantity_expression: that row inherits
   *  its uncertainty from the parameters in the expression. */
  uncertainty?: RowUncertainty | null
  /** Free-text provenance for this row. Never computed from; round-trips
   *  through the BOM workbook's `Description` column. */
  description?: string | null
  /** Fleet time basis for this subtree; null/absent inherits (nearest
   *  ancestor, else the stage default). */
  time_basis?: TimeBasis | null
  validation_status?: 'ok' | 'warning' | 'error'
  validation_message?: string | null
}

export interface ArchetypeTimelineRow {
  node_id: string
  name: string
  unit: string
  path: string[]
  quantities: Record<number, number>
  has_evolution: boolean
}

export interface ArchetypeTimeline {
  archetype_id: string
  years: number[]
  rows: ArchetypeTimelineRow[]
  total_mass_by_year: Record<number, number>
}

export interface TimelineCompareRow {
  node_id: string
  name: string
  path: string[]
  unit: string
  year_start: number
  year_end: number
  quantity_start: number
  quantity_end: number
  delta: number
  delta_pct: number | null
  has_evolution: boolean
}

export interface TimelineCompareResult {
  archetype_id: string
  year_start: number
  year_end: number
  rows: TimelineCompareRow[]
  total_mass_start: number
  total_mass_end: number
}

/** A reference from one archetype to another: the child's whole BOM, scaled by `quantity`. */
export interface ArchetypeInclude {
  archetype_id: string
  quantity: number
  quantity_expression?: string | null
}

export interface Archetype {
  id?: string | null
  name: string
  description?: string | null
  category?: string | null
  folder?: string | null
  bom: BOMNode[]
  /** Composition references. Absent on an older server. A save that omits this
   *  keeps the stored list; send the list (even empty) only to change it. */
  includes?: ArchetypeInclude[]
  created_at?: string | null
  updated_at?: string | null
  validation_report?: ValidationReport | null
}

export interface ArchetypeSummary {
  id: string
  name: string
  description: string | null
  category: string | null
  folder: string | null
  material_count: number
  unlinked_count: number
  stages: string[]
  /** stage name → declared basis. null/absent = UNDECLARED (multiplier 1).
   *  This decides the multiplier. */
  stage_basis?: Record<string, 'per_unit' | 'per_year' | null>
  /** stage name → stage-root node id, for declaring basis in-app. */
  stage_ids?: Record<string, string>
  /** stage name → scope-derived SUGGESTION. A hint only; never a multiplier. */
  stage_annual: Record<string, boolean>
  created_at: string
  updated_at: string
  validation_error_rows?: number
  validation_warning_rows?: number
  /** Composition: archetypes this one includes, archetypes that include it, and
   *  how many of its includes name an archetype that no longer exists. */
  includes_count?: number
  included_by_count?: number
  dangling_includes?: number
  /** Materials whose quantity changes over time, included archetypes too. */
  evolving_materials?: number
}

export interface FlattenedMaterial {
  node_id: string
  name: string
  quantity: number
  unit: string
  ecoinvent_activity?: EcoinventLink | null
  path: string[]
}

export interface FlattenedBOM {
  archetype_id: string
  materials: FlattenedMaterial[]
  total_mass_kg: number
  unlinked_count: number
}

export interface ArchetypeLCAResult {
  archetype_id: string
  method: string[]
  score: number
  unit: string
  amount: number
  impact_by_material: Record<string, number>
}

export interface CohortMappingEntry {
  cohort_key: string
  archetype_id: string
  scaling_factor: number
}

export interface CohortMapping {
  mfa_system_id: string
  mappings: CohortMappingEntry[]
  // Patch 4AK — per-row color overrides keyed by cohort_key.
  row_colors?: Record<string, string>
}

export interface CohortMappingResult {
  mapped_cohorts: number
  unmapped_cohorts: string[]
  invalid_cohorts: string[]
  invalid_archetypes: string[]
  // Patch 4AK — surfaced separately from invalid_cohorts/archetypes so
  // the upload UI can distinguish "the row didn't import" from "the row
  // imported but its color was rejected."
  invalid_row_colors?: string[]
}

export interface DSMLCAYearResult {
  year: number
  total_impact: number
  impact_by_cohort: Record<string, number>
  impact_by_material: Record<string, number>
  count_by_cohort?: Record<string, number>
  unit: string
}

export interface DSMLCASummary {
  total_impact: number
  peak_year: number
  peak_impact: number
}

export interface DSMLCAResult {
  mfa_system_id: string
  method: string[]
  method_label?: string
  scope: 'inflows' | 'outflows' | 'stock' | 'all'
  unit: string
  years: DSMLCAYearResult[]
  summary: DSMLCASummary
  stages_included?: string[]
}

export interface DSMLCABatchResult {
  /** Known limits of the methods and databases used. Absent on results from before 0.5.7. */
  known_limits?: KnownLimit[] | null
  /** Indicators this result cannot speak for (a PARTIAL authored activity with no
   *  characterised flow for that method). Absent on results stored before step 4. */
  coverage_gaps?: CoverageGap[] | null
  results: DSMLCAResult[]
  methods_calculated: number
  year_start?: number | null
  year_end?: number | null
  warnings?: string[]
  compute_metrics?: ComputeMetrics | null
}

// ── Subsystems (coupled product populations) ─────────────────────────────────

export interface DependencyRule {
  id: string
  dependent_archetype_id: string
  driver_filter: Record<string, string[]>
  expression: string
  description?: string | null
}

export interface SubsystemCohortMapping {
  archetype_id: string
  scaling_factor: number
  // Optional per-cohort chart color, `#rrggbb`. null/absent → app default color.
  color?: string | null
}

export interface Subsystem {
  id: string
  name: string
  type: 'primary' | 'dependent'
  dimensions: DimensionDef[]
  depends_on?: string | null
  dependency_rules: DependencyRule[]
  mode?: 'rules' | 'manual'
  manual_inflows?: Record<string, Record<string, number>>
  manual_outflows?: Record<string, Record<string, number>>
  initial_stock?: Record<string, number>
  cohort_mappings?: Record<string, SubsystemCohortMapping>
  unit_name?: string
  integer_units?: boolean
}

export interface SubsystemInitialStockUploadResult {
  archetypes_found: number
  total_items: number
  rows_parsed: number
}

export interface SubsystemSummary {
  id: string
  name: string
  type: 'primary' | 'dependent'
  dimension_count: number
  archetype_count: number
  rule_count: number
  depends_on?: string | null
}

export interface SubsystemList {
  subsystems: Subsystem[]
}

export interface RuleValidationResult {
  ok: boolean
  errors: string[]
}

export interface SubsystemComputeAllResponse {
  subsystem_results: Record<string, SimulationResult>
}

// ── HTTP helpers ──────────────────────────────────────────────────────────────

export class HttpError extends Error {
  status: number
  detail: string
  constructor(status: number, detail: string) {
    super(detail || `HTTP ${status}`)
    this.name = 'HttpError'
    this.status = status
    this.detail = detail
  }
}

/** A refusal whose FastAPI `detail` is an object with an `error` code: the UI keys on
 * `code`, never on the message text, and reads the other fields (database, archetypes). */
export class CodedHttpError extends HttpError {
  code: string
  data: Record<string, unknown>
  constructor(status: number, code: string, message: string, data: Record<string, unknown>) {
    super(status, message)
    this.name = 'CodedHttpError'
    this.code = code
    this.data = data
  }
}

/** POST/DELETE that keeps a structured refusal: `CodedHttpError` when `detail.error` is a
 * code, `HttpError` with a never-empty message otherwise. */
async function requestCoded<T>(path: string, options: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, _withProjectHeader(options))
  if (res.ok) return res.json()
  const body = await res.text()
  _projectRefusal(res.status, body)
  try {
    const detail = JSON.parse(body)?.detail
    if (detail && typeof detail === 'object' && !Array.isArray(detail) && typeof detail.error === 'string') {
      throw new CodedHttpError(res.status, detail.error, String(detail.message || detail.error), detail)
    }
  } catch (e) {
    if (e instanceof CodedHttpError) throw e
  }
  throw new HttpError(res.status, _extractDetail(body) || `Request failed (HTTP ${res.status} ${res.statusText})`)
}

function _extractDetail(body: string): string {
  // FastAPI returns JSON like {"detail": "..."}; pull out the message so
  // callers don't surface a raw JSON blob to the UI.
  const trimmed = (body || '').trim()
  if (!trimmed.startsWith('{')) return trimmed
  try {
    const parsed = JSON.parse(trimmed)
    if (typeof parsed?.detail === 'string') return parsed.detail
    if (Array.isArray(parsed?.detail)) {
      return parsed.detail.map((d: { msg?: string }) => d?.msg ?? '').filter(Boolean).join('; ')
    }
  } catch {
    // fall through
  }
  return trimmed
}

// Patch X1+++ — project-state-desync guard. Every request includes
// the client's expected project as ``X-Mapper-Project`` so the
// backend can 409 on mismatch (avoids silent misrouting of writes
// when bw2data.projects.current and the frontend's currentProject
// drift). When ``currentProject`` is null (cold app boot, before
// fetchProjects()), the header is omitted and the backend skips
// validation. The 409 handler below auto-triggers a project re-sync.
let _expectedProjectProvider: () => string | null = () => null
let _onProjectMismatch: ((detail: string) => void) | null = null

export function configureProjectGuard(
  expectedProjectProvider: () => string | null,
  onMismatch: (detail: string) => void,
): void {
  _expectedProjectProvider = expectedProjectProvider
  _onProjectMismatch = onMismatch
}

/** The message of a refusal about the open project, to show instead of the raw JSON
 *  answer. Null for any other failure.
 *  - `project_state_mismatch`: the backend is on another project, so this also starts the re-sync.
 *  - `project_busy`: a calculation, a database job or a project change is running. The open
 *    project is still the right one: no re-sync, which would drop the results on screen. */
function _projectRefusal(status: number, body: string): string | null {
  if (status !== 409) return null
  const mismatch = body.includes('project_state_mismatch')
  if (!mismatch && !body.includes('project_busy')) return null
  let message = _extractDetail(body)
  try {
    const m = JSON.parse(body)?.detail?.message
    if (typeof m === 'string' && m) message = m
  } catch {
    // not JSON: keep the text as it came
  }
  if (mismatch) _onProjectMismatch?.(message)
  return message
}

/** The same refusal as an error that keeps its code, for a screen that shows it differently
 *  from a failure (see `isProjectRefusal`). */
function _projectRefusalError(status: number, body: string): CodedHttpError | null {
  const message = _projectRefusal(status, body)
  if (message === null) return null
  const code = body.includes('project_state_mismatch') ? 'project_state_mismatch' : 'project_busy'
  return new CodedHttpError(status, code, message, {})
}

/** True when a request was refused because of the open project: nothing was started, and the
 *  message is a sentence for the user. */
export function isProjectRefusal(e: unknown): boolean {
  return e instanceof CodedHttpError && (e.code === 'project_busy' || e.code === 'project_state_mismatch')
}

function _withProjectHeader(options?: RequestInit): RequestInit {
  // `cache: 'no-store'` is load-bearing, not a nicety. The API serves dynamic
  // data with NO cache directives, and read/write live on different URLs (e.g.
  // GET …/cohort-mappings vs POST …/cohort-mappings/upload). So after a mutation,
  // a webview/browser can serve the GET from its HTTP cache and the UI freezes on
  // stale data (the cohort-mapping upload "table doesn't update" bug). Forcing
  // no-store on every API request defeats that whole stale-read class at the
  // source. Caller-supplied `cache` (none today) still wins via the spread.
  const base: RequestInit = { cache: 'no-store', ...(options ?? {}) }
  const headers = new Headers(options?.headers || {})
  let touched = false

  // A STRING body from this client is always JSON, and `fetch` sends no
  // Content-Type for one unless asked. Starlette then hands FastAPI the raw
  // text, and every model-bodied route answers 422 model_attributes_type
  // ("Input should be a valid dictionary or object to extract fields from")
  // with the JSON *as a string* in the error — which reads like a schema bug,
  // not a missing header. That is what the five authored-database routes hit.
  //
  // Set here rather than at each call site because this is the one place the
  // client builds headers. The `typeof === 'string'` test is load-bearing: a
  // FormData body MUST be left alone so the browser can set the multipart
  // boundary, and a caller that sets its own Content-Type still wins.
  if (typeof base.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
    touched = true
  }

  const expected = _expectedProjectProvider()
  if (expected) {
    headers.set('X-Mapper-Project', expected)
    touched = true
  }
  // Untouched requests keep their original options object, so a caller that
  // passed no headers still gets none.
  return touched ? { ...base, headers } : base
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, _withProjectHeader(options))
  if (!res.ok) {
    const body = await res.text()
    throw _projectRefusalError(res.status, body) ?? new HttpError(res.status, _extractDetail(body))
  }
  return res.json()
}

// Patch 5AM — a network-level error is the browser's `fetch` rejection
// (`TypeError: Failed to fetch` in Chromium, "NetworkError…" in Firefox,
// "Load failed" in Safari) — typically the backend connection wasn't ready yet
// (cleared by a refresh). An `HttpError` (4xx/5xx) is a REAL server response and
// is never transient.
export function isTransientNetworkError(err: unknown): boolean {
  if (err instanceof HttpError) return false
  if (err instanceof TypeError) return true
  const msg = err instanceof Error ? err.message : String(err)
  return /failed to fetch|networkerror|network error|load failed/i.test(msg)
}

// Retry a fetch-bearing call ONLY on a transient network error, with a small
// bounded backoff. Genuine HTTP errors rethrow immediately so the caller can
// surface them (e.g. the AESA config-load banner). Opt-in per caller — the
// global `request()` is intentionally NOT wrapped, so this doesn't change other
// tabs' behaviour or mask real endpoint failures.
export async function withTransientRetry<T>(
  fn: () => Promise<T>,
  { attempts = 3, baseDelayMs = 200 }: { attempts?: number; baseDelayMs?: number } = {},
): Promise<T> {
  let lastErr: unknown
  for (let i = 0; i < attempts; i++) {
    try {
      return await fn()
    } catch (e) {
      lastErr = e
      if (!isTransientNetworkError(e) || i === attempts - 1) throw e
      await new Promise((resolve) => setTimeout(resolve, baseDelayMs * (i + 1)))
    }
  }
  throw lastErr
}

// ── Universal task cancellation ─────────────────────────────────────────────
// Cancels any registered long-running task. Backend returns 200 on success
// with ``{cancelled: true, task_id}``; 404 if the server has no such task.
//
// A 404 is NOT proof the task finished. Until 0.3.1 the route was mounted at
// /api/api/tasks/... and EVERY cancel was a 404, which callers read as
// "finished" -- so every Stop button silently did nothing. A caller that gets
// null while its task is still running must say Stop failed and keep waiting
// for the task's own terminal frame, never drop to idle on its own.
export const CANCEL_NOT_FOUND_MESSAGE =
  'Stop did not reach the calculation: the server has no record of this task. '
  + 'It may be just finishing; if it keeps running, try Stop again.'

export interface CancelTaskResponse {
  cancelled: true
  task_id: string
}

export async function cancelTask(taskId: string): Promise<CancelTaskResponse | null> {
  const res = await fetch(`${API_BASE}/tasks/${encodeURIComponent(taskId)}/cancel`, _withProjectHeader({ method: 'POST' }))
  if (res.status === 404) return null
  if (!res.ok) throw new HttpError(res.status, await res.text())
  return res.json()
}

async function uploadFile<T>(path: string, file: File): Promise<T> {
  const form = new FormData()
  form.append('file', file)
  // Patch X1+++ — propagate the project guard header on file uploads
  // too (FormData bodies bypass the request() wrapper).
  const res = await fetch(`${API_BASE}${path}`, _withProjectHeader({ method: 'POST', body: form }))
  if (!res.ok) throw await _transferError(res)
  return res.json()
}

/** The error of a failed file upload or download: a refusal about the project in plain
 *  words, any other answer as it came. */
async function _transferError(res: Response): Promise<Error> {
  const body = await res.text()
  return new Error(_projectRefusal(res.status, body) ?? (body || `HTTP ${res.status}`))
}

/**
 * Save a file the backend produced, under the name the backend sent.
 *
 * The backend names every file it produces (`mapper/core/export_names.py`), so
 * the frontend never builds a second name for it: the `DEMO_` prefix and the
 * run's parameters are in the server's name and were lost when a
 * frontend-built name won. `fallback` is used only if the header is missing.
 */
export async function saveResponse(res: Response, fallback: string): Promise<string> {
  const name = serverFilename(res, fallback)
  downloadBlob(await res.blob(), name)
  return name
}

export async function downloadCSV(path: string, fallback: string): Promise<void> {
  // Send X-Mapper-Project so project-scoped endpoints (e.g. the subsystem
  // stock template on the subsystems router) resolve against the client's
  // declared project even if the backend's bw2 current project drifted.
  const res = await fetch(`${API_BASE}${path}`, _withProjectHeader({ method: 'POST' }))
  if (!res.ok) throw await _transferError(res)
  await saveResponse(res, fallback)
}

// ── Phase 0 functions ─────────────────────────────────────────────────────────

export async function getHealth(): Promise<HealthResponse> {
  return request<HealthResponse>('/health')
}

export async function getProjects(): Promise<ProjectResponse[]> {
  return request<ProjectResponse[]>('/projects')
}

export async function switchProject(name: string): Promise<ProjectResponse> {
  return request<ProjectResponse>('/projects/switch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
}

export async function createProject(name: string): Promise<ProjectResponse> {
  return request<ProjectResponse>('/projects/create', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
}

export async function duplicateProject(sourceName: string, newName: string): Promise<ProjectResponse> {
  return request<ProjectResponse>('/projects/duplicate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source_name: sourceName, new_name: newName }),
  })
}

export type UsePhaseBasis = 'life_cycle' | 'one_year'

export interface ProjectSettings {
  /** Supplies the DEFAULT basis for Use Phase and Maintenance only. A
   *  per-stage declaration still overrides it. */
  use_phase_basis: UsePhaseBasis
}

export async function getProjectSettings(): Promise<ProjectSettings> {
  return request<ProjectSettings>('/project-settings')
}

export async function saveProjectSettings(s: ProjectSettings): Promise<ProjectSettings> {
  return request<ProjectSettings>('/project-settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(s),
  })
}

export async function renameProject(name: string, newName: string): Promise<ProjectResponse> {
  return request<ProjectResponse>('/projects/rename', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, new_name: newName }),
  })
}

export async function deleteProject(name: string): Promise<{ deleted: boolean; current_project: string }> {
  return request<{ deleted: boolean; current_project: string }>(
    `/projects/${encodeURIComponent(name)}`,
    { method: 'DELETE' },
  )
}

export type ProjectExportMode = 'modelling' | 'full'

/** Export a project.
 *
 * `modelling` is the DEFAULT: it carries MApper's own modelling only, which is
 * shareable. `full` additionally bundles the bw2 project directory, which
 * contains LICENSED ecoinvent content and is not redistributable — the server
 * marks that in both the manifest and the filename.
 */
export async function exportProject(
  name: string, mode: ProjectExportMode = 'modelling',
): Promise<void> {
  const res = await fetch(`${API_BASE}/projects/export`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, mode }),
  }))
  if (!res.ok) throw await _transferError(res)
  // The licence marker is in the server's name: `Project_full-LICENSED_...`.
  await saveResponse(res, exportName({
    kind: 'Project', subject: name, params: [mode === 'full' ? 'full-LICENSED' : 'modelling'],
    ext: 'mapperproj.tar.gz',
  }))
}

export async function importProject(file: File): Promise<ProjectResponse> {
  return uploadFile<ProjectResponse>('/projects/import', file)
}

export async function getDatabases(): Promise<DatabaseResponse[]> {
  return request<DatabaseResponse[]>('/databases')
}

// ── Phase 1A functions ────────────────────────────────────────────────────────

export async function getActivities(
  database: string,
  offset = 0,
  limit = 50,
  search?: string,
  opts?: { locations?: string[]; units?: string[]; sortBy?: ActivitySortBy },
  signal?: AbortSignal,
): Promise<ActivityPage> {
  const params = new URLSearchParams({ offset: String(offset), limit: String(limit) })
  if (search) params.set('search', search)
  if (opts?.sortBy) params.set('sort_by', opts.sortBy)
  for (const l of opts?.locations ?? []) params.append('locations', l)
  for (const u of opts?.units ?? []) params.append('units', u)
  return request<ActivityPage>(`/activities/${encodeURIComponent(database)}?${params}`, signal ? { signal } : undefined)
}

/** Who holds the Brightway write lock, who waits, and the background search
 * indexes (GET /brightway/status). Cheap; ask at most once a second. */
export interface BrightwayLockEntry {
  /** The operation's kind: "pLCA generation", "project switch", ... */
  what: string
  /** "writing 2035", or the database a search index is for. */
  detail: string | null
  /** Plain description for messages: "the pLCA generation". */
  description: string
  seconds: number
}

export type SearchIndexStateName = 'pending' | 'building' | 'ready' | 'failed'

export interface SearchIndexState {
  database: string
  state: SearchIndexStateName
  done?: number | null
  total?: number | null
}

export interface BrightwayStatus {
  lock: { holder: BrightwayLockEntry | null; waiting: BrightwayLockEntry[] }
  search_indexes: SearchIndexState[]
}

export async function getBrightwayStatus(): Promise<BrightwayStatus> {
  return request<BrightwayStatus>('/brightway/status')
}

export async function searchAllActivities(
  search: string,
  limit = 50,
  technosphereOnly = false,
): Promise<ActivitySummary[]> {
  const params = new URLSearchParams({ search, limit: String(limit) })
  if (technosphereOnly) params.set('technosphere_only', 'true')
  return request<ActivitySummary[]>(`/activities/search-all?${params}`)
}

export async function getActivityDetail(database: string, code: string): Promise<ActivityDetail> {
  return request<ActivityDetail>(
    `/activities/detail/${encodeURIComponent(database)}/${encodeURIComponent(code)}`,
  )
}

export async function getActivityDistinctValues(database: string): Promise<ActivityDistinctValues> {
  return request<ActivityDistinctValues>(
    `/activities/${encodeURIComponent(database)}/distinct-values`,
  )
}

export async function getActivityExportDetails(
  database: string,
  codes: string[],
): Promise<ActivityExportDetail[]> {
  const res = await fetch(`${API_BASE}/activities/${encodeURIComponent(database)}/export-details`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ codes }),
  }))
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function exportActivitySelection(
  database: string,
  codes: string[],
  format: 'csv' | 'xlsx',
): Promise<void> {
  const res = await fetch(`${API_BASE}/activities/${encodeURIComponent(database)}/export-selection`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ codes, format }),
  }))
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'Activities', subject: database, ext: format }))
}

export async function getMethods(): Promise<MethodFamily[]> {
  return request<MethodFamily[]>('/methods')
}

/** A known limit of a method or a database (backend: core/known_limits.py). */
export interface KnownLimit {
  /** Key of the help registry. */
  code: string
  message: string
  /** The affected indicators, as full method tuples. */
  methods: string[][]
  /** The databases it is about. Empty when it is about the method. */
  databases: string[]
}

export interface AESAKnownLimit extends KnownLimit {
  pb_ids: string[]
}

/** The notices of the open project, with every affected method. */
export async function getKnownLimits(): Promise<KnownLimit[]> {
  return request<KnownLimit[]>('/methods/known-limits')
}

// ── Authored databases (activities defined by biosphere exchanges) ─────────

export type PedigreeScoresInput = Record<string, number>
export type AuthoredScope = 'complete' | 'partial'
export type FloorStatus = 'floored' | 'below_floor_with_reason' | 'unfloored' | 'not_applicable'

/** Where an exchange's uncertainty comes from.
 *  `ecoinvent` (the default, and what every exchange written before this was):
 *  the amount is an emission, so ecoinvent's spread for that flow is the
 *  reference -- its median is the basic variance and the GSD2 floor applies.
 *  `supplied`: the amount is a characterised RESULT whose uncertainty belongs
 *  to whoever produced it (a supplier PCF, an EPD). The author states the
 *  variance and its source, and no floor is checked. */
export type UncertaintyBasis = 'ecoinvent' | 'supplied'

export interface AuthoredExchangeInput {
  flow_database: string
  flow_code: string
  amount: number
  pedigree: PedigreeScoresInput
  basic_variance?: number | null
  basic_variance_reason?: string | null
  floor_reason?: string | null
  /** Default `ecoinvent`. `supplied` asks for MORE than the default (a variance
   *  AND its source), never less -- see UncertaintyBasis. */
  uncertainty_basis?: UncertaintyBasis
}

export interface AuthoredActivityInput {
  name: string
  reference_product?: string | null
  unit: string
  location: string
  comment: string
  scope: AuthoredScope
  scope_note?: string | null
  exchanges: AuthoredExchangeInput[]
  /** PARTIAL only: indicators declared complete (full method tuples). Default: none. */
  complete_indicators?: string[][]
}

export interface AuthoredFlowSnapshot {
  database: string
  code: string
  name: string
  categories: string[]
  unit: string
}

export interface AuthoredExchange {
  flow: AuthoredFlowSnapshot
  amount: number
  pedigree: PedigreeScoresInput
  basic_variance: number
  basic_variance_source: 'ecoinvent_median' | 'user_entered' | 'supplied'
  basic_variance_detail: string
  sigma: number
  gsd2: number
  floor_status: FloorStatus
  floor_gsd2: number | null
  floor_detail: string
  floor_reason: string | null
  /** Absent on exchanges written before the field existed = `ecoinvent`. */
  uncertainty_basis?: UncertaintyBasis
}

export interface AuthoredActivity {
  code: string
  name: string
  reference_product: string
  unit: string
  location: string
  comment: string
  scope: AuthoredScope
  scope_note: string | null
  exchanges: AuthoredExchange[]
  has_unfloored_exchange: boolean
  /** PARTIAL only: indicators the author declared complete. Absent on activities written before the declaration existed = none. */
  complete_indicators?: string[][]
}

export interface AuthoredDatabase {
  name: string
  description: string
  created_at: string
  updated_at: string
  activities: AuthoredActivity[]
}

export interface MaterialisationStatus {
  database: string
  state: 'in_sync' | 'rebuilt' | 'pending' | 'failed'
  detail: string
}

export interface AuthoredDatabaseView {
  database: AuthoredDatabase
  status: MaterialisationStatus
}

/** An indicator a result cannot speak for: a PARTIAL authored activity it used
 *  has no flow characterised by `method`, so its contribution is unknown, not zero. */
export interface CoverageGap {
  method: string[]
  database: string
  code: string
  activity_name: string
  scope_note: string
  /** not_reached: no listed flow is characterised by the indicator.
   *  not_declared: listed flows contribute, but the author has not declared it complete.
   *  Absent on gaps stored before the declaration existed = not_reached. */
  kind?: 'not_reached' | 'not_declared'
}

/** One authored exchange a result used, and where its uncertainty came from.
 *  Carried on the result so a reader comparing GSD2s can see which of them are
 *  ecoinvent-referenced and which are not. Both bases are listed. */
export interface AuthoredUncertainty {
  database: string
  code: string
  activity_name: string
  flow_name: string
  flow_categories: string[]
  basic_variance: number
  gsd2: number
  basis: UncertaintyBasis
  detail: string
}

export interface AESACoverageGap extends CoverageGap {
  pb_id: string
}

export interface ExchangePreview {
  ok: boolean
  exchange: AuthoredExchange | null
  problems: string[]
  // Parallel to `problems`: a machine-readable code per problem (e.g. `below_floor`).
  codes: string[]
}

export async function listAuthoredDatabases(): Promise<AuthoredDatabaseView[]> {
  return request<AuthoredDatabaseView[]>('/authored-databases')
}

export async function createAuthoredDatabase(name: string, description = ''): Promise<AuthoredDatabase> {
  return request<AuthoredDatabase>('/authored-databases', {
    method: 'POST', body: JSON.stringify({ name, description }),
  })
}

export async function deleteAuthoredDatabase(name: string): Promise<{ deleted: string }> {
  return request(`/authored-databases/${encodeURIComponent(name)}`, { method: 'DELETE' })
}

export async function addAuthoredActivity(db: string, body: AuthoredActivityInput): Promise<AuthoredActivity> {
  return request<AuthoredActivity>(`/authored-databases/${encodeURIComponent(db)}/activities`, {
    method: 'POST', body: JSON.stringify(body),
  })
}

export async function updateAuthoredActivity(db: string, code: string, body: AuthoredActivityInput): Promise<AuthoredActivity> {
  return request<AuthoredActivity>(`/authored-databases/${encodeURIComponent(db)}/activities/${code}`, {
    method: 'PUT', body: JSON.stringify(body),
  })
}

export async function deleteAuthoredActivity(db: string, code: string): Promise<{ deleted: string }> {
  return request(`/authored-databases/${encodeURIComponent(db)}/activities/${code}`, { method: 'DELETE' })
}

// ── Authored databases through Excel ─────────────────────────────────────────

/** One finding about the workbook: where it is and what is wrong. */
export interface AuthoredExcelError {
  sheet: string
  row: number | null
  column: string | null
  code: string
  message: string
}

export interface AuthoredExcelPreview {
  database: string | null
  /** The name the file asked for, kept when it was refused, so the dialog can prefill it. */
  requested_name?: string
  description: string
  activities: number
  exchanges: number
  partial: number
  flows_resolved_by_name: number
  resolved_by_name: { row: number; name: string; compartment: string; code: string }[]
  activity_list: { key: string; name: string; scope: string; exchanges: number }[]
}

export interface AuthoredExcelValidation {
  ok: boolean
  errors: AuthoredExcelError[]
  warnings: string[]
  preview: AuthoredExcelPreview
}

export interface AuthoredExcelImportResult {
  database: AuthoredDatabase
  preview: AuthoredExcelPreview
  warnings: string[]
}

async function authoredExcelUpload<T>(path: 'validate' | 'import', file: File, name?: string): Promise<T> {
  const form = new FormData()
  form.append('file', file)
  const qs = name ? `?name=${encodeURIComponent(name)}` : ''
  const res = await fetch(`${API_BASE}/authored-databases/excel/${path}${qs}`, _withProjectHeader({ method: 'POST', body: form }))
  if (!res.ok) {
    const detail = await res.text()
    _projectRefusal(res.status, detail) // re-syncs if needed; the dialog reads the structured answer itself
    throw new HttpError(res.status, detail || `HTTP ${res.status}`)
  }
  return res.json()
}

/** Dry run: every error with sheet, row and column, plus a preview. Writes nothing. */
export const validateAuthoredExcel = (file: File, name?: string) =>
  authoredExcelUpload<AuthoredExcelValidation>('validate', file, name)

/** The real import. All or nothing: the server validates again and refuses on any error. */
export const importAuthoredExcel = (file: File, name?: string) =>
  authoredExcelUpload<AuthoredExcelImportResult>('import', file, name)

async function authoredExcelDownload(path: string, fallback: string): Promise<void> {
  const res = await fetch(`${API_BASE}/authored-databases/${path}`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, fallback)
}

export const downloadAuthoredTemplate = () =>
  authoredExcelDownload('excel/template', templateName('Authored', 'MApper', 'xlsx'))

export const exportAuthoredDatabase = (name: string) =>
  authoredExcelDownload(`${encodeURIComponent(name)}/export`, exportName({ kind: 'Authored', subject: name, ext: 'xlsx' }))

export async function reconcileAuthoredDatabases(): Promise<MaterialisationStatus[]> {
  return request<MaterialisationStatus[]>('/authored-databases/reconcile', { method: 'POST' })
}

/** The structured ``detail`` of a FastAPI error (e.g. ``{problems, codes}`` or
 *  ``{links}``), or null when the detail was a plain string. */
export function structuredErrorDetail(e: unknown): Record<string, unknown> | null {
  if (!(e instanceof HttpError)) return null
  try {
    const parsed = JSON.parse(e.detail)
    const d = parsed?.detail
    return d && typeof d === 'object' && !Array.isArray(d) ? d as Record<string, unknown> : null
  } catch {
    return null
  }
}

export interface ReachedIndicator { method: string[]; family: string; label: string }
export interface ReachedIndicatorsResponse {
  families: string[]
  default_family: string | null
  indicators: ReachedIndicator[]
}

/** The indicators these flows reach: the only ones a partial activity can be
 *  declared complete for. Same backend function as the save-time floor. */
export async function fetchReachedIndicators(flows: { database: string; code: string }[]): Promise<ReachedIndicatorsResponse> {
  return request<ReachedIndicatorsResponse>('/authored-databases/reached-indicators', {
    method: 'POST', body: JSON.stringify({ flows }),
  })
}

/** Dry run of one exchange by the SAME code that saving uses. */
export async function previewAuthoredExchange(body: AuthoredExchangeInput): Promise<ExchangePreview> {
  return request<ExchangePreview>('/authored-databases/preview-exchange', {
    method: 'POST', body: JSON.stringify(body),
  })
}

// ── Biosphere flows grouped by substance (compartment picker) ───────────────

export interface FlowMethodRef {
  label: string
  method: string[]
}

export interface FlowCandidate {
  database: string
  code: string
  name: string
  categories: string[]
  unit: string
  type: string
  /** Information only; never used to order candidates. */
  ecoinvent_exchanges: number
  floor_available: boolean
  floor_gsd2: number | null
  floor_n: number
  /** ecoinvent's median basic variance for the flow; null = authoring requires one. */
  basic_variance: number | null
  basic_variance_n: number
  characterised: number
  factors: Record<string, number>
}

export interface SubstanceGroup {
  name: string
  database: string
  units: string[]
  /** Alphabetical by compartment; the order carries no meaning. */
  candidates: FlowCandidate[]
  varying_methods: FlowMethodRef[]
  uniform_methods: FlowMethodRef[]
  family_indicator_count: number
}

export interface FlowSearchResponse {
  database: string
  family: string
  families: string[]
  groups: SubstanceGroup[]
  truncated: boolean
}

export async function searchBiosphereFlows(params: {
  q: string
  database?: string | null
  family?: string | null
  limit?: number
}): Promise<FlowSearchResponse> {
  const sp = new URLSearchParams({ q: params.q })
  if (params.database) sp.set('database', params.database)
  if (params.family) sp.set('family', params.family)
  if (params.limit) sp.set('limit', String(params.limit))
  return request<FlowSearchResponse>(`/biosphere-flows/search?${sp.toString()}`)
}

// ── Phase 1B functions ────────────────────────────────────────────────────────

export async function validateEcoinventCredentials(
  username: string,
  password: string,
): Promise<ValidateCredentialsResponse> {
  return request<ValidateCredentialsResponse>('/ecoinvent/validate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
}

/** Only with the user's explicit Replace: delete the existing database (after an
 * optional project backup into `backupDir`) and import again. */
export interface ImportReplaceOptions {
  replaceExisting?: boolean
  backupDir?: string | null
}

function _replaceFields(opts?: ImportReplaceOptions) {
  return opts?.replaceExisting
    ? { replace_existing: true, backup_dir: opts.backupDir || null }
    : {}
}

/** Starting an import refuses an existing database name with a `CodedHttpError`
 * whose code is `database_exists` and whose data is a `DatabaseReferences`. */
export async function startEcoinventImport(
  username: string,
  password: string,
  version: string,
  system_model: string,
  opts?: ImportReplaceOptions,
): Promise<TaskStartedResponse> {
  return requestCoded<TaskStartedResponse>('/ecoinvent/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, version, system_model, ..._replaceFields(opts) }),
  })
}

/** A biosphere3 flow matched to the release's flow by UUID and categories although
 * its name or unit label differs (left as it is; the exchanges link by UUID). */
export interface RenamedFlow {
  code: string
  categories: string[]
  name_in_project: string
  unit_in_project: string
  name_in_release: string
  unit_in_release: string
}

/** What deleting or replacing a database affects. */
export interface DatabaseReferences {
  database: string
  archetypes: { id: string; name: string; rows: number }[]
  derived: string[]
  deletable?: boolean
  refusal?: string | null
  authored?: boolean
}

export async function getDatabaseReferences(name: string): Promise<DatabaseReferences> {
  return request<DatabaseReferences>(`/databases/${encodeURIComponent(name)}/references`)
}

export async function deleteDatabase(name: string): Promise<{ deleted: string }> {
  return requestCoded<{ deleted: string }>(`/databases/${encodeURIComponent(name)}`, { method: 'DELETE' })
}

/** What an ecoinvent import did with the release's biosphere exchanges. */
export interface EcoinventImportSummary {
  coverage_checked: boolean
  flows_added: number
  exchanges_found: number
  dropped_by_design: number
  exchanges_linked: number
  exchanges_dropped: number
  exchanges_stored: number | null
  /** Non-empty when any exchange was dropped that is not on bw2io's drop-by-design list. */
  warning: string
  message: string
  /** Flows matched by UUID and categories despite a different name or unit label. */
  flows_renamed?: number
  renamed_flows?: RenamedFlow[]
  /** Set on a FAILED replace: `import_failed_after_delete`, with the backup path if one was made. */
  error?: string
  database?: string
  backup?: string | null
}

export async function getEcoinventImportSummary(taskId: string): Promise<EcoinventImportSummary> {
  return request<EcoinventImportSummary>(`/ecoinvent/import-summary/${taskId}`)
}

export interface BrowseFolderResponse {
  valid: boolean
  spold_count: number
  path: string
  message: string
}

export async function browseEcoinventFolder(path: string): Promise<BrowseFolderResponse> {
  return request<BrowseFolderResponse>('/ecoinvent/browse-folder', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
}

export async function startEcoinventLocalImport(
  db_name: string,
  dirpath: string,
  opts?: ImportReplaceOptions,
): Promise<TaskStartedResponse> {
  return requestCoded<TaskStartedResponse>('/ecoinvent/import-local', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ db_name, dirpath, ..._replaceFields(opts) }),
  })
}

// ── Phase 1C functions ────────────────────────────────────────────────────────

export async function startLCACalculation(
  functionalUnitKey: string,
  amount: number,
  method: string[],
): Promise<TaskStartedResponse> {
  return request<TaskStartedResponse>('/lca/calculate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ functional_unit: { key: functionalUnitKey, amount }, method }),
  })
}

export async function getLCAResult(taskId: string): Promise<LCAResult> {
  return request<LCAResult>(`/lca/results/${taskId}`)
}

export async function getLCAContributions(taskId: string, limit = 10): Promise<ContributionsResponse> {
  return request<ContributionsResponse>(`/lca/results/${taskId}/contributions?limit=${limit}`)
}

export async function getLCASupplyChain(taskId: string): Promise<SankeyData> {
  return request<SankeyData>(`/lca/results/${taskId}/supply-chain`)
}

// ── Multi-Activity LCA Calculator ─────────────────────────────────────────────

export interface ActivityDemandItem {
  database: string
  code: string
  amount: number
}

export interface ActivityContribution {
  name: string
  location: string
  database: string
  code: string
  demand_amount: number
  demand_unit: string
  impact: number
  percentage: number
}

export interface ActivityLCAMethodResult {
  method: string[]
  method_label: string
  score: number
  unit: string
  contributions: ActivityContribution[]
}

export interface ActivityLCAResult {
  /** Known limits of the methods and databases used. Absent on results from before 0.5.7. */
  known_limits?: KnownLimit[] | null
  /** Databases the activities really ran in. Absent on results from before 0.5.6. */
  databases_used?: string[] | null
  /** Indicators the result cannot speak for (a partial authored activity). */
  coverage_gaps?: CoverageGap[] | null
  results: ActivityLCAMethodResult[]
  elapsed_seconds: number
  /** Database the scores were computed against. null = each activity's own. */
  compute_database?: string | null
  warnings?: string[]
  /** How the activities were found in ``compute_database``. */
  link_translation?: LinkTranslationSummary[]
}

export async function calculateActivityLCA(
  activities: ActivityDemandItem[],
  methods: string[][],
  options: { computeDatabase?: string | null; signal?: AbortSignal } = {},
): Promise<ActivityLCAResult> {
  const { computeDatabase, signal } = options
  // Coded: a refused run (prospective_db_mismatch) keeps its code.
  return requestCoded<ActivityLCAResult>('/lca/calculate-activities', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ activities, methods, compute_database: computeDatabase ?? null }),
    ...(signal ? { signal } : {}),
  })
}

// ── Archetype LCA Calculator ─────────────────────────────────────────────────

export interface MaterialContribution {
  name: string
  stage: string
  component: string
  quantity: number
  unit: string
  impact: number
  percentage: number
}

export interface ArchetypeLCAMethodResult {
  method: string[]
  method_label: string
  score: number
  unit: string
  contributions: MaterialContribution[]
}

/** One method's per-stage subtotals, addressed by the FULL method tuple.
 *  `method[-1]` is not unique across a family (EF v3.1: 25 indicators, 14
 *  distinct labels), so it must never be used to look an entry up. */
export interface StageBreakdownEntry {
  method: string[]
  by_stage: Record<string, number>
}

/** A linked activity that stayed on the base database: its result is static. */
export interface LinkFallback {
  database: string
  code: string
  name: string
  location: string
  reason: 'missing' | 'ambiguous' | 'unit_mismatch'
}

/** How a run's links to the base were found in one prospective database:
 * by code, by name + reference product + location (premise 2.5.2 re-codes
 * every dataset; normal), or not at all (fell back to the base). */
export interface LinkTranslationSummary {
  database: string
  base_database: string | null
  linked: number
  by_code: number
  by_attributes: number
  fell_back: number
  fallbacks: LinkFallback[]
  /** Activities now taken from `database`, by the database they were linked to. */
  moved_from?: Record<string, number>
}

export interface ArchetypeLCACalculateResult {
  /** Known limits of the methods and databases used. Absent on results from before 0.5.7. */
  known_limits?: KnownLimit[] | null
  /** Databases the activities really ran in. Absent on results from before 0.5.6. */
  databases_used?: string[] | null
  /** Indicators this result cannot speak for (a PARTIAL authored activity with no
   *  characterised flow for that method). Absent on results stored before step 4. */
  coverage_gaps?: CoverageGap[] | null
  archetype_id: string
  archetype_name: string
  scope: string
  amount: number
  stage_amounts: Record<string, number>
  stages_included: string[]
  results: ArchetypeLCAMethodResult[]
  elapsed_seconds: number
  // Patch 3 (M1): backend echoes the LCI database the run was computed against
  // and the named parameter scenario (if any). `warnings` carries
  // database-translation messages (missing prospective keys etc.).
  compute_database?: string | null
  parameter_scenario?: string | null
  /** Year the archetype's quantities were resolved at; null = as entered. */
  foreground_year?: number | null
  /** Materials in scope whose quantity changes over time. Absent on results from before 0.5.6. */
  evolving_materials?: number | null
  warnings?: string[]
  // Patch 4B: per-method, per-stage subtotal of impact. Populated only
  // when `scope == "all"`. Shape: {method_label: {stage_name: score}}.
  // Sum of stage values per method equals the method total.
  stage_breakdown?: StageBreakdownEntry[] | null
  /** How the links to the base were found in each prospective database (one
   * per database, i.e. per year). Empty without a prospective database. */
  link_translation?: LinkTranslationSummary[]
}

export interface CalculateArchetypeLCAOptions {
  stageAmounts?: Record<string, number>
  amount?: number
  computeDatabase?: string | null
  parameterScenario?: string | null
  /** Frees the CLIENT only: the server finishes the computation anyway. */
  signal?: AbortSignal
}

export async function calculateArchetypeLCA(
  archetypeId: string,
  scope: string,
  methods: string[][],
  options: CalculateArchetypeLCAOptions = {},
): Promise<ArchetypeLCACalculateResult> {
  const { stageAmounts, amount, computeDatabase, parameterScenario, signal } = options
  // Coded: a refused prospective run (prospective_db_mismatch) keeps its code.
  return requestCoded<ArchetypeLCACalculateResult>('/lca/calculate-archetype', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      archetype_id: archetypeId,
      scope,
      amount: amount ?? 1,
      stage_amounts: stageAmounts ?? null,
      methods,
      compute_database: computeDatabase ?? null,
      parameter_scenario: parameterScenario ?? null,
    }),
    ...(signal ? { signal } : {}),
  })
}

// ── Multi-product LCA comparison (Patch 4AG) ─────────────────────────────────
//
// Request a side-by-side comparison across N items (mixed archetype +
// activity). Each item computes as an independent LCA; the response
// envelope preserves source order. Per-item error isolation: a failure
// on one item carries `status="error"` + `error_message`; remaining
// items still compute. See `mapper-backend/mapper/models/schemas.py`
// for the authoritative backend shape.

export interface MultiProductArchetypeItem {
  type: 'archetype'
  archetype_id: string
  stage_amounts?: Record<string, number> | null
  parameter_scenario?: string | null
}

export interface MultiProductActivityItem {
  type: 'activity'
  database: string
  code: string
  amount?: number
  // Per-item vintage label (e.g. 'ecoinvent', 'SSP1 2040'), composed into the
  // result label so two vintages of one activity don't collide on a chart axis.
  // Frontend-owned display concept; the per-item DB selection IS `database`.
  vintage_label?: string | null
}

export type MultiProductRequestItem =
  | MultiProductArchetypeItem
  | MultiProductActivityItem

export interface MultiProductLCARequest {
  items: MultiProductRequestItem[]
  methods: string[][]
  scope?: 'inflows' | 'stock' | 'outflows' | 'all'
  compute_database?: string | null
}

export interface MultiProductItemResult {
  type: 'archetype' | 'activity'
  item_id: string
  label: string
  status: 'success' | 'error'
  error_message?: string | null
  archetype_result?: ArchetypeLCACalculateResult | null
  activity_result?: ActivityLCAResult | null
}

export interface MultiProductLCAResult {
  items: MultiProductItemResult[]
  elapsed_seconds: number
  success_count: number
  error_count: number
}

export async function calculateMultiProductLCA(
  body: MultiProductLCARequest,
  signal?: AbortSignal,
): Promise<MultiProductLCAResult> {
  return request<MultiProductLCAResult>('/lca/calculate-multi-product', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    ...(signal ? { signal } : {}),
  })
}

/** Patch 4AG.4 — multi-product LCA comparison export (xlsx).
 *  Frontend assembles the request envelope (result + compute-config
 *  metadata) and POSTs to the backend; the response binary triggers
 *  a download. Filename comes from the backend's
 *  `Content-Disposition` header (`MApper_MultiProduct_Comparison_<date>.xlsx`). */
export async function exportMultiProductComparison(
  result: MultiProductLCAResult,
  scope: 'inflows' | 'stock' | 'outflows' | 'all',
  options: {
    computeDatabase?: string | null
    computedAt?: string
    // Patch 5J — per-item stage-amount provenance, keyed by item_id
    // (archetype_id for archetype items). Captures preset + lifetime +
    // resolved amounts so the export's "Stage amounts" sheet reproduces the run.
    stageAmountsMeta?: Record<string, { preset: string; lifetime: number | null; amounts: Record<string, number> }>
    // Per-item vintage provenance (activity mode), keyed by item_id
    // ("{database}|{code}"). Records which DB/SSP/year each activity item used.
    activityVintageMeta?: Record<string, {
      label: string; database: string
      base_database?: string | null; iam?: string | null; ssp?: string | null; year?: number | null
    }>
    /** Per-case envelopes. `result` stays the Base one; supplying these adds a
     *  leading `Sensitivity case` column to the two data sheets. */
    resultsByCase?: Record<string, MultiProductLCAResult> | null
    caseOrder?: string[]
  } = {},
): Promise<void> {
  await _downloadXlsx(
    `${API_BASE}/impact/export-multi-product`,
    {
      result,
      scope,
      compute_database: options.computeDatabase ?? null,
      computed_at: options.computedAt ?? new Date().toISOString(),
      stage_amounts_meta: options.stageAmountsMeta ?? null,
      activity_vintage_meta: options.activityVintageMeta ?? null,
      results_by_case: options.resultsByCase ?? null,
      case_order: options.caseOrder ?? [],
    },
    exportName({ kind: 'Items', subject: result.items[0]?.label, extra: Math.max(0, result.items.length - 1), ext: 'xlsx' }),
  )
}


// ── Contribution Analysis (Single-Product LCA) ───────────────────────────────

export interface ContributionAnalysisRequest {
  target_type: 'activity' | 'archetype'
  database?: string
  code?: string
  amount?: number
  archetype_id?: string
  scope?: 'inflows' | 'stock' | 'outflows' | 'all'
  stage_amounts?: Record<string, number> | null
  /** Sensitivity case the BOM is resolved against (archetype targets). null and "Base"
   *  both mean Base. Part of the backend cache key. Activity targets have no BOM and ignore it. */
  parameter_scenario?: string | null
  year?: number | null
  // Database to compute against — when set and different from each demand
  // key's source DB, the backend translates keys to this DB (typically a
  // premise-generated prospective database). When omitted, the backend
  // computes against each demand key's source DB (current behavior).
  compute_database?: string | null
  method: string[]
  limit?: number
  cutoff?: number
  max_depth?: number
  /** Cap on Sankey supply-chain graph nodes. Default 200; raise toward
   *  ~600 for high-branching market activities. Hard upper bound 1000. */
  max_nodes?: number
}

export interface BiosphereContributionItem {
  flow_name: string
  flow_key: string
  categories: string[]
  compartment: string
  subcompartment: string
  inventory_amount: number
  inventory_unit: string
  amount: number
  unit: string
  percentage: number
}

export interface ContributionTreeNode {
  name: string
  key: string
  location?: string
  amount: number
  unit: string
  score: number
  unit_score: string
  percentage: number
  children: ContributionTreeNode[]
}

export interface StageContribution {
  stage: string
  score: number
  unit?: string
  percentage?: number
}

export interface ContributionAnalysisResult {
  // Discriminator — paired with system-level ImpactAssessmentResult.
  result_type?: 'single_product'
  target_type: 'activity' | 'archetype'
  target_label: string
  method: string[]
  method_unit: string
  score: number
  scope: string
  year: number | null
  /** Year the archetype's quantities were resolved at; null = as entered. */
  foreground_year?: number | null
  /** Materials whose quantity changes over time. Absent = computed before 0.5.6. */
  evolving_materials?: number | null
  // Database the result was computed against (mirrors request.compute_database).
  compute_database?: string | null
  /** Sensitivity case echoed from the request (null = Base). */
  parameter_scenario?: string | null
  top_technosphere: ContributionsResponse
  top_biosphere: BiosphereContributionItem[]
  biosphere_rest_amount: number
  biosphere_rest_percentage: number
  supply_chain_sankey: SankeyData
  supply_chain_tree: ContributionTreeNode
  // Per-stage characterised scores for archetype targets (Manufacturing,
  // Use Phase, Maintenance, End of Life, …). Empty for activity targets.
  by_stage?: StageContribution[]
  cutoff: number
  max_depth: number
  /** Wall time of the run that produced the result; for a cached response, the original run's time. */
  elapsed_seconds: number
  /** Served from the backend's in-memory cache. */
  cached?: boolean
  // Non-fatal warnings (e.g. activity-key fallbacks for missing prospective DB entries).
  warnings?: string[]
  // Reproducibility stamps.
  computed_at?: string | null
  mapper_version?: string | null
  /** How the links to the base were found in each prospective database (one
   * per database, i.e. per year). Empty without a prospective database. */
  link_translation?: LinkTranslationSummary[]
}

export interface ProspectiveYearsResponse {
  pattern: string
  available_years: number[]
  is_prospective: boolean
}

export async function getProspectiveYears(
  database: string,
): Promise<ProspectiveYearsResponse> {
  const q = encodeURIComponent(database)
  return request<ProspectiveYearsResponse>(`/lca/prospective-years?database=${q}`)
}

/** `signal` frees the CLIENT only: the server finishes the computation anyway (a thread
 *  cannot be cancelled) and holds its compute lock until then. */
export async function runContributionAnalysis(
  body: ContributionAnalysisRequest,
  signal?: AbortSignal,
): Promise<ContributionAnalysisResult> {
  return request<ContributionAnalysisResult>('/lca/contribution-analysis', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    ...(signal ? { signal } : {}),
  })
}

export async function exportContributionAnalysis(
  result: ContributionAnalysisResult,
): Promise<void> {
  const res = await fetch(`${API_BASE}/lca/contribution-analysis/export`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ result }),
  }))
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'Contrib', subject: result.target_label, ext: 'xlsx' }))
}

// ── Multi-year contribution analysis ───────────────────────────────────────

export interface MultiYearContributionRequest {
  target_type: 'activity' | 'archetype'
  database?: string | null
  code?: string | null
  amount?: number
  archetype_id?: string | null
  scope?: string
  stage_amounts?: Record<string, number> | null
  // Year-stripped IAM × pathway pattern. None ⇒ every year computes against
  // the source DB (parameter-only trajectory).
  compute_database_pattern?: string | null
  years: number[]
  method: string[]
  limit?: number
  cutoff?: number
  max_depth?: number
  max_nodes?: number
}

export interface MultiYearTrajectoryPoint {
  year: number
  score: number
  compute_database?: string | null
  has_warnings: boolean
}

export interface MultiYearEvolutionItem {
  activity_key: string
  activity_name: string
  location?: string
  unit?: string
  by_year: Record<string, number>
}

export interface MultiYearContributionResult {
  result_type: 'multi_year_single_product'
  target_type: string
  target_label: string
  method: string[]
  method_unit: string
  compute_database_pattern?: string | null
  years: number[]
  results: Record<string, ContributionAnalysisResult>
  trajectory: MultiYearTrajectoryPoint[]
  evolution: MultiYearEvolutionItem[]
  cutoff: number
  max_depth: number
  elapsed_seconds: number
  /** Every year served from the cache; the time is then the sum of the years' original times. */
  cached?: boolean
  warnings: string[]
  computed_at?: string | null
  mapper_version?: string | null
}

export interface MultiYearContributionTaskStarted {
  task_id: string
  planned_years: number[]
  compute_databases: string[]
}

export async function startMultiYearContribution(
  body: MultiYearContributionRequest,
): Promise<MultiYearContributionTaskStarted> {
  return request<MultiYearContributionTaskStarted>(
    '/lca/contribution-analysis/multi-year',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    },
  )
}

export async function getMultiYearContribution(
  taskId: string,
): Promise<MultiYearContributionResult> {
  return request<MultiYearContributionResult>(
    `/lca/contribution-analysis/multi-year/${encodeURIComponent(taskId)}`,
  )
}

export interface MultiYearProgress {
  type: 'progress' | 'done' | 'error' | 'cancelled'
  stage?: string
  pct?: number
  year?: number
  task_id?: string
  error?: string
}

/** Subscribe to multi-year progress. Returns the WebSocket so the caller can
 *  close it on unmount. The ``onMessage`` callback is invoked for every frame
 *  including ``done`` / ``error`` (the socket closes itself afterwards). */
export function subscribeMultiYearProgress(
  taskId: string,
  onMessage: (msg: MultiYearProgress) => void,
): WebSocket {
  const ws = new WebSocket(`${WS_BASE}/ws/lca/multi-year/${encodeURIComponent(taskId)}`)
  ws.onmessage = (ev) => {
    try {
      onMessage(JSON.parse(ev.data) as MultiYearProgress)
    } catch {
      // Ignore unparseable frames — backend always sends JSON.
    }
  }
  return ws
}

export async function exportMultiYearContribution(
  result: MultiYearContributionResult,
): Promise<void> {
  const res = await fetch(`${API_BASE}/lca/contribution-analysis/multi-year/export`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ result }),
  }))
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'Trajectory', subject: result.target_label, ext: 'xlsx' }))
}

export async function exportArchetypeLCA(
  results: ArchetypeLCACalculateResult[],
): Promise<void> {
  const res = await fetch(`${API_BASE}/lca/export-archetype`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ results }),
  }))
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({
    kind: 'LCA', subject: results[0]?.archetype_name, extra: Math.max(0, results.length - 1), ext: 'xlsx',
  }))
}

// ── DSM endpoints ────────────────────────────────────────────────────────────

export async function createDSMSystem(def: Omit<SystemDefinition, 'id' | 'created_at'>): Promise<SystemDefinition> {
  return request<SystemDefinition>('/dsm/systems', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(def),
  })
}

export async function listDSMSystems(): Promise<SystemSummary[]> {
  return request<SystemSummary[]>('/dsm/systems')
}

export async function getDSMSystem(id: string): Promise<SystemDefinition> {
  return request<SystemDefinition>(`/dsm/systems/${id}`)
}

export interface SystemUpdateResponse {
  system: SystemDefinition
  warnings: string[]
}

export async function updateDSMSystem(id: string, def: SystemDefinition): Promise<SystemUpdateResponse> {
  return request<SystemUpdateResponse>(`/dsm/systems/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(def),
  })
}

export async function deleteDSMSystem(id: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/dsm/systems/${id}`, { method: 'DELETE' })
}

export async function getMFAState(id: string): Promise<DSMSystemState> {
  return request<DSMSystemState>(`/dsm/systems/${id}/state`)
}

export async function patchDSMSettings(
  id: string,
  body: { integer_units?: boolean },
): Promise<{ integer_units: boolean }> {
  return request<{ integer_units: boolean }>(`/dsm/systems/${id}/settings`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

function withScenario(path: string, scenarioId?: string | null): string {
  if (!scenarioId) return path
  const sep = path.includes('?') ? '&' : '?'
  return `${path}${sep}scenario_id=${encodeURIComponent(scenarioId)}`
}

export async function uploadStock(
  id: string, file: File, scenarioId?: string | null,
): Promise<StockUploadResult> {
  return uploadFile<StockUploadResult>(
    withScenario(`/dsm/systems/${id}/stock/upload`, scenarioId), file,
  )
}

export async function parseLabelFile(
  file: File,
  expectedDimension: string,
  validDimensions?: string[],
): Promise<{ labels: string[] }> {
  const form = new FormData()
  form.append('file', file)
  form.append('expected_dimension', expectedDimension)
  if (validDimensions && validDimensions.length > 0) {
    form.append('valid_dimensions', validDimensions.join(','))
  }
  const res = await fetch(`${API_BASE}/dsm/parse-labels`, _withProjectHeader({ method: 'POST', body: form }))
  if (!res.ok) {
    let detail: string
    try {
      const body = await res.json()
      detail = typeof body?.detail === 'string' ? body.detail : JSON.stringify(body)
    } catch {
      detail = await res.text()
    }
    throw new Error(detail || `HTTP ${res.status}`)
  }
  return res.json()
}

export async function uploadInflows(
  id: string, file: File, scenarioId?: string | null,
): Promise<InflowUploadResult> {
  return uploadFile<InflowUploadResult>(
    withScenario(`/dsm/systems/${id}/inflows/upload`, scenarioId), file,
  )
}

export async function setSurvivalConfigs(id: string, configs: SurvivalConfig[]): Promise<{ configs_set: number }> {
  return request<{ configs_set: number }>(`/dsm/systems/${id}/survival`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ configs }),
  })
}

export async function getSurvivalConfigs(id: string): Promise<{ configs: SurvivalConfig[] }> {
  return request<{ configs: SurvivalConfig[] }>(`/dsm/systems/${id}/survival`)
}

export async function previewSurvival(
  id: string,
  shape: number,
  scale: number,
  maxAge?: number,
): Promise<SurvivalPreviewPoint[]> {
  const params = new URLSearchParams({ shape: String(shape), scale: String(scale) })
  if (maxAge !== undefined) params.set('max_age', String(maxAge))
  return request<SurvivalPreviewPoint[]>(`/dsm/systems/${id}/survival/preview?${params}`)
}

export async function simulateMFA(id: string, scenarioId?: string | null): Promise<SimulationResult> {
  const qs = scenarioId ? `?scenario_id=${encodeURIComponent(scenarioId)}` : ''
  const res = await request<SimulationResult>(`/dsm/systems/${id}/simulate${qs}`, { method: 'POST' })
  recordComputation({ module: 'DSM', description: `Simulate ${id}`, metrics: res.compute_metrics })
  return res
}

export async function getMFAResults(id: string): Promise<SimulationResult> {
  return request<SimulationResult>(`/dsm/systems/${id}/results`)
}

export async function downloadStockTemplate(id: string, name: string): Promise<void> {
  return downloadCSV(`/dsm/systems/${id}/templates/stock`, templateName('stock', name, 'xlsx'))
}

export async function exportMFAResults(systemId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/dsm/systems/${systemId}/export`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'DSM', subject: '', fallback: 'system', ext: 'xlsx' }))
}

// All-years cohort table export ("Cohorts in {year}" box, exports every year).
// Mirrors exportMFAResults — the established DSM data-xlsx pattern (backend
// builds the long-format workbook, frontend downloads the blob).
export async function exportDSMCohorts(systemId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/dsm/systems/${systemId}/cohorts/export`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'Cohorts', subject: '', fallback: 'system', ext: 'xlsx' }))
}

// Subsystem DSM (stock/flow) export. scope 'combined' = main system +
// subsystem; 'subsystem' = subsystem only. The backend names it.
export async function exportSubsystemDSM(
  systemId: string,
  subsystemId: string,
  scope: 'combined' | 'subsystem',
): Promise<void> {
  const res = await fetch(`${API_BASE}/dsm/systems/${systemId}/subsystems/${subsystemId}/export?scope=${scope}`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'DSM', subject: '', fallback: 'subsystem', ext: 'xlsx' }))
}

export interface ImportResult {
  years_imported: number
  cohorts_found: number
  warnings: string[]
}

export async function importMFASimulation(systemId: string, file: File): Promise<ImportResult> {
  return uploadFile<ImportResult>(`/dsm/systems/${systemId}/import-simulation`, file)
}

export async function importDSMSystem(file: File): Promise<SystemDefinition> {
  return uploadFile<SystemDefinition>(`/dsm/import-system`, file)
}

export async function downloadInflowTemplate(id: string, name: string): Promise<void> {
  return downloadCSV(`/dsm/systems/${id}/templates/inflows`, templateName('inflows', name, 'xlsx'))
}

export async function uploadStockTargets(
  id: string, file: File, scenarioId?: string | null,
): Promise<StockTargetUploadResult> {
  return uploadFile<StockTargetUploadResult>(
    withScenario(`/dsm/systems/${id}/stock-targets/upload`, scenarioId), file,
  )
}

export async function uploadOutflows(
  id: string, file: File, scenarioId?: string | null,
): Promise<OutflowUploadResult> {
  return uploadFile<OutflowUploadResult>(
    withScenario(`/dsm/systems/${id}/outflows/upload`, scenarioId), file,
  )
}

export async function downloadOutflowTemplate(id: string, name: string): Promise<void> {
  return downloadCSV(`/dsm/systems/${id}/templates/outflows`, templateName('outflows', name, 'xlsx'))
}

export async function uploadStockAggregate(
  id: string,
  file: File,
  opts?: { shape?: number; scale?: number; maxAge?: number; scenarioId?: string | null },
): Promise<StockUploadResult> {
  const params = new URLSearchParams()
  if (opts?.shape !== undefined) params.set('shape', String(opts.shape))
  if (opts?.scale !== undefined) params.set('scale', String(opts.scale))
  if (opts?.maxAge !== undefined) params.set('max_age', String(opts.maxAge))
  if (opts?.scenarioId) params.set('scenario_id', opts.scenarioId)
  const q = params.toString()
  const path = `/dsm/systems/${id}/stock/upload-aggregate${q ? `?${q}` : ''}`
  return uploadFile<StockUploadResult>(path, file)
}

export async function getModeConfigs(
  id: string, scenarioId?: string | null,
): Promise<{ configs: ModeConfig[] }> {
  return request<{ configs: ModeConfig[] }>(
    withScenario(`/dsm/systems/${id}/mode-configs`, scenarioId),
  )
}

export async function setModeConfigs(
  id: string, configs: ModeConfig[], scenarioId?: string | null,
): Promise<{ configs_set: number }> {
  return request<{ configs_set: number }>(
    withScenario(`/dsm/systems/${id}/mode-configs`, scenarioId),
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ configs }),
    },
  )
}

// ── Scaling rules (parameter-driven scenario scaling) ───────────────────────

export async function getScalingRules(
  id: string, scenarioId?: string | null,
): Promise<DSMScalingRuleList> {
  return request<DSMScalingRuleList>(
    withScenario(`/dsm/systems/${id}/scaling-rules`, scenarioId),
  )
}

export async function setScalingRules(
  id: string, rules: DSMScalingRule[], scenarioId?: string | null,
): Promise<{ rules_set: number }> {
  return request<{ rules_set: number }>(
    withScenario(`/dsm/systems/${id}/scaling-rules`, scenarioId),
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rules }),
    },
  )
}

export async function createScalingRule(
  id: string, rule: DSMScalingRule, scenarioId?: string | null,
): Promise<DSMScalingRule> {
  return request<DSMScalingRule>(
    withScenario(`/dsm/systems/${id}/scaling-rules`, scenarioId),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(rule),
    },
  )
}

export async function updateScalingRule(
  id: string, ruleId: string, rule: DSMScalingRule, scenarioId?: string | null,
): Promise<DSMScalingRule> {
  return request<DSMScalingRule>(
    withScenario(`/dsm/systems/${id}/scaling-rules/${ruleId}`, scenarioId),
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(rule),
    },
  )
}

export async function deleteScalingRule(
  id: string, ruleId: string, scenarioId?: string | null,
): Promise<void> {
  await request(
    withScenario(`/dsm/systems/${id}/scaling-rules/${ruleId}`, scenarioId),
    { method: 'DELETE' },
  )
}

// ── DSM scenarios ──────────────────────────────────────────────────────────

export async function listDSMScenarios(id: string): Promise<ScenarioList> {
  return request<ScenarioList>(`/dsm/systems/${id}/scenarios`)
}

export async function createDSMScenario(
  id: string, body: ScenarioCreateBody,
): Promise<DSMScenario> {
  return request<DSMScenario>(`/dsm/systems/${id}/scenarios`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function updateDSMScenario(
  id: string, scenarioId: string, body: ScenarioUpdateBody,
): Promise<DSMScenario> {
  return request<DSMScenario>(`/dsm/systems/${id}/scenarios/${scenarioId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function deleteDSMScenario(
  id: string, scenarioId: string,
): Promise<{ deleted: string }> {
  return request<{ deleted: string }>(
    `/dsm/systems/${id}/scenarios/${scenarioId}`,
    { method: 'DELETE' },
  )
}

export async function activateDSMScenario(
  id: string, scenarioId: string,
): Promise<ScenarioList> {
  return request<ScenarioList>(
    `/dsm/systems/${id}/scenarios/${scenarioId}/activate`,
    { method: 'POST' },
  )
}

export async function promoteDSMScenarioToBase(
  id: string, newBaseId: string,
): Promise<ScenarioList> {
  return request<ScenarioList>(
    `/dsm/systems/${id}/scenarios/${newBaseId}/promote-to-base`,
    { method: 'POST' },
  )
}

export async function simulateScenarios(
  id: string,
  body: { scenario_ids?: string[]; cases?: string[] },
): Promise<MultiScenarioSimulationResult> {
  const res = await request<MultiScenarioSimulationResult>(
    `/dsm/systems/${id}/simulate-scenarios`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    },
  )
  const count = Object.keys(res.scenarios).length
  // Pick any one result's compute_metrics as representative — multi-run
  // cross-product totals aren't yet aggregated server-side.
  const anyMetrics = Object.values(res.scenarios)[0]?.compute_metrics
  recordComputation({
    module: 'DSM',
    description: `Simulate ${id} · ${count} run${count === 1 ? '' : 's'}`,
    metrics: anyMetrics,
  })
  return res
}

export async function downloadStockTargetsTemplate(id: string, name: string): Promise<void> {
  return downloadCSV(`/dsm/systems/${id}/templates/stock-targets`, templateName('stock-targets', name, 'xlsx'))
}

export async function downloadStockAggregateTemplate(id: string, name: string): Promise<void> {
  return downloadCSV(`/dsm/systems/${id}/templates/stock-aggregate`, templateName('stock-aggregate', name, 'xlsx'))
}

// ── Subsystem endpoints ──────────────────────────────────────────────────────

export async function listSubsystems(systemId: string): Promise<SubsystemList> {
  return request<SubsystemList>(`/dsm/systems/${systemId}/subsystems`)
}

export async function listSubsystemSummaries(systemId: string): Promise<SubsystemSummary[]> {
  return request<SubsystemSummary[]>(`/dsm/systems/${systemId}/subsystems/summary`)
}

export async function getSubsystem(systemId: string, subsystemId: string): Promise<Subsystem> {
  return request<Subsystem>(`/dsm/systems/${systemId}/subsystems/${subsystemId}`)
}

export async function createSubsystem(
  systemId: string,
  body: Omit<Subsystem, 'id'> & { id?: string },
): Promise<Subsystem> {
  return request<Subsystem>(`/dsm/systems/${systemId}/subsystems`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, id: body.id ?? '' }),
  })
}

export async function updateSubsystem(
  systemId: string,
  subsystemId: string,
  body: Subsystem,
): Promise<Subsystem> {
  return request<Subsystem>(`/dsm/systems/${systemId}/subsystems/${subsystemId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function deleteSubsystem(
  systemId: string,
  subsystemId: string,
): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}`,
    { method: 'DELETE' },
  )
}

export async function validateDependencyRule(
  systemId: string,
  rule: DependencyRule,
): Promise<RuleValidationResult> {
  return request<RuleValidationResult>(
    `/dsm/systems/${systemId}/subsystems/validate-rule`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(rule),
    },
  )
}

export interface DependencyRuleImportError {
  row: number
  field: string
  message: string
}

export type DependencyRuleImportResult =
  | { ok: true; rules: DependencyRule[] }
  | { ok: false; errors: DependencyRuleImportError[] }

/** Native download of the populated dependency-rules Excel template. */
export async function downloadDependencyRulesTemplate(
  systemId: string,
  subsystemId: string,
  subsystemName = '',
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/dsm/systems/${systemId}/dependency-rules/template?subsystem_id=${encodeURIComponent(subsystemId)}`,
    _withProjectHeader({ method: 'GET' }),
  )
  if (!res.ok) throw await _transferError(res)
  await saveResponse(res, templateName('dependency-rules', subsystemName, 'xlsx'))
}

/**
 * Parse + validate an uploaded dependency-rules .xlsx. Returns `{ok:true, rules}`
 * (200) or `{ok:false, errors}` (422). Throws on a hard failure (wrong file
 * type, unreadable workbook, missing sheet/columns) so the caller shows a toast.
 */
export async function importDependencyRules(
  systemId: string,
  subsystemId: string,
  file: File,
): Promise<DependencyRuleImportResult> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(
    `${API_BASE}/dsm/systems/${systemId}/dependency-rules/import?subsystem_id=${encodeURIComponent(subsystemId)}`,
    _withProjectHeader({ method: 'POST', body: form }),
  )
  if (res.status === 200 || res.status === 422) {
    return (await res.json()) as DependencyRuleImportResult
  }
  throw await _transferError(res)
}

export async function computeSubsystem(
  systemId: string,
  subsystemId: string,
  parameterSetId?: string | null,
): Promise<SimulationResult> {
  return request<SimulationResult>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/compute`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ parameter_set_id: parameterSetId ?? null }),
    },
  )
}

export async function computeAllSubsystems(
  systemId: string,
  parameterSetId?: string | null,
): Promise<SubsystemComputeAllResponse> {
  return request<SubsystemComputeAllResponse>(
    `/dsm/systems/${systemId}/subsystems/compute-all`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ parameter_set_id: parameterSetId ?? null }),
    },
  )
}

export async function getSubsystemResult(
  systemId: string,
  subsystemId: string,
): Promise<SimulationResult | null> {
  // null = not computed yet (an ordinary state, not an error).
  return request<SimulationResult | null>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/results`,
  )
}

export async function uploadSubsystemInitialStock(
  systemId: string,
  subsystemId: string,
  file: File,
): Promise<SubsystemInitialStockUploadResult> {
  return uploadFile<SubsystemInitialStockUploadResult>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/stock/upload`,
    file,
  )
}

export async function clearSubsystemInitialStock(
  systemId: string,
  subsystemId: string,
): Promise<{ cleared: boolean }> {
  return request<{ cleared: boolean }>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/stock`,
    { method: 'DELETE' },
  )
}

export async function downloadSubsystemStockTemplate(
  systemId: string,
  subsystemId: string,
  subsystemName = '',
): Promise<void> {
  // CSV content, so `.csv` (it used to be named `.xlsx`, which Excel refused).
  return downloadCSV(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/stock/template`,
    templateName('initial-stock', subsystemName, 'csv'),
  )
}

// ── Manual-mode subsystem inflows/outflows ──────────────────────────────────

export interface ManualFlowUploadResult {
  cohorts_found: number
  rows_parsed: number
}

export async function uploadSubsystemManualFlow(
  systemId: string,
  subsystemId: string,
  kind: 'inflows' | 'outflows',
  file: File,
): Promise<ManualFlowUploadResult> {
  return uploadFile<ManualFlowUploadResult>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/manual-${kind}/upload`,
    file,
  )
}

export async function clearSubsystemManualFlow(
  systemId: string,
  subsystemId: string,
  kind: 'inflows' | 'outflows',
): Promise<{ cleared: boolean }> {
  return request<{ cleared: boolean }>(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/manual-${kind}`,
    { method: 'DELETE' },
  )
}

export async function downloadSubsystemManualFlowTemplate(
  systemId: string,
  subsystemId: string,
  kind: 'inflows' | 'outflows',
  name: string,
): Promise<void> {
  return downloadCSV(
    `/dsm/systems/${systemId}/subsystems/${subsystemId}/manual-${kind}/template`,
    templateName(`manual-${kind}`, name, 'csv'),
  )
}

// ── BOM / Archetype endpoints ────────────────────────────────────────────────

export async function listArchetypes(): Promise<ArchetypeSummary[]> {
  return request<ArchetypeSummary[]>('/bom/archetypes')
}

export async function getArchetype(id: string): Promise<Archetype> {
  return request<Archetype>(`/bom/archetypes/${id}`)
}

export async function createArchetype(data: {
  name: string
  description?: string | null
  category?: string | null
  folder?: string | null
  bom: BOMNode[]
  includes?: ArchetypeInclude[]
}): Promise<Archetype> {
  return request<Archetype>('/bom/archetypes', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

export async function updateArchetype(id: string, data: {
  name: string
  description?: string | null
  category?: string | null
  folder?: string | null
  bom: BOMNode[]
  includes?: ArchetypeInclude[]
}): Promise<Archetype> {
  return request<Archetype>(`/bom/archetypes/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

export async function deleteArchetype(id: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/bom/archetypes/${id}`, { method: 'DELETE' })
}

export async function addBOMNode(arcId: string, parentNodeId: string | null, node: BOMNode): Promise<Archetype> {
  return request<Archetype>(`/bom/archetypes/${arcId}/nodes`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ parent_node_id: parentNodeId, node }),
  })
}

// ── BOM Excel export / import ────────────────────────────────────────────────

export interface BOMImportResult {
  id: string
  name: string
  stages: number
  materials: number
  linked: number
  unlinked: number
  warnings: string[]
}

export interface MultiImportArchetypeSummary {
  id: string
  name: string
  folder: string | null
  stages: number
  materials: number
  linked: number
  unlinked: number
  action?: 'created' | 'updated'
  validation_error_rows?: number
  validation_warning_rows?: number
}

export type ValidationSeverity = 'error' | 'warning'
export type ValidationErrorType =
  | 'code_truncated'
  | 'code_not_found'
  | 'database_missing'
  | 'code_no_database'
  | 'database_no_code'
  | 'name_mismatch'
  | 'location_mismatch'
  | 'unit_mismatch'
  | 'stage_scope_defaulted'
  | 'biosphere_link'
  | 'waste_sign'

export interface ValidationIssue {
  severity: ValidationSeverity
  error_type: ValidationErrorType
  archetype: string
  stage: string
  row_idx: number
  name: string
  bad_value: string
  message: string
  bom_ecoinvent_name?: string
}

export interface ValidationGroupAffected {
  archetype: string
  stage: string
  row_idx: number
  name: string
}

export interface ValidationGroup {
  severity: ValidationSeverity
  error_type: ValidationErrorType
  bad_value: string
  bom_name: string
  count: number
  affected: ValidationGroupAffected[]
}

export interface ValidationReport {
  total_rows: number
  valid_rows: number
  error_rows: number
  warning_rows: number
  issues: ValidationIssue[]
  groups: ValidationGroup[]
  project_name?: string
  bw2_lookups?: number
  cache_hits?: number
}

export interface MultiImportResult {
  format: 'single' | 'multi'
  mode?: 'merge' | 'replace'
  created: number
  updated?: number
  folders_created: number
  archetypes: MultiImportArchetypeSummary[]
  warnings: string[]
  validation_reports?: Record<string, ValidationReport>
}

export async function getArchetypeValidationReport(
  arcId: string,
): Promise<ValidationReport> {
  return request<ValidationReport>(`/bom/archetypes/${arcId}/validation-report`)
}

export async function exportArchetype(arcId: string, name: string): Promise<void> {
  const res = await fetch(`${API_BASE}/bom/archetypes/${arcId}/export`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'BOM', subject: name, fallback: 'archetype', ext: 'xlsx' }))
}

export async function exportAllArchetypes(folder?: string | null): Promise<void> {
  const q = folder ? `?folder=${encodeURIComponent(folder)}` : ''
  const res = await fetch(`${API_BASE}/bom/archetypes/export-all${q}`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'BOM', subject: folder || 'all', ext: 'xlsx' }))
}

export async function downloadBOMTemplate(): Promise<void> {
  const res = await fetch(`${API_BASE}/bom/template`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, templateName('BOM', 'MApper', 'xlsx'))
}

export async function importArchetype(
  file: File,
  mode: 'merge' | 'replace' = 'merge',
): Promise<MultiImportResult> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${API_BASE}/bom/archetypes/import?mode=${mode}`, _withProjectHeader({
    method: 'POST',
    body: form,
  }))
  if (!res.ok) {
    const detail = await res.text()
    // An HttpError (still an Error with the same message) so the caller can read a structured
    // refusal such as `bom_biosphere_link` with `structuredErrorDetail`.
    throw new HttpError(res.status, detail)
  }
  return res.json()
}

// ── Folder endpoints ─────────────────────────────────────────────────────────

export async function listFolders(): Promise<string[]> {
  return request<string[]>('/bom/folders')
}

export async function createFolder(path: string): Promise<{ path: string; folders: string[] }> {
  return request<{ path: string; folders: string[] }>('/bom/folders/create', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
}

export async function renameFolder(
  oldPath: string,
  newPath: string,
): Promise<{ renamed: number; folders: string[] }> {
  return request<{ renamed: number; folders: string[] }>('/bom/folders/rename', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ old_path: oldPath, new_path: newPath }),
  })
}

export async function deleteFolder(
  path: string,
  deleteArchetypes = false,
): Promise<{ deleted_archetypes: number; moved_archetypes: number; folders: string[] }> {
  return request<{ deleted_archetypes: number; moved_archetypes: number; folders: string[] }>(
    '/bom/folders/delete',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, delete_archetypes: deleteArchetypes }),
    },
  )
}

export async function moveArchetype(
  archetypeId: string,
  newFolder: string | null,
): Promise<Archetype> {
  return request<Archetype>('/bom/archetypes/move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ archetype_id: archetypeId, new_folder: newFolder }),
  })
}

export async function updateBOMNode(
  arcId: string,
  nodeId: string,
  patch: { name?: string; quantity?: number; quantity_expression?: string | null; unit?: string; is_annual?: boolean; basis?: 'per_unit' | 'per_year' | 'unset'; scope?: 'inflows' | 'stock' | 'outflows' | null; ecoinvent_activity?: EcoinventLink | null; evolution?: MaterialEvolution | null; uncertainty?: RowUncertainty | 'unset' | null; description?: string | 'unset' | null; time_basis?: TimeBasis | 'unset' | null },
): Promise<BOMNode> {
  return request<BOMNode>(`/bom/archetypes/${arcId}/nodes/${nodeId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
}

export async function fetchArchetypeTimeline(
  arcId: string,
  opts: { years?: number[]; yearStart?: number; yearEnd?: number; step?: number },
): Promise<ArchetypeTimeline> {
  const q = new URLSearchParams()
  if (opts.years && opts.years.length > 0) q.set('years', opts.years.join(','))
  if (opts.yearStart !== undefined) q.set('year_start', String(opts.yearStart))
  if (opts.yearEnd !== undefined) q.set('year_end', String(opts.yearEnd))
  if (opts.step !== undefined) q.set('step', String(opts.step))
  return request<ArchetypeTimeline>(`/bom/archetypes/${arcId}/timeline?${q.toString()}`)
}

export async function compareArchetypeTimeline(
  arcId: string,
  yearStart: number,
  yearEnd: number,
): Promise<TimelineCompareResult> {
  const q = new URLSearchParams({ year_start: String(yearStart), year_end: String(yearEnd) })
  return request<TimelineCompareResult>(`/bom/archetypes/${arcId}/timeline/compare?${q.toString()}`)
}

export async function applyLearningRate(
  arcId: string,
  args: {
    node_ids?: string[] | null
    learning_rate: number | null
    base_year?: number
    reset?: boolean
  },
): Promise<Archetype> {
  return request<Archetype>(`/bom/archetypes/${arcId}/apply-learning-rate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(args),
  })
}

export async function applyReboundEffect(
  arcId: string,
  args: {
    node_ids?: string[] | null
    rebound_rate: number | null
    base_year?: number
    applies_to_stages?: string[] | null
    reset?: boolean
  },
): Promise<Archetype> {
  return request<Archetype>(`/bom/archetypes/${arcId}/apply-rebound-effect`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(args),
  })
}

export async function applyMilestones(
  arcId: string,
  nodeId: string,
  milestones: QuantityMilestone[],
): Promise<BOMNode> {
  return request<BOMNode>(`/bom/archetypes/${arcId}/apply-milestones`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ node_id: nodeId, milestones }),
  })
}

export async function deleteBOMNode(arcId: string, nodeId: string): Promise<Archetype> {
  return request<Archetype>(`/bom/archetypes/${arcId}/nodes/${nodeId}`, { method: 'DELETE' })
}

export async function flattenArchetype(arcId: string, year?: number | null): Promise<FlattenedBOM> {
  const suffix = year != null ? `?year=${year}` : ''
  return request<FlattenedBOM>(`/bom/archetypes/${arcId}/flatten${suffix}`)
}

export async function runArchetypeLCA(
  arcId: string,
  method: string[],
  amount = 1,
): Promise<ArchetypeLCAResult> {
  return request<ArchetypeLCAResult>(`/bom/archetypes/${arcId}/lca`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ method, amount }),
  })
}

// ── Cohort mappings + combined DSM × LCA ─────────────────────────────────────

export async function setCohortMappings(
  systemId: string,
  mappings: CohortMappingEntry[],
  rowColors?: Record<string, string>,
): Promise<CohortMappingResult> {
  return request<CohortMappingResult>(`/dsm/systems/${systemId}/cohort-mappings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      mfa_system_id: systemId,
      mappings,
      // Patch 4AK — row colors round-trip in the same payload.
      row_colors: rowColors ?? {},
    }),
  })
}

export async function getCohortMappings(systemId: string): Promise<CohortMapping> {
  return request<CohortMapping>(`/dsm/systems/${systemId}/cohort-mappings`)
}

export async function uploadCohortMappings(
  systemId: string,
  file: File,
): Promise<CohortMappingResult> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${API_BASE}/dsm/systems/${systemId}/cohort-mappings/upload`, _withProjectHeader({
    method: 'POST',
    body: form,
  }))
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(detail || `Upload failed (${res.status})`)
  }
  return res.json()
}

export async function downloadCohortMappingsTemplate(
  systemId: string,
  systemName = '',
): Promise<void> {
  const url = `${API_BASE}/dsm/systems/${encodeURIComponent(systemId)}/cohort-mappings/template`
  const res = await fetch(url, _withProjectHeader())
  if (!res.ok) {
    const body = await res.text().catch(() => '')
    throw new Error(`Template download failed (${res.status}) ${url}: ${body || '(no body)'}`)
  }
  await saveResponse(res, templateName('cohort-mappings', systemName, 'xlsx'))
}

/** Result of validating an uploaded subsystem cohort-mapping .xlsx. Mirrors
 *  {@link DependencyRuleImportResult}: `{ok:true, mappings}` (200) or
 *  `{ok:false, errors}` (422). Throws on a hard failure (wrong type, unreadable
 *  workbook, missing sheet/columns) so the caller shows a toast. */
export type SubsystemCohortMappingImportResult =
  | { ok: true; mappings: Record<string, SubsystemCohortMapping> }
  | { ok: false; errors: DependencyRuleImportError[] }

/** Native download of the subsystem's populated cohort-mapping Excel template,
 *  named by the backend: `TPL-cohort-mappings_<Subsystem>.xlsx`. */
export async function downloadSubsystemCohortMappingTemplate(
  systemId: string,
  subsystemId: string,
  subsystemName: string,
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/dsm/systems/${systemId}/cohort-mapping/template?subsystem_id=${encodeURIComponent(subsystemId)}`,
    _withProjectHeader({ method: 'GET' }),
  )
  if (!res.ok) throw await _transferError(res)
  await saveResponse(res, templateName('cohort-mappings', subsystemName, 'xlsx'))
}

/** Parse + validate an uploaded subsystem cohort-mapping .xlsx (validate-only —
 *  does not save; the caller confirms + saves via the subsystem update). */
export async function importSubsystemCohortMapping(
  systemId: string,
  subsystemId: string,
  file: File,
): Promise<SubsystemCohortMappingImportResult> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(
    `${API_BASE}/dsm/systems/${systemId}/cohort-mapping/import?subsystem_id=${encodeURIComponent(subsystemId)}`,
    _withProjectHeader({ method: 'POST', body: form }),
  )
  if (res.status === 200 || res.status === 422) {
    return (await res.json()) as SubsystemCohortMappingImportResult
  }
  throw await _transferError(res)
}

export interface DSMLCARunOptions {
  scope: 'inflows' | 'outflows' | 'stock' | 'all'
  yearStart?: number | null
  yearEnd?: number | null
  parameterSetId?: string | null
}

export async function runDSMLCA(
  systemId: string,
  methods: string[][],
  opts: DSMLCARunOptions,
): Promise<DSMLCABatchResult> {
  const res = await request<DSMLCABatchResult>(`/dsm/systems/${systemId}/dsm-lca`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      methods,
      scope: opts.scope,
      year_start: opts.yearStart ?? null,
      year_end: opts.yearEnd ?? null,
      parameter_set_id: opts.parameterSetId ?? null,
    }),
  })
  recordComputation({
    module: 'DSM × LCA',
    description: `${methods.length} method${methods.length === 1 ? '' : 's'} · ${opts.scope}`,
    metrics: res.compute_metrics,
  })
  return res
}

export async function getDSMLCAResult(systemId: string): Promise<DSMLCABatchResult> {
  return request<DSMLCABatchResult>(`/dsm/systems/${systemId}/dsm-lca`)
}

export async function exportDSMLCA(systemId: string, year?: number | null): Promise<void> {
  const qs = year != null ? `?year=${year}` : ''
  const res = await fetch(`${API_BASE}/dsm/systems/${systemId}/dsm-lca/export${qs}`, _withProjectHeader({ method: 'POST' }))
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'LCA', subject: '', fallback: 'system', ext: 'xlsx' }))
}

// ── Material Flows ──────────────────────────────────────────────────────────

export interface MaterialSeries {
  name: string
  unit: string
  ecoinvent_name: string
  ecoinvent_code: string
  stage: string
  component: string
  values: Record<number, number>
  by_archetype: Record<string, Record<number, number>>
  evolution_method: string | null
  evolution_rate: number | null
  subsystem_id?: string
  subsystem_name?: string
}

export interface MaterialFlowSubsystemRef {
  id: string
  name: string
}

export interface MaterialFlowResult {
  scope: string
  stages_included: string[]
  year_start: number
  year_end: number
  group_by: string
  materials: MaterialSeries[]
  elapsed_seconds: number
  subsystems?: MaterialFlowSubsystemRef[]
  warnings?: string[]
  compute_metrics?: ComputeMetrics | null
  unit_name?: string
  system_units_by_year?: Record<number, number>
  archetype_units_by_year?: Record<string, Record<number, number>>
}

export async function calculateMaterialFlows(
  systemId: string,
  body: {
    scope: string
    year_start?: number | null
    year_end?: number | null
    group_by?: string
    // Patch 4M — in-task scenario fields. Both default to null /
    // unset for backward compat.
    dsm_scenario_id?: string | null
    parameter_scenario?: string | null
  },
): Promise<MaterialFlowResult> {
  const res = await request<MaterialFlowResult>(`/dsm/systems/${systemId}/material-flows`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  recordComputation({
    module: 'MFA',
    description: `Material flows · ${body.scope}`,
    metrics: res.compute_metrics,
  })
  return res
}

// Patch 4M — multi-axis fan-out for Material Flows.
//
// Sync server-side loop, returns a flat envelope. axisConflict applies:
// at most one of `dsm_scenario_ids` / `parameter_scenarios` may be
// non-empty.
export interface MaterialFlowScenarioRun {
  axis: 'dsm' | 'parameter'
  scenario_id: string
  scenario_label: string
  result: MaterialFlowResult
}
export interface MultiMaterialFlowResult {
  axis: 'dsm' | 'parameter'
  runs: MaterialFlowScenarioRun[]
  elapsed_seconds: number
}

export async function calculateMaterialFlowsMulti(
  systemId: string,
  body: {
    scope: string
    year_start?: number | null
    year_end?: number | null
    group_by?: string
    dsm_scenario_ids?: string[] | null
    parameter_scenarios?: string[] | null
  },
): Promise<MultiMaterialFlowResult> {
  return request<MultiMaterialFlowResult>(
    `/dsm/systems/${systemId}/material-flows-multi`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    },
  )
}

export async function exportMaterialFlows(
  systemId: string,
  scope: string,
  yearStart: number | null,
  yearEnd: number | null,
): Promise<void> {
  const params = new URLSearchParams({ scope })
  if (yearStart != null) params.set('year_start', String(yearStart))
  if (yearEnd != null) params.set('year_end', String(yearEnd))
  const res = await fetch(`${API_BASE}/dsm/systems/${systemId}/material-flows/export?${params}`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'MFA', subject: '', fallback: 'system', params: [scope], ext: 'xlsx' }))
}

// ── WebSocket helper ──────────────────────────────────────────────────────────

export function connectToTask(
  path: string,
  onMessage: (data: TaskProgressMessage) => void,
  onError?: (e: Event) => void,
  onClose?: (e: CloseEvent) => void,
): WebSocket {
  const ws = new WebSocket(`${WS_BASE}${path}`)
  ws.onmessage = (e) => {
    try {
      onMessage(JSON.parse(e.data))
    } catch { /* ignore malformed frames */ }
  }
  if (onError) ws.onerror = onError
  if (onClose) ws.onclose = onClose
  return ws
}

// ── Phase 3A: Prospective LCA ────────────────────────────────────────────────

export interface PLCAScenarios {
  iams: string[]
  ssps: string[]
  ssps_by_iam: Record<string, string[]>
  years: number[]
  key_configured: boolean
  /** Installed premise version, e.g. "2.5.2". */
  premise_version?: string
  /** ecoinvent versions that premise accepts, oldest first. */
  ecoinvent_versions?: string[]
}

/** The base database's ecoinvent version and whether premise accepts it. */
export interface PLCABaseVersion {
  base_db: string
  version: string | null
  /** "metadata" or "name"; null when the version could not be determined. */
  source: string | null
  supported: boolean
  premise_version: string
  /** Why generation would be refused; null when supported. */
  message: string | null
}

export type PLCAMode = 'separate' | 'superstructure'

export interface ProspectiveDB {
  name: string
  base_db: string
  iam: string
  ssp: string
  year: number | null
  years: number[]
  mode: PLCAMode
  sdf_path?: string | null
  created_at: string
  /**
   * True when these per-year databases came from the superstructure FALLBACK.
   *
   * Not a quality signal — the content is identical either way, because the
   * fallback fires only in the write step, after premise has already produced
   * the transformed databases. It is a durable record, because the generation
   * warning is transient and the registry is what someone reads months later.
   */
  fallback?: boolean
}

export interface PLCAGenerateRequest {
  base_db: string
  iam: string
  ssp: string
  years: number[]
  source_version?: string
  system_model?: string
  mode?: PLCAMode
}

export interface PLCAGenerateResponse {
  task_id: string
  planned_names: string[]
  mode: PLCAMode
}

/** One generation stage and its elapsed seconds (the running one so far). */
export interface PLCAStage {
  label: string
  seconds: number
  done: boolean
}

export interface PLCAProgressMessage {
  type: 'progress' | 'done' | 'error' | 'cancelled'
  stage?: string
  pct?: number
  /** Every stage so far, in order: Setup, Calculations (all years),
   * Preparing / Writing per year, Done. */
  stages?: PLCAStage[]
  written?: string[]
  error?: string
  task_id?: string
}

export async function getPLCAScenarios(): Promise<PLCAScenarios> {
  const res = await fetch(`${API_BASE}/plca/scenarios`, _withProjectHeader())
  if (!res.ok) throw new Error(`GET /plca/scenarios failed: ${res.status}`)
  return res.json()
}

export async function getPLCADatabases(): Promise<ProspectiveDB[]> {
  const res = await fetch(`${API_BASE}/plca/databases`, _withProjectHeader())
  if (!res.ok) throw new Error(`GET /plca/databases failed: ${res.status}`)
  return res.json()
}

export async function getPLCABaseVersion(name: string): Promise<PLCABaseVersion> {
  const res = await fetch(
    `${API_BASE}/plca/base-version?name=${encodeURIComponent(name)}`, _withProjectHeader(),
  )
  if (!res.ok) throw new Error(`GET /plca/base-version failed: ${res.status}`)
  return res.json()
}

/** Every non-prospective database of the active project, with the verdict
 *  getPLCABaseVersion gives for each; supported ones first. */
export async function getPLCABaseCandidates(): Promise<PLCABaseVersion[]> {
  const res = await fetch(`${API_BASE}/plca/base-candidates`, _withProjectHeader())
  if (!res.ok) throw new Error(`GET /plca/base-candidates failed: ${res.status}`)
  return res.json()
}

export async function startPLCAGeneration(body: PLCAGenerateRequest): Promise<PLCAGenerateResponse> {
  const res = await fetch(`${API_BASE}/plca/generate`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) {
    const text = await res.text()
    const refusal = _projectRefusalError(res.status, text)
    if (refusal) throw refusal
    // A refusal (unsupported ecoinvent version, no key) carries a sentence
    // meant for the user in `detail`; show that, not the raw JSON.
    let detail: unknown = null
    try { detail = (JSON.parse(text) as { detail?: unknown }).detail } catch { /* not JSON */ }
    if (typeof detail === 'string' && detail) throw new Error(detail)
    throw new Error(`POST /plca/generate failed: ${res.status} ${text}`)
  }
  return res.json()
}

export async function deletePLCADatabase(name: string): Promise<void> {
  const res = await fetch(`${API_BASE}/plca/databases/${encodeURIComponent(name)}`, _withProjectHeader({ method: 'DELETE' }))
  if (!res.ok) throw new Error(`DELETE /plca/databases failed: ${res.status}`)
}

export interface PremiseKeyStatus {
  configured: boolean
  path: string
}

export async function getPremiseKeyStatus(): Promise<PremiseKeyStatus> {
  // The key-status endpoint is project-independent and always 200s when reached
  // — so a "Load failed"/"Failed to fetch" here is a first-paint network race
  // (the backend connection wasn't ready yet), not a real endpoint failure.
  // Retry transiently so a mount-time blip self-heals instead of sticking a
  // stale error banner (same class + fix as the AESA config load, Patch 5AM).
  return withTransientRetry(async () => {
    const res = await fetch(`${API_BASE}/plca/key/status`, _withProjectHeader())
    if (!res.ok) throw new Error(`GET /plca/key/status failed: ${res.status}`)
    return res.json()
  })
}

export async function savePremiseKey(key: string): Promise<void> {
  const res = await fetch(`${API_BASE}/plca/key`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key }),
  }))
  if (!res.ok) {
    let detail: string
    try { detail = (await res.json()).detail ?? (await res.text()) } catch { detail = await res.text() }
    throw new Error(detail || `POST /plca/key failed: ${res.status}`)
  }
}

export async function deletePremiseKey(): Promise<void> {
  const res = await fetch(`${API_BASE}/plca/key`, _withProjectHeader({ method: 'DELETE' }))
  if (!res.ok) throw new Error(`DELETE /plca/key failed: ${res.status}`)
}

export function connectToPLCATask(
  taskId: string,
  onMessage: (data: PLCAProgressMessage) => void,
  onError?: (e: Event) => void,
): WebSocket {
  const ws = new WebSocket(`${WS_BASE}/plca/ws/${encodeURIComponent(taskId)}`)
  ws.onmessage = (e) => {
    try {
      onMessage(JSON.parse(e.data))
    } catch { /* ignore malformed */ }
  }
  if (onError) ws.onerror = onError
  return ws
}

// ── Phase 3C: Impact Assessment (unified) ────────────────────────────────────

export interface ProspectiveScenarioRef {
  base_db: string
  iam: string
  ssp: string
}

export interface ImpactAssessmentRequest {
  mode: 'static' | 'projected'
  mfa_system_id: string
  scope: 'inflows' | 'outflows' | 'stock' | 'all'
  methods: string[][]
  year_start?: number | null
  year_end?: number | null
  base_db?: string | null
  scenario?: ProspectiveScenarioRef | null
  parameter_set_id?: string | null
  /** Optional multi-scenario sweep: one task is launched per entry. */
  scenarios?: string[] | null
  /** Multi-LCI-scenario projected runs: pass N prospective scenarios to run
   *  sequentially under a single task_id. ``len === 1`` collapses to legacy
   *  single-scenario semantics. Takes precedence over ``scenario``. */
  lci_scenarios?: ProspectiveScenarioRef[] | null
  /** Singular, in-task: when set, the backend simulates this DSM scenario
   *  fresh (without polluting ``_proj_results``) and runs the pipeline
   *  against it. When unset, the cached active-scenario sim is used. */
  dsm_scenario_id?: string | null
  /** List form for ``/impact/calculate-scenarios`` fan-out: spawn one task
   *  per id, threading each into per-task ``dsm_scenario_id``. Mutually
   *  exclusive with ``scenarios`` (parameter axis). */
  dsm_scenario_ids?: string[] | null
  /** Paired DSM × LCI co-variation (Patch 2F): one task per pair, threading
   *  both ``dsm_scenario_id`` (singular) AND ``scenario`` (singular LCI ref)
   *  into the per-task body. Mutually exclusive with ``scenarios``,
   *  ``dsm_scenario_ids``, and multi-LCI ``lci_scenarios``. */
  paired_scenarios?: PairedDSMLCIRef[] | null
  /** Projected-mode prospective-LCA temporal handling. ``'block'`` (default):
   *  per-year nearest-earlier premise anchor db (step at anchors).
   *  ``'interpolate'``: blend the two bracketing-anchor solves linearly
   *  (smooth). Default ``'block'`` → no drift; interpolate is opt-in. */
  temporal_mode?: 'block' | 'interpolate'
}

export interface ImpactAssessmentMeta {
  mode: 'static' | 'projected'
  mfa_system_id: string
  scope: 'inflows' | 'outflows' | 'stock' | 'all'
  year_start?: number | null
  year_end?: number | null
  base_db?: string | null
  scenario?: ProspectiveScenarioRef | null
  parameter_set_id?: string | null
  /** Echoed back from ``ImpactAssessmentRequest.dsm_scenario_id`` when the
   *  request explicitly named a DSM scenario; otherwise None. */
  dsm_scenario_id?: string | null
  year_to_database: Record<number, string>
  warnings?: string[]
  /** How the links to the base were found in each prospective database (one
   * per database, i.e. per year). Empty without a prospective database. */
  link_translation?: LinkTranslationSummary[]
}

export interface ImpactAssessmentResult {
  /** Known limits of the methods and databases used. Absent on results from before 0.5.7. */
  known_limits?: KnownLimit[] | null
  /** Indicators this result cannot speak for (a PARTIAL authored activity with no
   *  characterised flow for that method). Absent on results stored before step 4. */
  coverage_gaps?: CoverageGap[] | null
  task_id: string
  meta: ImpactAssessmentMeta
  results: DSMLCAResult[]
  elapsed_seconds?: number | null
  /** Discriminator. Single-scenario projected/static runs return the legacy
   *  shape (no field present, treat as ``'system_level'``). */
  result_type?: 'system_level'
}

export interface ScenarioProjectedResult {
  scenario: ProspectiveScenarioRef
  result: ImpactAssessmentResult
}

export interface MultiScenarioProjectedImpactResult {
  result_type: 'multi_scenario_projected'
  task_id: string
  meta: ImpactAssessmentMeta
  scenarios: ScenarioProjectedResult[]
  elapsed_seconds?: number | null
}

export type ImpactResultEnvelope =
  | ImpactAssessmentResult
  | MultiScenarioProjectedImpactResult

export function isMultiScenarioProjected(
  r: ImpactResultEnvelope,
): r is MultiScenarioProjectedImpactResult {
  return (r as MultiScenarioProjectedImpactResult).result_type === 'multi_scenario_projected'
}

export interface ParamScenarioImpactResult {
  scenario: string
  result: ImpactAssessmentResult
}

/** Frontend-assembled envelope for multi-parameter Excel export. Mirrors the
 *  multi-LCI envelope shape but without a backend ``task_id`` — multi-param
 *  fan-out runs as N parallel single-scenario tasks under
 *  ``/impact/calculate-scenarios``, so the envelope is built client-side from
 *  the per-scenario task results. The backend reads the active project's
 *  parameter table to populate the index sheet's varying-parameters columns. */
export interface MultiParamImpactResult {
  result_type: 'multi_param'
  meta: ImpactAssessmentMeta
  scenarios: ParamScenarioImpactResult[]
  elapsed_seconds?: number | null
}

export interface DSMScenarioImpactResult {
  scenario_id: string
  scenario_name: string
  result: ImpactAssessmentResult
}

/** Frontend-assembled envelope for multi-DSM-scenario fan-out (Patch 2E.2).
 *  Topology mirrors ``MultiParamImpactResult``: N parallel single-scenario
 *  tasks under ``/impact/calculate-scenarios`` (DSM branch), envelope built
 *  client-side from per-task results. ``scenario_name`` is echoed at fan-out
 *  time so the envelope is self-contained for downstream consumers. */
export interface MultiDSMImpactResult {
  result_type: 'multi_dsm'
  meta: ImpactAssessmentMeta
  scenarios: DSMScenarioImpactResult[]
  elapsed_seconds?: number | null
}

export function isMultiDSM(
  r: { result_type?: string } | null | undefined,
): r is MultiDSMImpactResult {
  return !!r && (r as MultiDSMImpactResult).result_type === 'multi_dsm'
}

/** Patch 2F — Paired DSM × LCI scenario co-variation.
 *
 * One pair = one DSM scenario id matched 1:1 with one prospective LCI ref.
 * The pair list defines N paired runs that produce one task each (parallel
 * to multi-DSM topology, NOT a Cartesian product). */
export interface PairedDSMLCIRef {
  dsm_scenario_id: string
  lci_scenario: ProspectiveScenarioRef
}

export interface PairedScenarioImpactResult {
  dsm_scenario_id: string
  dsm_scenario_name: string
  lci_scenario: ProspectiveScenarioRef
  /** Pre-computed verbose label echoed at fan-out time, keeps the envelope
   *  self-contained for the Excel builder and Comparison tab consumers. */
  lci_scenario_label: string
  result: ImpactAssessmentResult
}

/** Frontend-assembled envelope for paired DSM×LCI fan-out. Topology mirrors
 *  ``MultiDSMImpactResult`` / ``MultiParamImpactResult``: N parallel single-
 *  scenario tasks under ``/impact/calculate-scenarios`` (paired branch),
 *  envelope built client-side from per-task results. */
export interface MultiPairedImpactResult {
  result_type: 'multi_paired_dsm_lci'
  meta: ImpactAssessmentMeta
  scenarios: PairedScenarioImpactResult[]
  elapsed_seconds?: number | null
}

export function isMultiPaired(
  r: { result_type?: string } | null | undefined,
): r is MultiPairedImpactResult {
  return !!r && (r as MultiPairedImpactResult).result_type === 'multi_paired_dsm_lci'
}

/** Deterministic pair key used as response dict key and as the pair's
 *  identity in the frontend store. Format mirrors the backend orchestrator
 *  exactly so frontend lookups match server-issued task_id keys. */
export function pairKey(p: PairedDSMLCIRef): string {
  const { dsm_scenario_id, lci_scenario: r } = p
  return `${dsm_scenario_id}::${r.base_db}::${r.iam}::${r.ssp}`
}

/** Short, repeated-use label for chart legends and discriminator columns.
 *  Format: ``<dsm_name> × <iam>/<ssp>`` (drops base_db). */
export function pairedShortLabel(
  dsmName: string, ref: ProspectiveScenarioRef,
): string {
  return `${dsmName} × ${ref.iam}/${ref.ssp}`
}

/** Verbose label for tooltips and the index sheet.
 *  Format: ``<dsm_name> stock × <base_db>/<iam>/<ssp>``. */
export function pairedFullLabel(
  dsmName: string, ref: ProspectiveScenarioRef,
): string {
  return `${dsmName} stock × ${ref.base_db}/${ref.iam}/${ref.ssp}`
}

export interface ImpactProgressMessage {
  type: 'progress' | 'done' | 'error' | 'cancelled'
  stage?: string
  pct?: number
  methods_calculated?: number
  year_to_database?: Record<number, string>
  elapsed_seconds?: number
  error?: string
  task_id?: string
  /** Multi-scenario done frames carry this discriminator + count. */
  result_type?: 'multi_scenario_projected'
  scenarios_calculated?: number
}

export interface ImpactComparePoint {
  year: number
  static_impact: number
  projected_impact: number
  delta: number
  delta_pct: number | null
}

export interface ImpactCompareMethodResult {
  method: string[]
  method_label: string
  unit: string
  points: ImpactComparePoint[]
  total_static: number
  total_projected: number
  total_delta: number
  total_delta_pct: number | null
}

export interface ImpactCompareResult {
  mfa_system_id: string
  scope: string
  methods: ImpactCompareMethodResult[]
}

export async function startImpactCalculation(body: ImpactAssessmentRequest): Promise<{ task_id: string }> {
  const res = await fetch(`${API_BASE}/impact/calculate`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(_projectRefusal(res.status, detail) ?? `POST /impact/calculate failed: ${res.status} ${detail}`)
  }
  return res.json()
}

/** Launch one impact task per scenario. The backend returns
 *  ``{scenarios: {scenario_name: task_id}}``; poll each task via
 *  ``getImpactResults`` and assemble the multi-scenario view client-side. */
export async function startImpactScenarios(
  body: ImpactAssessmentRequest,
): Promise<{ scenarios: Record<string, string> }> {
  const res = await fetch(`${API_BASE}/impact/calculate-scenarios`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(_projectRefusal(res.status, detail) ?? `POST /impact/calculate-scenarios failed: ${res.status} ${detail}`)
  }
  return res.json()
}

export async function getImpactResults(taskId: string): Promise<ImpactResultEnvelope> {
  const res = await fetch(`${API_BASE}/impact/results/${encodeURIComponent(taskId)}`, _withProjectHeader())
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`GET /impact/results failed: ${res.status} ${detail}`)
  }
  return res.json()
}

export async function compareImpact(
  staticTaskId: string,
  projectedTaskId: string,
): Promise<ImpactCompareResult> {
  const res = await fetch(`${API_BASE}/impact/compare`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ static_task_id: staticTaskId, projected_task_id: projectedTaskId }),
  }))
  if (!res.ok) throw new Error(`POST /impact/compare failed: ${res.status}`)
  return res.json()
}

export interface ImpactExportBody {
  task_id?: string | null
  result?: ImpactAssessmentResult | null
  /** When set, the backend routes the export through the multi-scenario
   *  builder (LCI Scenario column on every data sheet). */
  multi_result?: MultiScenarioProjectedImpactResult | null
  /** When set, the backend routes through ``_build_multi_param_workbook``
   *  (Sensitivity case column on every data sheet, Parameter Scenarios
   *  index). Mutually exclusive with ``multi_result``. */
  multi_param_result?: MultiParamImpactResult | null
  /** When set, routes through ``_build_multi_dsm_workbook`` (DSM scenario
   *  column on every data sheet). Builder ships in Patch 2E.3; until then
   *  the backend route 501s on a lone ``multi_dsm_result``. Mutually
   *  exclusive with ``multi_result`` and ``multi_param_result``. */
  multi_dsm_result?: MultiDSMImpactResult | null
  /** Patch 2F — paired DSM × LCI envelope. Routes through
   *  ``_build_multi_paired_workbook`` (Pair column on every data sheet).
   *  Mutually exclusive with all other multi-axis envelopes. */
  multi_paired_result?: MultiPairedImpactResult | null
  year?: number | null
  compare_task_id?: string | null
  compare_result?: ImpactAssessmentResult | null
}

export async function exportImpact(body: ImpactExportBody): Promise<void> {
  const res = await fetch(`${API_BASE}/impact/export`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) throw new Error(`POST /impact/export failed: ${res.status} ${await res.text()}`)
  await saveResponse(res, exportName({ kind: 'LCA', subject: '', fallback: 'system', ext: 'xlsx' }))
}

// Patch 4G — Single-product Impact Assessment exports. Three sibling
// endpoints, one per sub-tab. Each returns a binary xlsx with a
// server-generated filename in Content-Disposition.

export interface SingleProductStaticScenarioPayload {
  label: string
  result: ArchetypeLCACalculateResult
}
export interface SingleProductProspectiveRunPayload {
  db_name: string
  year: number | null
  iam: string
  ssp: string
  result: ArchetypeLCACalculateResult
}

async function _downloadXlsx(url: string, body: unknown, fallbackName: string): Promise<void> {
  const res = await fetch(url, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) throw new Error(`POST ${url} failed: ${res.status} ${await res.text()}`)
  await saveResponse(res, fallbackName)
}

// Patch 5K+ — stage-amount provenance (preset + lifetime + resolved amounts),
// reusing 5J's shape. Single archetype → a single instance (not a dict like
// the multi-item export). Threaded into the single-product export requests so
// the Configuration block can record preset/lifetime alongside the amounts.
export interface StageAmountsMeta {
  /** '1year' | 'custom' ('lifetime' only on results made before it was removed). */
  preset: string
  /** The years entered under Custom; null when none were entered. */
  lifetime: number | null
  /** The parameter the lifetime came from, when one was referenced. */
  lifetime_param?: string | null
  amounts: Record<string, number>
}

export async function exportSingleProductStatic(
  archetypeName: string,
  scope: string,
  scenarios: SingleProductStaticScenarioPayload[],
  stageAmountsMeta?: StageAmountsMeta,
): Promise<void> {
  await _downloadXlsx(
    `${API_BASE}/impact/export-single-product-static`,
    { archetype_name: archetypeName, scope, scenarios, stage_amounts_meta: stageAmountsMeta ?? null },
    exportName({ kind: 'LCA', subject: archetypeName, ext: 'xlsx' }),
  )
}

export async function exportSingleProductProspective(
  archetypeName: string,
  scope: string,
  runs: SingleProductProspectiveRunPayload[],
  stageAmountsMeta?: StageAmountsMeta,
): Promise<void> {
  await _downloadXlsx(
    `${API_BASE}/impact/export-single-product-prospective`,
    { archetype_name: archetypeName, scope, runs, stage_amounts_meta: stageAmountsMeta ?? null },
    exportName({ kind: 'pLCA', subject: archetypeName, ext: 'xlsx' }),
  )
}

export async function exportSingleProductComparison(
  archetypeName: string,
  scope: string,
  staticResult: ArchetypeLCACalculateResult,
  projectedRuns: SingleProductProspectiveRunPayload[],
  stageAmountsMeta?: StageAmountsMeta,
): Promise<void> {
  await _downloadXlsx(
    `${API_BASE}/impact/export-single-product-comparison`,
    {
      archetype_name: archetypeName,
      scope,
      static_result: staticResult,
      projected_runs: projectedRuns,
      stage_amounts_meta: stageAmountsMeta ?? null,
    },
    exportName({ kind: 'LCA-vs-pLCA', subject: archetypeName, ext: 'xlsx' }),
  )
}

export function connectToImpactTask(
  taskId: string,
  onMessage: (data: ImpactProgressMessage) => void,
  onError?: (e: Event) => void,
): WebSocket {
  const ws = new WebSocket(`${WS_BASE}/impact/ws/${encodeURIComponent(taskId)}`)
  ws.onmessage = (e) => {
    try {
      onMessage(JSON.parse(e.data))
    } catch { /* ignore malformed */ }
  }
  if (onError) ws.onerror = onError
  return ws
}

// ── Parameter System ─────────────────────────────────────────────────────────

/** New schema: parameter row with Base value + per-scenario overrides. The
 *  ``value`` field is a read-only convenience alias for ``base_value`` kept so
 *  older UI code (BOMTree, DependencyRulesEditor) can keep using ``p.value``
 *  during the scenarios rollout. */
export interface ParameterKeyframe {
  year: number
  value: number
}

export interface Parameter {
  name: string
  base_value: number
  value?: number // alias for base_value (back-compat)
  unit?: string | null
  description?: string | null
  category?: string | null
  scenario_overrides?: Record<string, number>
  // Optional year-varying trajectory (Phase 1). null/empty → scalar parameter.
  keyframes?: ParameterKeyframe[] | null
  /** Monte Carlo uncertainty on this parameter. Drawn ONCE per iteration and
   *  propagated through every expression referencing it, which is what keeps a
   *  shared driver correlated across rows. null → held at its resolved value. */
  uncertainty?: ParamUncertainty | null
  /** Fleet time basis wherever this parameter is referenced; null inherits
   *  the referencing row's basis. Only a keyframed parameter can tell the
   *  two apart. */
  time_basis?: TimeBasis | null
}

export interface RowUncertainty {
  pedigree?: Record<string, number> | null
  basic_variance?: number
  /** Direct 95% range multiplier. Wins over pedigree so the two never compound. */
  gsd2?: number | null
}

export interface ParamUncertainty {
  pedigree?: Record<string, number> | null
  basic_variance?: number
  /** Direct 95% range multiplier. Wins over pedigree so the two never compound. */
  gsd2?: number | null
}

export interface ParameterTable {
  parameters: Record<string, Parameter>
  scenarios: string[]
  categories: string[]
  created_at?: string | null
  updated_at?: string | null
}

export const BASE_SCENARIO = 'Base'

/** Resolve a single parameter's value under ``scenario`` (empty cell =
 *  inherit from base). Falls back to ``base_value`` for unknown scenarios. */
export function resolveParameterValue(p: Parameter, scenario: string | null): number {
  if (!scenario || scenario === BASE_SCENARIO) return p.base_value
  const ov = p.scenario_overrides?.[scenario]
  if (ov === undefined || ov === null) return p.base_value
  return ov
}

export interface ScenarioCreatePayload {
  name: string
  copy_from?: string | null
}

export interface ScenarioRenamePayload {
  old_name: string
  new_name: string
}

// ── Legacy types, preserved for callers still reading ``ParameterSet`` ──

export interface ParameterSet {
  id?: string | null
  name: string
  parameters: Parameter[]
  created_at?: string | null
  updated_at?: string | null
}

export interface ParameterSetSummary {
  id: string
  name: string
  parameter_count: number
  categories: string[]
  created_at: string
  updated_at: string
}

export interface ResolveResult {
  expression: string
  value: number | null
  error: string | null
  references: string[]
}

export interface ValidateResult {
  results: ResolveResult[]
}

// ── New ParameterTable API ──────────────────────────────────────────────────

export async function getParameterTable(): Promise<ParameterTable> {
  return request<ParameterTable>('/parameters/table')
}

export async function updateParameterTable(body: {
  parameters?: Record<string, Parameter> | null
  scenarios?: string[] | null
  categories?: string[] | null
}): Promise<ParameterTable> {
  return request<ParameterTable>('/parameters/table', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function createScenario(
  body: ScenarioCreatePayload,
): Promise<ParameterTable> {
  return request<ParameterTable>('/parameters/table/scenarios', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function deleteScenario(name: string): Promise<ParameterTable> {
  return request<ParameterTable>(
    `/parameters/table/scenarios/${encodeURIComponent(name)}`,
    { method: 'DELETE' },
  )
}

export async function renameScenario(
  body: ScenarioRenamePayload,
): Promise<ParameterTable> {
  return request<ParameterTable>('/parameters/table/scenarios', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function exportParameterTable(): Promise<void> {
  const res = await fetch(`${API_BASE}/parameters/export`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'Params', subject: '', fallback: 'project', ext: 'xlsx' }))
}

export async function importParameterTable(
  file: File,
  mode: 'replace' | 'merge' = 'replace',
): Promise<ParameterTable> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${API_BASE}/parameters/import?mode=${mode}`, _withProjectHeader({
    method: 'POST',
    body: form,
  }))
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

// ── Legacy ParameterSet API (kept for back-compat) ─────────────────────────

export async function listParameterSets(): Promise<ParameterSetSummary[]> {
  return request<ParameterSetSummary[]>('/parameters/sets')
}

export async function getParameterSet(setId: string): Promise<ParameterSet> {
  return request<ParameterSet>(`/parameters/sets/${encodeURIComponent(setId)}`)
}

export async function createParameterSet(body: {
  name: string; parameters: Parameter[]
}): Promise<ParameterSet> {
  return request<ParameterSet>('/parameters/sets', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function updateParameterSet(
  setId: string,
  body: { name?: string | null; parameters?: Parameter[] | null },
): Promise<ParameterSet> {
  return request<ParameterSet>(`/parameters/sets/${encodeURIComponent(setId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function deleteParameterSet(setId: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(
    `/parameters/sets/${encodeURIComponent(setId)}`,
    { method: 'DELETE' },
  )
}

export async function duplicateParameterSet(
  setId: string,
  newName?: string | null,
): Promise<ParameterSet> {
  const q = newName ? `?new_name=${encodeURIComponent(newName)}` : ''
  return request<ParameterSet>(
    `/parameters/sets/${encodeURIComponent(setId)}/duplicate${q}`,
    { method: 'POST' },
  )
}

export async function resolveExpression(
  expression: string,
  parameterSetId?: string | null,
): Promise<ResolveResult> {
  return request<ResolveResult>('/parameters/resolve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expression, parameter_set_id: parameterSetId ?? null }),
  })
}

export async function validateExpressions(
  expressions: string[],
  parameterSetId?: string | null,
): Promise<ValidateResult> {
  return request<ValidateResult>('/parameters/validate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expressions, parameter_set_id: parameterSetId ?? null }),
  })
}

export async function downloadParameterTemplate(): Promise<void> {
  const res = await fetch(`${API_BASE}/parameters/template`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, templateName('Params', 'MApper', 'xlsx'))
}

export async function importParameterSet(
  file: File,
  opts?: { name?: string | null; replaceSetId?: string | null },
): Promise<ParameterSet> {
  const params = new URLSearchParams()
  if (opts?.name) params.set('name', opts.name)
  if (opts?.replaceSetId) params.set('replace_set_id', opts.replaceSetId)
  const form = new FormData()
  form.append('file', file)
  const qs = params.toString() ? `?${params}` : ''
  const res = await fetch(`${API_BASE}/parameters/sets/import${qs}`, _withProjectHeader({
    method: 'POST',
    body: form,
  }))
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

// ── Phase 2B: AESA — Multi-D allocation model (Ferhati et al., SETAC 36th) ───

export type SharingPrincipleId = 'EpC' | 'IN' | 'AGR' | 'LA' | 'AR'
export type PBBoundaryType = 'cumulative' | 'flow'
export type PBStatus2023 = 'safe' | 'exceeded' | 'increasing_risk' | 'regional'
export type AESAZone = 'safe' | 'zone_of_uncertainty' | 'high_risk'

export interface PlanetaryBoundary {
  id: string
  name: string
  control_variable: string
  ef_indicator: string
  pb_value: number
  unit: string
  zone_of_uncertainty: [number, number]
  boundary_type: PBBoundaryType
  status_2023: PBStatus2023
  provisional?: boolean
  /** Label for space-constrained surfaces. Absent for Sala2020_EF, whose
   *  `name` is already EF's short category name — a duplicate string would be
   *  two copies that can drift. Consumers fall back to `name`. */
  short_name?: string | null
  /** GLOSSARY ONLY — the abbreviation LCA readers recognise (AP, HTPc…),
   *  from CML/ILCD convention. EF defines no per-category acronyms, so MApper
   *  never renders this as a label; the glossary shows it as
   *  "commonly written AP". */
  conventional_acronym?: string | null
  /** GLOSSARY ONLY: where this value comes from, when it is not the set's `source`. */
  source?: string | null
}

export interface BoundarySet {
  id: string
  name: string
  source: string
  /** GLOSSARY ONLY: what a reader must know about the set's values. */
  note?: string | null
  boundaries: Record<string, PlanetaryBoundary>
}

export interface SharingPrincipleConfig {
  principle: SharingPrincipleId
  justification: string
  system_value: number
  global_value: number
  system_time_series?: Record<number, number> | null
  global_time_series?: Record<number, number> | null
}

export interface MultiDConfig {
  layer1: Record<string, SharingPrincipleConfig>
  layer2_sector_share: number
  layer2_source: string
}

// ── N-layer downscaling chain + presets ─────────────────────────────────────

export type PrincipleMode = 'category_specific' | 'fixed'

export interface PrincipleDefinition {
  id: string
  name: string
  description?: string
}

export interface CategoryAssignment {
  pb_id: string
  principle_id: string
  justification?: string
}

/** Layer data: principle_id → year → [system_value, global_value]. */
export type LayerData = Record<string, Record<number, [number, number]>>

/** How a principle's sparse year series is read BETWEEN the years supplied.
 *  'step' (the default, and the behaviour of every configuration written
 *  before this existed) holds each value until the next supplied year;
 *  'interpolate' draws a straight line. Both clamp at the ends. */
export type ResolutionMode = 'step' | 'interpolate'

export interface DownscalingLayer {
  layer_number: number
  name: string
  principle_mode: PrincipleMode
  fixed_principle?: string | null
  description?: string
  data: LayerData
  /** Principle id → resolution mode. Keyed per (layer, principle) because
   *  `data` is: one layer can hold a moving EpC series beside a frozen AR
   *  one. Only non-default entries are stored, so a missing key means
   *  'step' — the backend normalises explicit 'step' away. */
  resolution?: Record<string, ResolutionMode>
}

export interface DownscalingChain {
  layers: DownscalingLayer[]
}

export interface SharingPreset {
  id: string
  name: string
  description?: string
  built_in: boolean
  principles: PrincipleDefinition[]
  category_assignments: CategoryAssignment[]
  chain: DownscalingChain
  created_at?: string
  updated_at?: string
}

export interface SharingPresetCreate {
  name: string
  description?: string
  principles: PrincipleDefinition[]
  category_assignments: CategoryAssignment[]
  chain: DownscalingChain
}

export interface RatioCO2eConversion {
  kind: 'ratio'
  factor: number
  source: string
}

export interface CarbonBudgetConfig {
  initial_budget_gt: number
  budget_source: string
  start_year: number
  end_year: number
  projected_emissions: Record<number, number>
  ssp_scenario: string
  provisional?: boolean
  // CO2 vs CO2e/GHG budget basis. Backend default "CO2"; fresh frontend drafts
  // default to "CO2e_GHG". `co2e_conversion` carries the per-budget CO2→CO2e
  // factor so the CO2e basis is selectable for every budget.
  budget_basis?: 'CO2' | 'CO2e_GHG'
  co2e_conversion?: RatioCO2eConversion | null
}

export interface MethodPBMapping {
  method_tuple: string[]
  pb_id: string
  conversion_factor?: number
}

export interface AESAConfiguration {
  id: string
  name: string
  mfa_system_id: string | null  // null for a single-product configuration
  /**
   * Patch 4O — explicit DSM scenario id. ``null`` means "use whatever's
   * active when this config is loaded" (backward-compat default for
   * pre-Patch-4O configs).
   */
  dsm_scenario_id?: string | null
  impact_mode: 'static' | 'projected'
  boundary_set_id: string
  /** Legacy 2-layer config. Optional since the N-layer refactor. */
  multi_d?: MultiDConfig | null
  /** Inline preset snapshot (principles + assignments + chain). Preferred. */
  sharing?: SharingPreset | null
  /** Bookmark to the global preset this config was cloned from (UI only). */
  sharing_preset_id?: string | null
  carbon_budget: CarbonBudgetConfig | null
  method_mapping: MethodPBMapping[]
  created_at: string
  /** Single-product only: 'as_computed' (default) or 'per_year' (divide by the run's lifetime). */
  impact_basis?: 'as_computed' | 'per_year'
}

export interface AESAConfigurationCreate {
  name: string
  mfa_system_id: string | null  // null for a single-product configuration
  dsm_scenario_id?: string | null
  impact_mode?: 'static' | 'projected'
  boundary_set_id?: string
  multi_d?: MultiDConfig | null
  sharing?: SharingPreset | null
  sharing_preset_id?: string | null
  carbon_budget?: CarbonBudgetConfig | null
  method_mapping?: MethodPBMapping[]
  impact_basis?: 'as_computed' | 'per_year'
}

export interface SustainabilityRatioResult {
  year: number
  pb_id: string
  pb_name: string
  /** Label stamped from the boundary record — see aesaBoundaryLabels.ts. */
  pb_short_name?: string
  ef_indicator: string
  impact: number
  allocated_sos: number
  /** null when allocated SOS is 0 (e.g. carbon budget depleted). Treat as +∞; zone will be 'high_risk'. */
  sr: number | null
  zone: AESAZone
  /** Principle chosen at the (first) category_specific layer; null if none. */
  sharing_principle: string | null
  /** One factor per chain layer, in order. */
  layer_factors: number[]
  total_sharing_factor: number
  /** Legacy: layer_factors[0] and product-of-rest (kept for older readers). */
  sharing_factor_l1: number
  sharing_factor_l2: number
  boundary_type: PBBoundaryType
  confidence: 'high' | 'medium' | 'low'
  unit: string
  impact_by_cohort: Record<string, number>
  method_label: string
  /**
   * Global remaining carbon budget at `year`, in Gt CO₂ — only on cumulative
   * (carbon-budget) boundaries; null on flow boundaries and when no budget is
   * configured.
   *
   * The backend has emitted this since the carbon-budget path shipped; the
   * frontend type simply never declared it, which is how the timeline inset
   * came to re-derive the value (and to get it wrong by one year). Read this,
   * do not recompute it — see `budgetSeriesFromResults`.
   */
  remaining_budget_gt?: number | null
  /** `remaining_budget(year) / (end_year − year)`, Gt CO₂/yr. Same rule: the
   *  engine's per-year allocation, not something to re-derive here. */
  global_allocation_gt?: number | null
}

export interface AESAYearSummary {
  year: number
  safe: number
  zone_of_uncertainty: number
  high_risk: number
  total_assessed: number
}

/** One sensitivity case beside the base (backend `AESACase`). */
export interface AESACase {
  id: string
  kind: 'sharing' | 'parameter'
  label: string
  definition: string[]
  results: SustainabilityRatioResult[]
}

/** One choice on an axis of the case x sharing matrix. */
export interface AESAAxisEntry { id: string; label: string; definition: string[] }

/** The SRs of one (case, sharing) pair; (base, base) is ``results``. */
export interface AESACell { case: string; sharing: string; results: SustainabilityRatioResult[] }

export interface AESAComputeResult {
  /** Known limits of the mapped indicators, with the boundaries they feed. */
  known_limits?: AESAKnownLimit[] | null
  /** PB axes whose SR rests on a partial authored activity: unknown, not small. */
  coverage_gaps?: AESACoverageGap[] | null
  config_id: string | null
  results: SustainabilityRatioResult[]
  summary_by_year: AESAYearSummary[]
  missing_categories: string[]
  sensitivity?: Partial<Record<SharingPrincipleId, SustainabilityRatioResult[]>> | null
  compute_metrics?: ComputeMetrics | null
  /** What each impact is per (SR numerator). Echoed by compute. */
  impact_basis?: 'as_computed' | 'per_year'
  /** The lifetime divided by under 'per_year'; null otherwise. */
  lifetime_years?: number | null
  /** Selected sensitivity cases, in selection order. Absent on old results. */
  cases?: AESACase[]
  /** Case x sharing matrix: Base + parameter cases, base chain + principles.
   *  Absent on results made before it existed (read ``cases`` then). */
  case_axis?: AESAAxisEntry[]
  sharing_axis?: AESAAxisEntry[]
  matrix?: AESACell[]
  /** What fed the SR numerators, stamped at compute time (null on older results). */
  impact_source?: 'single_product_static' | 'single_product_prospective' | 'fleet_static' | 'fleet_projected' | null
}

export interface MultiDDefault {
  pb_id: string
  principle: SharingPrincipleId
  justification: string
}

export interface SharingDataLayer1 {
  description: string
  system_value: number
  global_value: number
  unit?: string
  source: string
  provisional?: boolean
}

export interface SharingData {
  entity: string
  sector: string
  year_base: number
  layer1_defaults: Record<SharingPrincipleId, SharingDataLayer1>
  layer2: { sector_share: number; source: string; provisional?: boolean }
}

export interface SSPTrajectory {
  id: string
  name: string
  source: string
  anchors_gt_co2: Record<string, number>
  projected_emissions: Record<number, number>
  provisional?: boolean
}

export interface CarbonBudgetOption {
  id: string
  name: string
  remaining_gt_from_2025: number
  source: string
  provisional?: boolean
  // Per-budget CO2→CO2e conversion (get_defaults attaches it) so switching the
  // budget option can patch the right factor onto the config.
  co2e_conversion?: RatioCO2eConversion | null
}

export interface AESADefaultsBundle {
  boundary_sets: BoundarySet[]
  multi_d_defaults: MultiDDefault[]
  sharing_data: SharingData
  ssp_trajectories: SSPTrajectory[]
  carbon_budget_options: CarbonBudgetOption[]
  default_multi_d: MultiDConfig
  default_carbon_budget: CarbonBudgetConfig
}

async function _aesaJson<T>(path: string, init?: RequestInit): Promise<T> {
  // Through _withProjectHeader like every other call. This helper used to pass
  // `init` straight to fetch, so AESA requests carried no X-Mapper-Project
  // (writes went to whatever project the backend was on, unchecked) and no
  // `cache: 'no-store'` (the template list is one URL for every project, so a
  // webview could answer it from cache with the previous project's list).
  const res = await fetch(`${API_BASE}${path}`, _withProjectHeader(init))
  if (!res.ok) {
    const body = await res.text()
    throw new Error(_projectRefusal(res.status, body) ?? `${init?.method ?? 'GET'} ${path} failed: ${res.status} ${body}`)
  }
  return res.json()
}

export async function getAESADefaults(): Promise<AESADefaultsBundle> {
  return _aesaJson('/aesa/defaults')
}

export async function getBoundarySets(): Promise<BoundarySet[]> {
  return _aesaJson('/aesa/boundary-sets')
}

export async function suggestAESAMethodMapping(
  methods: string[][], boundarySetId = 'Sala2020_EF',
): Promise<MethodPBMapping[]> {
  return _aesaJson('/aesa/method-mapping/suggest', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ methods, boundary_set_id: boundarySetId }),
  })
}

export async function getAESAConfigurations(): Promise<AESAConfiguration[]> {
  return _aesaJson('/aesa/configurations')
}

export async function createAESAConfiguration(body: AESAConfigurationCreate): Promise<AESAConfiguration> {
  return _aesaJson('/aesa/configurations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function updateAESAConfiguration(id: string, body: AESAConfigurationCreate): Promise<AESAConfiguration> {
  return _aesaJson(`/aesa/configurations/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function deleteAESAConfiguration(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/aesa/configurations/${encodeURIComponent(id)}`, _withProjectHeader({ method: 'DELETE' }))
  if (!res.ok) throw new Error(`DELETE /aesa/configurations failed: ${res.status}`)
}

// ── Saved sessions (Patch 4R) ──────────────────────────────────────────────
//
// Sessions are immutable historical records of one AESA compute event:
// configuration snapshot at compute time + the result that came out +
// a traceability reference to the upstream Impact Assessment task.
// Distinct from `AESAConfiguration` (reusable input templates).

export interface AESASession {
  id: string
  name: string
  project: string
  created_at: string
  modified_at: string
  configuration_snapshot: AESAConfiguration
  result: AESAComputeResult
  upstream_ia_task_id: string | null
  // Patch 4T — saved display filter. ``null`` = "show all"; an
  // explicit list narrows the radar / timeline / box-plot /
  // detail-table render on session reload. Optional on read because
  // sessions saved before Patch 4T don't carry the field.
  displayed_indicators?: string[] | null
}

export interface AESASessionCreate {
  name: string
  configuration_snapshot: AESAConfiguration
  result: AESAComputeResult
  upstream_ia_task_id?: string | null
  displayed_indicators?: string[] | null
}

export async function getAESASessions(): Promise<AESASession[]> {
  return _aesaJson<AESASession[]>('/aesa/sessions')
}

export async function getAESASession(id: string): Promise<AESASession> {
  return _aesaJson<AESASession>(`/aesa/sessions/${encodeURIComponent(id)}`)
}

export async function createAESASession(body: AESASessionCreate): Promise<AESASession> {
  return _aesaJson<AESASession>('/aesa/sessions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function renameAESASession(id: string, name: string): Promise<AESASession> {
  return _aesaJson<AESASession>(`/aesa/sessions/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
}

export async function deleteAESASession(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/aesa/sessions/${encodeURIComponent(id)}`, _withProjectHeader({ method: 'DELETE' }))
  if (!res.ok) throw new Error(`DELETE /aesa/sessions failed: ${res.status}`)
}

// One year-point of a prospective single-product trajectory: the LCA result
// computed against that year's premise database (year-resolved background).
export interface ProspectiveSingleProductPoint {
  year: number
  result: ArchetypeLCACalculateResult
}

export interface AESAComputeBody {
  config_id?: string | null
  config?: AESAConfiguration | null
  impact_task_id?: string | null
  impact_result?: ImpactAssessmentResult | null
  run_sensitivity?: boolean
  // Part C1 / C2 — single-LCA (non-fleet) source. `single_product_basis`
  // discriminates the two single-product bases (defaults to 'static').
  //   static     → backend flat-adapts `single_product_result` at
  //                `reference_year` (impact held flat; SR moves via SOS/budget).
  //   prospective→ backend uses `prospective_single_product` (year-resolved
  //                trajectory) directly; SR year axis = the trajectory's years.
  // Single-product fields take precedence over impact_task_id / impact_result;
  // mfa_system_id may be empty (no DSM system).
  single_product_basis?: 'static' | 'prospective'
  single_product_result?: ArchetypeLCACalculateResult | null
  reference_year?: number
  prospective_single_product?: ProspectiveSingleProductPoint[] | null
  /** Stage amounts of the consumed single-product run (for 'per_year'). */
  single_product_stage_meta?: StageAmountsMeta | null
  /** Principle ids to sweep (null = every testable one). */
  sharing_cases?: string[] | null
  /** Parameter sensitivity cases, recomputed through the single-product LCA. */
  parameter_cases?: string[]
}

export async function computeAESA(body: AESAComputeBody): Promise<AESAComputeResult> {
  const res = await _aesaJson<AESAComputeResult>('/aesa/compute', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  recordComputation({
    module: 'AESA',
    description: body.run_sensitivity ? 'Compute + sensitivity' : 'Compute',
    metrics: res.compute_metrics,
  })
  return res
}

/**
 * Export the AESA result. Returns where the file went when the backend wrote it.
 *
 * In the packaged app the backend writes the workbook to ~/Downloads and
 * returns the path, which the UI shows; in a browser the usual blob download
 * runs and `path` is null. (Blob downloads work in the packaged app too -- most
 * exports use one. This export's failure was an early return and a 404, see
 * #170; the server-side save is kept because it says where the file went.)
 */
export async function exportAESA(
  config: AESAConfiguration,
  result: AESAComputeResult,
  displayedIndicators?: string[] | null,
  sourceName?: string | null,
): Promise<{ path: string | null }> {
  // Patch 4T — when `displayedIndicators` is provided, subset the
  // result CLIENT-SIDE before posting. Filtering on the wire keeps
  // the backend export route untouched and makes the export shape
  // identical to the rendered chart shape (no possibility of drift
  // between "what the chart shows" and "what the spreadsheet
  // contains"). Sensitivity arrays are subset to the same id set so
  // box-plot exports stay coherent. ``null`` / undefined sends the
  // unfiltered result — used by the explicit "Export all computed
  // indicators" override.
  let payloadResult = result
  if (displayedIndicators && displayedIndicators.length < (result.results.length || 0)) {
    const allow = new Set(displayedIndicators)
    const filteredResults = result.results.filter((r) => allow.has(r.pb_id))
    let filteredSensitivity: AESAComputeResult['sensitivity'] = null
    if (result.sensitivity) {
      filteredSensitivity = {}
      for (const [k, arr] of Object.entries(result.sensitivity)) {
        filteredSensitivity[k as keyof typeof filteredSensitivity] = arr.filter((r) => allow.has(r.pb_id))
      }
    }
    // Recompute year summaries from the filtered set so zone counts
    // reflect only the displayed indicators.
    const summaryMap = new Map<number, {
      year: number; safe: number; zone_of_uncertainty: number;
      high_risk: number; total_assessed: number;
    }>()
    for (const r of filteredResults) {
      const cur = summaryMap.get(r.year) ?? {
        year: r.year, safe: 0, zone_of_uncertainty: 0, high_risk: 0, total_assessed: 0,
      }
      cur.total_assessed += 1
      if (r.zone === 'safe') cur.safe += 1
      else if (r.zone === 'zone_of_uncertainty') cur.zone_of_uncertainty += 1
      else if (r.zone === 'high_risk') cur.high_risk += 1
      summaryMap.set(r.year, cur)
    }
    const filteredSummary = Array.from(summaryMap.values()).sort((a, b) => a.year - b.year)
    payloadResult = {
      ...result,
      results: filteredResults,
      summary_by_year: filteredSummary,
      sensitivity: filteredSensitivity,
    }
  }
  // `selection` only names the file: `AESA_visible_...` or `AESA_all_...`.
  const body = {
    config, result: payloadResult, source_name: sourceName ?? null,
    selection: displayedIndicators ? 'visible' : 'all',
  }
  if (isPackagedDesktop()) {
    const saved = await request<{ path: string; bytes: number }>(
      '/aesa/export/save', { method: 'POST', body: JSON.stringify(body) },
    )
    return { path: saved.path }
  }
  const res = await fetch(`${API_BASE}/aesa/export`, _withProjectHeader({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) throw new Error(`POST /aesa/export failed: ${res.status} ${await res.text()}`)
  // The backend names it, including any contributing dependent subsystem
  // (the SR numerator sums primary + subsystem impacts).
  await saveResponse(res, exportName({ kind: 'AESA', subject: sourceName, fallback: 'system', ext: 'xlsx' }))
  return { path: null }
}

// ── Sharing preset management (N-layer downscaling) ──────────────────────────

export async function getSharingPresets(): Promise<SharingPreset[]> {
  return _aesaJson('/aesa/sharing-presets')
}

export async function getSharingPreset(id: string): Promise<SharingPreset> {
  return _aesaJson(`/aesa/sharing-presets/${encodeURIComponent(id)}`)
}

export async function createSharingPreset(body: SharingPresetCreate): Promise<SharingPreset> {
  return _aesaJson('/aesa/sharing-presets', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function updateSharingPreset(id: string, body: SharingPresetCreate): Promise<SharingPreset> {
  return _aesaJson(`/aesa/sharing-presets/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function deleteSharingPreset(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/aesa/sharing-presets/${encodeURIComponent(id)}`, _withProjectHeader({ method: 'DELETE' }))
  if (!res.ok) throw new Error(`DELETE sharing-preset failed: ${res.status} ${await res.text()}`)
}

export async function duplicateSharingPreset(id: string, name?: string): Promise<SharingPreset> {
  return _aesaJson(`/aesa/sharing-presets/${encodeURIComponent(id)}/duplicate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(name ? { name } : {}),
  })
}

export async function getDownscalingChain(presetId: string): Promise<DownscalingChain> {
  return _aesaJson(`/aesa/downscaling-chain/${encodeURIComponent(presetId)}`)
}

export async function putDownscalingChain(presetId: string, chain: DownscalingChain): Promise<SharingPreset> {
  return _aesaJson(`/aesa/downscaling-chain/${encodeURIComponent(presetId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(chain),
  })
}





// ── System logs ──────────────────────────────────────────────────────────────

export interface SystemLogsResponse {
  lines: string[]
  total: number
  log_path: string
}

export async function getSystemLogs(
  lines = 200,
  level?: string,
): Promise<SystemLogsResponse> {
  const params = new URLSearchParams({ lines: String(lines) })
  if (level) params.set('level', level)
  return request<SystemLogsResponse>(`/system/logs?${params.toString()}`)
}

export interface ComputeMetrics {
  wall_time_seconds: number
  cpu_time_seconds: number
  estimated_energy_wh: number
  estimated_co2_g: number
  tdp_watts: number
  grid_intensity_g_per_kwh: number
}

export interface GridCountry {
  code: string
  name: string
  intensity: number
  year: number
  source: string
}

export interface GridIntensityResponse {
  countries: GridCountry[]
  eu_average: GridCountry
  world_average: GridCountry
  notes: string
}

export async function getGridIntensities(): Promise<GridIntensityResponse> {
  return request<GridIntensityResponse>('/system/grid-intensities')
}

export interface LogSaveResult {
  /** Where the file ended up, or null when the browser handled the download. */
  path: string | null
}

/**
 * True when this page is the packaged desktop app rather than a dev browser.
 *
 * The desktop webview is navigated to `http://localhost:8765/index.html` (the
 * backend serves the SPA same-origin), while `npm run dev` serves it from Vite
 * on 5173. The port is therefore the honest discriminator; `window.__TAURI__`
 * is NOT, because a page on a remote http origin never receives the IPC bridge.
 */
export function isPackagedDesktop(): boolean {
  return typeof window !== 'undefined' && window.location.port === '8765'
}

/**
 * Save the backend log file.
 *
 * In a browser: the usual `<a download>` on a blob, which works.
 *
 * In the packaged app the backend writes the file and tells us where. Logs
 * "Export" was a silent no-op there; the cause was attributed to the blob
 * download, but blob downloads of the pLCA, LCA and Monte Carlo workbooks work
 * in the installed app, so that attribution is unconfirmed. The server-side
 * save works and shows the path, so it stays.
 */
/**
 * Show a file the backend saved (Logs or AESA export) in Finder / Explorer.
 * Packaged app only: there is no Tauri IPC on the http origin, so the backend,
 * which wrote the file, asks the OS. It refuses any path outside the folders
 * it saves to.
 */
export async function revealSavedFile(path: string): Promise<void> {
  await request<{ revealed: string }>('/system/reveal', {
    method: 'POST', body: JSON.stringify({ path }),
  })
}

/**
 * Open an https, http or mailto link in the system default handler. Packaged app
 * only: the page has no Tauri IPC, so the backend, which runs as the user, asks
 * the OS. It refuses every other scheme.
 */
export async function openExternalUrl(url: string): Promise<void> {
  await request<{ opened: string }>('/system/open-external', {
    method: 'POST', body: JSON.stringify({ url }),
  })
}

export async function downloadSystemLogs(): Promise<LogSaveResult> {
  if (isPackagedDesktop()) {
    const saved = await request<{ path: string; bytes: number }>(
      '/system/logs/save', { method: 'POST' },
    )
    return { path: saved.path }
  }
  const res = await fetch(`${API_BASE}/system/logs/export`, _withProjectHeader())
  if (!res.ok) throw new Error(await res.text())
  await saveResponse(res, exportName({ kind: 'Logs', subject: 'MApper', ext: 'txt' }))
  return { path: null }
}

// ── LCIA Method Library ──────────────────────────────────────────────────────

export interface LCIAMethodInfo {
  id: string
  name: string
  description: string
  long_description: string | null
  source: 'bundled' | 'downloadable' | 'custom' | 'ecoinvent_file'
  installed: boolean
  category_count: number | null
  size_mb: number | null
  source_url: string | null
  citation: string | null
  installer: string | null
  notes: string | null
  detected_ei_version: string | null
  available_variants: string[] | null
  unit: string | null
  /** Installs from the installed software, no download. */
  offline?: boolean
  /** False for an installed entry whose methods this app did not register: no Uninstall. */
  removable?: boolean | null
  /** One plain sentence on where the characterisation factors come from. */
  factor_source?: string | null
  /** An ecoinvent LCIA file install found by its tag, with no record for this project. */
  found_by_tag?: boolean
  tagged_methods?: string[][]
}

/** What installing a family that links factors to biosphere3 did with its factors. */
export interface LCIAInstallReport {
  family: string
  /** The bw2io families the entry installed (ReCiPe: three perspectives). */
  families?: string[]
  methods_registered: number
  methods_already_present: number
  cfs_found: number
  cfs_linked: number
  cfs_linked_by_code: number
  cfs_linked_by_name: number
  cfs_skipped: number
  skipped_flows: number
  top_skipped: { name: string; categories: string[]; cfs: number }[]
  /** Indicators that lost a quarter or more of their factors, worst first. */
  worst_methods?: { name: string[]; cfs_found: number; cfs_skipped: number; share: number }[]
}

export interface LCIALibraryResponse {
  detected_ecoinvent_version: string | null
  supported_ecoinvent_versions: string[]
  methods: LCIAMethodInfo[]
}

export interface LCIAInstallTask {
  task_id: string
  method_id: string
}

export type LCIAInstallMessage =
  | { type: 'progress'; stage: string; pct: number }
  | { type: 'done'; method_tuples: string[][]; warnings: string[]; report?: LCIAInstallReport | EcoinventFileInstallReport | null }
  | { type: 'error'; error: string }
  | { type: 'cancelled'; task_id: string }

export async function getLcaMethodLibrary(): Promise<LCIALibraryResponse> {
  return request<LCIALibraryResponse>('/impact/methods/library')
}

export async function installLcaMethod(
  method_id: string,
  ecoinvent_version?: string,
): Promise<LCIAInstallTask> {
  return request<LCIAInstallTask>('/impact/methods/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ method_id, ecoinvent_version: ecoinvent_version ?? null }),
  })
}

export async function uploadCustomLcaMethod(
  file: File,
  name_tuple: string[],
  description: string,
  unit: string,
): Promise<LCIAInstallTask> {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('name_tuple', JSON.stringify(name_tuple))
  fd.append('description', description)
  fd.append('unit', unit)
  const res = await fetch(`${API_BASE}/impact/methods/install-custom`, _withProjectHeader({
    method: 'POST',
    body: fd,
  }))
  if (!res.ok) throw await uploadFailure(res, 'The upload')
  return res.json()
}

/** One method of an ecoinvent LCIA implementation file, as the preview reports it. */
export interface EcoinventFileMethodPreview {
  /** The workbook's own tuple (what the install call names). */
  method: string[]
  /** The tuple it gets in this project: the family carries the release tag. */
  installs_as: string[]
  unit: string
  factors: number
  linked: number
  /** Skipped factors by reason code (see `skip_reasons`). */
  skipped: Record<string, number>
  /** Skipped flows that an exchange in this project's databases actually uses. */
  skipped_used_by_project: number
  already_installed: boolean
}

export interface EcoinventFilePreview {
  file_name: string
  sha256: string
  ecoinvent_version: string
  master_data_file_name: string
  master_data_sha256: string
  tag: string
  method_id: string
  totals: { factors: number; linked: number; skipped: number; skipped_used_by_project: number; methods: number }
  skip_reasons: Record<string, string>
  families: { family: string; installs_as: string; methods: EcoinventFileMethodPreview[]; factors: number; linked: number }[]
  skipped_flows: { reason: string; name: string; compartment: string; subcompartment: string; uuid: string; used_by_project: boolean }[]
}

/** The install report of an ecoinvent LCIA file (the `done` frame's `report`). */
export interface EcoinventFileInstallReport {
  factors: number
  linked: number
  skipped: number
}

/** The error of a failed upload: a refusal about the project keeps its code. */
async function uploadFailure(res: Response, what: string): Promise<Error> {
  const text = await res.text().catch(() => '')
  return _projectRefusalError(res.status, text) ?? new Error(uploadFailureMessage(res, text, what))
}

/** The message a failed upload response carries, never empty: the backend's `detail`
 *  (a string, or an object with a `message`), else the body, else the status. */
function uploadFailureMessage(res: Response, text: string, what: string): string {
  let detail: unknown = null
  try { detail = JSON.parse(text)?.detail } catch { /* not JSON */ }
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    const msg = (detail as { message?: unknown }).message
    if (typeof msg === 'string' && msg.trim()) return msg
    return JSON.stringify(detail)
  }
  if (text.trim()) return text.trim()
  return `${what} failed (HTTP ${res.status}${res.statusText ? ` ${res.statusText}` : ''}).`
}

function ecoinventFileForm(file: File, masterData: File, ecoinventVersion?: string | null): FormData {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('master_data', masterData)
  fd.append('ecoinvent_version', ecoinventVersion ?? '')
  return fd
}

/** What installing this ecoinvent LCIA file would do in the current project. Writes nothing. */
export async function previewEcoinventLciaFile(
  file: File, masterData: File, ecoinventVersion?: string | null,
): Promise<EcoinventFilePreview> {
  const res = await fetch(`${API_BASE}/impact/methods/ecoinvent-file/preview`, _withProjectHeader({
    method: 'POST',
    body: ecoinventFileForm(file, masterData, ecoinventVersion),
  }))
  if (!res.ok) throw await uploadFailure(res, 'The preview')
  return res.json()
}

/** Install the selected methods (the workbook's own, untagged tuples) next to the others. */
export async function installEcoinventLciaFile(
  file: File, masterData: File, methods: string[][], ecoinventVersion?: string | null,
): Promise<LCIAInstallTask> {
  const fd = ecoinventFileForm(file, masterData, ecoinventVersion)
  fd.append('methods', JSON.stringify(methods))
  const res = await fetch(`${API_BASE}/impact/methods/ecoinvent-file/install`, _withProjectHeader({
    method: 'POST',
    body: fd,
  }))
  if (!res.ok) throw await uploadFailure(res, 'The install')
  return res.json()
}

/** `byTag`: remove the methods found by their `[ecoinvent <version> LCIA]` tag, for an
 * install this project has no record of (a copied project). Listed to the user first. */
export async function uninstallLcaMethod(method_id: string, opts?: { byTag?: boolean }): Promise<{ method_id: string; tuples_removed: number }> {
  const q = opts?.byTag ? '?by_tag=true' : ''
  const res = await fetch(`${API_BASE}/impact/methods/${encodeURIComponent(method_id)}${q}`, _withProjectHeader({
    method: 'DELETE',
  }))
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export function connectToLcaInstallTask(
  taskId: string,
  onMessage: (data: LCIAInstallMessage) => void,
  onError?: (e: Event) => void,
): WebSocket {
  const ws = new WebSocket(`${WS_BASE}/impact/methods/ws/${encodeURIComponent(taskId)}`)
  ws.onmessage = (e) => {
    try { onMessage(JSON.parse(e.data)) } catch { /* ignore malformed */ }
  }
  if (onError) ws.onerror = onError
  return ws
}

// ── Demo project (licence-free path) ─────────────────────────────────────────
//
// The demo is a synthetic Brightway2 project that lets MApper be exercised with
// no ecoinvent licence. `isDemoActive` drives the persistent banner — every
// number produced while it is true is fictional.

export interface DemoStatus {
  demo_project_name: string
  demo_database: string
  current_project: string | null
  is_demo_active: boolean
}

export interface DemoLoadResult extends DemoStatus {
  bw2setup_ran: boolean
  biosphere_flows: number
  lcia_methods: number
  technosphere_activities: number
  dsm_system_id: string
  dsm_years: number
  archetypes: string[]
  simulated: boolean
  total_inflow_units: number
  notes: string[]
}

export async function getDemoStatus(): Promise<DemoStatus> {
  return request<DemoStatus>('/demo/status')
}

// First call installs biosphere3 + LCIA methods, so it can take ~1 minute.
export async function loadDemoProject(rebuild = false): Promise<DemoLoadResult> {
  return request<DemoLoadResult>(`/demo/load?rebuild=${rebuild}`, { method: 'POST' })
}

// ── AESA whole-configuration workbook (AESACFG) ──────────────────────────────
//
// Supersedes the preset-only /aesa/sharing/* trio for the UI: these carry all
// of section (2), not just the sharing preset. The server owns the filename
// (and prefixes DEMO_ on a demo project), so these prefer Content-Disposition
// over any client-side guess — CORS already exposes that header.

export interface AESAConfigBundle {
  boundary_set_id: string
  sharing_preset_id: string | null
  sharing: SharingPreset
  method_mapping: MethodPBMapping[]
  carbon_budget: CarbonBudgetConfig | null
}

export interface AESAConfigImportError {
  sheet: string
  field: string
  error: string
}

async function _downloadPreferringServerName(
  path: string,
  init: RequestInit,
  fallback: string,
): Promise<void> {
  const res = await fetch(`${API_BASE}${path}`, _withProjectHeader(init))
  if (!res.ok) throw new Error(`${path} failed: ${res.status} ${await res.text()}`)
  await saveResponse(res, fallback)
}


/**
 * What POST /aesa/config/export accepts — the server's AESAConfigurationCreate.
 *
 * Deliberately NOT `AESAConfiguration`: that requires `id` and `created_at`,
 * which the server assigns on save. The sidebar exports the live draft, which
 * has neither, and typing this as the saved shape forced an
 * `as unknown as` cast at the call site that hid a 422 from the type checker.
 */
export interface AESAConfigExportInput {
  name: string
  boundary_set_id?: string
  sharing?: SharingPreset | null
  sharing_preset_id?: string | null
  carbon_budget?: CarbonBudgetConfig | null
  method_mapping?: MethodPBMapping[]
  impact_mode?: 'static' | 'projected'
  mfa_system_id?: string | null
  dsm_scenario_id?: string | null
}

export async function exportAESAConfig(config: AESAConfigExportInput): Promise<void> {
  return _downloadPreferringServerName(
    '/aesa/config/export',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(config),
    },
    exportName({ kind: 'AESA-config', subject: config.name, fallback: 'AESA', ext: 'xlsx' }),
  )
}

/**
 * Parse + validate a workbook. Applies NOTHING — the caller shows the confirm
 * dialog and then applies the returned bundle, because replacing the active
 * configuration is destructive.
 *
 * Throws with `.errors` populated when the workbook is rejected, so the caller
 * can list every failing sheet/field rather than just the first.
 */
export async function importAESAConfig(file: File): Promise<AESAConfigBundle> {
  // The server still accepts `?save_as_preset=` — that API surface is tested
  // and stays — but nothing calls it: with the sharing-preset selector gone,
  // a preset created this way would be unreachable.
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${API_BASE}/aesa/config/import`, _withProjectHeader({ method: 'POST', body: form }))
  if (!res.ok) {
    let errors: AESAConfigImportError[] = []
    try {
      const body = await res.json()
      errors = body?.detail?.errors ?? []
    } catch { /* non-JSON error body */ }
    const err = new Error(
      errors.length ? `Import rejected (${errors.length} problem(s))` : `Import failed: ${res.status}`,
    ) as Error & { errors: AESAConfigImportError[] }
    err.errors = errors
    throw err
  }
  return res.json()
}

// ── Monte Carlo uncertainty propagation (single-product) ─────────────────────

export interface ArchetypeLCAMethodDistribution {
  method: string[]
  method_label: string
  unit: string
  /** The ordinary point score for the SAME configuration, carried alongside
   *  so the two can be shown together. See MonteCarloPage for why the median
   *  is EXPECTED to sit above it rather than on it. */
  deterministic: number
  median: number
  mean: number
  p2_5: number
  p25: number
  p75: number
  p97_5: number
  /** Squared geometric standard deviation, exp(2σ) — ecoinvent's convention and
   *  the same definition the pedigree input side uses, so an output GSD² and a
   *  scored-input GSD² are the same statistic. The 95% interval spans
   *  APPROXIMATELY median ÷ and × this; for the exact figure use
   *  `dispersion_95`. */
  gsd2: number
  /** Empirical upper 95% multiplier, p97.5 / median. Assumes nothing about the
   *  shape. Optional so a result stored before the field existed still parses. */
  dispersion_95?: number
  n_iterations: number
  seed: number
  samples?: number[] | null
}

export interface ScoredInput {
  name: string
  kind: 'row' | 'parameter'
  pedigree?: Record<string, number>
  basic_variance?: number
  gsd2?: number
  inherited?: boolean
}

export interface VarianceContributor {
  name: string
  kind: 'row' | 'parameter'
  share: number
  gsd2: number
}

export interface MonteCarloResult {
  /** Indicators this result cannot speak for (a PARTIAL authored activity with no
   *  characterised flow for that method). Absent on results stored before step 4. */
  coverage_gaps?: CoverageGap[] | null
  archetype_id: string
  archetype_name: string
  scope: string
  n_iterations: number
  seed: number
  elapsed_seconds: number
  compute_database: string | null
  parameter_scenario: string | null
  /** Year the archetype's quantities were resolved at; null = as entered. */
  foreground_year?: number | null
  /** Materials in scope whose quantity changes over time. Absent on results from before 0.5.6. */
  evolving_materials?: number | null
  distributions: ArchetypeLCAMethodDistribution[]
  contributors: VarianceContributor[]
  rows_with_uncertainty: number
  /** How many of those inherited from the material library rather than
   *  carrying their own score. Display only — an inherited score is drawn
   *  exactly like a typed one. */
  rows_inherited: number
  parameters_with_uncertainty: number
  /** Exactly what carried uncertainty, so the workbook is self-contained. */
  scored_inputs?: ScoredInput[]
  warnings: string[]
}

export interface MonteCarloRequest {
  archetype_id: string
  methods: string[][]
  scope?: 'inflows' | 'stock' | 'outflows' | 'all'
  amount?: number
  stage_amounts?: Record<string, number>
  basis_amounts?: Record<string, number> | null
  parameter_scenario?: string | null
  compute_database?: string | null
  iterations?: number
  seed?: number | null
  keep_samples?: boolean
  variance_contributions?: boolean
}

export async function startMonteCarlo(body: MonteCarloRequest): Promise<{ task_id: string }> {
  return request('/lca/monte-carlo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function getMonteCarloResult(taskId: string): Promise<MonteCarloResult> {
  return request(`/lca/monte-carlo/${taskId}`)
}

export function monteCarloWsUrl(taskId: string): string {
  return `${WS_BASE}/lca/monte-carlo/ws/${taskId}`
}

export interface PedigreeTable {
  indicators: string[]
  /** indicator → factor by score 1..5. Score 1 is always 1.0. */
  factors: Record<string, number[]>
  default_basic_variance: number
  convention: string
}

/** The pedigree constants, served so the UI holds no second copy of them. */
export async function getPedigreeTable(): Promise<PedigreeTable> {
  return request('/lca/pedigree')
}

// ── Material pedigree library ────────────────────────────────────────────────

export interface MaterialPedigreeLibrary {
  /** material name → score. A name absent here is unscored. */
  entries: Record<string, RowUncertainty>
}

export interface UnscoredMaterial {
  name: string
  share: number
  impact: number
}

export interface PedigreeCoverage {
  materials_total: number
  materials_scored: number
  archetype_materials_total: number
  archetype_materials_scored: number
  /** Share of this archetype's total |impact| carried by SCORED rows. The
   *  figure that matters — a row count reports clicking, this reports how
   *  much of the answer is assessed.
   *
   *  `null` when the archetype has NO scoreable rows: every row is a parameter
   *  expression. Categorically different from 0%, which says there is
   *  something here you could score and have not. */
  impact_share: number | null
  method_label: string
  unit: string
  top_unscored: UnscoredMaterial[]
}

export async function getMaterialPedigree(): Promise<MaterialPedigreeLibrary> {
  return request('/lca/material-pedigree')
}

export async function saveMaterialPedigree(
  library: MaterialPedigreeLibrary,
): Promise<MaterialPedigreeLibrary> {
  return request('/lca/material-pedigree', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(library),
  })
}

export interface MaterialScoringScope {
  /** Distinct literal material names, computed on the SPLICED tree. */
  materials: string[]
  /** Material rows whose quantity is a parameter expression. */
  expression_rows: number
  expression_names: number
  literal_rows: number
  archetypes: number
}

export async function listProjectMaterials(): Promise<MaterialScoringScope> {
  return request('/lca/material-pedigree/materials')
}

export async function getPedigreeCoverage(
  archetypeId: string,
  method: string[],
  opts: { scope?: string; computeDatabase?: string | null } = {},
): Promise<PedigreeCoverage> {
  const q = new URLSearchParams({ archetype_id: archetypeId, method: method.join('|') })
  if (opts.scope) q.set('scope', opts.scope)
  if (opts.computeDatabase) q.set('compute_database', opts.computeDatabase)
  return request(`/lca/material-pedigree/coverage?${q.toString()}`)
}

/** Monte Carlo results as an Excel workbook, named by the backend
 *  (`MC_<N>it_<M>m_<archetype>_<time>.xlsx`). */
export async function exportMonteCarlo(
  result: MonteCarloResult,
  coverage: PedigreeCoverage | null,
): Promise<void> {
  await _downloadXlsx(
    `${API_BASE}/lca/monte-carlo/export`,
    { result, coverage },
    exportName({ kind: 'MC', subject: result.archetype_name, params: [`${result.n_iterations}it`], ext: 'xlsx' }),
  )
}

// ── Paired multi-item uncertainty ────────────────────────────────────────────

export interface ItemDistribution {
  /** Indicators this result cannot speak for (a PARTIAL authored activity with no
   *  characterised flow for that method). Absent on results stored before step 4. */
  coverage_gaps?: CoverageGap[] | null
  archetype_id: string
  archetype_name: string
  /** Materials in scope whose quantity changes over time. Absent on results from before 0.5.6. */
  evolving_materials?: number | null
  distributions: ArchetypeLCAMethodDistribution[]
}

export interface PairwiseDifference {
  method: string[]
  method_label: string
  unit: string
  a_id: string; a_name: string
  b_id: string; b_name: string
  deterministic: number
  median: number; mean: number
  p2_5: number; p25: number; p75: number; p97_5: number
  /** Share of iterations where a < b. */
  fraction_a_lower: number
  /** Informative, not a warning: says where the precision comes from. */
  correlation: number
}

export interface MonteCarloMultiResult {
  scope: string
  n_iterations: number
  seed: number
  elapsed_seconds: number
  compute_database: string | null
  parameter_scenario: string | null
  /** Year the archetype's quantities were resolved at; null = as entered. */
  foreground_year?: number | null
  items: ItemDistribution[]
  differences: PairwiseDifference[]
  warnings: string[]
}

export interface MonteCarloMultiRequest {
  archetype_ids: string[]
  methods: string[][]
  scope?: 'inflows' | 'stock' | 'outflows' | 'all'
  stage_amounts?: Record<string, Record<string, number>>
  basis_amounts?: Record<string, number> | null
  parameter_scenario?: string | null
  compute_database?: string | null
  iterations?: number
  /** ONE seed for the whole job: it defines the shared draw sequence. */
  seed?: number | null
  keep_samples?: boolean
}

export async function startMonteCarloMulti(
  body: MonteCarloMultiRequest,
): Promise<{ task_id: string }> {
  return request('/lca/monte-carlo/multi', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function getMonteCarloMultiResult(taskId: string): Promise<MonteCarloMultiResult> {
  return request(`/lca/monte-carlo/multi/${taskId}`)
}

export async function exportMonteCarloMulti(result: MonteCarloMultiResult): Promise<void> {
  const names = result.items.map((i) => i.archetype_name)
  await _downloadXlsx(
    `${API_BASE}/lca/monte-carlo/multi/export`,
    { result },
    // The other items are "+N": archetypes, never "subsystems".
    exportName({
      kind: 'MC', subject: names[0], params: [`${result.n_iterations}it`, 'paired'],
      extra: Math.max(0, names.length - 1), ext: 'xlsx',
    }),
  )
}

/**
 * Wall-clock estimate for a paired run, from measurement rather than a guess.
 *
 * Paired samples the matrices ONCE per iteration and re-solves each demand
 * against them, so the marginal cost of an extra item is far below a whole
 * run. Measured on Battery Circularity: 59 s for one item per 1000 iterations,
 * then ~39 s per additional item.
 */
export function estimatePairedSeconds(itemCount: number, iterations: number): number {
  if (itemCount < 1) return 0
  return ((59 + 39 * (itemCount - 1)) * iterations) / 1000
}

export function formatEstimate(seconds: number): string {
  if (seconds < 90) return `~${Math.round(seconds)} s`
  return `~${Math.round(seconds / 60)} min`
}
