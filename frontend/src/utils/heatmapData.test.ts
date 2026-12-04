import { describe, expect, it } from 'vitest'

import { heatmapFrames, hourIndex, lonSpacing, SLIDER_HOURS, sliderHours } from './heatmapData'

describe('heatmapFrames', () => {
  const response = {
    grid: [
      [40, -100],
      [40, -99.4],
      [40.5, -100],
    ] as [number, number][],
    hours: ['2026-12-03T21:00:00+00:00', '2026-12-03T22:00:00+00:00'],
    frames: [
      [0, 3, null],
      [4, 1, 2],
    ],
  }

  it('builds one point layer per hour with level keys and lon/lat order', () => {
    const { frames } = heatmapFrames(response)
    expect(frames).toHaveLength(2)
    expect(frames[1]?.features.map((f) => f.properties.level)).toEqual(['no_travel', 'moderate', 'high'])
    expect(frames[0]?.features[1]?.geometry.coordinates).toEqual([-99.4, 40])
  })

  it('leaves out points without a forecast instead of drawing them as Low', () => {
    expect(heatmapFrames(response).frames[0]?.features).toHaveLength(2)
  })

  it('reports the grid spacing', () => {
    expect(heatmapFrames(response).lonSpacingDeg).toBeCloseTo(0.6)
  })
})

describe('lonSpacing', () => {
  it('falls back to the 0.1 degree lattice for a single column', () => {
    expect(lonSpacing([[40, -100], [41, -100]])).toBe(0.1)
  })
})

describe('sliderHours', () => {
  it('runs 0..48 h from the full UTC hour of the departure', () => {
    const hours = sliderHours('2026-12-03T14:40:00-07:00')
    expect(hours).toHaveLength(SLIDER_HOURS)
    expect(hours[0]).toBe('2026-12-03T21:00:00.000Z')
    expect(hours[48]).toBe('2026-12-05T21:00:00.000Z')
  })
})

describe('hourIndex', () => {
  const hours = sliderHours('2026-12-03T21:00:00Z')

  it('picks the nearest hour', () => {
    expect(hourIndex(hours, '2026-12-03T21:29:00Z')).toBe(0)
    expect(hourIndex(hours, '2026-12-03T21:30:00Z')).toBe(1)
    expect(hourIndex(hours, '2026-12-04T16:10:00Z')).toBe(19)
  })

  it('is null outside the 48 h window', () => {
    expect(hourIndex(hours, '2026-12-05T21:29:00Z')).toBe(48)
    expect(hourIndex(hours, '2026-12-05T21:31:00Z')).toBeNull()
    expect(hourIndex(hours, '2026-12-03T20:00:00Z')).toBeNull()
  })
})
