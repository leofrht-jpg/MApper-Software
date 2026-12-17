# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""TLS CA bundle for the frozen desktop app.

Why this exists: conda-forge's certifi (from 2026.11.20) no longer ships its
own ``cacert.pem``. Its ``certifi.where()`` returns
``sys.base_prefix/Library/ssl/cacert.pem`` on Windows if that file exists,
otherwise ``sys.base_prefix/ssl/cacert.pem``: the file of the conda
``ca-certificates`` package. In the PyInstaller build ``sys.base_prefix`` is
the bundle's ``_internal`` folder, where neither file was bundled, so every
``requests`` call (premise's scenario download, the ecoinvent account import)
failed with "Could not find a suitable TLS CA certificate bundle, invalid
path: ...\\_internal\\ssl\\cacert.pem". 0.5.2 for Windows was built with that
certifi; 0.5.2 for macOS was built with 2026.7.22, which still shipped the
file, so it worked.

The fix has two halves. ``mapper-desktop.spec`` bundles the build
environment's CA bundle at ``_internal/ssl/cacert.pem`` (where the new
``certifi.where()`` looks), and :func:`configure_ca_bundle` points
``SSL_CERT_FILE`` and ``REQUESTS_CA_BUNDLE`` at a bundle that really exists, so
``requests`` and the standard library agree whatever certifi does.
Certificate verification is never turned off: with no bundle found the
variables are left alone and the self-check fails.
"""
from __future__ import annotations

import os
import sys
import traceback
from collections.abc import Callable, MutableMapping
from pathlib import Path

ENV_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")

# Where a CA bundle can sit inside the frozen bundle, in order of preference:
# the spec's copy (where conda-forge certifi looks), certifi's own file
# (certifi before 2026.11.20), and the conda Windows layout.
BUNDLE_RELATIVE_PATHS = (
    Path("ssl") / "cacert.pem",
    Path("certifi") / "cacert.pem",
    Path("Library") / "ssl" / "cacert.pem",
)

NETWORK_CHECK_URL = "https://zenodo.org"


def _certifi_where() -> str | None:
    try:
        import certifi

        return certifi.where()
    except Exception:  # noqa: BLE001 (any failure means "no answer")
        return None


def _bundle_dir() -> Path | None:
    """The PyInstaller bundle folder (``_internal``), or None when not frozen."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else None


def find_ca_bundle(
    bundle_dir: Path | None,
    certifi_where: Callable[[], str | None] = _certifi_where,
) -> Path | None:
    """The first CA bundle file that exists, or None.

    ``certifi.where()`` first when its file exists (so a normal environment is
    unchanged), then the known places inside the frozen bundle.
    """
    candidates: list[Path] = []
    where = certifi_where()
    if where:
        candidates.append(Path(where))
    if bundle_dir is not None:
        candidates += [bundle_dir / rel for rel in BUNDLE_RELATIVE_PATHS]
    for path in candidates:
        if path.is_file():
            return path
    return None


def configure_ca_bundle(
    environ: MutableMapping[str, str] | None = None,
    bundle_dir: Path | None = None,
    certifi_where: Callable[[], str | None] = _certifi_where,
) -> Path | None:
    """Point ``SSL_CERT_FILE`` and ``REQUESTS_CA_BUNDLE`` at an existing bundle.

    A variable already set to an existing file (a user's own corporate bundle,
    for example) is kept. One that is unset, empty or points at a missing file
    is set to the bundle found by :func:`find_ca_bundle`. If none is found,
    nothing is changed. Returns the bundle found, or None.
    """
    env = os.environ if environ is None else environ
    if bundle_dir is None:
        bundle_dir = _bundle_dir()
    found = find_ca_bundle(bundle_dir, certifi_where)
    if found is None:
        return None
    for var in ENV_VARS:
        current = env.get(var)
        if current and Path(current).is_file():
            continue
        env[var] = str(found)
    return found


def network_report(url: str = NETWORK_CHECK_URL, timeout: float = 15.0) -> tuple[bool, str]:
    """``(ok, text)`` for ``desktop_entry.py --self-check-network``.

    Checks that the CA bundle file exists and that an HTTPS request succeeds,
    with certificate verification on, through ``requests`` (what premise and
    ecoinvent_interface use) and through the standard library.
    """
    lines: list[str] = []
    found = find_ca_bundle(_bundle_dir())
    if found is None:
        lines.append(f"FAIL CA bundle: none found (certifi.where() = {_certifi_where()})")
        return False, "\n".join(lines)
    lines.append(f"ok   CA bundle {found}")
    for var in ENV_VARS:
        value = os.environ.get(var)
        if not value or not Path(value).is_file():
            lines.append(f"FAIL {var} = {value!r} is not an existing file")
            return False, "\n".join(lines)
        lines.append(f"ok   {var} = {value}")

    try:
        import requests

        resp = requests.get(url, timeout=timeout)
        lines.append(f"ok   requests GET {url}: HTTP {resp.status_code}, certificate verified")
    except Exception:  # noqa: BLE001
        lines.append(f"FAIL requests GET {url}\n{traceback.format_exc()}")
        return False, "\n".join(lines)

    try:
        import ssl
        import urllib.request

        ctx = ssl.create_default_context()
        with urllib.request.urlopen(url, timeout=timeout, context=ctx) as r:  # noqa: S310 (fixed https URL)
            lines.append(f"ok   urllib GET {url}: HTTP {r.status}, certificate verified")
    except Exception:  # noqa: BLE001
        lines.append(f"FAIL urllib GET {url}\n{traceback.format_exc()}")
        return False, "\n".join(lines)
    return True, "\n".join(lines)
