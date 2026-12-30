# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""Send the whole test process, and its children, to temporary data folders.

``projects._use_temp_directory()`` moves a test to a temporary folder and
``_restore_orig_directory()`` moves the PROCESS back to the folder bw2data found
at import. When that was the real one, a job thread that outlived its test
wrote into the user's real open project (2026-12-30). So the folder bw2data
finds at import must already be temporary: ``activate()`` runs at the top of
``conftest.py``, before anything imports bw2data or mapper.

It works through environment variables only, so child processes inherit it.
Every library here (bw2data, platformdirs, premise, ecoinvent_interface, wurst)
builds its folders from the home folder, hence HOME.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import site
import sys
import tempfile
from pathlib import Path

import platformdirs

#: The real folders, found by the first process and passed on to its children,
#: which can no longer find them themselves.
REAL_ENV = "MAPPER_TEST_REAL_FOLDERS"
#: A folder holding COPIES of the ``Brightway3`` and ``mapper`` data folders.
COPY_ENV = "MAPPER_TEST_DATA_COPY"


class RealFolderError(RuntimeError):
    """The test run would have used the user's real data."""


def find() -> dict[str, Path]:
    """The folders of the user, as the libraries themselves look them up now."""
    data, logs = platformdirs.user_data_dir, platformdirs.user_log_dir
    return {k: Path(v).resolve() for k, v in {
        "brightway": data("Brightway3", "pylca"),
        "brightway_logs": logs("Brightway3", "pylca"),
        "mapper": data("mapper"),
        "mapper_logs": logs("mapper"),
        "premise": data("premise", "pylca"),
        "premise_logs": logs("premise", "pylca"),
        "ecoinvent_interface": data("EcoinventInterface", "pylca"),
    }.items()}


def _same(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)          # also right on a case-insensitive disk
    except OSError:
        return a == b


def refuse_if_real(path: str | os.PathLike, real: dict[str, Path], what: str) -> None:
    """Raise when ``path`` is a real folder, is inside one, or contains one."""
    p = Path(path).resolve()
    for r in real.values():
        if any(_same(x, r) for x in (p, *p.parents)) or any(_same(p, x) for x in r.parents):
            raise RealFolderError(
                f"{what} is {p}, which reaches the real data folder {r}. "
                "Tests run on temporary folders, or on a copy. No test was run."
            )


def _refuse_links(copy: Path, real: dict[str, Path]) -> None:
    """A copy made of links is not a copy: a write would land in the original."""
    for folder, dirs, files in os.walk(copy):
        for name in (*dirs, *files):
            f = Path(folder, name)
            if f.is_symlink():
                refuse_if_real(f, real, f"The link {f} in {COPY_ENV}")
            elif name in files and f.stat().st_nlink > 1:
                raise RealFolderError(f"{f} in {COPY_ENV} is a hard link, not a copy. No test was run.")


def activate() -> dict[str, Path]:
    """Redirect, and return the REAL folders (for the comparison at the end)."""
    loaded = [m for m in ("bw2data", "mapper") if m in sys.modules]
    if loaded:
        raise RealFolderError(f"{loaded} imported before the redirect: already bound to the real folders.")

    env = os.environ
    copy = env.get(COPY_ENV)
    if REAL_ENV in env:
        # A child of a test run: the folders it inherited are already temporary.
        real = {k: Path(v) for k, v in json.loads(env[REAL_ENV]).items()}
    else:
        real = find()
        if copy and env.get("BRIGHTWAY2_DIR"):
            raise RealFolderError(f"Set {COPY_ENV} or BRIGHTWAY2_DIR, not both.")
        if copy:
            refuse_if_real(copy, real, COPY_ENV)
            for name in ("Brightway3", "mapper"):
                if not (Path(copy) / name).is_dir():
                    raise RealFolderError(f"{COPY_ENV}={copy} has no folder {name!r}.")
            _refuse_links(Path(copy), real)
        if env.get("BRIGHTWAY2_DIR"):
            refuse_if_real(env["BRIGHTWAY2_DIR"], real, "BRIGHTWAY2_DIR")

        root = Path(tempfile.mkdtemp(prefix="mapper-tests-")).resolve()
        atexit.register(_remove, root, os.getpid())
        home = root / "home"
        home.mkdir()
        # Packages installed for the user must stay importable in a child.
        env.setdefault("PYTHONUSERBASE", site.getuserbase())
        for name in [n for n in env if n.startswith("XDG_")]:
            del env[name]
        env["HOME"] = env["USERPROFILE"] = str(home)
        # platformdirs asks Windows itself, not the environment, unless told so.
        env["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = env["WIN_PD_OVERRIDE_APPDATA"] = str(home)
        if not env.get("BRIGHTWAY2_DIR"):
            bw = Path(copy) / "Brightway3" if copy else root / "brightway"
            bw.mkdir(exist_ok=True)
            env["BRIGHTWAY2_DIR"] = str(bw)
        if copy:
            store = Path(platformdirs.user_data_dir("mapper"))
            store.parent.mkdir(parents=True, exist_ok=True)
            store.symlink_to((Path(copy) / "mapper").resolve(), target_is_directory=True)
        env[REAL_ENV] = json.dumps({k: str(v) for k, v in real.items()})

    refuse_if_real(env["BRIGHTWAY2_DIR"], real, "BRIGHTWAY2_DIR")
    for what, path in find().items():
        # bw2data takes BRIGHTWAY2_DIR first; the lookup is checked all the same.
        refuse_if_real(path, real, f"The {what} folder after the redirect")
    return real


def _remove(root: Path, pid: int) -> None:
    if os.getpid() == pid:
        shutil.rmtree(root, ignore_errors=True)
