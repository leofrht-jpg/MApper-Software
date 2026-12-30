/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

// Bundles the server and its dependencies into one file: dist/mapper-mcp.js.
import { build } from 'esbuild'

/** `metafile` says which packages are in the bundle; pack.mjs collects their licences. */
export const { metafile } = await build({
  absWorkingDir: import.meta.dirname,
  metafile: true,
  entryPoints: ['src/main.ts'],
  outfile: 'dist/mapper-mcp.js',
  bundle: true,
  platform: 'node',
  target: 'node20',
  format: 'esm',
  legalComments: 'inline',
  // Some bundled dependencies are CommonJS and call require() for Node modules.
  banner: { js: "import { createRequire as __createRequire } from 'node:module'; const require = __createRequire(import.meta.url);" },
})
