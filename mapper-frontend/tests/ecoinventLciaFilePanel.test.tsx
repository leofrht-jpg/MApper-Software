// SPDX-License-Identifier: MPL-2.0
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// © Copyright 2026 Technical University of Denmark
// Lead developer: Leonardo Ferhati

/**
 * Method Library: install from ecoinvent's own LCIA implementation file.
 *
 * The panel shows #266's preview (versions, families, per-method factors,
 * linked, skipped by reason, skipped flows the project uses, the tagged name,
 * already installed), installs the chosen methods through the install route
 * with the usual progress, and shows every backend refusal with its message.
 * Synthetic data only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import { MethodLibrary } from '../src/components/impact/MethodLibrary'
import { DialogHost, __resetDialogsForTests } from '../src/components/ui/dialogs'
import * as client from '../src/api/client'
import { disambiguatedLabels, indicatorLabels, methodKey } from '../src/utils/methodLabels'
import { relPosix } from './helpers/relPosix'

const TAG = '[ecoinvent 3.10 LCIA]'
const H = 'ReCiPe 2016 v1.03, midpoint (H)'
const GWP = ['climate change', 'global warming potential (GWP100)']
const ACID = ['acidification: terrestrial', 'terrestrial acidification potential (TAP)']
const EF = 'EF v3.1'

const PREVIEW: client.EcoinventFilePreview = {
  file_name: 'LCIA Implementation 3.10.xlsx', sha256: 'a'.repeat(64), ecoinvent_version: '3.10',
  master_data_file_name: 'ElementaryExchanges.xml', master_data_sha256: 'b'.repeat(64),
  tag: TAG, method_id: 'ecoinvent_lcia_3_10',
  totals: { factors: 1210, linked: 1180, skipped: 30, skipped_used_by_project: 4, methods: 3 },
  skip_reasons: {
    not_in_biosphere3: "the flow's UUID is not in this project's biosphere3",
    biosphere3_compartment_differs: 'biosphere3 holds this UUID under a different compartment',
  },
  families: [
    {
      family: H, installs_as: `${H} ${TAG}`, factors: 1000, linked: 975,
      methods: [
        { method: [H, ...GWP], installs_as: [`${H} ${TAG}`, ...GWP], unit: 'kg CO2-Eq', factors: 600, linked: 580,
          skipped: { not_in_biosphere3: 18, biosphere3_compartment_differs: 2 }, skipped_used_by_project: 3, already_installed: false },
        { method: [H, ...ACID], installs_as: [`${H} ${TAG}`, ...ACID], unit: 'kg SO2-Eq', factors: 400, linked: 395,
          skipped: { not_in_biosphere3: 5 }, skipped_used_by_project: 1, already_installed: true },
      ],
    },
    {
      family: EF, installs_as: `${EF} ${TAG}`, factors: 210, linked: 205,
      methods: [
        { method: [EF, 'water use', 'user deprivation potential'], installs_as: [`${EF} ${TAG}`, 'water use', 'user deprivation potential'],
          unit: 'm3 world eq. deprived', factors: 210, linked: 205, skipped: { not_in_biosphere3: 5 }, skipped_used_by_project: 0, already_installed: false },
      ],
    },
  ],
  skipped_flows: [
    { reason: 'not_in_biosphere3', name: 'Methane, newer', compartment: 'air', subcompartment: 'unspecified', uuid: 'u1', used_by_project: true },
  ],
}

const ECO_ENTRY: client.LCIAMethodInfo = {
  id: 'ecoinvent_lcia_3_10', name: 'ecoinvent 3.10 LCIA implementation', description: 'LCIA Implementation 3.10.xlsx',
  long_description: null, source: 'ecoinvent_file', installed: true, category_count: 1, size_mb: null,
  source_url: null, citation: null, installer: 'ecoinvent_lcia', notes: null, detected_ei_version: null,
  available_variants: null, unit: null, removable: true,
}

let onMessage: (m: client.LCIAInstallMessage) => void
let library: client.LCIAMethodInfo[]
let detected: string | null

beforeEach(() => {
  library = []
  detected = '3.10'
  vi.spyOn(client, 'getLcaMethodLibrary').mockImplementation(async () => ({
    detected_ecoinvent_version: detected, supported_ecoinvent_versions: ['3.10', '3.11'], methods: library,
  }))
  vi.spyOn(client, 'previewEcoinventLciaFile').mockResolvedValue(PREVIEW)
  vi.spyOn(client, 'installEcoinventLciaFile').mockResolvedValue({ task_id: 't-eco', method_id: 'pending_ecoinvent_file' })
  vi.spyOn(client, 'connectToLcaInstallTask').mockImplementation((_id, cb) => {
    onMessage = cb
    return { close: vi.fn() } as unknown as WebSocket
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

const click = async (el: Element) => { await act(async () => { fireEvent.click(el) }) }
const wb = new File(['x'], 'LCIA Implementation 3.10.xlsx')
const md = new File(['<x/>'], 'ElementaryExchanges.xml')

async function openPanel() {
  render(<MethodLibrary onClose={() => {}} />)
  await click(await screen.findByTestId('method-library-tab-ecoinvent'))
  expect(screen.getByTestId('method-library-tab-ecoinvent').textContent).toBe('Install from ecoinvent LCIA file')
}

async function chooseFilesAndPreview() {
  await openPanel()
  await waitFor(() => expect(screen.getByTestId('ecoinvent-file-project-version').textContent).toContain('3.10'))
  fireEvent.change(screen.getByTestId('ecoinvent-file-workbook'), { target: { files: [wb] } })
  fireEvent.change(screen.getByTestId('ecoinvent-file-master'), { target: { files: [md] } })
  await click(screen.getByTestId('ecoinvent-file-preview'))
  await screen.findByTestId('ecoinvent-file-preview-result')
}

const k = (m: string[]) => methodKey(m)

describe('preview', () => {
  it('sends both files and the detected release, and renders the report', async () => {
    await chooseFilesAndPreview()
    expect(client.previewEcoinventLciaFile).toHaveBeenCalledWith(wb, md, '3.10')
    expect(screen.getByTestId('ecoinvent-file-versions').textContent).toMatch(/File: ecoinvent 3\.10 · project: ecoinvent 3\.10/)
    const totals = screen.getByTestId('ecoinvent-file-totals').textContent ?? ''
    expect(totals).toContain('3 methods')
    expect(totals).toContain('1,210 factors')
    expect(totals).toContain('1,180 linked')
    expect(totals).toContain('30 skipped')
    expect(totals).toContain('4 of the skipped flows used in this project')
    expect(screen.getByTestId('ecoinvent-file-tag').textContent).toBe(`<family> ${TAG}`)
    // Families, each with the name it installs as.
    const fam = screen.getByTestId(`ecoinvent-family-${H}`)
    expect(fam.textContent).toContain(`${H} ${TAG}`)
    expect(screen.getByTestId(`ecoinvent-family-${EF}`)).toBeTruthy()
  })

  it('shows per method: factors, linked, skipped by reason, skipped flows used here, already installed', async () => {
    await chooseFilesAndPreview()
    const gwp = screen.getByTestId(`ecoinvent-method-counts-${k([H, ...GWP])}`).textContent ?? ''
    expect(gwp).toContain('580 / 600 linked')
    expect(gwp).toContain('skipped 18 not in biosphere3, 2 other compartment')
    expect(gwp).toContain('3 used here')
    // The installed name is in the row's tooltip, tag included.
    expect(screen.getByTestId(`ecoinvent-method-${k([H, ...GWP])}`).querySelector('[title]')?.getAttribute('title'))
      .toBe([`${H} ${TAG}`, ...GWP].join(' › '))
    // Already installed: shown, and cannot be selected (nothing is overwritten).
    expect(screen.getByTestId(`ecoinvent-method-installed-${k([H, ...ACID])}`)).toBeTruthy()
    expect((screen.getByTestId(`ecoinvent-method-check-${k([H, ...ACID])}`) as HTMLInputElement).disabled).toBe(true)
  })

  it('lists the skipped flows behind a Details toggle', async () => {
    await chooseFilesAndPreview()
    const box = screen.getByTestId('ecoinvent-file-skipped-flows')
    await click(within(box).getByTestId('ecoinvent-file-skipped-flows-toggle'))
    expect(box.textContent).toContain('Methane, newer (air / unspecified) · not in biosphere3 · used here')
  })

  it('asks for the release when the project does not say, and sends it', async () => {
    detected = null
    await openPanel()
    fireEvent.change(screen.getByTestId('ecoinvent-file-workbook'), { target: { files: [wb] } })
    fireEvent.change(screen.getByTestId('ecoinvent-file-master'), { target: { files: [md] } })
    await click(screen.getByTestId('ecoinvent-file-preview'))
    expect(screen.getByTestId('ecoinvent-file-local-error').textContent).toMatch(/release/)
    expect(client.previewEcoinventLciaFile).not.toHaveBeenCalled()
    fireEvent.change(screen.getByTestId('ecoinvent-file-version'), { target: { value: '3.10' } })
    await click(screen.getByTestId('ecoinvent-file-preview'))
    expect(client.previewEcoinventLciaFile).toHaveBeenCalledWith(wb, md, '3.10')
  })

  it('needs both files before it calls the backend', async () => {
    await openPanel()
    fireEvent.change(screen.getByTestId('ecoinvent-file-workbook'), { target: { files: [wb] } })
    await click(screen.getByTestId('ecoinvent-file-preview'))
    expect(screen.getByTestId('ecoinvent-file-local-error').textContent).toMatch(/ElementaryExchanges\.xml/)
    expect(client.previewEcoinventLciaFile).not.toHaveBeenCalled()
  })
})

describe('refusals and errors', () => {
  it('shows a version mismatch as a refusal naming both releases, on its visible line', async () => {
    const msg = 'The workbook is the ecoinvent 3.11 LCIA implementation, but this project holds ecoinvent 3.10. Use the 3.10 file.'
    vi.mocked(client.previewEcoinventLciaFile).mockRejectedValueOnce(new Error(msg))
    await openPanel()
    fireEvent.change(screen.getByTestId('ecoinvent-file-workbook'), { target: { files: [wb] } })
    fireEvent.change(screen.getByTestId('ecoinvent-file-master'), { target: { files: [md] } })
    await click(screen.getByTestId('ecoinvent-file-preview'))
    const box = await screen.findByTestId('ecoinvent-file-refusal')
    expect(box.textContent).toContain('3.11')
    expect(box.textContent).toContain('3.10')
    expect(box.textContent).toContain('Refused')
    expect(screen.queryByTestId('ecoinvent-file-preview-result')).toBeNull()
  })

  it('never shows an empty refusal', async () => {
    vi.mocked(client.previewEcoinventLciaFile).mockRejectedValueOnce(new Error(''))
    await openPanel()
    fireEvent.change(screen.getByTestId('ecoinvent-file-workbook'), { target: { files: [wb] } })
    fireEvent.change(screen.getByTestId('ecoinvent-file-master'), { target: { files: [md] } })
    await click(screen.getByTestId('ecoinvent-file-preview'))
    expect((await screen.findByTestId('ecoinvent-file-refusal')).textContent).toMatch(/no reason/)
  })

  it('shows an install failure from the worker with its message', async () => {
    await chooseFilesAndPreview()
    await click(screen.getByTestId(`ecoinvent-method-check-${k([H, ...GWP])}`))
    await click(screen.getByTestId('ecoinvent-file-install'))
    await waitFor(() => expect(onMessage).toBeDefined())
    act(() => onMessage({ type: 'error', error: '1 of the selected methods are already in this project.' }))
    expect(screen.getByTestId('ecoinvent-file-install-error').textContent).toContain('Install failed')
  })

  it('shows an install POST that is refused with its message', async () => {
    vi.mocked(client.installEcoinventLciaFile).mockRejectedValueOnce(new Error('The master data file (ElementaryExchanges.xml) is empty.'))
    await chooseFilesAndPreview()
    await click(screen.getByTestId(`ecoinvent-method-check-${k([H, ...GWP])}`))
    await click(screen.getByTestId('ecoinvent-file-install'))
    const box = await screen.findByTestId('ecoinvent-file-install-error')
    await click(within(box).getByRole('button', { name: /Details/ }))
    expect(box.textContent).toContain('ElementaryExchanges.xml) is empty')
  })
})

describe('selection and install', () => {
  it('the family box selects every selectable method of the family, never an installed one', async () => {
    await chooseFilesAndPreview()
    expect((screen.getByTestId('ecoinvent-file-install') as HTMLButtonElement).disabled).toBe(true)
    await click(screen.getByTestId(`ecoinvent-family-check-${H}`))
    expect(screen.getByTestId('ecoinvent-file-install').textContent).toContain('Install 1 selected')
    await click(screen.getByTestId(`ecoinvent-family-check-${EF}`))
    expect(screen.getByTestId('ecoinvent-file-install').textContent).toContain('Install 2 selected')
  })

  it('installs the untagged tuples with both files, then reports and lists the install', async () => {
    await chooseFilesAndPreview()
    await click(screen.getByTestId(`ecoinvent-method-check-${k([H, ...GWP])}`))
    await click(screen.getByTestId('ecoinvent-file-install'))
    expect(client.installEcoinventLciaFile).toHaveBeenCalledWith(wb, md, [[H, ...GWP]], '3.10')
    await waitFor(() => expect(onMessage).toBeDefined())
    act(() => onMessage({ type: 'progress', stage: 'writing climate change', pct: 0.5 }))
    expect(screen.getByTestId('ecoinvent-file-install').textContent).toContain('writing climate change')
    library = [ECO_ENTRY]
    await act(async () => onMessage({
      type: 'done', method_tuples: [[`${H} ${TAG}`, ...GWP]],
      warnings: ['20 of 600 factors were skipped; the preview lists each with its reason.'],
      report: { factors: 600, linked: 580, skipped: 20 },
    }))
    const report = screen.getByTestId('ecoinvent-file-report').textContent ?? ''
    expect(report).toContain('Installed 1 method')
    expect(report).toContain('600 factors · 580 linked · 20 skipped')
    expect(screen.getByTestId('ecoinvent-file-install-warnings').textContent).toContain('3.3% of factors skipped')
    // The installed method is now shown as installed in the preview, and cannot be picked again.
    expect(screen.getByTestId(`ecoinvent-method-installed-${k([H, ...GWP])}`)).toBeTruthy()
    // The library lists it with Uninstall.
    await click(screen.getByTestId('method-library-tab-library'))
    const row = await screen.findByTestId('method-row-ecoinvent_lcia_3_10')
    expect(within(row).getByRole('button', { name: /Uninstall/ })).toBeTruthy()
  })
})

describe('the upload helpers never return an empty message', () => {
  const realFetch = globalThis.fetch
  afterEach(() => { globalThis.fetch = realFetch })

  it('passes the backend detail through', async () => {
    vi.mocked(client.previewEcoinventLciaFile).mockRestore()
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: 'The LCIA implementation file must be a .xlsx file.' }), { status: 400 })) as typeof fetch
    await expect(client.previewEcoinventLciaFile(wb, md, '3.10')).rejects.toThrow('must be a .xlsx file')
  })

  it('falls back to the status when the body is empty', async () => {
    vi.mocked(client.installEcoinventLciaFile).mockRestore()
    globalThis.fetch = vi.fn(async () => new Response('', { status: 500, statusText: 'Internal Server Error' })) as typeof fetch
    await expect(client.installEcoinventLciaFile(wb, md, [[H, ...GWP]], '3.10')).rejects.toThrow('The install failed (HTTP 500 Internal Server Error).')
  })
})

describe('bundled and ecoinvent-file methods stay distinguishable', () => {
  const bundled = [H, ...GWP]
  const tagged = [`${H} ${TAG}`, ...GWP]
  const ef = (cat: string) => [EF, cat, 'global warming potential (GWP100)']

  it('in an indicator list, a shared indicator name gets the family, others keep their name', () => {
    const labels = indicatorLabels([bundled, tagged, [EF, 'water use', 'user deprivation potential']])
    expect(labels.get(k(bundled))).toBe(`${H} / climate change / global warming potential (GWP100)`)
    expect(labels.get(k(tagged))).toBe(`${H} ${TAG} / climate change / global warming potential (GWP100)`)
    expect(labels.get(k([EF, 'water use', 'user deprivation potential']))).toBe('user deprivation potential')
    expect(new Set(labels.values()).size).toBe(3)
  })

  it("EF v3.1's four GWP100 indicators are told apart by category, and a lone method keeps its indicator", () => {
    const four = [ef('climate change'), ef('climate change: fossil'), ef('climate change: biogenic'), ef('climate change: land use')]
    const labels = indicatorLabels(four)
    expect([...labels.values()]).toEqual(['climate change', 'climate change: fossil', 'climate change: biogenic', 'climate change: land use'])
    expect(indicatorLabels([bundled]).get(k(bundled))).toBe('global warming potential (GWP100)')
  })

  it('agrees with the picker chips and the export rule where they collide', () => {
    const both = [bundled, tagged]
    expect(indicatorLabels(both)).toEqual(disambiguatedLabels(both))
  })
})

describe('the label rule reaches the UI', () => {
  it('no result list labels a row by the bare indicator name', async () => {
    // A sidebar or table over `results` that calls indicatorLabel(r.method) shows a bundled method
    // and its ecoinvent-file copy (and EF v3.1's four GWP100s) under one name. They go through
    // indicatorLabelIn(r.method, <all methods>), which follows disambiguatedLabels where names collide.
    const fs = await import('node:fs')
    const path = await import('node:path')
    const src = path.resolve(__dirname, '../src')
    const hits: string[] = []
    const walk = (d: string) => {
      for (const e of fs.readdirSync(d, { withFileTypes: true })) {
        const p = path.join(d, e.name)
        if (e.isDirectory()) walk(p)
        else if (/\.tsx?$/.test(e.name)) {
          fs.readFileSync(p, 'utf8').split('\n').forEach((line: string, i: number) => {
            if (/indicatorLabel\(r\.method\)/.test(line)) hits.push(`${relPosix(src, p)}:${i + 1}`)
          })
        }
      }
    }
    walk(src)
    expect(hits).toEqual([])
  })

  it('the method picker lists the tagged family as its own family', async () => {
    const { MethodPicker } = await import('../src/components/MethodPicker')
    // @ts-expect-error stub for jsdom
    globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
    const fam = (family: string): client.MethodFamily => ({
      family,
      categories: [{ category: 'climate change', indicators: [{ tuple: [family, ...GWP] }] }],
    } as unknown as client.MethodFamily)
    vi.spyOn(client, 'getMethods').mockResolvedValue([fam(H), fam(`${H} ${TAG}`)])
    render(<MethodPicker onChange={() => {}} />)
    await waitFor(() => {
      const options = [...document.querySelectorAll('option')].map((o) => o.textContent)
      expect(options).toContain(H)
      expect(options).toContain(`${H} ${TAG}`)
    })
  })
})

describe('Uninstall in a copied project (no install record, found by tag)', () => {
  beforeEach(() => __resetDialogsForTests())
  it('lists the tagged methods first, then removes exactly those by tag', async () => {
    const tagged = [[`${H} ${TAG}`, ...GWP], [`${H} ${TAG}`, ...ACID]]
    library = [{ ...ECO_ENTRY, category_count: 2, found_by_tag: true, tagged_methods: tagged }]
    const un = vi.spyOn(client, 'uninstallLcaMethod').mockResolvedValue({ method_id: 'ecoinvent_lcia_3_10', tuples_removed: 2 })
    render(<><MethodLibrary onClose={() => {}} /><DialogHost /></>)
    const row = await screen.findByTestId('method-row-ecoinvent_lcia_3_10')
    await click(within(row).getByRole('button', { name: /Uninstall/ }))
    const dialog = screen.getByRole('alertdialog')
    const list = within(dialog).getByTestId('uninstall-by-tag-list').textContent ?? ''
    expect(list).toContain('no install record')
    expect(list).toContain(`${H} ${TAG} / climate change / global warming potential (GWP100)`)
    expect(list).toContain(`${H} ${TAG} / acidification: terrestrial`)
    expect(un).not.toHaveBeenCalled()
    await click(within(dialog).getByRole('button', { name: 'Uninstall' }))
    expect(un).toHaveBeenCalledWith('ecoinvent_lcia_3_10', { byTag: true })
  })

  it('a recorded install is uninstalled the usual way, never by tag', async () => {
    library = [ECO_ENTRY]
    const un = vi.spyOn(client, 'uninstallLcaMethod').mockResolvedValue({ method_id: 'ecoinvent_lcia_3_10', tuples_removed: 1 })
    render(<><MethodLibrary onClose={() => {}} /><DialogHost /></>)
    const row = await screen.findByTestId('method-row-ecoinvent_lcia_3_10')
    await click(within(row).getByRole('button', { name: /Uninstall/ }))
    expect(within(screen.getByRole('alertdialog')).queryByTestId('uninstall-by-tag-list')).toBeNull()
    await click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Uninstall' }))
    expect(un).toHaveBeenCalledWith('ecoinvent_lcia_3_10')
  })
})
