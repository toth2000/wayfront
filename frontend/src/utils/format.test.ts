import { describe, expect, it } from 'vitest'

import {
  formatDateTime,
  formatDuration,
  formatMiles,
  formatTime,
  formatUtcHour,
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
    expect(formatMiles(38.04)).toBe('38.0 mi')
    expect(formatDuration(19.61 * 3600 * 1.1)).toBe('21 h 34 min')
    expect(formatDuration(45 * 60)).toBe('45 min')
    expect(formatDuration(7200)).toBe('2 h')
  })
})
