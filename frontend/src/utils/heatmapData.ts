import type { FeatureCollection, Point } from 'geojson'

import type { HeatmapResponse, RiskLevel } from '../api/types'
import { LEVELS } from './risk'

const HOUR_MS = 3_600_000
export const SLIDER_HOURS = 49

export interface HeatPointProps {
  level: RiskLevel
}

export type HeatFrame = FeatureCollection<Point, HeatPointProps>

export interface HeatmapFrames {
  /** UTC instants, one per frame. */
  hours: string[]
  frames: HeatFrame[]
  /** Longitude step between neighbouring grid points, in degrees. */
  lonSpacingDeg: number
}

/** Every frame as map data, built once so the slider only swaps references. */
export function heatmapFrames(response: HeatmapResponse): HeatmapFrames {
  const { grid, hours } = response
  const frames = response.frames.map(
    (scores): HeatFrame => ({
      type: 'FeatureCollection',
      features: scores.flatMap((score, i) => {
        const level = score === null ? undefined : LEVELS[score]
        const point = grid[i]
        // Points without a forecast are left out rather than drawn as Low.
        if (level === undefined || point === undefined) return []
        return [{ type: 'Feature', properties: { level }, geometry: { type: 'Point', coordinates: [point[1], point[0]] } }]
      }),
    }),
  )
  return { hours, frames, lonSpacingDeg: lonSpacing(grid) }
}

/** The smallest gap between distinct grid longitudes; 0.1 degree (the lattice) if there is one column. */
export function lonSpacing(grid: readonly [number, number][]): number {
  const lons = [...new Set(grid.map(([, lon]) => Math.round(lon * 10)))].sort((a, b) => a - b)
  let step = Infinity
  for (let i = 1; i < lons.length; i++) step = Math.min(step, (lons[i] ?? 0) - (lons[i - 1] ?? 0))
  return Number.isFinite(step) ? step / 10 : 0.1
}

/** The 49 UTC hours of the slider: from the departure's full hour to 48 h later. */
export function sliderHours(departureIso: string): string[] {
  const start = Math.floor(Date.parse(departureIso) / HOUR_MS) * HOUR_MS
  return Array.from({ length: SLIDER_HOURS }, (_, h) => new Date(start + h * HOUR_MS).toISOString())
}

/**
 * The slider hour nearest an instant, the same rule a checkpoint uses to pick its forecast
 * hour. Null when the instant is more than half an hour outside the slider.
 */
export function hourIndex(hours: readonly string[], iso: string): number | null {
  const first = hours[0]
  if (first === undefined) return null
  const index = Math.round((Date.parse(iso) - Date.parse(first)) / HOUR_MS)
  return index >= 0 && index < hours.length ? index : null
}
