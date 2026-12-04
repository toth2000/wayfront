import { describe, expect, it } from 'vitest'

import type { Checkpoint, RouteResult } from '../api/types'
import { pointAlong, truckPosition } from './truckPosition'

const T0 = Date.parse('2026-12-03T21:00:00Z')
const HOUR = 3_600_000

function checkpoint(mile: number, hoursIn: number): Checkpoint {
  return { mile, eta: new Date(T0 + hoursIn * HOUR).toISOString() } as Checkpoint
}

/**
 * Along the equator, so longitude is proportional to distance: vertices at lon 0..4, with
 * checkpoints at vertices 0, 2 and 4, reached at 0 h, 2 h and 3 h.
 */
function route(overrides: Partial<RouteResult> = {}): RouteResult {
  return {
    geometry: { type: 'LineString', coordinates: [0, 1, 2, 3, 4].map((lon) => [lon, 0]) },
    checkpoints: [checkpoint(0, 0), checkpoint(100, 2), checkpoint(200, 3)],
    risk_segments: [
      { start_index: 0, end_index: 2, level: 'low' },
      { start_index: 2, end_index: 4, level: 'low' },
    ],
    distance_mi: 200,
    ...overrides,
  } as RouteResult
}

describe('truckPosition', () => {
  it('is hidden before departure', () => {
    expect(truckPosition(route(), T0 - 1)).toEqual({ state: 'before' })
  })

  it('is at the origin at the departure instant', () => {
    expect(truckPosition(route(), T0)).toEqual({ state: 'en_route', lngLat: [0, 0], mile: 0 })
  })

  it('is exactly at a checkpoint at its ETA', () => {
    const p = truckPosition(route(), T0 + 2 * HOUR)
    expect(p.state === 'en_route' && p.lngLat[0]).toBeCloseTo(2)
    expect(p.state === 'en_route' && p.mile).toBe(100)
  })

  it('moves at constant speed between two checkpoints', () => {
    const first = truckPosition(route(), T0 + 0.5 * HOUR)
    expect(first.state === 'en_route' && first.lngLat[0]).toBeCloseTo(0.5)
    expect(first.state === 'en_route' && first.mile).toBe(25)
    // The second stretch is driven twice as fast: half of its hour is half of its length.
    const second = truckPosition(route(), T0 + 2.5 * HOUR)
    expect(second.state === 'en_route' && second.lngLat[0]).toBeCloseTo(3)
    expect(second.state === 'en_route' && second.mile).toBe(150)
  })

  it('has arrived at and after the arrival ETA', () => {
    expect(truckPosition(route(), T0 + 3 * HOUR)).toEqual({ state: 'arrived' })
    expect(truckPosition(route(), T0 + 30 * HOUR)).toEqual({ state: 'arrived' })
  })

  it('stays at the earlier checkpoint when two share an ETA', () => {
    const r = route({ checkpoints: [checkpoint(0, 0), checkpoint(100, 0), checkpoint(200, 3)] })
    const p = truckPosition(r, T0)
    expect(p.state === 'en_route' && p.lngLat[0]).toBeCloseTo(2)
  })

  it('falls back to the whole line by mile when segments do not match the checkpoints', () => {
    const p = truckPosition(route({ risk_segments: [] }), T0 + 2.5 * HOUR)
    expect(p.state === 'en_route' && p.lngLat[0]).toBeCloseTo(3)
  })

  it('is hidden without checkpoints', () => {
    expect(truckPosition(route({ checkpoints: [] }), T0)).toEqual({ state: 'before' })
  })
})

describe('pointAlong', () => {
  const coords: [number, number][] = [
    [0, 0],
    [1, 0],
    [3, 0],
  ]

  it('splits by length, not by vertex count', () => {
    expect(pointAlong(coords, 0, 2, 0.5)[0]).toBeCloseTo(1.5)
  })

  it('clamps the fraction to the slice', () => {
    expect(pointAlong(coords, 0, 2, -1)).toEqual([0, 0])
    expect(pointAlong(coords, 0, 2, 2)).toEqual([3, 0])
  })

  it('handles a slice of one vertex', () => {
    expect(pointAlong(coords, 1, 1, 0.5)).toEqual([1, 0])
  })
})
