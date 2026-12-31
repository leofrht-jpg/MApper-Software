/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { defineConfig } from 'vitest/config'

export default defineConfig({
  test: {
    projects: [
      { test: { name: 'unit', include: ['tests/*.test.ts'] } },
      // Starts a real backend on a synthetic project. Needs the `map` conda env.
      { test: { name: 'e2e', include: ['tests/e2e/*.test.ts'], testTimeout: 180_000, hookTimeout: 600_000 } },
    ],
  },
})
