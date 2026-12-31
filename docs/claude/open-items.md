# Open items

What is open for MApper at the handover (2026-12-18). Code-level items found
while working in the repo are in `ToDo.md`; publication tasks and older items
are in `project-export-2026-12-18.md` (sections 2 and 5). Close an item by
deleting it in the PR that resolves it.

## From Leo

### Backlog

- [ ] **A later version: Superstructure support.** After 0.5.3, pLCA Developer generates
  Separate databases only, and every compute route refuses a superstructure
  (`refuse_superstructure_database` in `api/lca.py`). Missing before it can
  come back:
  - SDF year-slice activation in every compute path (single product, multi-item,
    contribution, multi-year, Monte Carlo, fleet Projected): today each one
    resolves one database per year and `resolve_prospective_dbs` rejects
    `year: null`.
  - Activity matching by name, reference product and location: done in 0.5.5
    for Separate databases (#299, `core/prospective_links.LinkTranslator`);
    a superstructure would use the same matching once it computes per year.
  - The superstructure write fails on ecoinvent 3.10 (premise edge case; the
    engine falls back to per-year databases), so 3.10 projects never produced
    one and only 3.12 hit the bug.
  - The Superstructure/Separate selector in pLCA Developer comes back with it,
    with the backend `mode` parameter and `premise_engine.py`'s superstructure
    branch, both kept for this.
- [ ] **The installed app does not stop cleanly by PID.** In the 0.5.4 install
  check, `kill` on the app's PID left the backend on port 8765, and macOS
  started MApper again about 5 seconds later (launchd as parent); a second PID
  stop ended it. Find out why it relaunches (likely the Tauri shell or launchd
  restoring the app), and make the release routine quit cleanly (Quit from the
  app menu, or a quit that also stops the sidecar). Build log 0.5.4, Notes.
  For 0.5.5, `osascript -e 'tell application "MApper" to quit'` stopped the
  app and its backend cleanly, with nothing relaunched.

### Waiting

- [ ] The Windows student (project "Master Thesis") reruns their prospective
  results on 0.5.6 or later: on 0.5.2 to 0.5.4 they were static (every link fell back,
  #299), and before 0.5.6 LCA Calculator scores ignored the selected
  prospective database (#305) and learning rates, milestones and rebound were
  not applied (#304). Their existing Separate databases need no regeneration.
  Ask for their mapper.log afterwards, and for `plca_fallback_check.py` output
  (`~/PhD/MApper-diagnostics/`) if anything still falls back. No test on a
  real Windows machine is recorded since 0.5.0; when possible, test 0.6.0 on
  the Windows laptop in Denmark (a prospective database and an ecoinvent
  account import).
- [ ] First frontend-only PR after #284: check that the required backend checks
  pass on Ubuntu and branch protection accepts them.
- [ ] Deploy the website if not done yet (MApper-Website #20, merged 2026-12-18).

### Optional

- [ ] Python 3.12, to follow newer premise (2.5.3 and later, ecoinvent 3.13).
- [ ] Install EF v3.1 from the ecoinvent LCIA file under its original names
  (AESA toxicity on newer ecoinvent; the tagged installer adds
  "[ecoinvent <version> LCIA]").
- [ ] Delete database should also remove `processed/<db>.<hash>*.npy` (about
  40 MB per premise database); EVS40 still holds old `guard-db` files.
- [ ] `mapper-frontend/src/utils/methodLabels.ts` contains a raw NUL character
  (GitHub shows the file as binary).
- [ ] Archetype includes in Excel export and import.
- [ ] AESA results carry no compute stamp and no boundary values, so a saved
  session or workbook from before 0.5.6 is not marked as using the old
  placeholder boundaries. Simplest: compare `allocated_sos /
  total_sharing_factor` with the current `pb_value` when a session opens (not
  for climate change on a carbon budget).
- [ ] `status_2023` in `boundary_sets.json` is read by nothing and names no
  source. Source it or remove it.
- [ ] Known limits: Material Flows ignores time-varying parameters and global
  levers (also in `ToDo.md`); single product ignores global levers in every
  path.
- [ ] The fleet Static results carry no marker telling whether they were computed
  before learning rates were applied (0.5.6), and neither do saved AESA sessions,
  the only results MApper keeps on disk. Neither records which archetypes it
  used, so neither shows the "run it again" notice.
- [ ] Impact Assessment, fleet Static: the source chip names the first static
  database listed (`baseDbName` in `DSMImpactPanel.tsx`), which can be a helper
  database. Label only, the numbers are right.
