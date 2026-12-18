# Open items

What is open for MApper at the handover (2026-12-18). Code-level items found
while working in the repo are in `ToDo.md`; publication tasks and older items
are in `project-export-2026-12-18.md` (sections 2 and 5). Close an item by
deleting it in the PR that resolves it.

## From Leo

### Backlog

- [ ] **0.6.0: Superstructure support.** After 0.5.3, pLCA Developer generates
  Separate databases only, and every compute route refuses a superstructure
  (`refuse_superstructure_database` in `api/lca.py`). Missing before it can
  come back:
  - SDF year-slice activation in every compute path (single product, multi-item,
    contribution, multi-year, Monte Carlo, fleet Projected): today each one
    resolves one database per year and `resolve_prospective_dbs` rejects
    `year: null`.
  - Activity matching by name, reference product and location: premise 2.5.2
    resets every activity code in a superstructure export (`reset_all_codes`),
    so the code-based translation of BOM links finds nothing and falls back to
    base ecoinvent.
  - The superstructure write fails on ecoinvent 3.10 (premise edge case; the
    engine falls back to per-year databases), so 3.10 projects never produced
    one and only 3.12 hit the bug.
  - The Superstructure/Separate selector in pLCA Developer comes back with it,
    with the backend `mode` parameter and `premise_engine.py`'s superstructure
    branch, both kept for this.

### Waiting

- [ ] The Windows student (project "Master Thesis") retries REMIND SSP1-NPi from
  ecoinvent-3.12-cutoff on 0.5.3 (0.5.2 could not download scenario files;
  premise 2.5.2 has no SSP1-Base). No test on a real Windows machine since
  0.5.0; when possible, test 0.5.3 on the Windows laptop in Denmark (a
  prospective database and an ecoinvent account import).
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
- [ ] Known limits: Material Flows ignores time-varying parameters and global
  levers (also in `ToDo.md`); the static fleet calculation ignores learning
  rates and milestones unless a global lever is set.
