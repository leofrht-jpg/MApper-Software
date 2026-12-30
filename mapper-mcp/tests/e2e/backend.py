# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""A MApper backend on a temporary folder: ``python backend.py <root> <port>``.

Refuses to start unless every place Brightway and MApper write to is inside
``root``, so a wrong environment can never reach a real project.
"""
import os
import sys
from pathlib import Path

import platformdirs

root, port = Path(sys.argv[1]).resolve(), int(sys.argv[2])
assert port not in (8000, 8765), "8000 is NOUS and 8765 is the user's MApper"
for place in (
    os.environ["BRIGHTWAY2_DIR"], os.environ["MAPPER_LOG_DIR"], Path.home(),
    platformdirs.user_data_dir("mapper"), platformdirs.user_data_dir("Brightway3", "pylca"),
):
    assert Path(place).resolve().is_relative_to(root), f"{place} is outside {root}"

import bw2data  # noqa: E402

assert Path(bw2data.projects.dir).resolve().is_relative_to(root), "Brightway is outside the test folder"

import uvicorn  # noqa: E402
from mapper.main import app  # noqa: E402

uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
