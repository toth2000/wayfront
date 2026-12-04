import { describe, expect, it } from 'vitest'

import {
  formatClock,
  formatDateTime,
  formatDuration,
  formatMiles,
  formatTime,
  formatUtcHour,
  mileDecimals,
  normalizeLocalInput,
  toLocalInput,
  upcomingHour,
} from './format'

describe('times are shown in the origin zone', () => {
  const recorded = '2026-12-03T21:00:00+00:00'

  it('labels a time with its zone abbreviation', () => {
    expect(formatTime(recorded, 'America/Denver')).toBe('Thu, 2:00 PM MST')
    expect(formatTime(recorded, 'America/Chicago')).toBe('Thu, 3:00 PM CST')
    expect(formatDateTime(recorded, 'America/Denver')).toBe('Thu, Dec 3, 2:00 PM MST')
  })

  it('switches abbreviation across a DST change', () => {
    expect(formatTime('2027-03-14T10:00:00Z', 'America/Denver')).toBe('Sun, 4:00 AM MDT')
    expect(formatTime('2027-03-14T08:00:00Z', 'America/Denver')).toBe('Sun, 1:00 AM MST')
  })

  it('gives the forecast hour in UTC', () => {
    expect(formatUtcHour('2026-12-03T21:00:00-07:00')).toBe('04:00 UTC')
  })
})

describe('datetime-local values', () => {
  it('converts an instant to wall time in a zone', () => {
    expect(toLocalInput(new Date('2026-12-03T21:00:00Z'), 'America/Denver')).toBe('2026-12-03T14:00')
    expect(toLocalInput(new Date('2026-12-04T05:30:00Z'), 'America/Chicago')).toBe('2026-12-03T23:30')
  })

  it('picks the hour after the next full hour', () => {
    const now = new Date('2026-12-04T18:20:00Z') // 11:20 MST
    expect(upcomingHour('America/Denver', 1, now)).toBe('2026-12-04T13:00')
    expect(upcomingHour('America/Denver', 0, new Date('2026-12-04T18:00:00Z'))).toBe('2026-12-04T12:00')
  })

  it('accepts minutes or seconds and rejects anything else', () => {
    expect(normalizeLocalInput('2026-12-03T14:00')).toBe('2026-12-03T14:00')
    expect(normalizeLocalInput('2026-12-03T14:00:00')).toBe('2026-12-03T14:00')
    expect(normalizeLocalInput('2026-12-03T14:00-07:00')).toBeNull()
    expect(normalizeLocalInput('tomorrow')).toBeNull()
  })
})

describe('numbers', () => {
  it('formats miles and durations', () => {
    expect(formatMiles(1005.4)).toBe('1,005 mi')
    expect(formatMiles(50)).toBe('50 mi')
    expect(formatMiles(38.04, 1)).toBe('38.0 mi')
    expect(formatDuration(19.61 * 3600 * 1.1)).toBe('21 h 34 min')
    expect(formatDuration(45 * 60)).toBe('45 min')
    expect(formatDuration(7200)).toBe('2 h')
  })
})

describe('mile precision', () => {
  it('uses whole miles when every value reads differently', () => {
    expect(mileDecimals([50, 779.4, 150])).toBe(0)
    expect(mileDecimals([929.4, 1029.2, 1012.8])).toBe(0)
  })

  it('adds a decimal when two different values would read the same', () => {
    expect(mileDecimals([49.8, 50.2])).toBe(1)
    expect(mileDecimals([929.4, 929.2])).toBe(1)
  })

  it('keeps whole miles for values that are really equal', () => {
    expect(mileDecimals([150, 150.01])).toBe(0)
    expect(mileDecimals([])).toBe(0)
  })

  it('never shows a non-zero value as 0 mi', () => {
    expect(mileDecimals([0.3])).toBe(1)
    expect(mileDecimals([0])).toBe(0)
  })
})

describe('clock time', () => {
  it('gives only the wall-clock time in the zone', () => {
    expect(formatClock('2026-12-04T04:30:00Z', 'America/Chicago')).toBe('10:30 PM')
  })
})
