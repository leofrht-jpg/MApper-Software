# Open items

What is open for MApper at the handover (2026-12-18). Code-level items found
while working in the repo are in `ToDo.md`; this file holds the rest. Close an
item by deleting it in the PR that resolves it.

## From Leo

<!-- Leo's list goes here. -->

## Carried over from the previous account's running list

### After 0.5.3

- [ ] Deploy the website if not done yet (MApper-Website #20, the download
  page for v0.5.3, was merged 2026-12-18).
- [ ] Tell the Windows student to update to 0.5.3 (0.5.2 could not download
  premise scenario files or import from an ecoinvent account) and to use
  REMIND SSP1-NPi: premise 2.5.2 has no SSP1-Base.
- [ ] Test 0.5.3 on the Windows laptop in Denmark: a prospective database from
  ecoinvent 3.11 or 3.12 (downloads a scenario file) and an ecoinvent account
  import. 0.5.2 and 0.5.3 were checked on Windows by CI only.
- [ ] CI path filter (#284): on the first PR that cannot affect the backend,
  check that `backend (macos-latest)` goes green from a Linux runner and still
  satisfies the required check.

### Data repair and cleanup in real projects (each needs Leo's explicit go-ahead)

- [ ] Repair `ecoinvent-3.10-cutoff` in "Battery Size & Charging Speed" (and
  MAp-test, EVS40, Battery Circularity, default: same database, same 4,034
  dropped exchanges) through the app's Replace existing database, with a
  backup. Rehearsed on a copy; the safe import shipped in 0.5.1.
- [ ] Delete database should also remove the database's processed arrays
  (`processed/<db>.<hash>*.npy`); EVS40 still holds `guard-db` processed files
  from an old test database.
- [ ] After installing ReCiPe midpoint (H) `[ecoinvent 3.10 LCIA]` in
  "Battery Size & Charging Speed", re-run the comparison with Activity Browser
  (the climate gap is expected to close: it was non-fossil CO2).

### Releases not fully recorded

- [ ] Zenodo DOIs for 0.4.0 to 0.5.0 are not in the repo
  (`release-history.md` says "not recorded"); add them if wanted.
