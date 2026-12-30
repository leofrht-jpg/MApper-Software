# ToDo

Open items, newest release first. The developer's own running list lives
outside the repository; this file holds items recorded from work done in it.

## Unreleased

- [ ] **Material Flows ignores keyframed parameters and global levers.**
  `bom.material_flows` resolves archetypes once at `year=None` and passes no
  parameter table to `compute_material_flows`, so a keyframed parameter takes
  its `base_value` in every year and a lever multiplies by 1. Impact
  Assessment resolves both per year. Found while adding the vintage time basis
  (which Material Flows does follow for MaterialEvolution, and agrees with the
  projected pipeline there). Pre-existing; no live project has keyframes or
  levers. Fix by giving Material Flows the table and the resolver's
  per-year values, like the fleet pipeline.

## 0.3.2

- [ ] **Multi-item Uncertainty tab blank in the packaged app (walkthrough 5,
  item 1): confirm on the installed build.** It did not reproduce in jsdom,
  Chromium (dev server and the backend-served production build) or against a
  live backend with the demo project. fix/0.3.1-walkthrough-5 adds a per-tab error boundary, so
  if it still happens the tab should now show the error; send the Settings ›
  Logs entry.
- [ ] **Most backend write routes ignore a mismatching `X-Mapper-Project`.**
  Since fix/0.3.1-project-header every frontend request carries the header,
  but only 13 write routes check it (409 on mismatch): `POST /dsm/systems`,
  `/bom/archetypes`, `/bom/archetypes/import`, `/aesa/configurations`,
  `/aesa/sessions`, `/parameters/import`, `/parameters/table/scenarios`, and the
  authored-database writes. Since 0.5.7 five calculation routes check it too:
  `/lca/calculate-archetype`, `/lca/calculate-multi-product`,
  `/impact/calculate`, `/impact/calculate-scenarios`, `/aesa/compute`. The
  other POST/PUT/PATCH/DELETE routes ignore
  the header and act on the backend's current Brightway project. Verified:
  `PUT /project-settings` with a mismatching header returns 200 and saves under
  the backend's project. Routes scoped by an id usually 404 on a mismatch
  instead, but a duplicated project keeps its ids, so a write to a duplicate's
  archetype or system can land in the original. The ones with no id at all are
  the riskiest: `PUT /parameters/table`, `PATCH /parameters/table/scenarios`,
  `DELETE /parameters/table/scenarios/{name}`, `POST/DELETE /parameters/sets`,
  `PUT /project-settings`, `PUT /lca/material-pedigree`,
  `POST /bom/folders/{create,rename,delete}`, `POST /bom/archetypes/move`,
  `POST /dsm/import-system`, `POST /aesa/config/import`,
  `POST /aesa/sharing-presets`, `POST /plca/generate`,
  `DELETE /plca/databases/{name}`, `POST /impact/methods/install[-custom]`,
  `DELETE /impact/methods/{id}`, `POST /ecoinvent/import[-local]`. Do not guard
  `/projects/*` (switch, create, rename, ...): they name their project
  explicitly. Suggested: one router-level dependency that refuses every write
  on a mismatch.
- [ ] **Subsystem routes SWITCH the backend's project to the header's.**
  `subsystems.py` `_reconcile_project_from_header` calls
  `bw2data.projects.set_current(header)` when the header names a different
  known project, for all 17 subsystem writes (and reads). That makes the
  request work, but it changes the global current project for every later
  request, which is the opposite of what the 409 guard does. Decide one
  policy.
- [ ] **A project switch can still move a database job into another project.**
  Calculations are covered (`core/project_gate.py`); these jobs are not, and each
  reads the current project again after its start:
  - **pLCA generation** holds the Brightway write lock only while it writes. A
    switch during the setup or the calculations sends the databases to the new
    project, while the registry and the search index use the old one.
  - **ecoinvent import** takes the lock at the start of its thread and keeps it,
    so a switch gets in only before that, for example while it waits.
  - **LCIA install**: custom, downloaded and ecoinvent-file installs read the
    file, and link its flows, before they take the lock.
  - The subsystem routes and the demo load change the project WITHOUT the write
    lock, so they can also do it while one of these jobs writes.
  Suggested: register the three jobs with the gate, under their own name.
- [ ] **Most long calculations have no Stop at all.** The cancel route works
  since fix/0.3.1-cancel-route, and two long operations honour it: Monte Carlo
  (single and paired; checked every iteration) and system-level Prospective
  (checked every LCA solve, and at each LCI-scenario boundary). These run with
  a full-screen card and NO Stop, because they are not cancellable tasks:
  - **AESA compute** (77 s measured with cases): a synchronous
    `POST /aesa/compute`, no task id, no checkpoint.
  - **System-level Static**: the single run is a synchronous
    `POST /dsm/systems/{id}/dsm-lca`; the Sensitivity-cases / multi-DSM
    fan-out does go through `/impact/calculate-scenarios`, whose tasks DO
    check the flag, but the Static card offers no Stop.
  - **Single-product Prospective and Static**: N sequential synchronous
    `POST /lca/calculate-archetype` calls from the browser. A Stop could at
    least end the loop between background databases client-side.
  - **Multi-item comparison**: one synchronous `POST /lca/calculate-multi-product`,
    so a long comparison cannot be stopped either.
  - **Project export / import**: synchronous; export streams a tar of the
    whole project.
  Making any of these stoppable means turning it into a registered task with
  checkpoints (the plca/impact/monte_carlo pattern), not a frontend change.
  **Update:** the LCA Architect "Calculating LCA" cards (activity and archetype
  mode), Multi-item comparison, and single-product Static and Prospective now
  have a client-side "Stop waiting" (feat/stop-waiting-lca). It aborts the
  request and ends the screen's wait; the server finishes the computation
  anyway and holds `compute_lock`, so the next calculation queues behind it.
  A real server-side stop (registered tasks with checkpoints, or a worker
  process) remains open, and is needed for the single factorization that takes
  about 154 s on one Windows laptop without UMFPACK (the 0.4.0 installer; 0.4.1 and later include it). Still without any Stop: AESA,
  System-level Static, DSM simulation, project export and import.
- [ ] **pLCA generation honours cancel only between premise stages.** The
  checkpoint is premise_engine's stage callback, so a Stop during one long
  premise transformation waits until that stage ends.
- [ ] **pageErrorBoundary.test.tsx times out at 5000 ms on a cold first run
  (dynamic import of the whole App).** Seen once in three frontend runs on
  main after #180 (run 1 only); runs 2 and 3 passed. Not investigated.
- [ ] **`test_content_hash[Battery Circularity]` fails on a copy of the real
  data.** The BOM hash of the archetype `Battery Pack` changes when it is
  exported and imported again without any edit (1 of 8 archetypes). It skips
  without `MAPPER_TEST_DATA_COPY`. Why the hash moves is not investigated.
- [ ] **Give the tests that need only some ecoinvent database a synthetic one.**
  They now skip by default (`real_data` marker), so they check nothing in a
  normal run. A small synthetic world like `tests/_foreground_world.py` can
  replace the real data in `test_supply_chain_sankey.py` (2),
  `test_contribution_multi_year.py` (2), `test_contribution_prospective.py` (4),
  `test_database_fingerprint.py` (1) and `test_contribution_analysis.py` (9 of
  11; the two clay brick tests check a known ecoinvent result). The other 7 need
  real data on purpose: `test_content_hash.py` (2),
  `test_monte_carlo_paired_foreground.py` (4), `test_aesa_method_mapping.py` (1).
- [ ] **Two backend tests fail only in the cloud container:**
  `test_aesa_export_real_path::test_a_write_failure_is_reported_not_swallowed`
  and `test_reveal_saved_file::test_a_saved_file_is_revealed`. Both fail on
  main there and pass in CI. Not investigated.
- [x] **Open external links in the default browser.** Done: the navigation
  guard hands a real click on an https, http or mailto anchor to the backend
  (`POST /api/system/open-external`, the pattern Reveal in Finder uses, because
  the packaged page has no Tauri IPC), which opens it in the system default
  handler. Every other scheme stays blocked, and the message shows the real URL.
  Not verified without a packaged build: that macOS and Windows hand the URL to
  the default browser and mail client.
- [ ] **A Rust-level navigation block in the app shell.** Add an
  `on_navigation` handler in `mapper-tauri/src/main.rs` that refuses any
  navigation away from `http://localhost:8765`, as a second layer behind the
  page-level guard in `utils/navigationGuard.ts`.
- [ ] **The scenario manager's Duplicate button is easy to miss.** It is an
  unlabelled Copy icon in the far-right Actions column of a table that scrolls
  sideways inside the modal, so it can be off-screen. Give it a label or move
  it.
- [ ] **Delete the old `unlinked.log` by hand.** premise's `unlinked.log` is
  now capped at warnings, but the existing file (about 1.7 GB in the user's
  workspace folder, `~/Library/Application Support/mapper/workspace` on macOS)
  stays. Delete it by hand; the app does not and should not.
