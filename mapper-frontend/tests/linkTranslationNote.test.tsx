// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * Links not found in a prospective database: one Diagnostic line with the
 * count, each activity and its reason behind Details; nothing when every link
 * was found (by code or by name, product and location). A refused run keeps
 * its code through calculateArchetypeLCA.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import * as client from '../src/api/client'
import type { LinkTranslationSummary } from '../src/api/client'
import { LinkTranslationNote, ProspectiveMismatchNote, linkFallbackTotals } from '../src/components/impact/LinkTranslationNote'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

const summary = (over: Partial<LinkTranslationSummary> = {}): LinkTranslationSummary => ({
  database: 'ei-3.12_premise_remind_ssp2-ndc_2030',
  base_database: 'ecoinvent-3.12-cutoff',
  linked: 40, by_code: 0, by_attributes: 28, fell_back: 12,
  fallbacks: [
    { database: 'ecoinvent-3.12-cutoff', code: 'c1', name: 'market for cement', location: 'CH', reason: 'missing' },
    { database: 'ecoinvent-3.12-cutoff', code: 'c2', name: 'glass production', location: 'RER', reason: 'ambiguous' },
    { database: 'ecoinvent-3.12-cutoff', code: 'c3', name: 'market for electricity', location: 'DE', reason: 'unit_mismatch' },
  ],
  ...over,
})

describe('LinkTranslationNote', () => {
  it('says how many linked activities fell back, to which base, in one line', () => {
    render(<LinkTranslationNote summaries={[summary()]} />)
    const line = screen.getByTestId('link-translation-note-summary').textContent
    expect(line).toContain('12 of 40 linked activities fell back to ecoinvent-3.12-cutoff; results static')
    expect(screen.getByTestId('link-translation-note').getAttribute('data-code')).toBe('prospective_links_fell_back')
  })

  it('lists each activity with its location and reason behind Details', () => {
    render(<LinkTranslationNote summaries={[summary()]} />)
    const list = screen.getByTestId('link-translation-note-list').textContent ?? ''
    expect(list).toContain('market for cement (CH): not in the prospective database')
    expect(list).toContain('glass production (RER): several matches in the prospective database')
    expect(list).toContain('market for electricity (DE): the match has a different unit')
  })

  it('shows nothing when every link was found, by code or by attributes', () => {
    render(<LinkTranslationNote summaries={[summary({ fell_back: 0, fallbacks: [], by_attributes: 40 })]} />)
    expect(screen.queryByTestId('link-translation-note')).toBeNull()
    render(<LinkTranslationNote summaries={[]} />)
    render(<LinkTranslationNote summaries={undefined} />)
    expect(screen.queryByTestId('link-translation-note')).toBeNull()
  })

  it('adds up several years and names each database in the details', () => {
    const a = summary({ database: 'db_2030' })
    const b = summary({ database: 'db_2040', linked: 40, fell_back: 2, fallbacks: a.fallbacks.slice(0, 2) })
    expect(linkFallbackTotals([a, b])).toMatchObject({ fellBack: 14, linked: 80 })
    render(<LinkTranslationNote summaries={[a, b]} />)
    expect(screen.getByTestId('link-translation-note-summary').textContent).toContain('14 of 80')
    const list = screen.getByTestId('link-translation-note-list').textContent ?? ''
    expect(list).toContain('db_2030: 12 of 40')
    expect(list).toContain('db_2040: 2 of 40')
  })
})

describe('a refused prospective run', () => {
  it('renders as the prospective_db_mismatch diagnostic', () => {
    render(<ProspectiveMismatchNote message="The prospective database x does not match y." base="ecoinvent-3.12-cutoff" />)
    const note = screen.getByTestId('prospective-mismatch')
    expect(note.getAttribute('data-code')).toBe('prospective_db_mismatch')
    expect(note.getAttribute('data-severity')).toBe('error')
    expect(screen.getByTestId('prospective-mismatch-summary').textContent).toContain(
      'Refused: the prospective database does not match ecoinvent-3.12-cutoff')
  })

  it('calculateArchetypeLCA keeps the code of a 422 refusal', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
      detail: { error: 'prospective_db_mismatch', message: 'The prospective database x does not match y.', summary: {} },
    }), { status: 422 }))
    const err = await client.calculateArchetypeLCA('arc', 'all', [['m']], { computeDatabase: 'x' }).catch((e) => e)
    expect(err).toBeInstanceOf(client.CodedHttpError)
    expect(err.code).toBe('prospective_db_mismatch')
    expect(err.message).toBe('The prospective database x does not match y.')
  })
})
