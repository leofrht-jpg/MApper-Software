# MApper: export of the private Claude Project "MApper" (2026-12-18)

Exported for the move of MApper development to the DTU Claude account. Suggested place in the repo: `docs/claude/project-export-2026-12-18.md`. Upload this file to the new DTU Project "MApper".

Contents:
1. Working rules (how Leo, Claude in claude.ai and Claude Code work together)
2. Current state and open items
3. Release record 0.5.0 to 0.5.3
4. Database finding and repair (December 2026)
5. Still-relevant items from the older to-do list
6. Short history 0.3.0 to 0.4.3

---

## 1. Working rules

- Roles: Claude in claude.ai plans and writes prompts; Leo pastes them into Claude Code on his Mac (called "CC-local") in the repo `leofrht-jpg/MApper-Software` (local folder `~/Developer/softwares/MApper`); CC-local reports back; Leo pastes the report into claude.ai.
- Claude Code never merges, never publishes a release, never force-pushes, never deletes branches. Leo merges every PR (Squash and merge) and publishes every release himself.
- Every code block is labelled: "Prompt to paste into Claude Code" or "Commands to run in the terminal". Terminal blocks contain only runnable commands (no `#` comment lines; zsh errors on them).
- Standing rules for every Claude Code prompt:
  - Port 8000 belongs to NOUS; MApper's backend uses 8765.
  - Never call `set_current` or anything that can create a Brightway project on a name not first confirmed to exist with exact spelling and capitals (a wrong capital once created an empty project).
  - Real projects are read-only unless the prompt explicitly allows a write; tests use synthetic data and temporary folders.
  - Never touch `~/Library/WebKit/com.leonardoferhati.mapper` or MApper's data folders; no `pkill -f`, stop processes by PID.
  - No em dashes or double hyphens in user-facing text.
  - Release files (dmg, build logs) go to `/Users/leo_frht/PhD/MApper-releases/<version>/`, never the scratchpad (cleaned automatically) or iCloud folders (Desktop, Documents).
  - Backups go to `/Users/leo_frht/PhD/MApper-backup/`.
- Release routine: release PR (version bump in the same files as the previous release PR, changelog, release notes in the PR description) → Leo merges → Mac build from the exact commit in a clean worktree (RELEASING.md, port 8765 checks at four stages, `--self-check-premise`, `--self-check-network`), install, pause → Leo writes "tag now" → annotated tag, push only the tag (starts the Windows workflow), DRAFT release with the dmg → Windows run (premise and network self-checks must pass) → CC-local verifies the exe by download → Windows laptop test when possible → Leo publishes → build log PR, website PR (MApper-Website `lib/release.ts`), Zenodo DOI.
- Test machines: Leo's Mac (Apple silicon); a Windows laptop (Intel Core Ultra 7 258V, 31.5 GB, Windows 11), currently in Denmark. A Master's student also tests on Windows.
- CI: GitHub macOS arm64 runners are often unavailable ("The job was not acquired by Runner"); re-run failed jobs. Since #284 the backend and frontend jobs finish on Ubuntu in seconds when their files are untouched.

---

## 2. Current state and open items (as of 2026-12-18)

### State
- Latest release 0.5.3 (tag v0.5.3 on b5630cd, published 2026-12-18, Zenodo DOI 10.5281/zenodo.25372556). Fixes the missing TLS CA bundle in the 0.5.2 Windows app (conda-forge certifi 2026.11.20 no longer ships cacert.pem); the Windows build now runs `--self-check-premise` and `--self-check-network`. dmg 350,691,754 bytes (SHA-256 03e65672b3341feb9c518b0f4ab18e7aa6b301fca7ffeb506cc31d8212bd999e), exe 328,671,098 bytes (SHA-256 c7156304668b8c10999a60df5707474696bc10cc296af04919b2b0feba813137). Build log #287, website #20.
- 0.5.2 (2026-12-16, DOI 10.5281/zenodo.25294812): premise 2.5.2, ecoinvent 3.11 and 3.12 in pLCA, wurst 0.4 and pyarrow 22.0.0 pinned, REMIND Base scenarios gone (NPi is the nearest baseline).
- #284: CI skips untouched backend or frontend jobs quickly.

### Waiting
- Student (project "Master Thesis", Windows): retry REMIND SSP1-NPi from ecoinvent-3.12-cutoff on 0.5.3. No test on a real Windows machine has been done since 0.5.0.
- First frontend-only PR after #284: check the required backend checks pass on Ubuntu and branch protection accepts them.

### Backlog (Leo, 2026-12-18)
1. pLCA Developer: do not list biosphere3 (or any database premise cannot transform) in the Base database dropdown. Today it is offered and only refused with "Cannot tell which ecoinvent version 'biosphere3' is".
2. Export file names: review how they are generated. Example: a Monte Carlo export came out as `V2_FH_-_77_kWh_-_1_vkm+3_subsystems_MC`; wanted something like `MC-<n_iterations>-<archetype_name>`. Review all export names for one consistent, readable pattern (type, key settings, item name).

### Optional
- Python 3.12 upgrade to follow newer premise (2.5.3 and later, ecoinvent 3.13).
- Install EF v3.1 from the ecoinvent LCIA file under its original names (needed for AESA toxicity on newer ecoinvent; the tagged installer adds "[ecoinvent <version> LCIA]").
- Delete database leaves `processed/*.npy` files behind.
- `methodLabels.ts` contains a raw NUL character (GitHub shows it as binary).
- Includes (archetype composition) in Excel export and import.
- Known limits: Material Flows ignores time-varying parameters and global levers; the static fleet calculation ignores learning rates and milestones unless a global lever is set.

### Publication
- MAp methodology preprint before 27 Dec 2026; JOSS submission not before 28 Dec 2026 (see section 5).

---

## 3. Release record 0.5.0 to 0.5.3

### 0.5.0, released 2026-12-03
- Tag v0.5.0 on 1762443 (release PR #272). Zenodo DOI 10.5281/zenodo.24785546.
- macOS dmg 440,999,241 bytes (a85bd7f8...), Windows exe 417,270,931 bytes (7fc2db32...). Build log #273, website #17. Published with a "Known issue": re-importing an ecoinvent database under an existing name can delete it.
- Contents: #258/#260 folder rename guard; #259 Windows release workflow robustness; dependency updates; #265 every result export names its impact assessment method (row plus sheet); #266 install ecoinvent's own LCIA implementation workbook linked by flow UUID through the release ElementaryExchanges.xml (methods tagged "[ecoinvent <version> LCIA]", installed next to existing ones); #267 vintage time basis in fleet runs (inflows at build year, stock at calendar year, outflows at build year, background always at calendar year; Calendar/Vintage/Inherit override on parameters and BOM nodes; projects without year-dependent content bit-identical, WP5 proven); #271 Method Library panel for the ecoinvent LCIA file.
- Checks: Activity Browser replication for "Battery Size & Charging Speed" exact for climate change with ReCiPe 2016 v1.03 midpoint (H) [ecoinvent 3.10 LCIA]. The 37 to 45% gap with the bundled ReCiPe was entirely biogenic CO2 ("Carbon dioxide, non-fossil" = 1 in ecoinvent's 3.9 implementation, 0 in 3.10). MAp-test: Car Fleet plus Fueling Infrastructure 241,746,579,274 kg CO2-eq (EF v3.1, static, Base, 2025 to 2050); WP5 system 199,517,946,180.35394, unchanged by the vintage rule.

### 0.5.1, released 2026-12-08
- Tag v0.5.1 on fa2ba05 (release PR #275). Zenodo DOI 10.5281/zenodo.24978306.
- dmg 441,003,440 bytes (ca0d7b71...), exe 417,392,199 bytes (977fc967...). Build log #276, website #18.
- Contents (#274): imports refuse an existing database name unless "Replace existing database" is chosen (confirmation, optional project backup, correct delete first); biosphere rule: same UUID and same categories is the same flow whatever its name or unit; Delete database in the Database Explorer; Uninstall by tag in copied projects.
- Defect found later: pLCA generation failed on Windows ("'NoneType' object is not callable", wurst 0.5.3 needs Brightway 2.5). pLCA had never worked in a Windows release.

### 0.5.2, released 2026-12-16
- Tag v0.5.2 on e47136e (release PR #282, feature PR #281). Zenodo DOI 10.5281/zenodo.25294812.
- dmg 357,159,883 bytes (90eb3a5b...), exe 328,490,771 bytes (cb9ea25d...). Build log #283, website #19.
- Contents: premise 2.1.3 → 2.5.2 (newest on Python 3.11; ecoinvent 3.5 to 3.12); wurst 0.4 and pyarrow 22.0.0 pinned; MApper reads the base database's ecoinvent version and sends it to premise (before, always "3.10"); unsupported versions refused; pLCA errors show type and message with the traceback in mapper.log; Windows build runs `--self-check-premise`.
- Scenarios now offered: REMIND SSP1-NPi, SSP1-PkBudg1000, SSP1-PkBudg650, SSP2-NDC, SSP2-NPi, SSP2-PkBudg1000, SSP2-PkBudg650, SSP3-rollBack; REMIND-EU SSP2 NDC/NPi/PkBudg1000/PkBudg650; IMAGE; MESSAGE; TIAM-UCL. REMIND Base and PkBudg1150 and GCAM gone. Scenario files download on first use (internet and premise key).
- Decision (Leo): keep the MAp-test and EVS40 prospective databases generated with REMIND SSP1/2/5-Base under premise 2.1.3; do not regenerate them. Keep the 0.5.1 installer for reproducibility.
- Defect found the next day: downloads failed on Windows (missing TLS CA bundle). Fixed in 0.5.3.

### 0.5.3, released 2026-12-18
- See section 2.

---

## 4. Database finding and repair (December 2026)

- All ecoinvent 3.10 projects held the same ecoinvent-3.10-cutoff imported 2026-04-14 into a 3.9-era biosphere3 (4,709 flows). That import dropped 4,034 biosphere exchanges on 71 flows new in 3.10: ecotoxicity and human toxicity slightly low (ReCiPe marine ecotoxicity about 5.5% low), climate change unaffected.
- Repaired with 0.5.1 "Replace existing database": Battery Size & Charging Speed (81 flows added, 398 renamed flows matched by UUID, 449,622 exchanges linked, 0 dropped), Battery Circularity, MAp-test and EVS40 (all 0 dropped). MAp-test (18) and EVS40 (4) premise databases deleted and regenerated with premise 2.1.3.
- default moved to ecoinvent 3.11 (5,514 flows added, 541,321 linked, 0 dropped). Geo-pol-risk already complete (3.11).
- Lesson: a method installed from the ecoinvent file before a database repair keeps its skipped factors; uninstall and reinstall it after the repair.
- Final replication, Battery Size & Charging Speed, ReCiPe 2016 v1.03 midpoint (H) [ecoinvent 3.10 LCIA], per vkm at 160,000 km: climate change FH 0.09680, FM 0.08569, SH 0.09492, SM 0.08387 kg CO2-eq; marine ecotoxicity FH 0.05114 (Activity Browser 0.05114369), FM 0.04571, SH 0.05011, SM 0.04471 kg 1,4-DCB-eq. Matches Activity Browser.
- EF v3.1 note: the bundled EF v3.1 (ecoinvent 3.9 implementation) is identical for climate change on 3.11 but lacks factors for about a quarter of the toxicity flows the 3.11 file characterises.
- Monte Carlo note: negative GWP seen by a student comes from ecoinvent 3.12 "aluminium hydroxide production" {IAI Area, Asia, without China and GCC}, SF6 exchange 9.13e-9 kg with a NORMAL distribution and variance 0.02 (SD about 1.5e7 times the amount). An ecoinvent data error, no MApper change planned; MApper's own pedigree is lognormal only.
- Files: extracted ecoinvent releases were deleted (re-download from ecoinvent when needed); project backups in `~/PhD/MApper-backup`; release dmgs in `~/PhD/MApper-releases`.

---

## 5. Still-relevant items from the older to-do list (last edited 2026-12-15)

### Publication
- MAp methodology preprint (before 27 Dec 2026), needed for the JOSS research impact statement.
- JOSS submission, earliest 28 Dec 2026. Decision 2026-10-24: wait for the preprint.
  - Full paper.md rewrite: valid YAML front matter; State of the field, Software design, Research impact statement, AI usage disclosure (Leo's wording), Acknowledgements and funding, Availability (repo URL, Zenodo DOI); real ORCID and date; check claims against the current version. 750 to 1750 words.
  - Move paper.md and paper.bib into the repo (current files: `~/Desktop/MyPhD/9. Entrepreneurship/MApper/JOSS paper/`).
  - Bib: fix tilsted2023 title ("Green frontrunner or indebted culprit? Assessing Denmark's climate targets in light of fair contributions under the Paris Agreement"); verify Sacchi, Pauliuk, Ryberg, Richardson, Steffen, IPCC; fix the ecoinvent entry; add EF v3.1 and MAp.
  - Repo: CITATION.cff real author and preferred citation; support and issue-reporting section in README and CONTRIBUTING; issue templates; Issues and Discussions; find outside users or citations.
  - Version DOI of the submitted release in paper.md.

### Content
- YouTube tutorials on MApper; a tutorials page on the website linked from the download page.
- LinkedIn announcement (MApper page plus personal profile).

### Older technical items still open
- Project header check (409) on the write routes that ignore it (largest data risk, 121 routes counted in November).
- Server-side Stop for AESA compute, system-level Static, single-product runs, multi-item comparison, project export and import (only client-side "Stop waiting" exists).
- Supply chain tree: real cancel route; contribution analysis per item in more screens (PR 2 of #209 not started).
- Button template cleanup (46 real violations listed in #215).
- Real-data test `test_content_hash[Battery Circularity]` fails (Battery Pack BOM hash changes on export and re-import); proposal: synthetic fixture by default, live projects opt-in with MAPPER_LIVE_TESTS=1.
- Authored Excel: comment fields not stored by the engine.
- Export "Method path" column still shows GWP1000 for bundled ReCiPe (H) climate (display names fixed in #211).
- METALS: 20 metal flows (PGMs, rare earths, hafnium, scandium) plus graphite have no ADPmm or CML ADP factor; ecoinvent's own file does not close it. Note in the Method Library pointing to CSI 2020 not yet written.
- bw2data delete runs a full VACUUM on large projects and swallows errors (needs about the project size free on disk); not checked whether MApper 0.5.x still triggers it.
- Scenario manager Duplicate button is easy to miss.

### Data hygiene (Leo)
- Phase0 Probe system in default and EVS40 (decide); folders sysX, sys_promote_1/2/5 in default dsm.
- Demo-project test leftovers (zz-test folder, archetype copy, test scenario), Walk-config and smoke-* templates.

---

## 6. Short history 0.3.0 to 0.4.3

- 0.3.x (October 2026): 20-step walkthroughs, fixes for Monte Carlo export with no scored material, the iterations field, stale archetype ids after a project switch; 0.3.2 released with setup scripts and ecoinvent docs.
- 0.4.0 (2026-11-07): biosphere coverage on ecoinvent import (#202), one-click EF v3.1, ReCiPe and CML installs (#203, #204), Windows splu reuse and heavy routes off the event loop (#200, #201), UI consistency and diagnostics registry (#215, #218), BOM template and row number fixes. Windows installer without UMFPACK (about 154 s per calculation).
- 0.4.1 (2026-11-09): Windows installer with UMFPACK (about 5 s, identical result 2.1194 kg CO2-eq on the walk-arc test), Stop waiting button, popover fixes, contribution time display.
- 0.4.2 (2026-11-10): archetype includes editor (an archetype includes another, scaled by a quantity or expression) and safety fixes (#248, #249).
- 0.4.3 (2026-11-11): external links open in the default browser or mail client (#255).
- Full details per release are in the repo's `build-logs/` and `CHANGELOG.md`.
