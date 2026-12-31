# Release history, 0.4.0 to 0.6.0

One entry per release, from `build-logs/` and `CHANGELOG.md`. The build log of
each release has the full record (steps, checks, the PRs it contains).
Concept DOI for all versions: [10.5281/zenodo.22246255](https://doi.org/10.5281/zenodo.22246255).

## 0.6.0 (2026-12-31)

- Tag `v0.6.0` on `02b0c90`, published 2026-12-31 15:46 UTC. Release PR #320.
  Zenodo 10.5281/zenodo.25839305. Earlier notes call this work 0.5.7.
- No calculation method changed. A connector for Claude (beta, demo project
  only) that ships as a third release file (#314, #318); notices about known
  limits of the bundled LCIA methods and ecoinvent 3.10 (#319); the project
  cannot change during a calculation or a database job (#310, #311, #317); the
  LCA Calculator shows a score with one indicator (#315). Backend tests run
  behind a barrier around the real data folders (#316); frontend dependency
  updates (#312, #313).
- macOS dmg 350,767,981 bytes, SHA-256 `f655db3e…2f020798`; Windows installer
  328,854,674 bytes, SHA-256 `ecb7fc89…572e760b` (run 52988168293); connector
  `MApper-MCP_0.6.0.mcpb` 317,838 bytes, SHA-256 `c7e138ec…7b47f815`.
- No result of a test on a real Windows machine is recorded.
- Log: `build-logs/2026-12-31_0.6.0_02b0c90.md`.

## 0.5.6 (2026-12-29)

- Tag `v0.5.6` on `e0eee29`, published 2026-12-29 13:19 UTC. Release PR #308.
  Zenodo 10.5281/zenodo.25755641.
- Corrects results that have to be rerun. Learning rates, milestones and
  rebound were ignored in most single-product paths and fleet Static, and
  parameters with values per year stayed at 2025 in the prospective ones
  (#304). LCA Calculator scores ignored the selected prospective database
  since 0.1.0-alpha; the page now starts "As linked" (#305). AESA used
  placeholder Sala 2020 boundaries (#306). A push to main no longer cancels
  the previous CI run (#307); frontend dependency updates (#302, #303).
- macOS dmg 350,745,021 bytes, SHA-256 `42dc885d…1ba81fba`; Windows installer
  328,802,526 bytes, SHA-256 `8ec6b78d…476818c4` (run 52509798479).
- CHANGELOG and CITATION.cff date it 2026-12-28; the tag is from 2026-12-29.
- No result of a test on a real Windows machine is recorded.
- Log: `build-logs/2026-12-29_0.5.6_e0eee29.md`.

## 0.5.5 (2026-12-21)

- Tag `v0.5.5` on `9d1e04b`, published 2026-12-21 09:12 UTC. Release PR #300.
  Zenodo 10.5281/zenodo.25481010.
- Prospective archetype and fleet results on databases generated with 0.5.2
  to 0.5.4 were static: premise 2.5.2 gives every dataset a new code, and
  links were translated by code only. Links are now matched by name,
  reference product and location with the unit checked; results report what
  still falls back, and more than half falling back refuses the run (#299).
  Faster premise writes and stage timers (#296); waiting messages and project
  operations off the event loop (#297); a 30 s SQLite busy timeout with reads
  and project export off the event loop (#298).
- macOS dmg 350,734,328 bytes, SHA-256 `defb4cad…5539a7a3`; Windows installer
  328,768,533 bytes, SHA-256 `f2fdae70…dc550c5f` (run 50761966159).
- CHANGELOG and CITATION.cff date it 2026-12-20; the tag is from 2026-12-21.
- No test on a real Windows machine before publishing.
- Log: `build-logs/2026-12-21_0.5.5_9d1e04b.md`.

## 0.5.4 (2026-12-19)

- Tag `v0.5.4` on `12834c1`, published 2026-12-19 09:50 UTC. Release PR #294.
  Zenodo 10.5281/zenodo.25413389.
- pLCA Developer generates Separate databases only: on ecoinvent 3.12 a
  superstructure database computed nothing, because premise resets every
  activity code in it; existing ones are greyed out and every compute route
  refuses them (#293). One export file-name pattern, and no more HTTP 500 on
  names outside Latin-1 (#291). The Base database list offers only what
  premise can transform (#290).
- macOS dmg 350,691,231 bytes, SHA-256 `793302c8…bc60b8f`; Windows installer
  328,660,508 bytes, SHA-256 `6ec6a234…4618c1` (run 50470793397).
- No test on a real Windows machine before publishing.
- Log: `build-logs/2026-12-19_0.5.4_12834c1.md` (PR #295).

## 0.5.3 (2026-12-18)

- Tag `v0.5.3` on `b5630cd`, published 2026-12-18 07:51 UTC. Zenodo
  10.5281/zenodo.25372556.
- Fixes downloads from the Windows app: 0.5.2 for Windows had no TLS CA bundle
  (conda-forge certifi 2026.11.20 stopped shipping `cacert.pem`), so premise
  scenario downloads and the ecoinvent account import failed (#285). New
  `--self-check-network` in both release builds. CI runs a suite only when a
  change can affect it (#284); frontend dependency updates (#279, #280).
- macOS dmg 350,691,754 bytes, SHA-256 `03e65672…d999e`; Windows installer
  328,671,098 bytes, SHA-256 `c7156304…13137` (run 50172097067).
- No test on a real Windows machine before publishing.
- Log: `build-logs/2026-12-18_0.5.3_b5630cd.md`.

## 0.5.2 (2026-12-16)

- Tag `v0.5.2` on `e47136e`, published 2026-12-16 14:00 UTC. Zenodo
  10.5281/zenodo.25294812.
- premise 2.5.2 (ecoinvent 3.11 and 3.12; version detected and refused when
  unsupported); REMIND Base and PkBudg500/1150 scenarios gone (NPi is the
  nearest baseline); scenario files downloaded on first use; pLCA on Windows
  fixed (wurst pinned to 0.4, pyarrow to 22.0.0), with a premise self-check of
  the frozen Windows build (#281).
- macOS dmg 357,159,883 bytes, SHA-256 `90eb3a5b…146b9`; Windows installer
  328,490,771 bytes, SHA-256 `cb9ea25d…3abd` (run 49807479021).
- No Windows laptop test before publishing. Its Windows downloads were broken
  (fixed in 0.5.3).
- Log: `build-logs/2026-12-16_0.5.2_e47136e.md`.

## 0.5.1 (2026-12-08)

- Tag `v0.5.1` on `fa2ba05`, published 2026-12-08 14:50 UTC. Zenodo
  10.5281/zenodo.24978306.
- Delete database in the Database Explorer; an ecoinvent import never
  overwrites an existing database silently (delete first, with an optional
  backup); renamed biosphere flows linked by UUID; uninstall works in a copied
  project (#274, #202, #266).
- macOS dmg 441,003,440 bytes, SHA-256 `ca0d7b71…84ebe` (a rebuild: the first
  dmg was lost when the scratchpad was wiped); Windows installer 417,392,199
  bytes, SHA-256 `977fc967…97027` (run 48078506961).
- pLCA on Windows failed in this release ("'NoneType' object is not callable",
  fixed in 0.5.2). Windows laptop test: not recorded.
- Log: `build-logs/2026-12-08_0.5.1_fa2ba05.md`.

## 0.5.0 (2026-12-03)

- Tag `v0.5.0` on `1762443`, published 2026-12-03 14:00 UTC. Zenodo
  10.5281/zenodo.24785546.
- Fleet runs resolve end-of-life rows at the build year (vintage time basis,
  #267); every result workbook names its impact assessment method (#265);
  install methods from ecoinvent's own LCIA implementation file (#266, #271);
  the Windows release workflow survives two transient failures (#259).
- macOS dmg 440,999,241 bytes, SHA-256 `a85bd7f8…0ad27`; Windows installer
  417,270,931 bytes, SHA-256 `7fc2db32…b688f3` (run 47116979143).
- Log: `build-logs/2026-12-03_0.5.0_1762443.md`.

## 0.4.3 (2026-11-11)

- Tag `v0.4.3` on `373b69b`, published 2026-11-11 21:25 UTC. Zenodo
  10.5281/zenodo.24146514.
- External links open in the system browser or mail client; dependency updates.
- macOS dmg 440,905,622 bytes, SHA-256 `7cf6a6ef…b18e8`; Windows installer
  416,085,865 bytes, SHA-256 `b3b8b2e4…d7c09` (run 43093385152).
- Log: `build-logs/2026-11-11_0.4.3_373b69b.md`.

## 0.4.2 (2026-11-10)

- Tag `v0.4.2` on `a825c1a`, published 2026-11-11 06:03 UTC. Zenodo
  10.5281/zenodo.24126757.
- Archetype includes (an archetype as a BOM input) with an Includes editor; the
  Windows build retries the installer bundling step.
- macOS dmg 440,896,792 bytes, SHA-256 `5dac00a8…4e4761`; Windows installer
  416,098,645 bytes, SHA-256 `fb9fc088…8e45af7` (run 42954455370).
- Log: `build-logs/2026-11-10_0.4.2_a825c1a.md`.

## 0.4.1 (2026-11-08)

- Tag `v0.4.1` on `798f65c`, published 2026-11-09 17:05 UTC. Zenodo
  10.5281/zenodo.24089543.
- The Windows installer gets the fast UMFPACK solver; "Stop waiting" on the
  Calculating LCA cards; dependency and CI updates.
- macOS dmg 440,899,469 bytes, SHA-256 `7ae8f588…37cf81`; Windows installer
  416,018,415 bytes, SHA-256 `7e13a34a…8e330` (run 42577702731).
- Windows laptop test: PASS (`UMFPACK solver: OK`).
- Log: `build-logs/2026-11-08_0.4.1_798f65c.md`.

## 0.4.0 (2026-11-07)

- Tag `v0.4.0` on `4562f6f`, published 2026-11-07. Zenodo
  10.5281/zenodo.24044156.
- One-line warnings and errors with Help; authored databases through Excel;
  one-click EF v3.1, ReCiPe 2016 and CML v4.8 in the LCIA Method Library; supply
  chain tree in Impact Assessment.
- macOS dmg 440,888,827 bytes, SHA-256 `816a7ac7…7a40f`; Windows installer
  414,952,905 bytes, SHA-256 `7cba0cc2…0ff8f9` (run 42409352510).
- Log: `build-logs/2026-11-07_0.4.0_4562f6f.md`.
