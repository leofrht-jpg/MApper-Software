/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import { BOMTree } from '../src/components/bom/BOMTree'
import type { BOMNode } from '../src/api/client'

// The fleet time basis: every BOM row has a Calendar / Vintage / Inherit
// selector, and an inherited row shows what it inherits (nearest ancestor,
// else the stage default for the root's scope). Mirrors the backend rule in
// mapper/core/time_basis.py.

afterEach(cleanup)

const mat = (id: string, time_basis: BOMNode['time_basis'] = null): BOMNode => ({
  id, name: id, node_type: 'material', quantity: 1, unit: 'kg', time_basis,
})

function eolTree(): BOMNode {
  return {
    id: 'eol', name: 'End of Life', node_type: 'component', quantity: 1, unit: 'piece',
    scope: 'outflows',
    children: [
      { id: 'pack', name: 'Pack', node_type: 'component', quantity: 1, unit: 'piece',
        time_basis: 'calendar', children: [mat('cells'), mat('casing', 'vintage')] },
      mat('steel'),
    ],
  }
}

const select = (id: string) => screen.getByTestId(`bom-time-basis-${id}`) as HTMLSelectElement
const inheritText = (id: string) => select(id).options[0].textContent

describe('BOM time basis', () => {
  it('shows the stage default, the nearest ancestor, and an explicit value', () => {
    render(<BOMTree node={eolTree()} isRoot onPatch={vi.fn()} onAddChild={vi.fn()} onDelete={vi.fn()} />)
    // Root: end of life defaults to vintage.
    expect(inheritText('eol')).toBe('Inherit (vintage)')
    expect(select('eol').dataset.effective).toBe('vintage')
    // Pack is set to calendar explicitly.
    expect(select('pack').value).toBe('calendar')
    // Cells inherits from Pack (calendar), not from the stage (vintage).
    expect(inheritText('cells')).toBe('Inherit (calendar)')
    expect(select('cells').dataset.effective).toBe('calendar')
    // Casing overrides its parent.
    expect(select('casing').dataset.effective).toBe('vintage')
    // Steel sits directly under the stage.
    expect(inheritText('steel')).toBe('Inherit (vintage)')
  })

  it('a use-phase stage defaults to calendar; a root with no scope says stage default', () => {
    const use: BOMNode = { id: 'use', name: 'Use Phase', node_type: 'component', quantity: 1, unit: 'piece', scope: 'stock', children: [mat('kwh')] }
    const { unmount } = render(<BOMTree node={use} isRoot onPatch={vi.fn()} onAddChild={vi.fn()} onDelete={vi.fn()} />)
    expect(inheritText('kwh')).toBe('Inherit (calendar)')
    unmount()
    const unscoped: BOMNode = { ...use, id: 'x', scope: null, children: [mat('y')] }
    render(<BOMTree node={unscoped} isRoot onPatch={vi.fn()} onAddChild={vi.fn()} onDelete={vi.fn()} />)
    expect(inheritText('x')).toBe('Inherit (stage default)')
  })

  it('choosing a basis patches it, and Inherit sends unset', async () => {
    const onPatch = vi.fn().mockResolvedValue(undefined)
    render(<BOMTree node={eolTree()} isRoot onPatch={onPatch} onAddChild={vi.fn()} onDelete={vi.fn()} />)
    await act(async () => { fireEvent.change(select('steel'), { target: { value: 'calendar' } }) })
    expect(onPatch).toHaveBeenLastCalledWith('steel', { time_basis: 'calendar' })
    await act(async () => { fireEvent.change(select('pack'), { target: { value: '' } }) })
    expect(onPatch).toHaveBeenLastCalledWith('pack', { time_basis: 'unset' })
  })
})
