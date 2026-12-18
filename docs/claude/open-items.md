# Open items

What is open for MApper at the handover (2026-12-18). Code-level items found
while working in the repo are in `ToDo.md`; publication tasks and older items
are in `project-export-2026-12-18.md` (sections 2 and 5). Close an item by
deleting it in the PR that resolves it.

## From Leo

### Backlog

- [ ] **pLCA Developer: offer only databases premise can transform.** biosphere3
  (or any database premise cannot use as a base) is listed in the Base database
  dropdown today and only refused afterwards with "Cannot tell which ecoinvent
  version 'biosphere3' is".
- [ ] **One readable pattern for export file names**: type, key settings, item
  name. A Monte Carlo export came out as
  `V2_FH_-_77_kWh_-_1_vkm+3_subsystems_MC`; wanted something like
  `MC-<n_iterations>-<archetype_name>`. Review every export name.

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
