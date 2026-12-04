import type { RouteResult } from '../api/types'

type LngLat = [number, number]

export type TruckPosition =
  | { state: 'before' }
  | { state: 'arrived' }
  | { state: 'en_route'; lngLat: LngLat; mile: number }

const EARTH_RADIUS_MI = 3958.8

function haversineMi([lon1, lat1]: LngLat, [lon2, lat2]: LngLat): number {
  const rad = Math.PI / 180
  const dLat = (lat2 - lat1) * rad
  const dLon = (lon2 - lon1) * rad
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLon / 2) ** 2
  return 2 * EARTH_RADIUS_MI * Math.asin(Math.min(1, Math.sqrt(a)))
}

/** The point ``fraction`` (0..1) of the way along ``coords[start..end]``, by length. */
export function pointAlong(coords: readonly LngLat[], start: number, end: number, fraction: number): LngLat {
  const first = coords[start]
  if (first === undefined) throw new RangeError(`no vertex ${start}`)
  const lengths: number[] = []
  let total = 0
  for (let i = start; i < end; i++) {
    const a = coords[i]
    const b = coords[i + 1]
    const d = a && b ? haversineMi(a, b) : 0
    lengths.push(d)
    total += d
  }
  let remaining = Math.min(Math.max(fraction, 0), 1) * total
  for (let i = start; i < end; i++) {
    const d = lengths[i - start] ?? 0
    const a = coords[i]
    const b = coords[i + 1]
    if (a && b && remaining <= d && d > 0) {
      const t = remaining / d
      return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]
    }
    remaining -= d
  }
  return coords[end] ?? first
}

/**
 * Where the truck is at ``instantMs``: between the two checkpoints whose ETAs bracket it,
 * moving at constant speed along that stretch of road. The ETAs already carry the truck
 * duration factor, so this agrees with the checkpoint times shown in the popups.
 */
export function truckPosition(route: RouteResult, instantMs: number): TruckPosition {
  const cps = route.checkpoints
  const etas = cps.map((c) => Date.parse(c.eta))
  const departs = etas[0]
  const arrives = etas.at(-1)
  if (departs === undefined || arrives === undefined || instantMs < departs) return { state: 'before' }
  if (instantMs >= arrives) return { state: 'arrived' }

  // Last checkpoint reached at or before the instant; i + 1 exists because the instant is
  // before the arrival.
  let i = 0
  while (i + 2 < etas.length && (etas[i + 1] ?? Infinity) <= instantMs) i++
  const t0 = etas[i] ?? departs
  const t1 = etas[i + 1] ?? arrives
  const fraction = t1 > t0 ? (instantMs - t0) / (t1 - t0) : 0
  const m0 = cps[i]?.mile ?? 0
  const m1 = cps[i + 1]?.mile ?? m0
  const mile = m0 + (m1 - m0) * fraction

  const coords = route.geometry.coordinates
  const segment = route.risk_segments[i]
  const lngLat =
    route.risk_segments.length === cps.length - 1 && segment
      ? pointAlong(coords, segment.start_index, segment.end_index, fraction)
      : pointAlong(coords, 0, coords.length - 1, route.distance_mi > 0 ? mile / route.distance_mi : 0)
  return { state: 'en_route', lngLat, mile }
}
