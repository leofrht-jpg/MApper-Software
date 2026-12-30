#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati
#
# Run the backend tests on macOS with the real data folders write-protected by
# the operating system (sandbox-exec). Every local backend run goes through this
# script. It covers all threads and all child processes, which no guard inside
# Python can promise. tests/conftest.py is the second layer.
#
#   scripts/run_backend_tests.sh [--also-deny FOLDER]... [pytest arguments]
#   scripts/run_backend_tests.sh --self-test      # only prove the barrier
#
# BACKEND_DIR: the mapper-backend folder to test (default: this checkout's).
# PYTHON: the interpreter (default: python of the active environment).
#
# Each run first proves the barrier on a stand-in folder in the same profile,
# and refuses to start pytest if a write there gets through.
set -euo pipefail

SANDBOX=/usr/bin/sandbox-exec
[ "$(uname)" = Darwin ] && [ -x "$SANDBOX" ] || { echo "This script needs macOS sandbox-exec. No test was run." >&2; exit 2; }

real_path() {   # symlinks resolved, also for a folder that does not exist yet
  "${PYTHON:-python}" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1" 2>/dev/null || {
    echo "cannot resolve $1" >&2; exit 2; }
}

# The account's own home, also when HOME points elsewhere.
home=$(eval echo "~$(id -un)")
data="$home/Library/Application Support"
logs="$home/Library/Logs"
stand_in=$(mktemp -d "${TMPDIR:-/tmp}/mapper-stand-in.XXXXXX")
control=$(mktemp -d "${TMPDIR:-/tmp}/mapper-control.XXXXXX")
trap 'rm -rf "$stand_in" "$control"' EXIT

denied=(
  "$data/Brightway3" "$logs/Brightway3"
  "$data/mapper" "$logs/mapper"
  "$data/premise" "$logs/premise"
  "$data/EcoinventInterface"
  "$home/Library/WebKit/com.leonardoferhati.mapper"
  "$home/PhD/MApper-backup"
  "$stand_in"
)
self_test=0
while [ $# -gt 0 ]; do
  case "$1" in
    --also-deny) denied+=("$2"); shift 2 ;;
    --self-test) self_test=1; shift ;;
    *) break ;;
  esac
done

profile='(version 1)(allow default)'
params=()
for i in "${!denied[@]}"; do
  params+=(-D "DENY$i=$(real_path "${denied[$i]}")")
  profile+="(deny file-write* (subpath (param \"DENY$i\")))"
done

# The proof: from a child process, the stand-in refuses a write, a control folder takes it.
"$SANDBOX" "${params[@]}" -p "$profile" /bin/sh -c \
  '(echo x > "$1/probe") 2>/dev/null; echo x > "$2/probe"' sh "$stand_in" "$control" || true
if [ -e "$stand_in/probe" ] || [ ! -e "$control/probe" ]; then
  echo "The write barrier does not work here (already inside a sandbox?). No test was run." >&2
  exit 2
fi
echo "Write barrier active: ${#denied[@]} folders, proven on a stand-in."
[ "$self_test" = 0 ] || exit 0

cd "${BACKEND_DIR:-$(dirname "${BASH_SOURCE[0]}")/../mapper-backend}"
# The stand-in is passed on, so that a test can check threads and child processes too.
status=0
MAPPER_SANDBOX_STAND_IN="$stand_in" "$SANDBOX" "${params[@]}" -p "$profile" \
  "${PYTHON:-python}" -m pytest "$@" || status=$?
exit "$status"
