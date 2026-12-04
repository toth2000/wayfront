import type { Feature, FeatureCollection, LineString, Point } from 'geojson'

import type { RouteResult } from '../api/types'

type LngLat = [number, number]

export interface RouteProps {
  id: string
  selected: boolean
}

export interface SegmentProps {
  /** A risk level key, or "unknown" when either end has no forecast. */
  level: string
}

export interface CheckpointProps {
  index: number
  level: string
}

export function routeFeatures(routes: readonly RouteResult[], selectedId: string | null): FeatureCollection<LineString, RouteProps> {
  return {
    type: 'FeatureCollection',
    features: routes.map((r) => ({
      type: 'Feature',
      properties: { id: r.id, selected: r.id === selectedId },
      geometry: r.geometry,
    })),
  }
}

/**
 * The route cut at its checkpoints, one line per run of equal risk. Neighbouring stretches of
 * the same level are merged so a long calm drive is one feature, not dozens.
 */
export function riskSegmentFeatures(route: RouteResult | undefined): FeatureCollection<LineString, SegmentProps> {
  const features: Feature<LineString, SegmentProps>[] = []
  if (!route) return { type: 'FeatureCollection', features }

  const coords = route.geometry.coordinates
  let run: { level: string; start: number; end: number } | null = null
  const flush = (): void => {
    if (run && run.end > run.start) {
      features.push({
        type: 'Feature',
        properties: { level: run.level },
        geometry: { type: 'LineString', coordinates: coords.slice(run.start, run.end + 1) },
      })
    }
  }
  for (const seg of route.risk_segments) {
    const level = seg.level ?? 'unknown'
    if (run && run.level === level && run.end === seg.start_index) {
      run.end = seg.end_index
    } else {
      flush()
      run = { level, start: seg.start_index, end: seg.end_index }
    }
  }
  flush()
  return { type: 'FeatureCollection', features }
}

export function checkpointFeatures(route: RouteResult | undefined): FeatureCollection<Point, CheckpointProps> {
  return {
    type: 'FeatureCollection',
    features: (route?.checkpoints ?? []).map((c, index) => ({
      type: 'Feature',
      properties: { index, level: c.level ?? 'unknown' },
      geometry: { type: 'Point', coordinates: [c.lon, c.lat] },
    })),
  }
}

/** [[west, south], [east, north]] around every route. */
export function routesBounds(routes: readonly RouteResult[]): [LngLat, LngLat] | null {
  let west = Infinity
  let south = Infinity
  let east = -Infinity
  let north = -Infinity
  for (const r of routes) {
    for (const [lon, lat] of r.geometry.coordinates) {
      if (lon < west) west = lon
      if (lon > east) east = lon
      if (lat < south) south = lat
      if (lat > north) north = lat
    }
  }
  return Number.isFinite(west) ? [[west, south], [east, north]] : null
}
