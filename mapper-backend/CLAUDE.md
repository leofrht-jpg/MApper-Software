# MApper backend: conventions and gotchas

> Moved out of the root CLAUDE.md. Loads when working under mapper-backend/.

## Logging

- Backend writes a rotating log file at `{platform user-log dir}/mapper/mapper.log` (1 MB × 3 rotations).
- Format: `[YYYY-MM-DD HH:MM:SS] [LEVEL] [module] message`
- Unhandled exceptions are routed through `logging` (both `sys.excepthook` and a FastAPI `@app.exception_handler(Exception)`).
- Frontend captures uncaught errors (`window.onerror`, `onunhandledrejection`, React `ErrorBoundary`) and non-2xx `fetch()` responses into a Zustand `logStore` (last 50 entries).
- Users view combined frontend + backend logs under Settings → Logs (filter, copy, export to `.txt`).
  Both of those buttons were broken in the packaged app; see below.

## Cancellable operations (Patch 1)

Long-running tasks expose a universal stop control. Five backend endpoints are
wired through a single in-process cancellation registry at `mapper.api.tasks`:

| Endpoint | Worker | Cancellation checkpoint |
|----------|--------|-------------------------|
| `POST /api/lca/contribution/multi-year` (multi-year LCA contribution) | `mapper/api/lca.py` | per-year boundary in the year loop |
| `POST /api/plca/generate` (pLCA premise generate) | `mapper/api/plca.py` | stage-callback via `_emit` in `core/premise_engine.py` |
| `POST /api/impact/calculate` + `POST /api/impact/calculate-scenarios` | `mapper/api/impact.py` | `_progress_runner` closure (per archetype × method × year) |
| `POST /api/impact/methods/install` (bw2package + pip + xlsx variants) | `mapper/api/lcia_methods.py` | stage-callback via `_emit` in `core/lcia_method_engine.py` |
| Legacy single-year LCA (`calculate_lca` worker) | `mapper/api/lca.py` | three manual checkpoints between major stages (UI exposure deferred — sync POST) |

DSM/MFA/AESA simulate / compute paths are intentionally NOT wired in Patch 1 —
they're sub-3s in-process compute, not background-thread workers, and adding
checkpoints would be churn without user value.

### Registry primitives — `mapper/api/tasks.py`

- `register(task_id) → Event` immediately before launching the worker.
- `is_cancelled(task_id) → bool` polled at worker checkpoints (O(1)).
- `cancel(task_id) → bool` flips the flag (returns False for unknown ids).
- `unregister(task_id)` always called in the worker's `finally` block.
- `in_grace_period(task_id) → bool` — 1.0s window after `register()` during
  which a zero-subscriber WS state is **not** treated as a disconnect cancel.
  This covers the `POST returns → client opens WS` race.
- `maybe_cancel_on_last_subscriber_leave(task_id, *, remaining_subscribers,
  task_done) → bool` — the disconnect-cancel rule:
  `cancel iff (remaining_subscribers == 0 AND not task_done AND past grace)`.

### Cross-module exception convention

Workers raise `mapper.api.tasks.CancelledOperation` at checkpoints. Engines
that live in `mapper.core` (premise_engine, lcia_method_engine, core/tasks)
must NOT import from `mapper.api` (one-way dependency). The dispatch in
`core/tasks.py:run_in_thread` and the `_emit` helpers therefore matches by
class name (`type(exc).__name__ == "CancelledOperation"`). This contract is
asserted in `tests/test_cancellation.py::
test_cancelled_operation_class_name_match_is_module_independent`.

### Wire protocol

- Cancel POST: `POST /api/tasks/{task_id}/cancel` → 200
  `{"cancelled": true, "task_id": ...}` on success, 404 if the registry has
  no entry for `task_id` (already finished or never started).
- WS terminal frame: `{"type": "cancelled", "task_id": ...}`. The frame set
  is `{progress, done, error, cancelled}` — `cancelled` is the discriminator
  for "stopped cleanly", distinct from `error`.
- Result-fetch GET: returns `Union[<ResultModel>, CancelledTaskResponse]`
  where `CancelledTaskResponse = {"cancelled": True, "task_id": ...}` (HTTP
  200, NOT 499). The `cancelled: True` discriminator + `Literal[True]`
  pydantic field lets clients narrow without type-introspection. We chose
  200+discriminator (not 499) because cancellation is a documented expected
  outcome, not a server error; 499 is non-standard (nginx-only) and
  complicates frontend error handling.

### Frontend pieces

- `src/components/ui/StopButton.tsx` — shared component, idle/running/stopping
  visual states.
- `src/hooks/useCancellableTask.ts` — state machine; `useRef<string>` guards
  against stale closures and late WS frames from superseded tasks.
- `src/api/client.ts:cancelTask(taskId)` — POST wrapper, returns null on
  404. **A 404 is NOT proof the task finished**: callers whose task is still
  running say Stop did not reach it and offer Stop again, and only the task's
  own terminal frame ends the run (`CANCEL_NOT_FOUND_MESSAGE`).
- **The route lived at `/api/api/tasks/{id}/cancel` until 0.3.1** (`tasks.py`
  had `prefix="/api/tasks"` under main's `/api` mount), so every cancel was a
  404, read as "finished": every Stop button did nothing, silently, and the
  unit tests missed it because they called the handler directly.
  `tests/test_cancel_route_through_app.py` cancels a running task through
  `mapper.main.app` and fails on any route starting `/api/api`. Test a route
  through the app, not its handler.
- `<ComputeOverlay cancelling cancelError>`: after Stop the card says
  "Stopping" with a disabled button, never just loses the button; the panel
  then shows a stopped state (Monte Carlo `mc-cancelled`, Prospective
  `projected-stopped`).

### What NOT to do

- Don't add cancellation to in-process compute that runs in the request
  thread (DSM simulate, AESA compute, parameter resolve). Those are <3s and
  return synchronously; a Stop button would just confuse the UI.
- Don't emit a `cancelled` frame from a WS handler that doesn't own a
  registered task (e.g. ecoinvent imports). The shared `progress.py` calls
  `maybe_cancel_on_last_subscriber_leave` which is a no-op for unregistered
  ids — relying on that is fine.
- Don't `--amend` the cancel-frame pattern back to "no body, just close the
  socket". The explicit terminal frame is what lets the frontend
  distinguish Stopped from Errored without inferring from socket state.
- Don't write the result cache before checking `is_cancelled` one last time
  at the end of the worker. A late cancel that arrives after the final
  computation but before the cache write should still be honoured (skip the
  write, emit the cancelled frame). Most workers achieve this by raising at
  the next iteration boundary; the legacy LCA worker does it via the third
  manual checkpoint.

### Known follow-ups

- Multi-scenario Impact Assessment fan-out: the current StopButton fires
  cancel POSTs in parallel for every in-flight scenario task. This works
  but isn't atomic — if the server is mid-fan-out you can race a cancel
  ahead of registration. In practice the `runProjectedScenarios` POST
  returns all task ids before the workers spin up, so this hasn't bitten;
  flag if it ever does.

## Multi-year LCA performance: known bottleneck and Stage 3 plan

### Current state (post Stage 2, depth=5/cutoff=0.01 multi-year default)

A 6-year ICEV-Petrol × REMIND SSP2-PkBudg1150 contribution-analysis run currently
takes **~311 s** (≈52 s/year). At the original deeper config (depth=6/cutoff=0.005)
the same run takes **~338 s**, down from a pre-Stage-2 baseline of 542 s. Per-year
scores are byte-identical to the pre-cache implementation — Stage 2 was a pure
performance fix, no methodology change.

The wall-clock breakdown per year at the new defaults is roughly:
- `solve` ~3.8 s (UMFPACK factorization on a fresh per-year prospective DB; one
  refactorization per year, unavoidable until preloading is on the table)
- `sankey` ~40 s (BFS at depth=4 — capped via `min(max_depth, 4)` in `lca.py`)
- `tree` ~7-8 s (after Stage 2's unit-score memoization)
- everything else <0.2 s combined

### Stage 2: what it did

`get_recursive_contribution_tree` and `get_supply_chain` now share a single
`unit_score_cache: dict[(db, code), float]` per call. The cache exploits LCA
linearity (`score(act, x) = x × unit_score(act)`) so each unique upstream
activity is characterised once via `runner({act_key: 1.0}, [m_t])` instead of
once per (activity × propagated amount) tuple. The cache is created in
`_compute_contribution_analysis` and passed to both functions. Cache size is
logged in the `[CA-phases]` line for verification (typical: 2 500-2 700 unique
activities per year on ecoinvent 3.10). Tree time dropped 4-6× at all depths;
total redo_calls fell ~40% on the depth=6 baseline.

### Bottleneck: sankey BFS at depth-4 frontier

After Stage 2, sankey is the dominant phase at any `max_depth ≥ 4`. The cost is
**not** characterisation work — sankey's per-call cache (which Stage 2 promoted
to be the shared one) already eliminates redundant unit-score calls. The cost
is `act.technosphere()`, which is a peewee/SQLite query against the
`ActivityDataset` table for every node visited. At the depth-4 BFS frontier the
fan-out widens substantially and the query count dominates wall-clock.

Going from sankey-depth 3 → 4 alone produces an ~8× cost increase
(~5-6 s/year → ~40 s/year on ecoinvent 3.10). Sankey at depth 5 is not currently
exposed (capped at 4 server-side because Sankey rendering becomes unintelligible
past 4 layers).

### Stage 3 lever (deferred — do NOT implement until triggered)

**Plan**: batch-load technosphere exchanges via `Database.load()` once per year,
hold in memory keyed by activity, replace per-call `act.technosphere()` with
dict lookups. `Database.load()` returns the full activity list with all
exchanges resolved in one shot, avoiding the per-activity peewee round-trip.

**Expected gain**: ~311 s → 80-120 s for the same depth=5/cutoff=0.01 6-year
config. Sankey would drop from ~40 s/year to ~5-10 s/year (matching the
characterisation-only cost).

**Open question to validate before implementation**: memory footprint of the
full exchange graph for a premise database. ecoinvent 3.10 has ~22k activities
and `Database.load()` materialises every exchange of every activity — this could
be substantial (tens to hundreds of MB per database). Multi-year holds 6+
prospective DBs; if memory pressure is real we'd need either an LRU on loaded
DBs or a partial load (only activities reachable from the BFS root). Measure
peak RSS for `Database.load()` on one premise DB before committing to the path.

**Trigger to revisit**: external user feedback that multi-year compute is too
slow, OR a workflow that involves rapid multi-year iteration (e.g. parameter
sweeps, sensitivity analysis over many archetype variants). Do not start Stage 3
speculatively.

### What NOT to do

- Don't drop the `[CA-phases]` or `[multi-year]` log instrumentation — it's
  INFO-level (rotates with `mapper.log`, no console spam) and is the only
  vehicle for verifying performance claims when this becomes a problem again.
- Don't lower the multi-year `max_depth` default below 5 to "fix" speed —
  ecotoxicity-class methods have hot paths beyond depth 5 (largest hidden
  depth-5/6 node = 25.5% of root impact for freshwater ecotox on ICEV-Petrol).
  Depth=5 is the methodologically-defensible minimum.
- Don't add a unit-score cache to a different scope (cross-call, cross-method,
  cross-database) — Stage 2's cache is correct because it's per-call. Sharing
  across calls would silently serve stale values when the database changes.

## A route taking externally-keyed identifiers needs one test per identifier-space

**A route accepting a list of externally-keyed identifiers needs one test per
identifier-space, not one repeated across the happy path — concretely, at least
two distinct method families on any method-taking route.**

Every Monte Carlo test used `EF v3.1` and only `EF v3.1`. A family-dependent
assumption was therefore structurally invisible: the suite was green while the
feature crashed on the second family a user tried. Repeating the same
identifier across twenty assertions adds confidence in the *route* and none in
the *identifier space*.

`methods: list[list[str]]` is externally keyed — the tuples are `bw2data`
registry keys, project-scoped, and installable/uninstallable at runtime. The
same shape applies to activity `(database, code)` pairs, premise database
names, and LCIA method tuples generally.

**Up-front validation is the guard.** `mapper/api/method_validation.py`
`validate_methods_registered()` is the single implementation; every route
taking `methods` calls it before launching any work:
`/lca/monte-carlo`, `/lca/monte-carlo/multi`, `/lca/calculate-archetype`,
`/lca/calculate-multi-product`, `/impact/calculate`.

Without it the failure is a bare `KeyError((...))` raised from inside
`PersistentLCARunner` → `lca.switch_method(mt)` (bw2calc's `load_lcia_data`
does `methods[self.method]`) — deep in a worker, often minutes into a run,
naming nothing.

### What NOT to do

- **Don't validate by skipping with a warning.** Silently dropping an
  indicator returns a result the user believes covers N indicators when it
  covers fewer. Fail loudly and name the tuple.
- **Don't write a route test that uses one identifier N times and call the
  space covered.** Two distinct families, minimum. `test_worker_launch_coverage`
  measures *that* a worker launches, not *what* it launches with — it cannot
  close this gap, and a payload-shape guard could not either, because validity
  is environment-dependent (CI has no registered methods at all). This stays
  per-route test discipline.
- **Don't let a test fixture POST an unregistered tuple.** After validation
  landed, two worker-launch fixtures 400'd before their launch and silently
  stopped measuring what they existed to measure. A fixture must declare the
  registry it POSTs against (`monkeypatch.setattr(bw2data, "methods", {...})`),
  not rely on the route accepting unvalidated input.
- **Don't assume a KeyError naming a method tuple means the method is
  missing.** It can equally be an internal cache keyed by method tuple. The
  reported `KeyError(('EF v3.1', 'acidification', 'accumulated exceedance
  (AE)'))` was NOT a registry miss — that tuple is installed in every project —
  it was the paired multi-item CF cache being reset *inside* the per-method
  loop, so only the last method survived and item 2 raised on the first.
  Check the registry before theorising: a tuple that is installed everywhere
  cannot be a project-scoping problem.

### Neither Car Fleet total is a baseline (2026-09-02 vs 2026-09-04)

**Car Fleet's fleet-level GWP100 moved by more than the tailpipe relink
accounts for, and the residual is UNIDENTIFIED.** Do not treat either figure as
a reference.

| | |
|---|---|
| measured during the #65 station pass, 2026-09-02 | **136,077,173,549.18** kg CO2-eq |
| measured 2026-09-04 (static, scope=all, base scenario) | **241,761,757,901.48** kg CO2-eq |
| of the +105.68 Gt gap, the tailpipe relink explains | 36,338,956,529 (15.0 %) |
| **residual, cause unknown** | **~69.3 Gt** |

Ruled out, each by measurement rather than reasoning:

- **Archetypes.** All 24 non-station archetypes diff byte-identical against the
  2026-09-02 snapshot except the 12 tailpipe rows and the three chargers'
  e-waste activity code — and those two codes differ by 0.0035 kg CO2-eq/kg,
  immaterial.
- **DSM inputs.** `state.json` (initial stock, inflows, survival config) is
  unchanged since **2026-08-11**; `system.json` (year range, dimensions) since
  **2026-07-18**. The fleet configuration did not move.
- **Scenario.** Car Fleet has only `base`.
- **Scope.** all 241.76 / stock 170.76 / inflows 70.99 / outflows 0.009 Gt —
  they sum correctly and none is 136.08.
- **The station repair.** Infrastructure is 0.6 % of the Car Fleet total, and
  WP5 recomputed **bit-identical** (199517946180.3539, delta exactly 0) across
  that repair.

One near-miss, recorded as a hypothesis and NOT a conclusion: scope=stock minus
the tailpipe contribution is 134.42 Gt, 1.2 % under the 09-02 figure. Close, but
it does not land, and inventing a reconciliation from a 1.2 % gap is how a wrong
baseline gets adopted.

**WP5 is unaffected and remains verified** — it is the paper's system; Car Fleet
is not. The #65 station restoration is confirmed structurally (6/6 concrete and
asphalt links, 25 EoL waste-stream rows, the R134a row with its description,
Fuel Station scrap steel at 2250 kg), which is what actually establishes it.

#### What NOT to do

- **Don't quote either Car Fleet number as a before/after pair.** The 09-02
  figure predates an intended change (tailpipe) AND an unexplained one.
- **Don't reconcile the residual by picking the scope that comes closest.**
  Four scopes were measured; none matches, and the nearest is 1.2 % off.
- **Don't infer the DSM inputs drifted.** They are older than both figures.

## The DSM sim binds the sensitivity case; the LCA half always did

`scenario_id` (a DSM scenario) and `case` (a parameter sensitivity case) are
**different axes**. `simulate_for_scenario` hard-coded
`_engine_for_scenario(None)`, so the DSM sim always ran under Base — while
BOTH of its callers had the user's selection in hand and dropped it:

| caller | knew | forwarded |
|---|---|---|
| `impact.post_calculate` | `body.parameter_set_id` | nothing |
| `bom.material_flows` | `body.parameter_scenario` | nothing |

Each applies the case to the archetypes and then simulated the fleet under
Base, so one run mixed two cases. `case` is now threaded through
`simulate_for_scenario(system_id, scenario_id, case=None)`, both callers
forward it, and `/simulate` takes an optional `case` query param (validated by
the shared helper). `None` means Base — every pre-existing caller is
byte-identical.

**Scaling rules are the only channel from parameters into DSM output**
(`_resolve_rule`, reached only from `_scale_year_cohort` / `_scale_outflows`,
both short-circuiting when there are none). Neither live project has a single
scaling rule — 0 across both — which is why this was latent. The binding is
wrong regardless of whether today's data exercises it.

**The frontend does not send `case` on `/simulate` yet** — `simulateMFA` sends
only `scenario_id`, and the DSM Dashboard has no sensitivity-case selector.
The query param exists so the boundary is complete and a direct API caller can
express it; wiring the UI is a separate decision.

### Two channels, not one: dependency rules resolve per year too

Parameters reach DSM output through **two** channels, and the scaling-rules fix
closed one. The second is **subsystem dependency-rule expressions**
(`compute_dependent_subsystem`), and it is the more exposed of the two: unlike
the scaling-rules editor (removed 2026-05-01), `DependencyRulesEditor.tsx` is
live in the UI.

Keyframes collapsed **twice** on the way in. `get_parameter_set` calls
`table.resolve_all(scenario)` with **no year**, so a time-varying parameter was
already flattened to its `base_value` before the engine existed; and
`ParameterEngine(pset.parameters)` is the legacy pre-resolved shape, which
ignores `year` outright. Passing the raw table closes both — `_table_kwargs`
in `subsystems.py` supplies it alongside `_build_engine`'s pre-resolved engine,
and `impact.py` / `bom.py` already held the table for their pipelines.

Same year distinction as the scaling-rules fix: the loop is per-year and
already injects `year` as an EXPRESSION variable, which is a different thing
from resolving a parameter's VALUE for that year. Only the second was broken.

**The reserved-name collision check runs ONCE, up front.** Parameter names do
not vary by year, so a per-year check would repeat the work and — worse — name
a year that has nothing to do with the collision. Pinned by a test asserting
the message contains no year.

**Live data shows the workaround.** MAp-test's `Fueling Infrastructure` rules
hand-roll their year dependence inline —
`filtered_stock * (0.60 - (year - 2025) * 0.006)` — which is exactly what a
keyframed parameter is for. Those trends are now expressible as parameters;
migrating them is optional and separate.

#### What NOT to do

- **Don't assume the scaling-rules fixture covers this.** It exercises
  `DSMScalingRule` through `DynamicStockModel` and never touches the subsystem
  path. Its LOOKING like it covered both is why this survived.
  `test_the_scaling_rules_fixture_does_NOT_cover_this_channel` pins the
  boundary and fails if that file grows a subsystem import — at which point
  say so THERE and delete the pin, rather than leaving two files each assuming
  the other covers it.
- **Don't hand a subsystem only a pre-resolved `ParameterSet`.** It has already
  lost the keyframes. The raw table is what carries them.
- **Don't move the collision check inside the per-year loop.**

### Keyframed parameters resolve PER SIMULATION YEAR inside a scaling rule

`ParameterEngine.__init__` resolves the whole table **eagerly** into
`self.params` for ONE year, and `resolve()` then evaluates against that frozen
map. Every DSM caller built it with `year=None`, under which keyframes are
ignored and a time-varying parameter silently collapses to its `base_value` —
so `base * adoption` applied the SAME adoption to 2026 and 2050.

**The year was never missing.** `_resolve_rule` already receives it — it
injects it as an expression variable — and both callers
(`_scale_year_cohort`, `_scale_outflows`) are per-year loops. It was available
and unused for parameter RESOLUTION. Those are two different things and only
the second was broken: injecting `year` into the *expression* always worked,
which is part of why the path looked covered.

`DynamicStockModel` now takes keyword-only `parameter_table` +
`parameter_scenario` alongside the legacy `parameter_engine`, and
`_engine_for_year(year)` returns a per-year engine cached in `_year_engines`.
This is the shape `DSMLCAPipeline` has always used — passing the raw table so
keyframes resolve per year — applied to the half that never got it.

**Byte-identical everywhere except keyframes × scaling rules**:
`_engine_for_year` falls back to the single pre-built engine when no table was
handed in (every legacy caller) AND when the table carries no keyframes (both
live projects). One `resolve_all` per year per simulate, not per cohort.

**`subsystem_engine` is deliberately not threaded.** Its
`compute_subsystem_result` builds a synthetic `MaterializedDSMState` with **no
`scaling_rules` field set at all**, so per-year resolution is unreachable there
by construction, and its engine comes from a pre-resolved `ParameterSet` rather
than a table. Threading it would mean changing `_build_engine`'s return shape
for a path that cannot use it.

#### The fixture asserts ABSOLUTE values, not difference

`tests/test_dsm_scaling_year_varying.py` computes each expected count in the
test file from the keyframe anchors — a **second implementation** of the
clamp-and-interpolate rule, deliberately not a call to
`_interpolate_keyframes`, because asserting the engine against the very
function the engine uses verifies nothing.

A test that only checked "the years differ" would pass on any
wrong-but-varying resolution — an off-by-one year, anchors read in reverse.
The anchors are chosen so one run covers a clamp before the first anchor, the
anchors exactly, an interior interpolated year, and a clamp after the last:
`[100, 100, 150, 200, 250, 250]`.

`base_value` is set to an absurd `99.0` so that ignoring keyframes produces
`9900.0` — unmissable rather than plausible. Verified load-bearing: reverting
`_engine_for_year` to the single engine fails 9 of 12 with exactly that
uniform 9900.0, and leaves the three no-drift cases passing.

#### What NOT to do

- **Don't build one `ParameterEngine` per simulate and expect keyframes to
  work.** It resolves eagerly at construction and is pinned to whatever `year`
  it was given. Pass the table.
- **Don't confuse the injected `year` variable with year-resolved parameter
  VALUES.** `extra_vars={"year": ...}` always worked and is not the fix.
- **Don't assert a resolver against the function it uses.** Recompute the
  expected value independently in the test, or the assertion is circular.
- **Don't test year-varying behaviour by asserting only that years differ.**
  Absolute expected values per year, or a wrong-but-varying resolution passes.

### Why this survived: the engine was tested, the invocation was not

`test_dsm_scaling.py::test_multi_scenario_produces_distinct_results` constructs
`ParameterEngine(table, scenario=...)` **directly** and asserts the three
trajectories differ. It never goes through a route. So it proved the mechanism
honours a case while the wiring one level up passed `None` — the same shape as
the worker-launch coverage gap, where a test measures *that* something runs and
never *what it is invoked with*.

`tests/test_dsm_simulate_case_binding.py` goes through the routes, and carries
a test asserting `test_dsm_scaling.py` still does NOT, so the note cannot go
stale silently.

#### What NOT to do

- **Don't conflate `scenario_id` with `case`.** DSM scenario and parameter
  sensitivity case are separate axes that both reach `simulate`. The names are
  close and the bug was exactly this conflation being invisible.
- **Don't test a parameter binding by constructing the engine yourself.** That
  is what left this open. Drive the route.
- **Don't read "no live data exercises it" as "not a bug".** Zero scaling rules
  today is a property of today's projects, not a guarantee.

## Nothing cleared the parameter registry between tests

`parameters._tables` is a module-level `dict[project -> ParameterTable]`, and
until `tests/conftest.py` existed **there was no conftest at all** — no
teardown, no autouse fixture, nothing. A table installed by test *n* was still
there for test *n+40*, so a fixture could name a sensitivity case it never
registered and another test's table would quietly satisfy it. Three did. The
full suite passed on all three locally; CI failed on one.

`tests/conftest.py` now clears that ONE registry on both setup and teardown.
Measured before landing: **zero breakage** (1357 passed), and **load-bearing** —
reverting one of the three fixture corrections is invisible without it (1357
passed) and caught with it.

**Twenty other module-level registries share the property** and are
deliberately NOT cleared: `bom._archetypes / _cohort_mappings /
_dsm_lca_results`, `dsm._systems / _states / _results / _multi_results`,
`subsystems._subsystems / _subsystem_results`, `project_settings._settings`,
`lca._lca_results / _contribution_cache`, the five task registries,
`tasks._events / _started_at`, `core.tasks._tasks`, `bw2_wrapper._distinct_cache`.
Clearing all twenty-one also breaks nothing but costs ~25 % suite time, and the
standalone sweep proves none is leaned on. (`material_pedigree_storage` is
disk-only and has no registry at all.)

Merge-vs-replace is a **production** distinction — it is why `_prune_registries`
exists — and NOT the one that matters here. `install_parameters` replaces,
`dsm.hydrate_from_disk` merges; no test calls either as teardown, so all
twenty-one leaked equally. The property is "nothing clears it".

### The per-file CI loop IS the standalone sweep

The Windows backend job already runs **one pytest process per test file** on
every push and PR. It was added as a native-library workaround (premise's GDAL
stack and openpyxl's libxml2 crash one interpreter), but it is structurally the
isolation sweep: fresh interpreter per file, no leakage possible, names the
failing file. It is what caught the third leaky fixture.

So the sweep is not a procedure someone has to remember — it runs. The risk is
that it gets collapsed into a single-process run as a tidy-up once the native
issue is fixed, silently retiring the guarantee with no test failing. The
comment now records BOTH reasons and `tests/test_ci_isolation_guard.py` asserts
the loop still exists. **If it goes red, the failing file is named, and that is
the signal to revisit clearing the other twenty.**

Ground truth as of this patch: all 123 test files pass standalone.

#### What NOT to do

- **Don't collapse the Windows per-file loop into a single-process run**, even
  if the native-library crash is fixed. The isolation reason stands on its own.
  The guard test fails if the loop, its body, or the documented isolation
  reason disappears.
- **Don't extend the conftest to the other twenty registries** without a
  measurement. It costs ~25 % suite time for no demonstrated benefit; the CI
  sweep is the cheaper answer and it names the file when it fires.
- **A full-suite green does not prove a fixture registers what it names.** Run
  the candidate files in isolation, one process each.

## Prospective link translation: only the BASE database translates

> Reference detail lives in the `mapper-prospective-lca` skill (invoke it before changing this area). Rules that always apply:

- The fleet pipeline must actually KNOW its base (walkthrough 4).
- Don't rewrite a link's database without checking its SOURCE.
- Don't treat "cannot probe" as "absent". Only a positive `False` may fall back. The `None` branch is what keeps a run whose target database is merely unloaded computing the same numbers as before.
- Don't warn when pinning a non-base database. It is correct behaviour, and a warning that fires on every row of every year is a warning nobody reads.
- Don't add a third copy of the rule. Both callers keep their own iteration; the decision is shared.

## Prospective Monte Carlo is UNREACHABLE, and premise carries no uncertainty

> Reference detail lives in the `mapper-prospective-lca` skill (invoke it before changing this area). Rules that always apply:

- [`compute()`'s `computeDatabase` parameter is DEAD, deliberately kept] Don't add a background selector to multi-item Archetypes without settling the premise-uncertainty question.
- [`compute()`'s `computeDatabase` parameter is DEAD, deliberately kept] Don't read `computeDatabase: null` on a Monte Carlo handoff as a bug.
- [`compute()`'s `computeDatabase` parameter is DEAD, deliberately kept] Don't delete the dead parameter to satisfy a linter.
- [`compute()`'s `computeDatabase` parameter is DEAD, deliberately kept] Don't test for a NaN scale with `is not None`.
- [When it becomes reachable, settle this FIRST] If a background selector is ever added to multi-item Archetypes, or a "Run uncertainty" button to the single-product Prospective panel, then a prospective Monte Carlo becomes reachable from the UI and this question must be settled before that ships.
- [When it becomes reachable, settle this FIRST] If `scale` is still 0 % usable, either the run must refuse, or every prospective MC result must say in the UI that its background spread is absent rather than small.
- [When it becomes reachable, settle this FIRST] Do not ship the selector and the caveat separately.

## The premise superstructure fallback is recorded, not gated

> Reference detail lives in the `mapper-prospective-lca` skill (invoke it before changing this area). Rules that always apply:

- Don't add an opt-in flag without re-checking step 3.
- Don't read the badge as "these databases are worse".
- Don't set `fallback` on the superstructure branch.
- Don't default it to anything but `False`. Every entry written before this — all 36 in MAp-test — has no key and must load unchanged.
- A superstructure that SUCCEEDED is not a fallback; a test pins that the branch never sets it.

## A weak, honest fingerprint of the databases and LCIA methods

`compute_database` is a mutable string, premise regenerates databases **in
place**, and the Method Library installs and uninstalls methods at runtime — so
a result named things that could point at different content than they did at
compute time, and nothing detected it.

**A full checksum is not viable, and the number is why: the MAp-test project
directory is 40.85 GB.** Even one database means materialising every exchange —
the `Database.load()` cost the multi-year performance notes already warn about.

**A weak fingerprint that detects the common case beats a strong one nobody can
compute.** Brightway already tracks everything needed, and reading it is free —
**0.02 ms for all 38 databases**, 0.010 ms for 16 EF methods. Both are dict
reads on metadata bw2 holds anyway; nothing is loaded.

| field | detects | misses |
|---|---|---|
| `modified` | **regeneration** — premise rewriting in place | **tampering**; it moves only when bw2 saves |
| `number` | a database swapped for a different one | any count-preserving edit |
| `num_cfs` | a method replaced by one with different coverage | a **count-preserving CF edit** |
| `abbreviation` | uninstall + reinstall (the Method Library case) | in-place factor edits |

**`abbreviation` is Brightway's persisted registration id, NOT a content
hash.** The trailing hex was checked against `md5(str(name))` and
`md5(" ".join(name))` — neither matches — and it is not documented as
content-derived, so it identifies a **registration**, not content. A test fails
if the module ever describes it otherwise.

**The limits note travels with the warning.** `LIMITS_NOTE` is appended to the
export's reproducibility block, because a reader of an exported file cannot see
the docstring, and *absence of a warning is not evidence the data is
unchanged*.

#### What NOT to do

- **Don't describe any of these as integrity or content verification.** They
  detect the ordinary ways a database or method moves under a stored result and
  nothing more. Overstating converts "we do not know" into a false assurance,
  which is worse than having no fingerprint.
- **Don't reach for a real checksum without measuring.** 40.85 GB.
- **Don't report an uninstalled name as a mismatch.** Absent from *this*
  project is not the same as changed — it is skipped at fingerprint time and
  reported as "not installed any more" only when it was present at compute
  time.
- **Don't let fingerprinting fail a compute.** Every read is guarded; an
  unreadable name is simply absent.

## Two content hashes: the authored BOM, and the parameter table

**Two, not one.** They change for different reasons and at different rates, so
separating them makes a change **attributable** rather than merely detectable —
the export names *which* moved, and "someone edited a parameter" is a different
investigation from "someone edited the BOM".

**Hash the AUTHORED content, never the resolved.** A BOM whose quantities are
expressions hashes the EXPRESSIONS. Hashing resolved values would move the BOM
hash every time a parameter moved, double-counting the parameter hash and
destroying exactly the attribution the split exists for.

**WARN on mismatch, never refuse.** The result is a true record of what was
computed; it just no longer reproduces from current state.

### A hash that moves on a cosmetic round trip is worse than no hash

It cries wolf until someone stops reading the warning. Everything below serves
that one property, and the test that proves it is
`test_export_then_merge_import_moves_NEITHER_hash` — export a project's
archetypes, re-import under merge, require both hashes unchanged. **Measured:
36 real archetypes across both projects, all 36 unchanged, none skipped.**
Verified load-bearing: hashing the node id fails it on both projects.

**Child DIGESTS are sorted, not children by a key.** A key-based sort leaves
ties — two siblings can share a name, a link and an expression while differing
in their SUBTREES — and Python's stable sort then falls back to authored order,
so a reorder would move the hash. Reordering children changes no result
(`flatten` sums), so it must not warn. A digest is a total order with no tie to
break, and it SUBSUMES the obvious key: it derives from name + link +
expression + quantity + subtree, so it is strictly more discriminating.

*(For the record, the key that prompted this: MAp-test's six duplicated names
in `Fuel Station` are all cross-parent — Diesel vs Petrol sub-assemblies — never
siblings, so name alone would collide zero times today. That is a property of
today's data, not a guarantee, and the failure mode is a nondeterministic sort
order producing a hash that flips between runs on identical content.)*

**Exclusions, each with a reason in `BOM_NODE_EXCLUDED`.** `id` is the critical
one: `assign_node_ids` fills only MISSING ids and the workbook parser builds
nodes without them, so a merge re-import mints a fresh uuid for every node.
Also excluded: `description` (nothing computes from it), `is_annual` (a UI
hint; only `basis` decides the multiplier), and `validation_status` /
`validation_message` (derived from bw2 state at upload, not authored).

**Canonicalisation, verified rather than assumed:** absent == null through
`model_dump()`; raw JSON `1` stays an int while Pydantic coerces to float, so
hashing the MODEL normalises it where hashing file bytes would not; `repr`
round-trips floats stably; **`-0.0` is the trap** — it survives a JSON round
trip, its `repr` differs from `0.0`, and `-0.0 == 0.0`, so it is normalised
explicitly. `sort_keys=True` is mandatory because `model_dump()` follows
field-DECLARATION order.

**Whole-table for parameters, not scenario-scoped.** A result under
`Optimistic` depends only on Base plus those overrides, so scoping would warn
less — but a scoped hash cannot be compared across results computed under
different cases, and the scenario is already recorded separately.

### Schema evolution is the real cry-wolf risk

`BOMNode` has gained fields repeatedly. With a wholesale `model_dump()`, the
NEXT field added with a default would silently move every stored hash and every
old result would start warning — discrediting the warning within one release.
Two mitigations, both present: an explicit **allowlist** (adding a field is a
no-op unless deliberately added), and a **version prefix** (`bom:v1:…`) so a
scheme change reports "hash scheme changed in a newer MApper — cannot compare"
rather than "content changed", which would be a lie.
`test_every_bom_node_field_is_decided` fails on any field that is neither
hashed nor excluded-with-a-reason, so a new field forces the decision when it
is added.

`MaterialEvolution` follows the same rule (`EVOLUTION_FIELDS`,
`EVOLUTION_FIELDS_WHEN_SET`, `EVOLUTION_EXCLUDED`), and its test checks both
directions: until 0.5.6 the list named three fields the model never had, `_pick`
read them as `None`, and editing milestones moved nothing. Those three names stay
in the payload as null (`_EVOLUTION_LEGACY_NULLS`), because every stored hash
contains them.

#### What NOT to do

- **Don't remove `_EVOLUTION_LEGACY_NULLS` as dead code.** It would move the
  hash of every archetype with a learning rate or rebound.
- **Don't hash resolved quantities.** Authored only, or the two hashes stop
  being independent and the attribution is gone.
- **Don't hash `id`.** It is re-minted on every import; the round-trip test
  fails on both real projects if you do.
- **Don't sort children by a key.** Sort their digests — a key leaves ties that
  fall back to authored order.
- **Don't use `model_dump()`.** The allowlist is what stops the next added
  field from invalidating every stored hash.
- **Don't refuse on a mismatch.** Warn, and name which of the two moved.
- **Don't treat an absent hash as a mismatch.** Every result stored before this
  shipped has none; absent is "nothing to say".
- **Don't let hashing fail a compute.** Both entry points swallow and return
  empty — provenance must never be the thing that breaks a run.

## A result records when it was computed. The export reads it.

Ten workbook builders stamped `datetime.now()` on a row labelled "Calculation
date" or "Generated". That is the **export** date — re-export last week's
result and the workbook claimed it was calculated today. A wrong date in a file
attached to a paper is worse than a missing one, and the builders had nothing
better to write because no result carried a compute stamp.

`computed_at` (ISO-8601 UTC) + `mapper_version` now ride on every
backend-produced result, stamped at compute time via
`mapper/core/run_provenance.py`. The two contribution results have carried them
since they shipped (`to_persistable_dict` is the documented "archive this for
reproducibility" shape) — this generalises that precedent rather than inventing
a second convention.

**An old stored result has `None`, and a builder writes "not recorded" — never
`now()`.** The fallback IS the bug. A result computed before this shipped
genuinely does not know when it ran; saying so is honest, and substituting
today's date reintroduces the defect where it is hardest to notice.

**Stamp the innermost backend-produced result; envelopes derive.**
`MultiParamImpactResult`, `MultiDSMImpactResult` and `MultiPairedImpactResult`
are assembled by the FRONTEND — constructed nowhere in the backend — so
`_prov_from_envelope` reads the stamp off an inner `ImpactAssessmentResult`
(earliest of the fan-out). Trusting a client to supply a compute timestamp
would make the field unverifiable at exactly the point it is load-bearing.

**Adapters carry through; they do not re-stamp.**
`single_product_to_impact_result` and
`prospective_single_product_to_impact_result` RESHAPE an already-computed
result for AESA. Stamping `now()` there is the same defect one layer in — the
adapted result would claim to have been computed at the moment it was reshaped,
possibly days later. The prospective adapter takes N per-year results from one
run and uses the earliest.

### The multipliers, and the multi-MC

`basis_amounts` was never echoed on any result, though it is load-bearing on
the NUMBER — `flatten_root_with_amounts` uses it as the per-unit/per-year
multiplier, so a lifetime-15 run and a 1-year run differ 15× on the annual
stages. Its companion `stage_amounts` **was** echoed, so a result recorded half
the multiplier. Both now ride, together with **`use_phase_basis`**: the
multiplier alone is ambiguous, because under `life_cycle` the BOM already holds
whole-life quantities and it does not apply at all.

`MonteCarloMultiResult` gained `scored_inputs` + the scored counts + the
multipliers, matching its single-item sibling. The paired path SAMPLES the
foreground as of the foreground patch, so a run that does not record WHAT was
scored is unreproducible in exactly the mode where the scoring decides the
answer. Row draws are per item (name-prefixed with the item); the parameter
draw is shared, so it is recorded once.

#### What NOT to do

- **Don't write `datetime.now()` into a row a reader will take as the
  calculation date.** `test_no_builder_stamps_the_export_date_as_the_calculation_date`
  sweeps the package for it. Read the result's `computed_at` and render it with
  `provenance_rows`.
- **Don't fall back to `now()` when `computed_at` is None.** "not recorded" is
  the answer. The fallback is the original bug.
- **Don't stamp in an adapter.** It reshapes; it does not compute.
- **Don't let a frontend-assembled envelope supply its own timestamp.** Derive
  it from an inner backend-produced result.
- **Don't echo one half of a multiplier pair.** `stage_amounts` without
  `basis_amounts` was exactly that, and `basis_amounts` without
  `use_phase_basis` would be the same mistake again.
- **The detector is AST-based, not a line grep.** The first version matched
  `run_provenance.py`'s own docstring, which DESCRIBES the defect. Exempting
  that module would have hidden the next real site in it — the fix was matching
  `datetime.now()` as CODE, the same structural-not-declarative rule the route
  decorators needed.

## A sensitivity case name is CHECKED, once, at every boundary

`ParameterTable.resolve` falls through to `base_value` when the requested
scenario carries no override. That is correct for a parameter the case does not
touch, and silent for a case that does not exist at all:

    scenario='Optimistic'    -> 150.0
    scenario='Optimsitic'    -> 100.0   <- Base, no warning
    scenario='does-not-exist' -> 100.0

So a sensitivity run against a typo reported "no sensitivity" and read as a
finding. Battery Circularity's cases are `sa_early_repurpose_120kkm`,
`sa_high_soc_100`, `sa_dc50_25c` — a typo in one of those is not hypothetical.

`dsm.py`'s `simulate_scenarios` had this check for ONE route. Every other
boundary taking a case name accepted anything. `validate_parameter_scenarios`
(`mapper/api/parameters.py`) is now the one implementation, called at nine
sites across six modules: `/lca/calculate-archetype`,
`/lca/calculate-archetype-trajectory`, `/impact/calculate`,
`/impact/calculate-scenarios`, `/lca/monte-carlo`, `/lca/monte-carlo/multi`,
`/dsm/.../simulate-scenarios`, `.../material-flows`, `.../material-flows-multi`,
plus the two parameter-editor preview routes (`/parameters/resolve`,
`/parameters/validate`) — a typo there previewed Base values, which reads as
confirmation that the name is fine.

**`None` and `"Base"` are always valid.** Absence of a selection means Base,
which is the documented default; only a NAMED case absent from a PRESENT table
raises. Same rule the global-lever guard settled on.

**Validity is membership, never whether the case moves a number.** MAp-test's
two cases carry ZERO overrides across 43 parameters — they resolve identically
to Base. They exist, so naming one is not an error.

**Fan-out validates the WHOLE list before spawning anything.** A bad name in
position 3 must not leave two fleet runs already in flight, or two material-flow
runs already assembled under wrong labels.

**The engine's fallthrough is deliberately unchanged.** The check is at the
boundary, so `resolve` keeps its simple rule and the name is validated once.

### `lci_scenarios` is an axis and counts toward axisConflict

`post_calculate_scenarios` computed `multi_axes` over three axes and omitted
multi-LCI, under a comment (and a docstring) saying `post_calculate` rejected it
alongside a fan-out parent. **It does not, and never did** — the only
`lci_scenarios` reference in `post_calculate` is
`multi_lci_mode = mode == "projected" and len(lci_scenarios_list) > 1`. So 3
sensitivity cases × 3 LCI scenarios launched **nine** fleet runs while the
validator counted one axis, and there is no numeric cap anywhere downstream to
catch it. Multi-LCI runs sequentially inside a single task, which is why it read
as "in-task" rather than "fan-out" — but sequential is not free, and the rule
exists to stop the multiplication, not the parallelism.

The count fires on `len(...) > 1`, never on presence: one LCI scenario is a
coordinate, not a fan-out, and must not conflict with a parameter sweep.

#### What NOT to do

- **Don't add a boundary taking a case name without calling the helper.**
  `test_every_route_taking_a_case_name_checks_it` sweeps every route whose
  request schema carries `parameter_scenario` / `parameter_scenarios` /
  `parameter_set_id` / `cases` and fails naming it. `_ALLOWED` is empty on
  purpose; an entry must say why not checking is correct.
- **`get_parameter_set` counts as a check, and is not a near-miss.** It returns
  `None` for any name outside `table.list_scenarios()` — the SAME namespace and
  rule — and its callers raise on `None`. `run_dsm_lca` and both
  `compute_subsystem` routes are guarded that way and were false positives of a
  name-based sweep.
- **Match ACCEPTED as CALLS, not substrings.** The first version of the guard
  matched bare names, so a `from ... import validate_parameter_scenarios` line
  inside a route body satisfied it on its own — deleting the actual call left
  the guard green. Caught by re-running the revert.
- **Don't move the check into `resolve` / `resolve_all`.** The fallthrough there
  is correct per parameter; raising inside it would refuse every parameter the
  case legitimately does not override.
- **A full-suite green does not prove a fixture registers what it names.** The
  parameter table lives in a module-level registry that no test clears, so one
  test's table satisfies the next test's case name. Three fixtures named cases
  they never registered; the full suite passed on all three locally and CI —
  a clean environment, different skips, different ordering — failed on one.
  **Verify a boundary guard by running each candidate test FILE in isolation**
  (`for f in ...; do pytest $f; done`), which removes the leakage. That sweep
  found the third; the full suite never would have.
- **A fixture naming a case no table carries is a fixture to correct.** Three did
  (`test_calculate_scenarios_static_mode_preserves_mode_per_task`,
  `test_parameter_axis_fans_out_one_call_per_scenario_name`,
  `test_calculate_scenarios_param_axis_unchanged_when_no_dsm_ids`); all three
  now register the cases they name.
- **Don't restore the claim that `post_calculate` rejects multi-LCI beside a
  fan-out parent.** A comment describing a protection nobody implemented is
  worse than no comment — it is why the omission survived review. Pinned by
  `test_the_false_claim_is_gone_from_the_source`.

## A negative quantity is a credit, not a reason to drop the row

`calculate_archetype_lca` shares an activity's score among the materials using
it. The guard was `if same_act_qty > 0`, so an activity group whose NET
quantity was negative — a credit or avoided-burden row, ordinary in a
circular-economy model — had its share sent to 0 and vanished from **both** the
stage breakdown and the contributions list, while its real impact stayed in
`total_score` from the bulk solve.

Measured: Battery Circularity's `A - Circular EV` has
`Battery-excluded glider shredding` summing to −0.0092125, and **6.5 %** of its
total went unattributed (`sum(stages)` 0.07873 vs `total` 0.08420).

The guard is now `!= 0`. Only an exactly-zero group is skipped, where the share
is genuinely undefined.

**Blast radius, measured across both real projects:** 33 of 36 archetypes are
byte-identical. All 28 WP5 archetypes are unchanged, including `Fuel Station`,
whose negative End of Life stage predates this — negative *contributions* were
never dropped, only groups whose *net* was ≤ 0. Three Battery Circularity
archetypes gain previously-unattributed impact in End of Life
(`A - Circular EV`, `A0 - Reference EV`, `EV-I life`); every **total** is
unchanged, because the bulk solve never had the bug.

### Credits in the stage bar

`StageBreakdownChart` is a proportional div stack, **not Recharts**, so a
negative stage does not render below an axis — it renders at `|v|` and, left
alone, is indistinguishable from a burden of the same size. It would read as
*adding* impact when it subtracts. Two changes:

- Credit segments are **hatched** (a repeating-linear-gradient), not merely
  recoloured, so the distinction survives the print/greyscale export re-theme.
  The tooltip says "credit, subtracted from the total", and a one-line note
  appears below the bar only when a credit is present.
- The denominator is the **gross** sum of `|v|`, not `|net|`. With `|net|` a
  mixed-sign bar's segments sum to more than 100 % and the excess is clipped by
  the container's `overflow: hidden` — segments silently disappear off the end.
  WP5's Fuel Station is a live example (−92.78 against ~6.9 × 10³ positive).

#### What NOT to do

- **Don't guard a proportional share on `> 0`.** The undefined case is `== 0`,
  not `< 0`. A negative share is meaningful and signed.
- **Don't size a mixed-sign proportional bar by `|net|`.** Use gross, or
  segments overflow and are clipped.
- **Don't distinguish credits by colour alone.** Chart exports re-theme ink and
  may be read in greyscale; the hatch is what survives.

## Vintage-aware time resolution (fleet only)

A fleet BOM row resolves at one of two years: **calendar** (the simulation
year `t`) or **vintage** (`v = t - age`, the year the unit was built). This is
a methodology decision; do not change the rule without Leo.

**The rule** (`mapper/core/time_basis.py`):

1. Stage default by scope: inflows vintage (`v == t` at age 0, so nothing
   moves), stock calendar, outflows vintage. A car built in 2030 and retired in
   2045 is treated at end of life with its 2030 composition.
2. `BOMNode.time_basis` overrides the default for that node's
   MaterialEvolution and global levers, and for the parameters its expression
   references. Inherited down the subtree; nearest ancestor wins; `None`
   inherits.
3. `Parameter.time_basis` resolves that parameter at its own year wherever it
   is referenced. Precedence for a parameter: its own basis, then the
   enclosing node's, then the stage default. One expression can mix a vintage
   and a calendar parameter.
4. The background database always follows `t` (block anchor or the
   interpolation bracket of `t`). End-of-life treatment happens in year `t`'s
   economy; only foreground quantities move to `v`.

**How it computes.** `TimeBasisResolver.in_play(archetype, scope)` is True
only when something that resolves at the vintage year can differ from its
calendar value: an evolution (where the engine applies evolution), a keyframed
parameter, a keyframed lever. Then the cohort's count is split by age from the
DSM's `stock_by_age`, or `outflow_by_age` PLUS `forced_retirement_by_age` for
outflows (the DSM keeps forced retirements in their own dict, and
`yr.outflow` includes them), and each age is flattened at its birth year.
Otherwise the totals path that ran before this change runs unchanged. Both
fleet engines (`dsm_lca_engine`, `material_flow_engine`) take vintage flats
from the same resolver. Attribution (`impact_by_cohort`, `impact_by_material`)
is unchanged.

**Verified, not assumed.** The fast-path test runs every pipeline kind x
scope plus Material Flows through the live engines AND through frozen copies
of main's two engines (`tests/_main_reference/*_89f139a.py`) in the same
process and compares the full result JSON byte for byte. Same process means
same libm and solver, so it is exact on every platform. A stored result file
is not: `tests/data/vintage_fastpath_golden.json` (written on the Mac from
89f139a, commit 32d7bdf) failed on Windows CI in the last digit, because the
Weibull hazard and the learning-rate `pow` round differently there. It is
still checked on macOS, against the frozen engines, to prove they are main. WP5 on the live project: all 25 EF v3.1
totals bit-identical before and after (climate change
199517946180.35394), read-only, with the Brightway and MApper directories
fingerprinted unchanged.

### Stated assumptions and limits

- **Initial stock before the first anchor is clamped.** A unit of age `a` in
  the base year `t0` has `v = t0 - a`, often before the first keyframe or
  milestone. `interpolate_anchors` clamps to the first anchor and never
  extrapolates, so such a unit takes the first anchor's value. A
  **learning-rate or rebound evolution is a formula, not anchors**: it extends
  backward (`(1 + rate)^(v - base_year)` with a negative exponent), so an old
  unit before `base_year` gets a LARGER quantity under a negative rate. That is
  what the formula says; it is not clamped.
- **Dependent subsystems have no ages.** `subsystem_engine` derives outflows as
  `max(0, -dS)`. A subsystem row that would resolve at the vintage year is
  resolved at the calendar year, and the run carries a warning naming the
  subsystem and the row (`subsystem_vintage_warnings`). Pipelines and
  `compute_material_flows` take `age_tracked=False, subsystem_name=...` for
  subsystems; every subsystem call site in `api/impact.py` and `api/bom.py`
  passes them.
- **A cohort total the by-age dict does not cover** (an old stored result)
  resolves at the calendar year with a warning asking for a re-run.
- **Every fleet engine applies MaterialEvolution.** The static pipeline did so
  only when the archetype also had a global lever, until the 0.5.6 fix; its
  `_applies_evolution` is now `has_evolution or has_global_levers`, and
  `_flatten` uses that same test for the year in its cache key, so vintage rows
  and the flatten cannot disagree. Archetypes with neither stay byte-identical.
- **Material Flows still ignores keyframes and levers** (pre-existing: its
  caller resolves archetypes once at `year=None` and threads no table). It
  applies the vintage rule to what it does resolve per year, evolution, and
  agrees with the projected pipeline on that
  (`test_material_flows_and_the_fleet_pipeline_report_the_same_quantities`).
  With a keyframed parameter the two engines disagree as they did before.
- **Single-product runs have no age**: they resolve at ONE year, see the next
  section.
- `time_basis` is hashed only WHEN SET (`BOM_NODE_FIELDS_WHEN_SET`,
  `PARAM_FIELDS_WHEN_SET`), so no stored hash moved.

#### What NOT to do

- **Don't put the background on the vintage.** Rule 4; the interpolation test
  fails if the bracket follows `v`.
- **Don't drop forced retirements from the outflow split.** Outflows by age
  are `outflow_by_age + forced_retirement_by_age`; the stock-driven fast-path
  case exercises 187 forced retirements.
- **Don't widen `in_play` to "any year-dependent content anywhere".** A
  calendar-only row in an outflow stage must keep the totals path, or projects
  without vintage-relevant content stop being byte-identical.
- **Don't regenerate the golden file from a branch that has the change, and
  don't edit the frozen engines in `tests/_main_reference`.** Either would
  certify the change against itself.
- **Don't compare a stored float result across platforms byte for byte.**
  Compare in-process against a reference computed on the same machine.
- **Don't silently fall back to calendar for a subsystem.** Warn per row.

## Single product resolves its foreground at ONE year (`core/foreground_year.py`)

Learning rates, milestones, rebound and keyframed parameters need a year. Every
single-product path (single, multi-item, trajectory, contribution, Monte Carlo)
gets it from one helper, `foreground_year(project, compute_database, chosen)`:

1. the prospective database's year, from the pLCA registry, never parsed from
   its name;
2. else the year the user chose (single-year contribution);
3. else `None`: quantities as entered, keyframes at `REFERENCE_YEAR`.

Multi-year contribution and the trajectory resolve each year at its OWN calendar
year; in interpolate mode only the background is blended. A prospective database
with no usable registry year keeps the quantities as entered and warns.

`resolve_quantity` stays the only implementation of the formula:
`flatten_root_with_amounts(..., year=None)` calls it when a year is set, and
`year=None` is byte-identical to before. Results carry `foreground_year` and
`evolving_materials`; `evolving_materials is None` means NOT RECORDED (a result
from before the fix), never "none". That missing field is the marker of the
"run it again" notice (`PredatesEvolutionNote`), so every single-product result
type must keep recording it, contribution analysis included. The version stamp
cannot do it: builds between releases report the old version.

#### What NOT to do

- **Don't add a single-product path that flattens without passing the year.**
  That is how one archetype with a learning rate and one without gave identical
  results. `tests/test_foreground_year.py` drives every path.
- **Don't use one year for the Monte Carlo base demand and another for the
  iterations.** The sampled factor multiplies the evolved quantity.
- **Don't default a static run to a year.** It has none; the UI says so.
- **Don't expect global levers here.** Single product ignores them (known limit).
- **Don't clear only the edited archetype from the contribution cache.** Its
  includers splice its rows (`_with_includers`), and a parameter save clears all.

## Use-phase basis is a PROJECT convention, with a per-stage override

Battery Circularity's archetypes are uniformly whole-lifecycle, so declaring a
basis per stage per archetype was repetitive for something that is really a
project fact. And the only stages that differ between the two real projects are
**Use Phase and Maintenance** — Manufacturing and End of Life are per-unit in
both.

`ProjectSettings.use_phase_basis ∈ {life_cycle, one_year}`, set in
LCA Architect → Manager between the Import/Export cards and Archetype Summary.

- **Life cycle** → the BOM already holds whole-life quantities, so **Stage
  amounts is hidden entirely** on Single-product (and on Multi-item, same page).
- **One year** → the control appears as before, Lifetime available.

### Where it lives, and why no copy-helper change was needed

`dsm/{project}/project_settings.json` — a FILE inside the **existing** dsm root,
not a sixth root. All three carry paths are whole-tree operations on
`root/{safe_project}` (`copy_project_storage` → `shutil.copytree`,
`write_archive_storage` → recursive `tf.add`, `install_archive_storage` →
`_copy_tree`), so duplicate, rename, export, import and delete carry it with
**zero changes to `project_storage.py`**. A new root would have needed a
`storage_roots()` entry and an archive label, and — the real hazard — an archive
from this build would be **silently dropped by an older one**, since
`install_archive_storage` does `root = roots.get(label); if root is None:
continue`. `dsm_storage._load_project` skips non-directories, so the file is
invisible to the existing loader.

The in-memory registry follows `parameters._tables` **including its lesson**:
reloaded by `_rehydrate_after_storage_write` and pruned by `_prune_registries`,
because `hydrate_from_disk` merges and never prunes. Sixth appearance of that
class.

### Defaults

- **Existing project → `one_year`.** No file means it predates the feature and
  must compute exactly as it did: the control renders, the preset defaults to
  1 year, every multiplier is 1.
- **New project → `life_cycle`, written explicitly at creation.** The
  difference between a new and a legacy project is a stored fact, not a guess
  at read time. Whole-lifecycle is the more common convention outside fleet
  modelling, and it is the more conservative failure — getting it wrong shows
  an implausibly small use phase, where the other direction silently multiplies
  a whole-life BOM by the lifetime.

### How it composes with the per-stage declaration

**Per-stage declaration › project setting › nothing.** The setting supplies a
default for **Use Phase and Maintenance only**; PR #41's declaration still
overrides it, which is what an archetype mixing bases against its project's
convention needs (WP5's station archetypes, whose Use Phase rows are
evaporative losses rather than annual driving).

This **revises what `basis = None` means** — PR #41 shipped "undeclared →
forced ×1", this is "undeclared → inherit the project setting". Gated: MAp-test
at the default preset is byte-identical, because existing projects resolve to
`one_year` and the 1-year preset is ×1 either way.

### Single-product only — never the fleet

The fleet gets annual semantics **structurally from `scope`**: `scope="stock"`
applies the Use Phase BOM once per simulation year for every unit alive. A
basis multiplier there would **double-count**. Guarded by a name sweep over
`dsm_lca_engine.py` in the same family as the resolution guard.

### The hidden control explains itself where it is missing

When Life cycle hides Stage amounts, Single-product renders a note saying so,
naming the setting and linking to Manager. A user with an annual BOM notices
the missing control **there**, not in Manager; a note only in Manager leaves a
hidden affordance with no explanation on the page it is missing from.

#### What NOT to do

- **Don't add a sixth storage root for project-level data.** A file inside an
  existing root is carried for free and cannot be dropped by an older build.
- **Don't let the setting reach `dsm_lca_engine`.** Double-counting against
  per-year cohort counting.
- **Don't extend the setting to Manufacturing or End of Life.** They are
  per-unit in every project examined; the setting says nothing about them.
- **Don't hide a control without explaining it on the page it vanished from.**

## Scope is WHEN the fleet counts it; basis is WHAT one row means

Two independent properties of a BOM stage. They were conflated, and the
conflation was expensive.

- **`scope`** — `inflows` / `stock` / `outflows`. Tells the DSM *when to count
  the stage*: manufacturing at the year of production, stock every year the
  unit is alive, end-of-life at deregistration. Correct for every project and
  unchanged.
- **`basis`** — `per_unit` / `per_year` / **undeclared**. Tells the app *what a
  single row's quantity means*: the whole-life amount for one functional unit,
  or one year's worth. It decides the stage-amounts multiplier.

**A stock-scoped stage is not necessarily per-year.** Every Battery Circularity
Use Phase carries `scope="stock"` while its quantities are already per kWh of
AC service. The Use Phase reaches that basis *by construction, not by
division*: its rows carry a literal `1.0` (plus the round-trip-loss term
`1 / bess_round_trip_efficiency - 1`), because one kWh of service is one kWh of
service. **Only Manufacturing and End of Life carry a divisor** — they hold
whole-life amounts and are divided by the archetype's own AC-energy normaliser
(§ *Two AC-energy normalisers* below; B0 divides by
`b0_cumulative_ac_energy_delivered_kwh`, B by `bess_ac_energy_delivered_kwh`).
The old `is_annual = (scope == "stock")` derivation therefore multiplied its use
phase by the lifetime and left manufacturing at 1 — the functional unit becomes
15 kWh for one stage and 1 kWh for another. Incoherent, not a rescale: ×8.76 on
B0's total.

Meanwhile WP5 genuinely *is* per-year (`d_annual * w_car * p_icev_petrol`), and
mixes bases inside one archetype — Manufacturing and End of Life one-time, Use
Phase and Maintenance annual. So basis is **per stage**, never per archetype: a
per-archetype declaration cannot express WP5 at all.

### Undeclared means undeclared

Every existing stage migrated to `basis = None`, which forces a multiplier of
**1** and disables the Lifetime preset with the reason stated in the panel.
That default is safe for *both* conventions precisely because it is not a
guess: ×1 is the one multiplier WP5 and Battery Circularity already agree on
(WP5 ×1 is exactly the previous `1year` default; BC ×1 is its intended FU).
Any basis guess is right for one project and wrong for the other — which is why
there is a declaration at all.

`basis` is three-state for the same reason. A boolean's absence is
indistinguishable from `False`, and that is exactly how the silent
scope-derived guess took hold.

### `is_annual` is demoted, not deleted

It is still computed and still published as `ArchetypeSummary.stage_annual`,
but **only as a UI suggestion** ("this stage is counted per simulation year —
probably per_year"). It must never determine a multiplier again;
`stage_basis` does that. It is kept because it is present in every persisted
archetype and drives the hint.

### Declaring it

In-app, per stage, via `BOMNodeUpdate.basis` → `bomStore.setStageBasis` →
the select in `<StageAmountsEditor>`. **Re-import is deliberately not the
migration path**: re-importing is what orphaned the WP5 cohort mapping on
2026-08-04, so the route for the project that most needs a basis must not be
the one that breaks it. `ArchetypeSummary.stage_ids` exists to make the
in-app route possible. The `Basis` workbook column is an additional route for
people who work in Excel, and round-trips on the stage-root row like `Scope`.

The Lifetime horizon may reference a parameter (`ArchetypeStageAmounts
.lifetimeParam`) so a project that already models it — Battery Circularity's
`bess_lifetime_years = 15` — drives it rather than carrying a hand-typed
duplicate that can drift from the BOM's own expressions.

#### What NOT to do

- **Never derive `basis` from `scope`.** They answer different questions. The
  `stock → per_year` rule is a *suggestion* surfaced in the UI and nothing
  more. `tests/test_stage_basis.py` and `tests/stageBasis.test.tsx` both pin
  this; restoring the fallback fails 5 frontend tests.
- **Don't reach for `stage_annual` when you need a multiplier.** It is the
  scope-derived hint. `stageBasis()` is the accessor that decides.
- **Don't make undeclared fall back to anything.** Undeclared computes at ×1
  and says so. A fallback is precisely the silent guess being removed.
- **Don't make basis per-archetype.** WP5 mixes bases within one archetype;
  a per-archetype flag would force all-per-year (Manufacturing ×15 — fifteen
  vehicles built, 141 732 kg CO₂e) or all-per-unit (no lifetime scaling at
  all).
- **Don't collapse `basis` to a boolean.** The third state is load-bearing.

### Two AC-energy normalisers — B0 and B are DIFFERENT, on purpose

Battery Circularity holds **two** cumulative-AC-energy parameters. They look
like a duplicate and are not; an external audit read them as "a confirmed
discrepancy" and it was a false positive.

| Parameter | Base value | Used by | Occurrences |
|---|---|---|---|
| `b0_cumulative_ac_energy_delivered_kwh` | **89 514.008 08** | `B0 - Reference BESS` | 3 quantity expressions |
| `bess_ac_energy_delivered_kwh` | **88 358.095 88** | `B - Circular BESS`, `BESS-II life`, `BESS-Inverter` | 4 + 1 + 1 |

**B0 is the NEW-battery reference BESS (100 % initial SoH); B is the
second-life one** (arrives at ~84 % SoH, ends at 75.2 %). A healthier battery
delivers more energy over the same 15 years, so B0 **must** exceed B — it does,
by **1.3082 %**. Two values, two archetypes, no overlap: verified by walking
every `quantity_expression` in all eight archetype JSONs. **Do not "harmonise"
them.**

Corroborating checks that pass: `bess_annual_ac_energy_delivered_kwh × 15`
reproduces B exactly (rel diff 0.000e+00); the round-trip closure against
`bess_cumulative_ac_charge_kwh` implies an effective RTE of 0.900 237 vs a
nominal 0.9 (+0.026 %); both parameters rise per-year under
`sa_bess_lifetime_10y` (+0.341 % B0, +0.279 % B), the correct sign for
degradation; and both sit near 38 % of community demand, so the system is
demand/PV-limited rather than capacity-limited — which is why a much healthier
battery buys only 1.3 %.

**The scenario-override asymmetry is correct, not a gap.** B0 carries an
override only in `sa_bess_lifetime_10y`; B carries all six. The other five
cases perturb **EV-side** parameters only (charging power/mode, target SoC, EV
cell temperature, service distance), which change how degraded the battery is
*when it arrives at second life*. That moves B and cannot touch a new reference
battery. Only the lifetime case changes B0's own operation.

**Changing the divisor is NOT a clean multiplier on the total**, because the
Use Phase carries no divisor. Forcing B0 onto B's value scales Manufacturing
and End of Life by exactly 1.013 082 13 and leaves the Use Phase at 1.000 000,
so the total moves **+0.585 % on GWP100 but +0.875 % on acidification** — the
multiplier is indicator-dependent, tracking each indicator's
Manufacturing : Use split (44.6/55.3 for GWP100, 66.8/33.1 for acidification).
`A`/`A0` are untouched by either value: the EVs normalise on
`ev_service_distance_km` (160 000 km), and their scores are bit-identical
across both.

#### Two open caveats for the paper — NOT defects, and NOT fixable here

Both need the source dispatch/degradation model, which does not live in this
repo. Record them; do not attempt to close them from the parameter table.

- **B0's normaliser has no corroborating sibling.** B can be cross-checked
  three ways (`bess_annual_…`, `bess_cumulative_ac_charge_kwh`,
  `bess_cumulative_fec`). B0 has none of these — no `b0_annual_…`, no
  `b0_cumulative_ac_charge_kwh`, no `b0_cumulative_fec`, no `b0_end_soh_pct`.
  Its 89 514.008 can only be checked by ratio against B and by physical
  plausibility. If the reference dispatch is re-run, **have it emit the
  siblings too.**
- **B's FEC closure is 0.68 % off and does not resolve.**
  `bess_cumulative_fec × 60 kWh × discharge_eff` = 87 756.729 kWh against a
  stored 88 358.096 (implied FEC 1552.294 vs stored 1541.729). Every
  redefinition constructible from the table — charge-side, discharge-side,
  their mean — lands at ~1552, never 1541.73. It is small and it is not the
  normaliser, but it is unexplained.

## A parameter scenario says WHICH values, never WHETHER to resolve

A BOM row whose Quantity cell is a parameter expression is imported with
`quantity = 1.0` as a **pre-resolution placeholder** and the formula in
`quantity_expression`. So skipping resolution does not fall back to the base
values — it computes against 1.0.

`_build_archetype_source_demand` (`mapper/api/lca.py`) used to gate resolution
on `parameter_scenario is not None or table.has_time_varying()`, on the stated
grounds that a scalar-only table "resolves identically anyway". That premise is
false for any BOM holding expressions. Both single-product panels send `None`
for Base — `SingleProductStaticPanel.tsx` (`sc === BASE_SCENARIO ? null : sc`)
and `multiProductLCAStore.ts` (a field the UI never sets) — so on a scalar-only
table the gate never opened and every expression row computed as its
placeholder.

**The system-level path never had this bug.** `DSMLCAPipeline` gates on
`parameter_table is not None`, and `parameters._table_for` always returns a
table (`setdefault`), so it always resolved. That asymmetry is what made the
defect invisible: WP5's fleet numbers were right the whole time and only the
single-product panels were wrong.

Measured on the real projects before the fix, **on 2026-08-28 at 06:46**:

| | before | after | |
|---|---|---|---|
| WP5 ICEV-Petrol, Use Phase (1 yr) | 0.78 | 567.7 kg CO₂e | 727× |
| Battery Circularity B0, total | 239.2 | 0.1499 kg CO₂e † | ÷1596 |
| B0 Manufacturing / Use split | 99.86 / 0.06 | 44.4 / 55.4 † | |

† **These two B0 rows no longer reproduce — they are a dated measurement, not a
current expectation.** B0's live GWP100 is **0.16292 kg CO₂e** (EF v3.1,
ecoinvent-3.10-cutoff, `scope="all"`, default preset), split
44.6 % Manufacturing / 55.3 % Use Phase. The figures moved for reasons outside
this patch and after it: `stage_basis` landed the same day at 08:27, and the
project's parameter table was last written at 22:18. The ratio the row exists
to demonstrate (÷1596, i.e. the divisor going from never-applied to applied) is
unaffected — **keep the dated numbers and this note rather than silently
restating them**, because a re-measured figure would no longer be evidence of
what this patch fixed.

The Battery Circularity case is the clearer failure: its functional unit is
1 kWh of AC service, produced by dividing Manufacturing and End of Life by the
archetype's AC-energy normaliser — for B0 that is
**`b0_cumulative_ac_energy_delivered_kwh` (89 514.008)**, not
`bess_ac_energy_delivered_kwh` (88 358.096), which is B's (see *Two AC-energy
normalisers* under the stage-basis section). The Use Phase is divided by
nothing: it carries a literal `1.0`, being per-kWh by construction. Unresolved,
the divisor never applies, so a whole battery pack is charged against 1 kWh.

**Resolution now always runs.** For an expression-free BOM,
`resolve_archetype_with_engine` is a deep copy with no substitutions, so
nothing moves — verified across every archetype in the demo, Wind Farm and
`default` projects, none of which carries an expression.

`tests/test_single_product_expression_resolution.py` is the guard, and
`test_matches_the_system_level_path` is the load-bearing one: it flattens the
same archetype through `DSMLCAPipeline` and through the single-product handler
and requires the same quantity, so the two paths' agreement is a checked
property rather than a coincidence.

### What NOT to do

- **Don't gate resolution on the scenario being non-None.** `None` and
  `"Base"` are the same scenario; if they compute different numbers, that is
  the bug. The scenario selects which values to substitute, never whether to
  substitute.
- **Don't treat `quantity` as meaningful when `quantity_expression` is set.**
  It is a placeholder the importer writes so the node validates; only the
  resolved value is real. Any code path that reads `quantity` without having
  run the engine is computing on 1.0.
- **Don't let the single-product and system-level paths diverge on parameter
  handling.** They compute the same archetype and must agree. The alignment
  test exists because a comment asserting equivalence is not a check.
- **A visual "the chart looks broken" report can be a compute bug.** The
  stacked bar rendering was correct throughout; it faithfully drew a use phase
  that really was 0.002 % of the total, because the quantity behind it was a
  placeholder. Read the values before touching the rendering.

## Project export is modelling-only by DEFAULT, and streamed

`export_project` buffered the whole tarball through `io.BytesIO`. Fine for an
archive of kilobytes; fatal for one of 38 GB — exporting MAp-test wedged the
backend. It now **streams to a temp file and returns a `Path`**; the route
serves it with `FileResponse` and deletes it in a `BackgroundTask` after the
response is sent.

One endpoint, `mode ∈ {"modelling", "full"}`:

- **`modelling` (default)** — MApper's own storage only: DSM systems,
  archetypes and BOMs, cohort mappings, AESA configuration, parameter table,
  pLCA registry. The archive still carries the project *folder* (with only
  `__mapper__` inside) so the importer's `roots[0]` finds it — same layout as a
  full archive, minus the bw2 payload.
- **`full`** — everything. Marked as carrying licensed content in the manifest
  **and in the filename** (`.full-LICENSED.mapperproj.tar.gz`), because a
  recipient reads the filename first and this archive is not redistributable.

Modelling-only is the default for two independent reasons: a full archive
bundles licensed ecoinvent content the recipient is not entitled to, and it is
the one that OOMs.

### The manifest records database NAMES, not a version string

`database_inventory()` writes per-database **link counts** taken from the
archetypes' `ecoinvent_activity.database`, plus the installed database list
split into base and premise.

A version string is not actionable, because resolution is by
`(database, code)`: **"ecoinvent 3.10 cutoff" will not match a link stored
against `ecoinvent-3.10-cutoff`.** Counting links per name also shows which
databases the project actually depends on rather than which happen to be
installed.

**Premise databases are listed separately** (`installed_premise`,
`premise_count`) because a recipient cannot obtain them by licensing
ecoinvent — they are derived by running premise against an IAM scenario, and
must be regenerated rather than acquired.

### Acceptance

The round trip that caught the id-reminting problem in #37: export
modelling-only, install under a NEW name, and require that the archetypes and
their BOM trees are present **and a cohort mapping still RESOLVES** against
them. Id equality alone passes while every pointer dangles, which is exactly
how the WP5 mapping broke.

**Composed archetypes are checked the same way.** Composition landed after this
export was designed, and an `ArchetypeInclude` is an ARCHETYPE ID — the same
class of pointer. So the round trip also requires that `includes` survive with
ids verbatim, that the referenced id lands on a real archetype in the imported
project, that the include quantity is intact (losing it silently rescales the
child's whole subtree), and — the strongest form — that the imported tree still
**splices**: resolving the reference must reproduce the child's rows at the
include's scaling.

#### What NOT to do

- **Don't buffer an export in memory.** Stream to a temp file and let the route
  clean up. `test_export_returns_a_path_not_bytes` asserts on the function
  BODY, not its docstring — the docstring explains the fix and mentions
  `BytesIO`.
- **Don't make `full` the default.** Unshareable and it OOMs.
- **Don't record only an ecoinvent version.** Resolution is by
  `(database, code)`; names with counts are what a recipient can act on.
- **Don't fold premise databases into the ecoinvent list.** Licensing ecoinvent
  does not obtain them.
- **Don't treat a modelling-only archive as truncated on import.** It carries
  no bw2 payload by design; the recipient supplies their own licensed
  databases.

## Renaming a project, and the registries that never prune

Brightway has no rename. `bw2data.projects` exposes `copy_project` /
`delete_project` / `set_current` and nothing else, and its project directory is
named after a hash of the project name, so there is no directory to move either.
`rename_project` (`mapper/core/bw2_wrapper.py`) is therefore copy-then-delete,
reusing the machinery the duplicate and delete paths already have:
`duplicate_project` (bw2 copy + `copy_project_storage`, ids verbatim), then
`delete_project` + `delete_project_storage`.

**Copy first, delete second.** The copy is the step that can fail — disk space,
or two names that sanitise to one storage directory — and doing it before the
delete means a failure leaves the original completely intact. The window in
between is a project that exists under both names; a crash there loses nothing.
Reversing the order turns a failed rename into data loss.

### The registries never prune — this is the fifth appearance

`hydrate_from_disk()` merges with `.update()`. Every earlier appearance of that
was benign because nothing had been removed: demo/load, duplicate and import all
ADD a project. **Rename is the first operation that MOVES storage**, so the old
name keeps answering out of the nine project-keyed in-memory registries until
the app restarts — and a rename that silently leaves the old project working is
worse than one that fails outright.

`_prune_registries(project)` in `mapper/api/databases.py` drops the key from all
nine: `bom._archetypes`, `bom._cohort_mappings`, `bom._dsm_lca_results`,
`dsm._systems`, `dsm._states`, `dsm._results`, `dsm._multi_results`,
`subsystems._subsystems`, `subsystems._subsystem_results`. It lives in the API
layer, not in `mapper/core/project_storage.py`, because core must not import
from `mapper.api` (the same one-way rule the cancellation convention follows).
Order at the route is **prune, then rehydrate** — the other way round, the
rehydrate's merge just sits alongside the stale entries.

Delete does the same, for the same reason: the storage is gone but the key
survives, and it becomes live data the moment a project is created under that
name again.

### `_rehydrate_after_storage_write` also has to reload parameter tables

`hydrate_from_disk()` does NOT cover `parameters._tables` — `main.py` hydrates
that separately at startup via `install_parameters`. This was a latent data-loss
path on the duplicate and import routes, not just rename: `_table_for` does
`_tables.setdefault(project, ParameterTable())`, so an unloaded project does not
read its file, it gets an **empty table**, and the next parameter write persists
that empty table over the real one. `install_parameters` clears before it
updates, so calling it is a full reload that both adds the new key and drops the
stale one.

### UI

Rename is a `'rename'` mode on `ProjectSwitcher`'s existing `InlineForm` — the
same inline pattern already behind "New project" and "Duplicate current",
prefilled with the current name. **Not `window.prompt`**: it is a no-op in
WKWebView, so the packaged desktop app would silently do nothing.

#### What NOT to do

- **Don't implement rename as anything other than copy-then-delete, and don't
  reverse the order.** There is no `projects.rename` to find; check
  `bw2data.projects`' surface before assuming otherwise. Copy-first is what
  makes a failure non-destructive.
- **Don't add a route that moves or removes a project's storage without
  pruning the registries.** Adding storage only needs the rehydrate; moving or
  removing it needs the prune as well. `test_project_rename.py` pins this from
  both directions, including the negative
  (`test_hydrate_alone_does_not_retire_the_old_name`) so the prune cannot be
  deleted as redundant while `hydrate_from_disk` still merges.
- **Don't re-mint ids on a rename.** Every registry is `dict[project][id]` and
  every path is `{project}/…`, so ids are already namespaced; cohort mappings
  reference archetype ids and AESA configs reference DSM system ids, and
  re-keying orphans them exactly the way a re-import once orphaned the WP5
  mapping.
- **Don't drop the `install_parameters` call from the rehydrate** on the
  grounds that `hydrate_from_disk` "already reloads everything". It does not
  touch parameter tables, and the failure is silent and destructive.
- **Don't reach for `window.prompt` for any rename in this app.** WKWebView
  ignores it. Standard input events only.

## `mapper-tailpipe` — the tank-to-wheel half ecoinvent does not isolate

> Reference detail lives in the `mapper-prospective-lca` skill (invoke it before changing this area). Rules that always apply:

- The factors are DERIVED at build time, never pasted.
- Why the three biosphere blockers do not bite.
- Don't link a `transport, passenger car, ... EURO n` dataset to add combustion. It bundles the vehicle and the road; a BOM that models those separately would count them twice. That bundling is the whole reason this database exists.
- Don't paste the factors as a table. They are derived from ecoinvent at build time so they track the installed version. A transcribed table is the `remaining_gt_from_2025` mistake in a new place.
- Don't mint codes with `uuid4()`, and don't change `stable_code`'s input string.
- Don't rename the database to anything containing `biosphere`.
- Don't drop the `type='production'` self-exchange.
- Don't leave the exchanges unscored, and don't flatten them to one stated pedigree.
- Don't add a generated database without adding it to `_GENERATED_DATABASES`.
- `mapper-tailpipe` trips none — which is also why the name must never contain that substring.

## Authored databases — user-defined activities by biosphere flows (step 2: backend)

> Reference detail lives in the `mapper-authored-databases` skill (invoke it before changing this area). Rules that always apply:

- [The 10-exchange floor minimum is a documented choice, not a derived one] Don't add a technosphere exchange type without first making the prospective translator handle authored databases.
- [The 10-exchange floor minimum is a documented choice, not a derived one] Don't let a missing uncertainty field mean "fixed" or "default".
- [The 10-exchange floor minimum is a documented choice, not a derived one] Don't reuse #94's `FALLBACK_BASIC_VARIANCE` for authored flows.
- [The 10-exchange floor minimum is a documented choice, not a derived one] Don't query flow statistics through the input index per flow.
- [The 10-exchange floor minimum is a documented choice, not a derived one] Don't save the definition before the bw2 write succeeds, and don't read a corrupt definition file as empty.
- Uncertainty — an authored activity must never report itself as better constrained than ecoinvent's own data for the same flow:
- Pedigree: all five indicators required on every exchange; no defaults.
- `floor_status` is always explicit: `floored`, `below_floor_with_reason`, or `unfloored` (with `floor_detail` saying why).
- Stored exchanges validate their own arithmetic on load (`sigma` must equal the composition of pedigree + basic variance, `gsd2 = exp(2σ)`), so a hand-edited file cannot carry numbers its scores do not produce.
- `scope ∈ {complete, partial}` is required on every activity with no default; `scope_note` is required for `partial`.
- Codes are minted once (`uuid4().hex`) and stored, never hashed from the name: a rename would change a name-derived code and dangle every BOM link.
- A modelling-only import usually has no biosphere yet → `pending`, never a failure; a flow key that resolves to a DIFFERENT flow in the recipient's biosphere3 (name, compartment or unit) is also `pending`, never written.
- [The 10-exchange floor minimum is a documented choice, not a derived one] Do not adopt the max (or any stricter small-sample estimator) without also measuring how often it refuses values that are actually fine.
- `resolve_link_db` deliberately never translates a link into a non-base database, so an authored activity with a technosphere input would keep base-ecoinvent electricity in every premise year, silently.

## A method is its TUPLE. The label is display only.

`method[-1]` is not unique. Across EF v3.1's 25 indicators there are **14**
distinct ones: "global warming potential (GWP100)" names four (climate change
and its biogenic / fossil / land-use variants), "comparative toxic unit for
human (CTUh)" six, "comparative toxic unit for ecosystems (CTUe)" three, and
"accumulated exceedance (AE)" names **both acidification and terrestrial
eutrophication**.

Used as a dict key, that silently dropped **11 of 25** indicators from the
single-product and multi-product exports, each group collapsing onto whichever
member was written last. The per-item `SB_*` sheets were the worst of the set:
they wrote all 25 rows and gave the four climate rows ONE shared stage vector,
so the sheet looked complete. Measured on delivered workbooks: the Stage
breakdown sheet held 14 rows against a 25-indicator result, and the surviving
"global warming potential (GWP100)" row was *climate change: land use and land
use change*.

**The fleet pipeline was never affected**, for two independent reasons, and
this is worth knowing before anyone "fixes" it there: every dict on that path
is keyed on `tuple(r.method)`, and its own `method_label` is
`" › ".join(m)` — the whole tuple — which is 25/25 distinct.

- **Key on the full tuple.** `stage_breakdown` is a `list[StageBreakdownEntry]`
  where each entry carries `method: list[str]`, not a `{label: ...}` dict.
  `method` is REQUIRED on that model: an entry that can be built without one
  can be written without one.
- **Labels come from `core/method_labels.py`**, the one implementation
  (`flow_characterisation._labels` delegates to it). A label is a property of
  the SET: `m[1]` where that category appears once, `" / ".join(m[1:])` where
  it does not. The frontend mirrors it in `utils/methodLabels.ts` — the two
  must agree or a column header and its export disagree.
- **Fleet sheet headers are disambiguated too.** Not a computation error: the
  numbers under four identically-named "global warming potential (GWP100)"
  columns were always correct and in request order. But a reader transcribing
  by column name cannot tell which climate variant they took, and these sheets
  are read off for publication. `_short_method_label(method, among)` takes the
  sheet's method set.
- **Don't reintroduce a label key.**
  `tests/test_methods_keyed_by_tuple.py` walks the AST of `api/lca.py`,
  `api/impact.py`, `api/bom.py`, `api/cohort_export.py`, `api/aesa.py`,
  `core/dsm_lca_engine.py` and `core/aesa_engine.py` and fails on any dict
  whose KEY is `.method_label`, `_sp_short_method(...)`, `_short_method_label(...)`
  or `method[-1]`. A label in a value or in a sheet row is fine.

**AESA was already safe and is unchanged**: `results_by_method` keys on
`"|".join(r.method)`, and `suggest_method_mapping` matches on `method[1]`,
which is 25/25 distinct for EF v3.1. Measured against Sala 2020 PB-EF: the 25
indicators map to 16 boundaries, one method each, so the `(year, pb_id)` SR
matrix cannot collapse anything. It would only bite with two LCIA packages in
one run, where two methods can share `method[1]`.

**`is_annual` is a UI hint, by design, not a multiplier.** The schema says so
(`bom_schemas.BOMNode.is_annual`: "DEPRECATED as a decision input… It must
never determine a multiplier; `basis` does that") and `content_hash` excludes
it for the same reason. So the stage-amount preset consulting `basis` and not
`is_annual` is correct — see the separate note on the lifetime preset.

## No undefined names -- pyflakes guards the package

Three names were called without ever being defined, and each shipped, because
each sat behind a route no test drove to that line:

| name | since | what broke |
|---|---|---|
| `lca._current_project` | #97, v0.2.1 | every single-product computation against an INSTALLED premise database (Prospective tab, prospective contribution, trajectory, Monte Carlo with a background) -- NameError |
| `dsm.build_template_filename` | #103, v0.2.2 | all five DSM "Download template" links -- 500 |
| `dsm.simulate_scenarios` `table` | v0.1.0 | `simulate-scenarios` for a scenario WITH scaling rules -- 500 (latent: no project has rules) |

The first is the instructive one: the unit tests only reached its early
returns, the integration tests skip without a premise database, and CI has
none -- so the line that raised was reachable only on a real user's machine.

`tests/test_undefined_names.py` drives each through its entry point, and runs
**pyflakes' undefined-name check over the whole package with no exemptions**
(annotation-only hits were fixed too, via `TYPE_CHECKING` / a real import, so
the rule stays "zero"). pyflakes is pinned in `environment.yml`; the guard
skips locally when it is absent but FAILS on CI (`CI` is set there), because a
guard that skips where it gates merges is not a guard.

`dsm` cannot import `bom` at module level (bom imports dsm), so dsm reaches
bom's helpers through thin lazy wrappers -- `_sanitize_filename`,
`build_template_filename`.

## "Not specified" markers (step 4 of authored databases)

> Reference detail lives in the `mapper-authored-databases` skill (invoke it before changing this area). Rules that always apply:

- Never fails a run, never vanishes silently. A failure becomes a result warning ("... NOT marked"), because an absent annotation reads as "nothing unspecified". Fast path: no linked partial activity -> the characterisation index is never ...
- Don't derive gaps in the frontend. Read `coverage_gaps` off the result.
- Don't colour "not specified" with a zone colour.
- Don't cache the fleet annotation in a new registry.
- Don't default `coverage_gaps` to `[]`. The default is `None` = NOT RECORDED (a result computed before the check existed). `[]` means "checked, none" -- a stored old result deserialising to `[]` would claim a check that never happened. ...
- Computed from what the run USED, never from a solve.
- A COMPLETE activity never gaps: there a missing flow really is zero.
- Keyed by the full method tuple, never the label.
- It is grey (`NOT_SPECIFIED_HATCH`, a literal so it survives export): unknown must not read as "in the uncertainty zone".
- Carry `None` through adapters and mirrors; never `?? []` it into a store that feeds an export.
- [Per-indicator coverage declaration] Never prefill from reach; the editor shows the reached indicators UNticked.
- [Per-indicator coverage declaration] The declaration can narrow what counts as specified, never widen it.
- [Per-indicator coverage declaration] The editor asks the backend what is reachable (`POST /authored-databases/reached-indicators`, the same `reached_methods` the save floor calls) -- it never derives reach itself -- and blocks saving on a tick that lost its reach after a flow was removed.
- [Per-indicator coverage declaration] It never reaches Brightway.

## Exchange-level uncertainty basis (step 5 of authored databases)

> Reference detail lives in the `mapper-authored-databases` skill (invoke it before changing this area). Rules that always apply:

- `supplied` asks for MORE than the default, never less (requires `basic_variance` AND `basic_variance_reason`).
- The basis never reaches Brightway. Only the variance it implies does.
- `supplied` asks for MORE than the default, never less.
- In the editor it is a closed `<details>` at the foot of the row, in the tertiary colour, phrased as a question about what the amount IS -- never as a remedy.
- Don't surface the basis from an error path.

## Authored databases through Excel (template, import, export)

`core/authored_excel.py` + routes under `/api/authored-databases/excel/*` and `/{name}/export`; UI in
`components/authored/AuthoredExcel.tsx` (Database Explorer header: **Import from Excel**,
**Download template**; on an authored database: **Export to Excel**).

The workbook hands the SAME inputs to the SAME engine. Nothing here validates a rule of its own:
an exchange is judged by `resolve_exchange`, an activity by `build_activity`, the database name by
`validate_database_name`, and the write is `materialize` then `save_definitions` (the create
route's `_commit`). The module only reads cells safely, resolves a flow from name + compartment,
attributes each engine verdict to a **sheet, row and column**, and refuses the whole file on any
error.

- **Sheets:** `Read me`, `Database`, `Activities`, `Exchanges`, `Lists` (dropdown values). The
  template has frozen headers, widths, dropdowns and ONE marked example per sheet (CO2, fossil and
  ammonia to air per kg). Rows whose Activity key starts with `EXAMPLE` are refused on import.
- **All or nothing + dry run:** `POST /excel/validate` returns every error and a preview (counts,
  partial scopes, flows resolved by name) and writes nothing; `POST /excel/import` validates
  AGAIN (the preview never authorises the write) and returns 422 `authored_excel_invalid` with the
  error list. Both run through `run_heavy`; import carries `verify_calculation_project`.
- **An existing database name is refused** (`validate_database_name`). There is no replace path
  and none was invented: the engine only has per-activity edit/delete, and a replace would
  re-mint codes and break BOM links.
- **Flow:** `Flow code` (+ `Flow database`, default biosphere3), or `Flow name` + `Compartment`
  looked up through `Backend.find_flows` (exact name, full compartment path; `air` is not
  `air / non-urban air ...`); zero or several matches are refused and the candidates are listed.
  A code that contradicts a given name or compartment is refused; the `Unit` column is only
  checked against the flow's unit (`kg` = `kilogram`), never converted.
- **Basic variance:** blank for flows ecoinvent measures (entering one is refused,
  `bv_not_settable`); for flows it does not measure a value AND a reason are required. Export
  writes variance and reason only when the user supplied them (`user_entered` / `supplied`).
- **Round trip:** export then import under a new name gives the same activities and exchanges
  (flow codes, amounts, pedigree, variance and reason, uncertainty basis, floor reason, scope,
  scope note, complete indicators, activity comment, database description). Activity codes are
  minted new. **Not carried, because the stored model has no field for them:** an activity
  description and an exchange comment (a follow-up; the Read me says so).
- **Safety:** size and zip checks before parsing (`check_file`: 5 MB, part count, expanded size,
  compression ratio), 5,000 rows per sheet, formulas rejected (a formula cell is reported, never
  evaluated). On export, text starting with `=`, `+`, `-` or `@` gets one leading apostrophe and
  is stored as a string cell; import removes exactly that apostrophe (`neutralise` / `restore`
  are injective, so the round trip is exact even for text that already starts with `'`).

#### What NOT to do

- **Don't write an exchange or activity rule in the Excel layer.** Call the engine and map its
  codes to columns (`_CODE_COLUMN`); the tests revert each protection and fail by name.
- **Don't add a replace-on-import without new engine behaviour that keeps activity codes.**
- **Don't write a workbook cell with `cell.value = text` alone:** a string starting with `=` becomes
  a formula cell. Use `_put` (neutralise, then set the cell type to string).
- **Don't let the template's example rows import.** They are marked, coloured and refused.

## An import never overwrites a database: delete first, then import

bw2io's `write_database` overwrites by default, and with bw2data 3.6.6 the
overwrite of a database with more than 500 activities runs `Database.delete`
inside its own open transaction: the `VACUUM` raises "cannot VACUUM from within
a transaction" and the rollback does NOT restore the deleted rows. Measured on a
copy of a real project (2026-12-03): ecoinvent 3.10 left registered with 0
activities. `tests/test_safe_ecoinvent_import.py::test_bw2data_overwrite_is_the_trap_this_avoids`
keeps that as a measurement.

- Both import routes refuse an existing name (409 `database_exists`, with the
  archetypes linked to it and the databases derived from it) unless the request
  says `replace_existing`. The worker checks again.
- A replace backs up (`database_admin.backup_project`, bw2io's archive format,
  into a folder the user picks), deletes through `database_admin.delete_database`
  (refuses inside an open transaction, checks nothing is left), then imports into
  a free name. A failure after the delete sets `task.result.error =
  import_failed_after_delete` with the backup path.
- #202's biosphere rule is code + categories. A different name or unit label
  under the same code is a rename, linked by UUID and listed in the summary
  (`flows_renamed`, `renamed_flows`); only different categories refuse.
- `DELETE /api/databases/{name}` deletes any database through the same function;
  biosphere3 only when it is the last one, an authored database only through its
  own route.

#### What NOT to do

- **Don't call `write_database` on a name that exists.** Delete it first, outside
  any transaction, and check it is gone.
- **Don't go back to name + unit + categories as the flow identity.** ecoinvent's
  UUID is the identity; 398 flows of a 3.9-era biosphere3 carry 3.10's UUIDs under
  older names, and the old rule refused every such project.

## DSM exports always carry a Scenario column

Every DSM Excel export sheet (Stock, Inflows, Outflows, Cohort Detail, Age
Distribution, Mass Balance, Summary totals) starts with a `Scenario` column,
also for a single Base run (the value is then `Base`); a `Case` column follows
only when sensitivity cases vary across the export (`_prefix_headers` in
`api/dsm.py`). Leo asked for one shape so the workbook round-trips and readers
never branch on single vs multi.

- Don't drop the column when `len(multi.scenarios) == 1` or on the
  single-result path.
- Import parsers (`_parse_sheet_rows`, `_parse_age_sheet`) find the Year column
  by header search, never by assuming column A.

## LCIA Method Library

Users can extend the built-in LCIA methods (EF, ReCiPe, CML, TRACI, IPCC, …) with additional characterisation factor sets via **Impact Assessment → Method Library**:

- **Registry**: `mapper/data/lcia_methods.json` lists downloadable methods with download URLs, per-ecoinvent-version variants, installer type (`bw2package` or `pip`), and size.
- **Installers** (`mapper/core/lcia_method_engine.py`):
  - `bw2package` — downloads a `.bw2package` file from Zenodo and imports via `bw2io.BW2Package.import_file()`. Used by **IMPACT World+ 2.2.1** (variants for ei 3.10 / 3.11 / 3.12).
  - `pip` — runs `pip install <spec>` at install time, then calls a configured entry function. Used by **LC-IMPACT** (via `bw2_lcimpact==0.4.2`).
  - `excel` — accepts a user-supplied `.xlsx` via `bw2io.ExcelLCIAImporter`. UI prompts for name tuple + description + unit (these are not read from the file). The workbook is checked with openpyxl first (one sheet; columns `name`, `categories`, `amount`), so a refusal names its reason; an ecoinvent LCIA implementation file is recognised and pointed at its own installer. Manifest is per project.
  - `ecoinvent_lcia` (`core/lcia_ecoinvent_file.py`, routes `POST /impact/methods/ecoinvent-file/preview` and `/install`) — ecoinvent's own `LCIA Implementation <version>.xlsx` plus the user's `ElementaryExchanges.xml` from the same release. Factors link name + compartment + subcompartment → UUID (master data) → biosphere3 code, exact at both steps. Measured on a 3.10 project whose biosphere3 carries 3.9 names: 97.8 % linked by UUID against 83.4 % by name; the remaining 76 flows are newer than that biosphere3 and no exchange in the project uses them.

### The ecoinvent LCIA file: rules that always apply

- **The master data names no release** (its header has only a revision counter). It is checked by content: every flow the workbook names must resolve in it, or the install is refused. A 3.10 workbook resolves 100 % in the 3.10 master data and 99.62 % in the 3.11 one, so no threshold below 100 % is safe.
- **Installed next to, never over.** The family carries `[ecoinvent <version> LCIA]`; an install that would reuse any registered tuple is refused whole, and biosphere3 is only read (`test_biosphere3_is_never_modified`).
- **The tagged ReCiPe climate indicators are already named by their horizon** (GWP100 for (H), GWP20 for (I)), so `RECIPE_GWP_DISPLAY` does not touch them. When a bundled and a tagged method share category AND indicator in one table, `disambiguated_labels` adds the family; both mirrors do this.
- **Don't add fuzzy, case-folded or prefix matching** "to link more". Anilazine is not Aniline. The mutation tests fail by name.
- **Ecoinvent detection**: `detect_ecoinvent_version()` parses installed databases and returns "3.10"/"3.11"/"3.12", or None if ambiguous (UI then shows a version picker).
- **Biosphere matching policy** (Excel path): `<5%` unmatched flows → warn and continue; `≥5%` → fail with a detailed error. This is especially important for stale methods (e.g. LC-IMPACT is ~4 years old; biosphere3 drift may surface here).
- **Manifest**: per-method install manifests live at `{platform user-data dir}/mapper/lcia_methods/<method_id>/manifest.json` and record the registered method tuples so uninstall can remove exactly what was installed.
- **Background tasks**: `POST /impact/methods/install` returns a `task_id`; progress (`{stage, pct}`) streams over `WebSocket /api/impact/methods/ws/{task_id}` until a `done` or `error` frame. Same pattern as `plca`.
- **Dropdown refresh**: on successful install/uninstall the frontend dispatches a `lcia-library-changed` `CustomEvent` on `window`. `useMethodSelection()` in `MethodPicker.tsx` listens and re-fetches `getMethods()`.
- **Install files cached at** `{user-data dir}/mapper/lcia_methods/<method_id>/<filename>` so repeat installs don't re-download.

## Future Extension: Product Systems (deferred to v1.1)

Product systems — a bag of archetypes with multipliers, drag-drop builder in LCA Architect, cross-tab integration into Impact Assessment Single product mode — was considered for v1.0 but deferred. Reasoning: archetypes already serve as product systems for the load-bearing research questions in MApper's domain (vehicle archetypes, charging infrastructure, wind farm components). Multi-archetype bundling is a sufficient-but-not-necessary feature for v1.0 — current users handle bundling via post-hoc summation of separate archetype results. Revisit for v1.1 if real user demand surfaces post-distribution.

Pre-work decisions for eventual implementation (preserved so a future thread doesn't re-litigate):

- **Interpretation**: bag of archetypes with multipliers (count semantics), not functional-unit normalization.
- **Storage**: new SQLite table or file format, JSON-serializable.
- **Compute**: separate backend endpoint (`/lca/calculate-product-system`); result shape includes per-component + per-stage breakdown.
- **UI**: segmented picker (Archetype / Product System) in Impact Assessment Single product mode; drag-drop tab in LCA Architect.
- **Import/export**: JSON with archetype references by ID; missing archetypes fail with a clear error.
- **Naming**: keep the existing "Single-product LCA" tab name in LCA Architect. The workshop-vs-canonical distinction between LCA Architect's calculator and Impact Assessment's Single product mode is meaningful as-is. Any "LCIA Calculator" rename is an independent decision — not bundled with product systems.

## Future Extension: Fixed Prospective LCI mode

Possible feature, not currently planned: a third Impact Assessment mode that computes cohorts against a **single** prospective database applied uniformly across all years (not year-matched). Distinct from both Static (base ecoinvent only) and Projected (year-matched per cohort year).

Use case: comparing what the fleet would look like if every cohort were produced under one specific future technology mix, regardless of actual production year. The other two modes don't express this — Static collapses to today's tech, Projected always varies tech by year.

Surface this only if a user requests it. Redefining Static or Projected to support it would be more confusing than adding a third mode. Implementation seam: extend `ImpactAssessmentRequest.mode` enum to `'static' | 'projected' | 'fixed_prospective'` and add a `fixed_prospective_db: str` field.

## Future Extension: Product-Based AESA

Currently AESA computes Sustainability Ratios from system-level Impact Assessment results
(DSM × archetypes × pLCA pipeline). A planned future extension is product-based AESA —
applying the same framework to Single-product LCA results.

### Architectural seams already in place

1. **Result type discriminator** — both `ContributionAnalysisResult` (`result_type =
   "single_product"`) and `ImpactAssessmentResult` (`result_type = "system_level"`)
   carry a `result_type` field. Future AESA endpoints can dispatch on this to apply
   different downscaling chains.

2. **Stable persistable serialization** — `ContributionAnalysisResult.to_persistable_dict()`
   produces a session-independent shape (`computed_at`, `mapper_version`, full method
   tuple, `compute_database`, `target_label`, score + unit). Stored product-level
   results stay meaningful 6+ months later, in a different MApper version, without
   the original session context — also good practice for paper reproducibility.

3. **Prospective database is a first-class field** — `ContributionAnalysisRequest.compute_database`
   and `ContributionAnalysisResult.compute_database` make the database the result was
   computed against explicit on every product-level result. Product-level AESA must
   include this in its cache key (the same product against `ecoinvent-3.10-cutoff` vs.
   `..._premise_remind_ssp2-pkbudg1150_2030` produces different SRs).

4. **AESA sharing presets are pluggable** — the existing N-layer chain editor can
   accommodate new preset families. A future "Product-based" preset family will define
   different default downscaling logic (per functional unit, per global market production
   volume, etc.) without modifying the chain math.

### Methodological notes for the future implementer

- Product-level SR requires a different default downscaling chain than fleet-level.
  System-level: country × sector × company. Product-level: per functional unit OR
  global market share OR product category SOS.
- A user applying a system-level preset to a product-level impact will get meaningless
  SRs. The AESA endpoint should detect mismatches and either refuse the computation,
  auto-suggest the appropriate preset family, or show a clear warning.
- Cache keys for AESA results must include `result_type` to avoid serving system-level
  cached SRs to a product-level query (or vice versa).

### What NOT to do when implementing

- Don't bolt product-level support onto the existing system-level AESA endpoint via
  conditionals. Add a sibling endpoint or a clean dispatcher.
- Don't break backward compatibility of the existing "Ferhati 2026 Multi-D" preset.
- Don't auto-mix product-level and system-level results in a single AESA computation.

## Notices about known limits: one function decides (`core/known_limits.py`)

`limits_for(methods, databases)` is the only place that decides the notices on
older factors (bundled 3.9 methods with ecoinvent 3.10 or later), biogenic CO2
and the coke error of ecoinvent 3.10. The picker (`GET /methods/known-limits`),
the results (`known_limits`, recorded at compute time; None = not recorded),
AESA and the "Impact assessment methods" export sheet all use it.

- It reads processed arrays, factors and method metadata. The version in a
  database name is the last resort, only when the data do not show it.
- It never writes, never raises and never changes a number.
- The project is read once and kept until a database or a method changes.
- The EF indicator list is measured (more than 1% different for more than a
  tenth of the activities, against ecoinvent's own file on 3.10 and 3.11). Do
  not extend it from a factor comparison alone.
