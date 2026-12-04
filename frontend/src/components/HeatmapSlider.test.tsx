import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { Checkpoint, RouteResult } from '../api/types'
import { sliderHours } from '../utils/heatmapData'
import type { PendingRetry } from '../utils/heatmapRetry'
import { TimelineStore } from '../utils/timeline'
import { HeatmapSlider } from './HeatmapSlider'

const ZONE = 'America/Chicago'
const HOUR = 3_600_000

function route(departureIso: string, hoursToArrive: number): RouteResult {
  const start = Date.parse(departureIso)
  const eta = (h: number): string => new Date(start + h * HOUR).toISOString()
  return {
    geometry: { type: 'LineString', coordinates: [[-97, 32], [-90, 35]] },
    checkpoints: [{ mile: 0, eta: eta(0) } as Checkpoint, { mile: 500, eta: eta(hoursToArrive) } as Checkpoint],
    risk_segments: [{ start_index: 0, end_index: 1, level: 'low' }],
    distance_mi: 500,
    eta_arrival: eta(hoursToArrive),
  } as RouteResult
}

/** The slider at hour 0, as visible text. */
function render(departureIso: string, options: { hoursToArrive?: number; pendingRetry?: PendingRetry } = {}): string {
  const html = renderToStaticMarkup(
    <HeatmapSlider
      store={new TimelineStore()}
      hours={sliderHours(departureIso)}
      departureIso={departureIso}
      route={route(departureIso, options.hoursToArrive ?? 10)}
      timeZone={ZONE}
      heatmap={{ loading: false, error: null, pendingRetry: options.pendingRetry ?? null, retry: () => {} }}
    />,
  )
  return html
    .replace(/<[^>]+>/g, '')
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, ' ')
}

describe('HeatmapSlider', () => {
  it('names a mid-hour departure at hour 0 instead of "Before departure"', () => {
    // 10:30 PM CST
    const text = render('2026-12-09T04:30:00.000Z')
    expect(text).toContain('Tue, 10:00 PM CST · departs 10:30 PM · +0 h')
    expect(text).not.toContain('Before departure')
  })

  it('adds nothing when the departure is on the hour', () => {
    const text = render('2026-12-09T04:00:00.000Z')
    expect(text).toContain('Tue, 10:00 PM CST · +0 h · Truck near mile 0')
    expect(text).not.toContain('departs')
  })

  it('separates the retry countdown from the arrival note', () => {
    const text = render('2026-12-09T04:00:00.000Z', {
      hoursToArrive: 60,
      pendingRetry: { attempt: 1, delayMs: 20_000 },
    })
    expect(text).toContain('retrying in 20 s… Retry · Arrival is beyond the 48 h slider.')
  })
})
