# Lessons from past sessions

Lessons that are not already a rule in a `CLAUDE.md` or a step in
`RELEASING.md`. Each one cost a failed build, a wrong number or a broken user
install at least once. Dates are when the lesson was learned. Where a lesson
became a rule, the rule is in `CLAUDE.md`, not repeated here.

## Packaging and releases

- **Unpinned transitive dependencies differ between CI and the Mac.** The
  Windows CI build solves its environment fresh; the long-lived local `map`
  env keeps old versions. Three times in December 2026 the Windows build got a
  stack the Mac never ran (two shipped, one was caught by CI):
  - wurst 0.5.3 (needs bw2data 4) broke pLCA in 0.5.1 for Windows: wurst turns
    the failed import into `None`, so the user saw "'NoneType' object is not
    callable". Pinned to 0.4. (2026-12-16)
  - pyarrow 26 refuses numpy 1.x at import; premise 2.5 imports pyarrow at load.
    Pinned to 22.0.0. (2026-12-16)
  - conda-forge certifi 2026.11.20 dropped its `cacert.pem`; every download from
    the 0.5.2 Windows app failed. Fixed in 0.5.3 by bundling the CA bundle and
    `--self-check-network`. (2026-12-17)

  When upgrading a library, list what it imports **at load** and pin each
  against the frozen stack. Compare package versions in the CI log before
  blaming the platform.
- **A frozen-build self-check is only trusted after it has failed once.**
  `--self-check-premise` found the wurst problem on its first run;
  `--self-check-network` was shown to exit 1 with the CA bundles removed.
- **premise's logging `dictConfig` uses `disable_existing_loggers=True`.**
  Imported lazily (after MApper configured logging), it silences every
  `mapper.*` logger. MApper imports it early and re-enables loggers after each
  run (`premise_engine.py`).
- **A pLCA error must carry its type and traceback.** The worker used to send
  only `str(exc)` and log nothing, so a user report had nothing to go on.
- **The scratchpad is not storage.** `/private/tmp/...` was wiped between
  sessions and took the first 0.5.1 dmg with it (2026-12-08). Release artifacts
  live in `/Users/leo_frht/PhD/MApper-releases/<version>/`.
- **Build in a worktree inside the scratchpad**, copy the dmg out, then remove
  the worktree. The Finder test needs no free port, so the build can run while
  the app is open; only the install and the 8765 sidecar check wait for Cmd+Q.
- **A DMG step can fail on Finder, not on the build.** create-dmg drives Finder
  through AppleScript; if Finder does not answer, `tauri build` fails with
  -1712 after the `.app` is complete. Hence the Finder one-liner before
  `tauri build`.
- **Paths baked into Cargo build state survive a repo move.** After moving the
  repo to `~/Developer/softwares/MApper`, `tauri build` failed on the old path;
  `cargo clean --release --target aarch64-apple-darwin` fixed it.
- **`/api/health` does not report the version**; read `info.version` from
  `/openapi.json`. `codesign --verify --strict` on the ad-hoc bundle reports
  "code has no resources but signature indicates they must be present"; the app
  still launches.
- **`curl -sIL` 200 is weak proof that a release asset is served.** A ranged GET
  (`curl -sL -r 0-1023` answering 206 with 1024 bytes) or a full download with a
  SHA-256 comparison is the real check. A newly published release can have zero
  assets for minutes while the upload runs.
- **GitHub's macOS arm64 runners are often unavailable.** A cancelled
  `backend (macos-latest)` with "The job was not acquired by Runner of type
  hosted" is runner scarcity, not a test failure; Leo re-runs the failed jobs.
  Since #284 a change that cannot affect a suite runs that job on Linux and
  passes with "no backend changes; skipped".

## Brightway and data

- **Rehearse every destructive Brightway step on a copy**
  (`projects.copy_project`). The bw2data 3.6.6 overwrite trap (database left
  with 0 activities) is in `mapper-backend/CLAUDE.md`.
- **Deleting a database leaves its `processed/*.npy` behind** (about 40 MB per
  premise database). MAp-test kept 36 orphaned premise stems (1.3 GiB).
- **bw2data opens one sqlite connection per thread**; switching project closes
  only the caller's. On Windows (WinError 32) a test cannot delete a project dir
  that a worker thread still holds. Fixtures: build in
  `projects._use_temp_directory()`, restore, `gc.collect()`,
  `rmtree(ignore_errors=True)`.
- **Project data can be read with bw2data closed:** sqlite
  `file:.../databases.db?mode=ro` plus `intermediate/<abbreviation>.pickle`.
  Fingerprint the project dir (stat of every file) before and after any
  read-only audit.
- **A project can run ecoinvent 3.10 on a 3.9-named biosphere3.** Exchanges link
  by UUID, so a version check passes while name matching of the 3.10 LCIA file
  reaches only 83.4 % of factors. Link by UUID.
- **ecoinvent's `ElementaryExchanges.xml` carries no release number.** Check it
  by content: the same release resolves 100 % of the LCIA file's flows, the next
  release still 99.62 %, so only "all flows resolve" is a safe gate.
- **ReCiPe climate gap against Activity Browser was biogenic CO2**: bw2io's 3.9
  data gives "Carbon dioxide, non-fossil" a factor of 1, ecoinvent's 3.10 file
  gives none.
- **Before comparing two fleet totals, check they are the same DSM system.** The
  export's Summary "Project" row holds the DSM system name, not the Brightway
  project; MAp-test holds Car Fleet and WP5 side by side.
- **The importer is a material-BOM interface, not an assembly language.** For a
  scenario built from reusable blocks, flatten their direct ecoinvent exchanges
  into each calculated archetype (or use archetype includes, since 0.4.2).

## Tests and verification

- **To prove "byte-identical to main", write the golden file from main in its
  own commit before touching the engine**, compare full result JSON, and test
  that the golden cases stay on the path you think they do.
- **Mutation-check every fix**: revert it and see a test fail by name. In the
  vintage work 2 of 16 reverts failed nothing at first.
- **Make the dangerous path load-bearing at real size.** The bw2data overwrite
  fails only above 500 activities, so the replace test adds 600.
- **A live-data test failing on a branch: run it on a clean `origin/main`
  worktree first.** `test_content_hash.py::test_export_then_merge_import_moves_NEITHER_hash[Battery Circularity]`
  fails from the real project's data, on main too.
- **Don't edit source while the backend suite runs**: tests that read source
  through `inspect` go out of step and fail spuriously.
- **The `map` env has no pytest-xdist.** The full backend suite runs serially
  (about 9 to 13 minutes, about 2,600 tests).
- **A test that sets a whole field value hides a per-keystroke bug**; type the
  keys one by one.
- **`float | None` is never formatted as a number** in an export; `None` can mean
  two different things. Test through the real route with a serialised body.
- **`mapper-frontend/src/utils/methodLabels.ts` contains a literal NUL** (the
  method-key separator). Edit it with byte-safe Python, not a text editor tool.
- **Components that use the in-app dialogs break tests that mock the project
  store as a bare function.** Mock it as
  `Object.assign(() => state, { getState: () => state, subscribe: () => () => {} })`.

## Working with git and processes

- **`git checkout -b X` branches from where you stand.** Run `git checkout main`
  and `git pull --ff-only` first, and `git log -1` before committing.
- **`pkill -f` matches its own shell** when the command line contains the
  pattern. Stop processes by PID (`lsof -t -iTCP:<port>`).
- **The WebKit folder size is not a fingerprint** (WAL checkpoints shrink it with
  nothing deleted). It is never touched anyway.
- **Desktop and Documents are iCloud-synced**: evicted files read at about one
  per second and builds fail with misleading timeouts. Keep code and build
  output in `~/Developer`.
