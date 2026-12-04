import { describe, expect, it } from 'vitest'

import type { RouteResult } from '../api/types'
import { checkpointFeatures, riskSegmentFeatures, routesBounds } from './mapData'

function route(levels: (RouteResult['risk_segments'][number]['level'])[]): RouteResult {
  const coords: [number, number][] = Array.from({ length: levels.length * 2 + 1 }, (_, i) => [-100 + i, 40])
  return {
    id: 'A',
    geometry: { type: 'LineString', coordinates: coords },
    risk_segments: levels.map((level, i) => ({ start_index: i * 2, end_index: i * 2 + 2, level })),
    checkpoints: [],
  } as unknown as RouteResult
}

describe('riskSegmentFeatures', () => {
  it('merges neighbouring stretches of the same level', () => {
    const fc = riskSegmentFeatures(route(['low', 'low', 'severe', null, null, 'low']))
    expect(fc.features.map((f) => [f.properties.level, f.geometry.coordinates.length])).toEqual([
      ['low', 5],
      ['severe', 3],
      ['unknown', 5],
      ['low', 3],
    ])
  })

  it('keeps every vertex of a stretch and shares the joint', () => {
    const fc = riskSegmentFeatures(route(['low', 'high']))
    expect(fc.features[0]?.geometry.coordinates.at(-1)).toEqual(fc.features[1]?.geometry.coordinates[0])
  })

  it('is empty without a route', () => {
    expect(riskSegmentFeatures(undefined).features).toEqual([])
  })
})

describe('map helpers', () => {
  it('bounds cover every route', () => {
    expect(routesBounds([route(['low']), { ...route(['low']), geometry: { type: 'LineString', coordinates: [[-90, 35], [-89, 45]] } }])).toEqual([
      [-100, 35],
      [-89, 45],
    ])
    expect(routesBounds([])).toBeNull()
  })

  it('checkpoints without forecast are marked unknown', () => {
    const r = { ...route(['low']), checkpoints: [{ lat: 40, lon: -100, level: null }] } as unknown as RouteResult
    expect(checkpointFeatures(r).features[0]?.properties).toEqual({ index: 0, level: 'unknown' })
  })
})
