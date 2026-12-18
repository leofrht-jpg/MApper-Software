/* SPDX-License-Identifier: MPL-2.0
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 *
 * © Copyright 2026 Technical University of Denmark
 * Lead developer: Leonardo Ferhati
 */

import { useMemo, useRef, useState } from 'react'
import {
  CartesianGrid, Legend, Line, LineChart,
  ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import type { AESACoverageGap, CarbonBudgetConfig, SharingPreset, SustainabilityRatioResult } from '../../api/client'
import { computeChainFactor } from '../../stores/aesaStore'
import { ZONE_COLOR } from './zones'
import { boundaryLabelText } from '../../utils/aesaBoundaryLabels'
import { budgetUnitLabel, formatBudgetGt, withBasisApplied } from '../../utils/carbonBudget'
import { ChartExportButton } from '../charts/ChartExportButton'
import { ChartExportContainer } from '../charts/ChartExportContainer'
import { NumberFormatControl } from '../charts/NumberFormatControl'
import { useNumberFormatter } from '../charts/numberFormat'
import { colorForIndicator } from '../../utils/aesaIndicatorColors'
import { NOT_SPECIFIED_HATCH, gapsForPb, notSpecifiedTitle } from '../authored/CoverageMarkers'
import { TOOLTIP_CONTENT_STYLE, TOOLTIP_ITEM_STYLE, TOOLTIP_LABEL_STYLE } from '../charts/tooltipStyle'

interface Props {
  results: SustainabilityRatioResult[]
  carbonBudget?: CarbonBudgetConfig | null
  sharing?: SharingPreset | null
  /** Indicators resting on a partial authored activity: dotted line and a
   *  legend note -- their SR is a lower bound. */
  coverageGaps?: AESACoverageGap[] | null
  /** The system or single product, for the chart's file name. */
  exportSubject?: string
}

// Patch 4S — palette moved to `utils/aesaIndicatorColors.ts`. Old
// local palette had `var(--mod-aesa)` as slot 0; CSS variables don't
// resolve reliably on SVG presentation attributes inside Recharts'
// detached legend wrapper, which is why the legend swatches rendered
// as faint outlines instead of filled colors.

export function TimelineView({ results, carbonBudget, sharing, coverageGaps, exportSubject }: Props) {
  const [logScale, setLogScale] = useState(false)
  const timelineRef = useRef<HTMLDivElement>(null)
  // SR ≈ 1.0 — Fixed-only is the only sensible notation.
  const srFormat = useNumberFormatter({ notation: 'fixed', decimals: 2 })

  const { data, pbs } = useMemo(() => {
    const pbMap = new Map<string, { full: string; short: string }>()
    const yearSet = new Set<number>()
    for (const r of results) {
      if (!pbMap.has(r.pb_id)) pbMap.set(r.pb_id, { full: r.pb_name, short: boundaryLabelText(r) })
      yearSet.add(r.year)
    }
    const pbArr = Array.from(pbMap.entries()).map(([id, v]) => ({ id, name: v.full, short: v.short }))
    const years = Array.from(yearSet).sort((a, b) => a - b)
    const byKey = new Map<string, number | null>()
    for (const r of results) byKey.set(`${r.year}|${r.pb_id}`, r.sr)
    const rows = years.map((y) => {
      const row: Record<string, number | string> = { year: y }
      for (const p of pbArr) {
        const v = byKey.get(`${y}|${p.id}`)
        if (v === undefined || v === null) continue // gap for depleted / missing
        row[p.id] = logScale ? Math.max(v, 1e-6) : v
      }
      return row
    })
    return { data: rows, pbs: pbArr }
  }, [results, logScale])

  if (!data.length) {
    return (
      <div style={{ padding: 'var(--space-6)', color: 'var(--text-tertiary)', fontSize: 'var(--text-xs)', textAlign: 'center' }}>
        No results
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, alignItems: 'center' }}>
        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11, color: 'var(--text-secondary)' }}>
          <input type="checkbox" checked={logScale} onChange={(e) => setLogScale(e.target.checked)} />
          Log scale
        </label>
        <NumberFormatControl
          settings={srFormat.settings}
          onChange={srFormat.setSettings}
          notations={['fixed']}
        />
        <ChartExportButton
          chartRef={timelineRef}
          // Recharts renders Legend as `<div class="recharts-legend-wrapper">`
          // inside the chart container; query for it at export time.
          legendSelector=".recharts-legend-wrapper"
          filename={{ chart: 'aesa-timeline', subject: exportSubject }}
        />
      </div>

      <ChartExportContainer ref={timelineRef} style={{ width: '100%', height: 320 }}>
      <ResponsiveContainer width="100%" height={320}>
        <LineChart data={data} margin={{ top: 8, right: 24, bottom: 8, left: 56 }}>
          <CartesianGrid stroke="var(--border-subtle)" strokeDasharray="3 3" />
          <XAxis dataKey="year" stroke="var(--text-tertiary)" tick={{ fontSize: 11 }} />
          <YAxis
            stroke="var(--text-tertiary)"
            tick={{ fontSize: 11 }}
            scale={logScale ? 'log' : 'auto'}
            domain={logScale ? [0.01, 'auto'] : [0, 'auto']}
            allowDataOverflow
            tickFormatter={(v: number) => srFormat.format(v)}
            label={{ value: 'SR', angle: -90, position: 'left', offset: 15, fontSize: 11, fill: 'var(--text-tertiary)', textAnchor: 'middle' }}
          />
          <Tooltip
            contentStyle={TOOLTIP_CONTENT_STYLE}
            itemStyle={TOOLTIP_ITEM_STYLE}
            labelStyle={TOOLTIP_LABEL_STYLE}
            formatter={(v, name) => {
              const p = pbs.find((x) => x.id === name)
              return [srFormat.format(Number(v)), p?.name ?? name]
            }}
          />
          {/* Patch 4S — explicit legend payload + iconType="square".
              Recharts' default `iconType` is "line", which renders
              the swatch as a 1-2px horizontal stroke that reads as a
              faint outline at legend size. Square swatches make the
              color-to-label mapping legible. The payload also passes
              concrete hex colors (not CSS variables) so the swatch
              fills resolve in the detached legend wrapper. */}
          {/* Patch 4AF — SR boundary references moved to the legend.
              Pre-Patch-4AF the labels lived inside the chart plot
              area (`insideTopLeft` per Patch 4AD); when the Y-range
              expanded to 0-60 in filtered views, 1.0 and 2.0
              collapsed to nearly identical pixel rows and the
              labels overlapped regardless of left/right placement.
              The methodologically-correct fix: reference markers
              are NOT data — they're interpretation aids — so they
              belong in the legend (where chart meanings are
              documented), not in the plot area (which is for
              data). The dashed lines themselves still render via
              the `<ReferenceLine>`s below; only the text labels
              move. */}
          {/* Patch 4AF — custom legend content. Recharts 3.x' default
              Legend renderer filters explicit-payload entries that
              don't match a chart series (only the `<Line>` entries
              survive), so the SR boundary entries we want to add
              alongside indicator entries get dropped. The
              `content={(props) => ...}` API gives us full render
              control: we walk the indicator list AND append the two
              reference-line entries, all in one custom `<ul>`. */}
          <Legend
            wrapperStyle={{ fontSize: 11 }}
            content={() => (
              <ul
                data-testid="aesa-timeline-legend"
                className="recharts-default-legend"
                style={{
                  padding: 0, margin: 0,
                  textAlign: 'center', fontSize: 11,
                  listStyle: 'none',
                }}
              >
                {pbs.map((p, idx) => {
                  const color = colorForIndicator(p.id, idx)
                  return (
                    <li
                      key={p.id}
                      className="recharts-legend-item"
                      style={{
                        display: 'inline-block',
                        marginRight: 10,
                        color,
                      }}
                    >
                      <svg
                        width="14" height="14"
                        viewBox="0 0 14 14"
                        style={{ display: 'inline-block', verticalAlign: 'middle', marginRight: 4 }}
                      >
                        <rect x="1" y="1" width="12" height="12" fill={color} rx="1" />
                      </svg>
                      {/* Legend has vertical room, so the EF category name
                          renders in full; `title` still carries it for the
                          rare case a container clips it. */}
                      <span style={{ color: 'var(--text-secondary)' }} title={p.name}>
                        {p.short}
                      </span>
                      {gapsForPb(coverageGaps, p.id).length > 0 && (
                        <span
                          data-testid={`aesa-timeline-not-specified-${p.id}`}
                          title={notSpecifiedTitle(gapsForPb(coverageGaps, p.id))}
                          style={{ color: NOT_SPECIFIED_HATCH }}
                        >
                          {' '}(not specified, SR is a lower bound)
                        </span>
                      )}
                    </li>
                  )
                })}
                {/* Reference-line entries. Swatch is a dashed
                    horizontal line matching the chart's actual
                    dashed boundary lines (strokeDasharray="4 4").
                    Label text is descriptive (boundary terminology)
                    because the legend has more horizontal room
                    than the chart plot area did. */}
                <li
                  data-testid="aesa-timeline-legend-ref-safe"
                  className="recharts-legend-item"
                  style={{ display: 'inline-block', marginRight: 10 }}
                >
                  <svg
                    width="20" height="14"
                    viewBox="0 0 20 14"
                    style={{ display: 'inline-block', verticalAlign: 'middle', marginRight: 4 }}
                  >
                    <line
                      x1="0" y1="7" x2="20" y2="7"
                      stroke={ZONE_COLOR.safe}
                      strokeWidth={2}
                      strokeDasharray="4 4"
                    />
                  </svg>
                  <span style={{ color: 'var(--text-secondary)' }}>
                    SR = 1.0 (safe boundary)
                  </span>
                </li>
                <li
                  data-testid="aesa-timeline-legend-ref-uncert"
                  className="recharts-legend-item"
                  style={{ display: 'inline-block', marginRight: 10 }}
                >
                  <svg
                    width="20" height="14"
                    viewBox="0 0 20 14"
                    style={{ display: 'inline-block', verticalAlign: 'middle', marginRight: 4 }}
                  >
                    <line
                      x1="0" y1="7" x2="20" y2="7"
                      stroke={ZONE_COLOR.zone_of_uncertainty}
                      strokeWidth={2}
                      strokeDasharray="4 4"
                    />
                  </svg>
                  <span style={{ color: 'var(--text-secondary)' }}>
                    SR = 2.0 (uncertainty boundary)
                  </span>
                </li>
              </ul>
            )}
          />
          {/* Dashed reference lines — text labels removed (now in
              the legend, Patch 4AF). The dashed strokes themselves
              remain so the chart's safe / uncertainty boundaries
              are still visually anchored. */}
          {/* SR=1.0 / SR=2.0 boundaries. stroke reads from the SAME
              ZONE_COLOR source as the legend swatches above (lines must
              match their swatches — single source of truth). strokeWidth
              is explicit and matches the swatch's `strokeWidth={2}`:
              Recharts' default ReferenceLine strokeWidth is 1, which
              rendered as a faint/near-invisible dashed line on the dark
              theme even though the (correct) zone colour was applied. */}
          {/* `mapper-semantic-ref` exempts these from the export's
              darkenReferenceLines pass — the Safe/Uncertainty zone colours
              are semantic (matched to the legend swatches) and must survive
              export, unlike ink annotation reference lines. */}
          <ReferenceLine
            y={1.0}
            className="mapper-semantic-ref"
            stroke={ZONE_COLOR.safe}
            strokeWidth={2}
            strokeDasharray="4 4"
          />
          <ReferenceLine
            y={2.0}
            className="mapper-semantic-ref"
            stroke={ZONE_COLOR.zone_of_uncertainty}
            strokeWidth={2}
            strokeDasharray="4 4"
          />
          {pbs.map((p, idx) => (
            <Line
              key={p.id}
              dataKey={p.id}
              type="monotone"
              stroke={colorForIndicator(p.id, idx)}
              strokeWidth={1.75}
              // Dotted, NOT the reference lines' "4 4" dash.
              strokeDasharray={gapsForPb(coverageGaps, p.id).length ? '1 3' : undefined}
              dot={{ r: 2 }}
              activeDot={{ r: 4 }}
              connectNulls
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
      </ChartExportContainer>

      {carbonBudget && (
        <CarbonBudgetInset budget={carbonBudget} sharing={sharing ?? null} results={results} exportSubject={exportSubject} />
      )}
    </div>
  )
}

/**
 * Build the remaining-budget series from what the ENGINE computed.
 *
 * `SustainabilityRatioResult` carries `remaining_budget_gt` on every cumulative
 * (carbon-budget) row, so the number the chart needs is already on the result
 * the page is rendering. Exported for the regression test.
 *
 * This replaces a frontend re-derivation that was quietly a different quantity.
 * It accumulated INCLUSIVELY —
 *
 *     cum += emissions[y]; remaining = initial - cum
 *
 * — while `CarbonBudgetConfig.remaining_budget(year)` sums
 * `range(start_year, year)`, EXCLUDING the current year. The chart therefore
 * drew `remaining_budget(year + 1)`: 37 Gt low at 2025, 32 at 2030, 22 at 2040
 * on the shipped 2°C/50 × SSP1-2.6 default, and the depletion annotation landed
 * one year early on every depleting configuration. Don't reintroduce the
 * arithmetic to "fix" the offset — read the field.
 */
export function budgetSeriesFromResults(results: SustainabilityRatioResult[]): Array<{
  year: number
  remaining: number
}> {
  const byYear = new Map<number, number>()
  for (const r of results) {
    if (r.remaining_budget_gt === null || r.remaining_budget_gt === undefined) continue
    // First row wins per year: every cumulative boundary at a given year shares
    // one global budget, so the value is the same whichever row supplies it.
    if (!byYear.has(r.year)) byYear.set(r.year, r.remaining_budget_gt)
  }
  return Array.from(byYear.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([year, remaining]) => ({ year, remaining }))
}

/** First year the engine's remaining budget reaches zero, else null.
 *  `remaining_budget` clamps at 0, so "depleted" is exactly `<= 0`. */
export function depletionYearFromSeries(
  series: Array<{ year: number; remaining: number }>,
): number | null {
  return series.find((p) => p.remaining <= 0)?.year ?? null
}

function CarbonBudgetInset({ budget: rawBudget, sharing, results, exportSubject }: {
  budget: CarbonBudgetConfig
  sharing: SharingPreset | null
  results: SustainabilityRatioResult[]
  exportSubject?: string
}) {
  // B2 — the series here is the ENGINE's `remaining_budget_gt`, which compute
  // produced from the BASIS-APPLIED budget. `rawBudget.initial_budget_gt` is
  // the pre-basis CO2 scalar. Pairing them was two separate defects on a
  // CO2-eq run: the "{N} Gt" caption stated a CO2 magnitude as the budget, and
  // `totalAllocated = initial - last` SUBTRACTED A CO2-eq REMAINING FROM A CO2
  // INITIAL — a mixed-basis figure, not just a mislabelled one.
  //
  // Basis-applying the scalar (the engine's own `with_basis_applied`, identity
  // under the CO2 basis) puts both terms in one unit. The SERIES is untouched:
  // it is still read from the SR rows, never recomputed here.
  // Memoised: `withBasisApplied` returns a NEW object under the CO2-eq basis,
  // and it feeds the dep array of the series memo below.
  const budget = useMemo(() => withBasisApplied(rawBudget), [rawBudget])
  const budgetUnit = budgetUnitLabel(rawBudget)
  const carbonRef = useRef<HTMLDivElement>(null)
  // Carbon budget Gt CO₂ — Fixed-only (typical range ~100s of Gt).
  const cbFormat = useNumberFormatter({ notation: 'fixed', decimals: 1 })
  const { depletionYear, series, totalAllocated, fleetShareFrac } = useMemo(() => {
    const pts = budgetSeriesFromResults(results)

    // Share factor for climate_change, taken at the first projected year so the
    // curve has a single scale.
    //
    // NOTE — this is NOT the SR denominator, though it is drawn on the same
    // axes. The SR divides by the year-by-year allocated SOS; this line samples
    // ONE year's chain factor and holds it flat, and multiplies the REMAINING
    // budget rather than the per-year allocation (`global_allocation_gt`).
    // Deliberate approximation, kept for shape; do not read a value off it.
    const shareFrac = sharing && pts.length > 0
      ? computeChainFactor(sharing, 'climate_change', pts[0].year)
      : null

    const withFleet = pts.map((p) => ({
      ...p,
      fleet_allocated: shareFrac !== null ? p.remaining * shareFrac : null,
    }))

    // Cumulative emissions consumed by the end of the horizon, derived from the
    // engine's own endpoint rather than re-summed: initial − last remaining.
    // Both terms are in the SAME basis now — `budget` is basis-applied and
    // `pts` comes from the engine, which computed on the basis-applied pair.
    const last = pts.length > 0 ? pts[pts.length - 1].remaining : null
    return {
      depletionYear: depletionYearFromSeries(pts),
      series: withFleet,
      totalAllocated: last === null ? null : budget.initial_budget_gt - last,
      fleetShareFrac: shareFrac,
    }
  }, [budget, sharing, results])

  // No engine series → draw nothing rather than a projection of our own.
  // A curve computed here is exactly what this patch removes: it would agree
  // with Compute only by coincidence, and there is no way for a reader to tell
  // which number is authoritative. Happens when the carbon budget is configured
  // but no cumulative boundary was mapped (so no row carries
  // `remaining_budget_gt`).
  if (series.length === 0) {
    return (
      <div
        data-testid="carbon-budget-no-engine-series"
        style={{
          padding: '10px 12px',
          border: '1px solid var(--border-subtle)',
          borderRadius: 'var(--radius-md)',
          backgroundColor: 'var(--bg-elevated)',
          fontSize: 11, color: 'var(--text-tertiary)',
        }}
      >
        <span style={{
          fontSize: 10, fontWeight: 600, color: 'var(--text-tertiary)',
          textTransform: 'uppercase', letterSpacing: 'var(--tracking-wide)',
        }}>
          Carbon budget depletion
        </span>
        <div style={{ marginTop: 4 }}>
          No depletion data in this result. The budget is configured, but no
          cumulative boundary (climate change) was mapped to an impact method,
          so Compute produced no remaining-budget series to show.
        </div>
      </div>
    )
  }

  return (
    <div style={{
      padding: '10px 12px',
      border: '1px solid var(--border-subtle)',
      borderRadius: 'var(--radius-md)',
      backgroundColor: 'var(--bg-elevated)',
    }}>
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'baseline',
        marginBottom: 2,
      }}>
        <span style={{
          fontSize: 10, fontWeight: 600, color: 'var(--text-tertiary)',
          textTransform: 'uppercase', letterSpacing: 'var(--tracking-wide)',
        }}>
          Carbon budget depletion
        </span>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 11, color: 'var(--text-secondary)' }}>
            {formatBudgetGt(budget.initial_budget_gt)} {budgetUnit} · {budget.ssp_scenario}
            {depletionYear ? (
              <span
                data-testid="carbon-budget-depletion-year"
                style={{ color: 'var(--danger)', marginLeft: 6 }}
              >
                depleted ~{depletionYear}
              </span>
            ) : (
              // Patch X2 — affirmative annotation for the SSP1-1.9 ×
              // 2°C and similar cases where late-century net-negative
              // emissions keep the budget from depleting. Without this
              // line, "depleted ~YYYY" silently disappeared which read
              // as a render bug; the affirmative phrasing makes the
              // methodological reality clear.
              <span
                data-testid="carbon-budget-not-depleted"
                style={{ color: 'var(--success)', marginLeft: 6 }}
                title={`Cumulative emissions under ${budget.ssp_scenario} stay below the ${formatBudgetGt(budget.initial_budget_gt)} ${budgetUnit} budget for the full horizon (${budget.start_year}-${budget.end_year}); late-century net-negative emissions in this scenario replenish the budget.`}
              >
                not depleted within horizon
              </span>
            )}
          </span>
          <NumberFormatControl
            settings={cbFormat.settings}
            onChange={cbFormat.setSettings}
            notations={['fixed']}
          />
          <ChartExportButton chartRef={carbonRef} filename={{ chart: 'aesa-budget', params: [budget.ssp_scenario], subject: exportSubject }} />
        </div>
      </div>
      {/* No chart title (per Leo) — the chart shows axes + data only. This
          line is a methodological caveat (an HTML caption for the figure), NOT
          a chart title; it stays. */}
      <div style={{ fontSize: 10, color: 'var(--text-tertiary)', marginBottom: 6, fontStyle: 'italic' }}>
        Based on projected global emissions under {budget.ssp_scenario}, not system emissions
      </div>
      <ChartExportContainer ref={carbonRef} style={{ width: '100%', height: 120 }}>
      <ResponsiveContainer width="100%" height={120}>
        {/* margin.top 12 — headroom so the top tick ("1,200.0") clears the SVG
            top edge (it clipped at the original 2). No chart title (per Leo). */}
        <LineChart data={series} margin={{ top: 12, right: 8, bottom: 2, left: 8 }}>
          <CartesianGrid stroke="var(--border-subtle)" strokeDasharray="3 3" />
          <XAxis dataKey="year" stroke="var(--text-tertiary)" tick={{ fontSize: 10 }} />
          <YAxis
            stroke="var(--text-tertiary)"
            width={48}
            tick={{ fontSize: 10 }}
            tickFormatter={(v: number) => cbFormat.format(v)}
          />
          <ReferenceLine y={0} stroke="var(--danger)" strokeDasharray="3 3" />
          <Line
            type="monotone"
            dataKey="remaining"
            name="Global remaining"
            stroke="var(--mod-aesa)"
            strokeWidth={1.75}
            dot={false}
          />
          {fleetShareFrac !== null && (
            <Line
              type="monotone"
              dataKey="fleet_allocated"
              name="System allocated share"
              stroke="var(--warning)"
              strokeWidth={1}
              strokeDasharray="3 2"
              dot={false}
            />
          )}
          <Legend wrapperStyle={{ fontSize: 10 }} />
          <Tooltip
            contentStyle={TOOLTIP_CONTENT_STYLE}
            itemStyle={TOOLTIP_ITEM_STYLE}
            labelStyle={TOOLTIP_LABEL_STYLE}
            formatter={(v, name) => {
              if (name === 'fleet_allocated' || name === 'System allocated share') {
                return [`${cbFormat.format(Number(v))} Gt`, 'System allocated share']
              }
              return [`${cbFormat.format(Number(v))} Gt`, 'Global remaining']
            }}
          />
        </LineChart>
      </ResponsiveContainer>
      </ChartExportContainer>
      <div style={{ fontSize: 10, color: 'var(--text-tertiary)', marginTop: 2 }}>
        {totalAllocated !== null && (
          <>Total global emissions over horizon: {totalAllocated.toFixed(1)} {budgetUnit} · </>
        )}
        {budget.budget_source}
        {fleetShareFrac !== null && (
          <> · system share {(fleetShareFrac * 100).toFixed(4)}%</>
        )}
      </div>
    </div>
  )
}
