# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""No test, thread or child process can reach the user's real data folders.

On 2026-12-30 a job thread outlived its test, ``_restore_orig_directory()`` had
moved the process back to the real ``default``, and the thread wrote there. The
cases below replay that against a STAND-IN for the real folder: a temporary home
that a child process takes for the user's own.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import conftest
from tests import _real_folders as rf

BACKEND = Path(__file__).resolve().parents[1]

# The accident: a job started in a temporary project is released only after the
# process has been moved back, and then writes a database.
_ACCIDENT = r'''
import json, os, subprocess, sys, threading
from pathlib import Path

import appdirs
stand_in = Path(sys.argv[1]).resolve()
if stand_in not in Path(appdirs.user_data_dir("Brightway3", "pylca")).resolve().parents:
    sys.exit("the stand-in home is not in use; stopping before bw2data is imported")
if sys.argv[2] == "with conftest":
    sys.path.insert(0, str(Path("tests").resolve()))
    import conftest
import bw2data

released = threading.Event()
def job():
    released.wait()
    bw2data.Database("late-job").write({("late-job", "a"): {"name": "a", "exchanges": []}})
bw2data.projects._use_temp_directory()
thread = threading.Thread(target=job)
thread.start()
bw2data.projects._restore_orig_directory()
released.set()
thread.join()

child = """
import json, bw2data, platformdirs
print("RESULT" + json.dumps([bw2data.projects.dir, platformdirs.user_data_dir("mapper"), platformdirs.user_log_dir("mapper"),
                             platformdirs.user_data_dir("premise", "pylca")]))
"""
out = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, check=True).stdout
print("RESULT" + json.dumps({"dir": bw2data.projects.dir, "databases": sorted(bw2data.databases),
                             "child": json.loads(out.split("RESULT")[1])}))
'''


def _files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _fresh_env(home: Path) -> dict[str, str]:
    """The environment of a user who has not started a test run yet."""
    drop = {rf.REAL_ENV, rf.COPY_ENV, "BRIGHTWAY2_DIR", "MAPPER_LOG_DIR"}
    env = {k: v for k, v in os.environ.items() if k not in drop and not k.startswith("XDG_")}
    return {**env, "HOME": str(home), "PYTHONPATH": str(BACKEND)}


def _replay(home: Path, how: str) -> dict:
    r = subprocess.run([sys.executable, "-c", _ACCIDENT, str(home), how], cwd=BACKEND,
                       env=_fresh_env(home), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.split("RESULT")[1])


_posix_home = pytest.mark.skipif(os.name == "nt", reason="Windows does not take the data folders from HOME")


@pytest.fixture()
def stand_in(tmp_path) -> Path:
    home = tmp_path / "user"
    home.mkdir()
    return home


@_posix_home
def test_without_the_redirect_a_late_job_and_a_child_reach_the_real_folder(stand_in):
    """The accident itself. If this stops failing the way it did, the next test proves nothing."""
    got = _replay(stand_in, "without conftest")
    assert got["databases"] == ["late-job"]
    assert stand_in.resolve() in Path(got["dir"]).resolve().parents
    assert any(f.endswith("lci/databases.db") for f in _files(stand_in))
    assert all(stand_in.resolve() in Path(p).resolve().parents for p in got["child"])


@_posix_home
def test_with_the_redirect_they_land_in_the_temporary_folder(stand_in):
    got = _replay(stand_in, "with conftest")
    assert got["databases"] == ["late-job"]                       # the write did happen
    for folder in [got["dir"], *got["child"]]:
        assert stand_in.resolve() not in Path(folder).resolve().parents
    assert _files(stand_in) == []


def test_this_process_and_a_child_use_temporary_folders():
    """The same for the run that is going on now, on every platform."""
    code = ("import json, bw2data, platformdirs; print('RESULT' + json.dumps("
            "[bw2data.projects.dir, platformdirs.user_data_dir('mapper'), platformdirs.user_data_dir('premise', 'pylca')]))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]
    import bw2data

    for folder in [*json.loads(r.stdout.split("RESULT")[1]), *rf.find().values(),
                   bw2data.projects._base_data_dir, getattr(bw2data.projects, "_orig_base_data_dir", os.environ["BRIGHTWAY2_DIR"])]:
        rf.refuse_if_real(folder, conftest.REAL, "a folder of this run")


@pytest.mark.parametrize("where", ["the folder", "inside it", "above it", "a link to it"])
def test_a_real_folder_is_refused(tmp_path, where):
    real = tmp_path / "Application Support" / "Brightway3"
    (real / "default.1").mkdir(parents=True)
    link = tmp_path / "link"
    if where == "a link to it":
        try:
            link.symlink_to(real, target_is_directory=True)
        except OSError:
            pytest.skip("this account may not create links on Windows")
    path = {"the folder": real, "inside it": real / "default.1", "above it": real.parent, "a link to it": link}[where]
    with pytest.raises(rf.RealFolderError):
        rf.refuse_if_real(path, {"brightway": real}, "BRIGHTWAY2_DIR")
    rf.refuse_if_real(tmp_path / "scratch", {"brightway": real}, "BRIGHTWAY2_DIR")


@_posix_home
@pytest.mark.parametrize("variable", ["BRIGHTWAY2_DIR", rf.COPY_ENV])
def test_a_run_does_not_start_on_a_real_folder(stand_in, variable):
    env = _fresh_env(stand_in)
    code = "import platformdirs; print(platformdirs.user_data_dir('Brightway3', 'pylca'))"
    real = Path(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.strip())
    assert stand_in in real.parents
    real.mkdir(parents=True)
    env[variable] = str(real if variable == "BRIGHTWAY2_DIR" else real.parent)
    r = subprocess.run([sys.executable, "-m", "pytest", "tests/test_suite_isolation_guards.py", "-q"],
                       cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode != 0
    assert "RealFolderError" in r.stdout + r.stderr and "No test was run" in r.stdout + r.stderr
    assert _files(stand_in) == []


@pytest.mark.skipif(os.name == "nt", reason="links need a special right on Windows")
@pytest.mark.parametrize("kind", ["symbolic link", "hard link"])
def test_a_copy_made_of_links_is_refused(tmp_path, kind):
    real, copy = tmp_path / "real", tmp_path / "copy"
    real.mkdir()
    copy.mkdir()
    (real / "databases.db").write_text("x")
    (copy / "own.db").write_text("x")
    rf._refuse_links(copy, {"brightway": real})                     # a true copy passes
    if kind == "hard link":
        os.link(real / "databases.db", copy / "databases.db")
    else:
        (copy / "databases.db").symlink_to(real / "databases.db")
    with pytest.raises(rf.RealFolderError):
        rf._refuse_links(copy, {"brightway": real})


@pytest.mark.parametrize("rel", ["mapping.pickle", "geomapping.pickle", "lci/databases.db", "lci/databases.db-wal"])
def test_the_comparison_names_a_changed_file(tmp_path, rel):
    project = tmp_path / "default.c21f969b"
    (project / "lci").mkdir(parents=True)
    (project / "databases.json").write_text("{}")
    f = project / rel
    f.write_bytes(b"before")
    before = conftest._bw2_registry_fingerprint(tmp_path)
    assert conftest._bw2_changes(before, conftest._bw2_registry_fingerprint(tmp_path)) == []
    f.write_bytes(b"after, longer")
    after = conftest._bw2_registry_fingerprint(tmp_path)
    assert conftest._bw2_changes(before, after) == [f"  default.c21f969b: file CHANGED {rel}"]


def test_the_comparison_sees_the_lcia_methods_folder(tmp_path):
    f = tmp_path / "lcia_methods" / "x" / "manifest.json"
    f.parent.mkdir(parents=True)
    f.write_text("{}")
    before = conftest._store_fingerprint(tmp_path)
    f.write_text("[1, 2]")
    assert conftest._store_changes(before, conftest._store_fingerprint(tmp_path), tmp_path) == [
        "  REWRITTEN lcia_methods/x/manifest.json"]


# ── threads ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("daemon, module, reported", [
    (False, "somewhere", True), (True, "mapper.api.plca", True), (True, "somewhere", False)])
def test_a_thread_left_running_fails_its_test_by_name(daemon, module, reported):
    before, release = set(threading.enumerate()), threading.Event()

    def job():
        release.wait()

    job.__module__ = module
    t = threading.Thread(target=job, daemon=daemon)
    t.start()
    try:
        if reported:
            with pytest.raises(AssertionError, match=r"tests/x\.py::test_y left 1 thread\(s\) running: .*job"):
                conftest._check_threads("tests/x.py::test_y", before, wait=0.05)
        else:
            conftest._check_threads("tests/x.py::test_y", before, wait=0.05)
    finally:
        release.set()
        t.join()
    conftest._check_threads("tests/x.py::test_y", before)


def test_a_daemon_thread_of_the_test_counts_while_it_runs_mapper_code():
    from mapper.core.brightway_lock import brightway_write

    def waits_for_the_lock():
        with brightway_write("the thread"):
            pass

    before = set(threading.enumerate())
    with brightway_write("the test"):
        t = threading.Thread(target=waits_for_the_lock, daemon=True)
        t.start()
        with pytest.raises(AssertionError, match="left 1 thread"):
            conftest._check_threads("t", before, wait=0.3)
    t.join()


def test_a_pool_worker_counts_only_while_it_works():
    from concurrent.futures import ThreadPoolExecutor

    before, release = set(threading.enumerate()), threading.Event()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(release.wait)
        with pytest.raises(AssertionError, match="left 1 thread"):
            conftest._check_threads("t", before, wait=0.05)
        release.set()
        future.result()
        conftest._check_threads("t", before)


def test_the_check_is_applied_to_every_test(tmp_path):
    """Through pytest itself: a real leaking test, with the real conftest."""
    probe = tmp_path / "test_leak_probe.py"
    probe.write_text("import threading, time\n"
                     "def test_leaks():\n    threading.Thread(target=time.sleep, args=(8,)).start()\n"
                     "def test_clean():\n    pass\n")
    r = subprocess.run([sys.executable, "-m", "pytest", str(probe), "-q", "-p", "conftest"], cwd=tmp_path,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join([str(BACKEND / "tests"), str(BACKEND)])},
                       capture_output=True, text=True, timeout=120)
    assert "test_leaks left 1 thread(s) running" in r.stdout, r.stdout[-3000:]
    assert "2 passed" in r.stdout and "1 error" in r.stdout      # and the next test is not blamed


# ── the barrier of the operating system (scripts/run_backend_tests.sh) ─────

@pytest.mark.skipif("MAPPER_SANDBOX_STAND_IN" not in os.environ, reason="not started by scripts/run_backend_tests.sh")
def test_the_barrier_holds_for_threads_and_children():
    target = Path(os.environ["MAPPER_SANDBOX_STAND_IN"])
    errors = []

    def write():
        try:
            (target / "thread").write_bytes(b"x")
        except OSError as exc:
            errors.append(exc)

    t = threading.Thread(target=write)
    t.start()
    t.join()
    child = subprocess.run([sys.executable, "-c", f"open({str(target / 'child')!r}, 'w')"], capture_output=True, text=True)
    assert len(errors) == 1 and "PermissionError" in child.stderr
    assert list(target.iterdir()) == []


@pytest.mark.skipif(sys.platform != "darwin" or "MAPPER_SANDBOX_STAND_IN" in os.environ,
                    reason="macOS only, and a sandbox cannot start inside a sandbox")
def test_the_script_proves_its_barrier():
    script = BACKEND.parent / "scripts" / "run_backend_tests.sh"
    r = subprocess.run([str(script), "--self-test"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHON": sys.executable})
    assert r.returncode == 0, r.stderr
    assert "proven on a stand-in" in r.stdout
