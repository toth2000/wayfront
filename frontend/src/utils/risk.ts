import type { Driver, RiskLevel } from '../api/types'

export const LEVELS: readonly RiskLevel[] = ['low', 'moderate', 'high', 'severe', 'no_travel']

export const LEVEL_LABEL: Record<RiskLevel, string> = {
  low: 'Low',
  moderate: 'Moderate',
  high: 'High',
  severe: 'Severe',
  no_travel: 'No Travel',
}

// A traffic-light ramp ending in purple, so No Travel reads as distinct from Severe and not as
// "more red". All of them are dark or saturated enough to show on the light basemap.
export const LEVEL_COLOR: Record<RiskLevel, string> = {
  low: '#2f9e5b',
  moderate: '#e3b505',
  high: '#ef7d1a',
  severe: '#d7302c',
  no_travel: '#6d28a8',
}

export const UNKNOWN_COLOR = '#9aa3ae'
export const UNKNOWN_LABEL = 'No forecast'

export function levelColor(level: RiskLevel | null): string {
  return level === null ? UNKNOWN_COLOR : LEVEL_COLOR[level]
}

/** Dark text on the light badges (Moderate, High), white on the rest. */
export function levelTextColor(level: RiskLevel | null): string {
  return level === 'moderate' || level === 'high' ? '#1f2937' : '#ffffff'
}

export function levelLabel(level: RiskLevel | null): string {
  return level === null ? UNKNOWN_LABEL : LEVEL_LABEL[level]
}

/** The level word nearest a distance-weighted average score (0 Low .. 4 No Travel). */
export function nearestLevel(avg: number): RiskLevel {
  const index = Math.min(LEVELS.length - 1, Math.max(0, Math.round(avg)))
  return LEVELS[index] ?? 'low'
}

export const DRIVER_LABEL: Record<Driver, string> = {
  wind: 'Wind',
  rain: 'Rain',
  snow: 'Snow',
  load: 'Load',
}

/** One sentence on what set a checkpoint's level, mirroring the backend's load rules. */
export function describeDrivers(level: RiskLevel | null, drivers: readonly Driver[], wind: number | null): string {
  if (level === null) return 'No forecast: the ETA is beyond the forecast horizon.'
  if (drivers.length === 0) return 'All conditions are below the Moderate thresholds.'
  const label = LEVEL_LABEL[level]
  if (drivers.includes('load')) {
    const limit = level === 'no_travel' ? '30,000' : '40,000'
    const others = drivers.filter((d) => d !== 'load' && d !== 'wind')
    const also = others.length ? ` ${others.map((d) => DRIVER_LABEL[d]).join(' and ')} also reach ${label}.` : ''
    return `Wind ${wind === null ? '' : `${Math.round(wind)} mph `}with a load over ${limit} lb raises this to ${label}.${also}`
  }
  const names = drivers.map((d) => DRIVER_LABEL[d])
  const joined = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0]
  return `${joined} ${names.length > 1 ? 'set' : 'sets'} the level to ${label}.`
}
