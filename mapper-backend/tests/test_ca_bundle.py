# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""The CA bundle path logic of the frozen app (mapper/core/ca_bundle.py).

The 0.5.2 Windows app failed every HTTPS download: conda-forge certifi
2026.11.20 returns ``<bundle>\\ssl\\cacert.pem`` and the file was not bundled.
These tests build that layout in a temp dir and check which file is chosen
and what the environment ends up pointing at. No network.
"""
from __future__ import annotations

import re
from pathlib import Path

from mapper.core import ca_bundle
from mapper.core.ca_bundle import ENV_VARS, configure_ca_bundle, find_ca_bundle

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "mapper-backend"


def _pem(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("-----BEGIN CERTIFICATE-----\n", encoding="ascii")
    return path


def _student_layout(tmp_path: Path) -> tuple[Path, str]:
    """The 0.5.2 Windows bundle: certifi.where() names a missing file."""
    internal = tmp_path / "_internal"
    internal.mkdir()
    return internal, str(internal / "ssl" / "cacert.pem")


def test_student_layout_without_the_file_finds_nothing_and_changes_nothing(tmp_path):
    internal, missing = _student_layout(tmp_path)
    env: dict[str, str] = {}
    assert configure_ca_bundle(env, internal, lambda: missing) is None
    assert env == {}


def test_bundled_ssl_cacert_is_used_when_certifi_points_at_it(tmp_path):
    internal, where = _student_layout(tmp_path)
    bundled = _pem(internal / "ssl" / "cacert.pem")
    env: dict[str, str] = {}
    assert configure_ca_bundle(env, internal, lambda: where) == bundled
    assert env == {var: str(bundled) for var in ENV_VARS}


def test_certifi_own_file_wins_when_it_exists(tmp_path):
    internal = tmp_path / "_internal"
    own = _pem(internal / "certifi" / "cacert.pem")
    _pem(internal / "ssl" / "cacert.pem")
    assert find_ca_bundle(internal, lambda: str(own)) == own


def test_bundle_dir_fallbacks_when_certifi_names_a_missing_file(tmp_path):
    internal = tmp_path / "_internal"
    missing = str(tmp_path / "nowhere" / "cacert.pem")
    lib = _pem(internal / "Library" / "ssl" / "cacert.pem")
    assert find_ca_bundle(internal, lambda: missing) == lib
    old = _pem(internal / "certifi" / "cacert.pem")
    assert find_ca_bundle(internal, lambda: missing) == old
    ssl = _pem(internal / "ssl" / "cacert.pem")
    assert find_ca_bundle(internal, lambda: missing) == ssl


def test_certifi_failing_is_not_fatal(tmp_path):
    internal = tmp_path / "_internal"
    ssl = _pem(internal / "ssl" / "cacert.pem")
    assert find_ca_bundle(internal, lambda: None) == ssl


def test_not_frozen_and_no_certifi_answer_finds_nothing():
    assert find_ca_bundle(None, lambda: None) is None


def test_existing_user_bundle_is_kept_and_broken_one_is_replaced(tmp_path):
    internal = tmp_path / "_internal"
    bundled = _pem(internal / "ssl" / "cacert.pem")
    corporate = _pem(tmp_path / "corp.pem")
    env = {
        "SSL_CERT_FILE": str(corporate),
        "REQUESTS_CA_BUNDLE": str(tmp_path / "gone.pem"),
    }
    configure_ca_bundle(env, internal, lambda: None)
    assert env["SSL_CERT_FILE"] == str(corporate)
    assert env["REQUESTS_CA_BUNDLE"] == str(bundled)


def test_empty_variable_is_replaced(tmp_path):
    internal = tmp_path / "_internal"
    bundled = _pem(internal / "ssl" / "cacert.pem")
    env = {"REQUESTS_CA_BUNDLE": ""}
    configure_ca_bundle(env, internal, lambda: None)
    assert env["REQUESTS_CA_BUNDLE"] == str(bundled)


def test_defaults_read_meipass(tmp_path, monkeypatch):
    internal = tmp_path / "_internal"
    bundled = _pem(internal / "ssl" / "cacert.pem")
    monkeypatch.setattr(ca_bundle.sys, "_MEIPASS", str(internal), raising=False)
    env: dict[str, str] = {}
    assert configure_ca_bundle(env, certifi_where=lambda: None) == bundled


def test_the_real_certifi_bundle_exists_in_this_environment():
    """The dev/CI environment the freeze runs in has a CA bundle to copy."""
    found = find_ca_bundle(None)
    assert found is not None and found.is_file()


def test_verification_is_never_disabled():
    src = (BACKEND / "mapper" / "core" / "ca_bundle.py").read_text()
    assert not re.search(r"verify\s*=\s*False", src)
    assert "CERT_NONE" not in src and "_create_unverified_context" not in src


# ── The wiring that the path logic depends on ────────────────────────────────


def test_spec_bundles_the_ca_bundle_at_ssl():
    spec = (BACKEND / "mapper-desktop.spec").read_text()
    assert "_certifi.where()" in spec
    assert 'datas += [(_ca_src, "ssl")]' in spec
    assert "raise SystemExit" in spec.split("_ca_src = _certifi.where()")[1].split("datas +=")[0]


def test_desktop_entry_configures_before_the_app_import():
    src = (BACKEND / "desktop_entry.py").read_text()
    configure = src.index("\nconfigure_ca_bundle()")
    assert configure < src.index("from mapper.main import app")
    assert configure < src.index('if "--self-check-premise" in sys.argv')
    assert '"--self-check-network"' in src


def test_release_windows_runs_the_network_self_check():
    wf = (ROOT / ".github" / "workflows" / "release-windows.yml").read_text()
    assert "--self-check-network" in wf
    assert "_internal\\ssl\\cacert.pem" in wf
