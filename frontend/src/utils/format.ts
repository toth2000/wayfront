const HOUR_MS = 3_600_000

export type MileDecimals = 0 | 1

/**
 * Whole miles, unless two of ``values`` would then read the same while differing (49.8 and
 * 50.2 are both "50 mi"), or a non-zero value would read as "0 mi". Then one decimal.
 */
export function mileDecimals(values: readonly number[]): MileDecimals {
  const seen = new Map<number, number>()
  for (const miles of values) {
    const tenths = Math.round(miles * 10)
    const whole = Math.round(miles)
    if (whole === 0 && tenths !== 0) return 1
    const other = seen.get(whole)
    if (other !== undefined && other !== tenths) return 1
    seen.set(whole, tenths)
  }
  return 0
}

export function formatMiles(miles: number, decimals: MileDecimals = 0): string {
  return `${miles.toLocaleString('en-US', { maximumFractionDigits: decimals, minimumFractionDigits: decimals })} mi`
}

/** "10:30 PM": wall-clock time only, for a label that already names the day and zone. */
export function formatClock(iso: string, timeZone: string): string {
  return formatter(timeZone, { hour: 'numeric', minute: '2-digit' }).format(new Date(iso))
}

export function formatDuration(seconds: number): string {
  const totalMinutes = Math.round(seconds / 60)
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  if (hours === 0) return `${minutes} min`
  return minutes === 0 ? `${hours} h` : `${hours} h ${minutes} min`
}

const formatters = new Map<string, Intl.DateTimeFormat>()

function formatter(timeZone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${timeZone}|${JSON.stringify(options)}`
  let f = formatters.get(key)
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', { timeZone, ...options })
    formatters.set(key, f)
  }
  return f
}

/** "Thu, 2:05 PM MST": weekday, time and zone abbreviation in ``timeZone``. */
export function formatTime(iso: string, timeZone: string): string {
  return formatter(timeZone, {
    weekday: 'short',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  }).format(new Date(iso))
}

/** "Thu, Dec 3, 2:00 PM MST" */
export function formatDateTime(iso: string, timeZone: string): string {
  return formatter(timeZone, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  }).format(new Date(iso))
}

/** "21:00 UTC": forecast hours are UTC hours. */
export function formatUtcHour(iso: string): string {
  return `${formatter('UTC', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(iso))} UTC`
}

/** The short zone name ("MST", "CDT") at an instant. */
export function zoneAbbreviation(iso: string, timeZone: string): string {
  const parts = formatter(timeZone, { timeZoneName: 'short' }).formatToParts(new Date(iso))
  return parts.find((p) => p.type === 'timeZoneName')?.value ?? timeZone
}

/** Wall-clock `YYYY-MM-DDTHH:MM` of an instant in ``timeZone``, as a datetime-local value. */
export function toLocalInput(instant: Date, timeZone: string): string {
  const parts = formatter(timeZone, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(instant)
  const get = (type: Intl.DateTimeFormatPartTypes): string => parts.find((p) => p.type === type)?.value ?? '00'
  return `${get('year')}-${get('month')}-${get('day')}T${get('hour')}:${get('minute')}`
}

/** The full hour ``hoursAfterNext`` hours after the next full hour, as wall time in ``timeZone``. */
export function upcomingHour(timeZone: string, hoursAfterNext: number, now: Date = new Date()): string {
  const nextHour = Math.floor(now.getTime() / HOUR_MS) * HOUR_MS + HOUR_MS
  return toLocalInput(new Date(nextHour + hoursAfterNext * HOUR_MS), timeZone)
}

const LOCAL_INPUT = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(:\d{2}(\.\d+)?)?$/

/** A datetime-local value trimmed to minutes, or null if it is not one. */
export function normalizeLocalInput(value: string): string | null {
  const match = LOCAL_INPUT.exec(value.trim())
  return match?.[1] ?? null
}
