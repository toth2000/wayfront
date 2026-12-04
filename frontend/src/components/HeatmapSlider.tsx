import { type CSSProperties, useEffect, useMemo, useState } from 'react'

import type { ApiError } from '../api/client'
import type { RouteResult } from '../api/types'
import { formatClock, formatTime } from '../utils/format'
import { hourIndex } from '../utils/heatmapData'
import type { PendingRetry } from '../utils/heatmapRetry'
import { type TimelineStore, useTimeline } from '../utils/timeline'
import { truckPosition } from '../utils/truckPosition'

const PLAY_STEP_MS = 500

export interface HeatmapStatus {
  loading: boolean
  error: ApiError | null
  /** An automatic retry is waiting because the weather provider is rate-limiting. */
  pendingRetry: PendingRetry | null
  retry: () => void
}

interface Props {
  store: TimelineStore
  hours: readonly string[]
  departureIso: string
  route: RouteResult | undefined
  timeZone: string
  heatmap: HeatmapStatus
}

function truckLabel(route: RouteResult | undefined, instant: string | undefined): string {
  if (!route || !instant) return ''
  const truck = truckPosition(route, Date.parse(instant))
  if (truck.state === 'before') return 'Before departure'
  if (truck.state === 'arrived') return 'Arrived'
  return `Truck near mile ${Math.round(truck.mile)}`
}

/** Seconds left on one retry wait; remount it (key) for the next wait. */
function RetryCountdown({ delayMs, onRetry }: { delayMs: number; onRetry: () => void }) {
  const [left, setLeft] = useState(Math.ceil(delayMs / 1000))

  useEffect(() => {
    const due = Date.now() + delayMs
    const timer = window.setInterval(() => {
      setLeft(Math.max(0, Math.ceil((due - Date.now()) / 1000)))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [delayMs])

  return (
    <span className="timeline__error">
      Weather provider is rate-limiting; {left > 0 ? `retrying in ${left} s…` : 'retrying now…'}{' '}
      <button type="button" className="link-button" onClick={onRetry}>
        Retry
      </button>
    </span>
  )
}

export function HeatmapSlider({ store, hours, departureIso, route, timeZone, heatmap }: Props) {
  const hour = useTimeline(store, (s) => s.hour)
  const showHeatmap = useTimeline(store, (s) => s.showHeatmap)
  const [playing, setPlaying] = useState(false)
  const last = hours.length - 1

  const departIndex = useMemo(() => hourIndex(hours, departureIso), [hours, departureIso])
  const arriveIndex = useMemo(() => (route ? hourIndex(hours, route.eta_arrival) : null), [hours, route])

  useEffect(() => {
    if (!playing) return
    const timer = window.setInterval(() => {
      const next = store.getState().hour + 1
      if (next >= last) setPlaying(false)
      store.requestHour(Math.min(next, last))
    }, PLAY_STEP_MS)
    return () => window.clearInterval(timer)
  }, [playing, store, last])

  const togglePlay = (): void => {
    if (!playing && store.getState().hour >= last) store.requestHour(0)
    setPlaying(!playing)
  }

  const instant = hours[hour]
  const timeLabel = instant ? formatTime(instant, timeZone) : ''
  // The slider moves in whole hours from the departure hour; when the truck leaves mid-hour,
  // say so, or "10:00 PM" next to a 10:30 PM departure looks like a mismatch.
  const departsMidHour = instant !== undefined && hour === departIndex && Date.parse(instant) !== Date.parse(departureIso)
  const departLabel = departsMidHour ? `departs ${formatClock(departureIso, timeZone)}` : ''

  return (
    <section className="timeline" aria-label="Forecast time">
      <div className="timeline__row">
        <button
          type="button"
          className="timeline__play"
          onClick={togglePlay}
          aria-label={playing ? 'Pause' : 'Play forecast'}
          title={playing ? 'Pause' : 'Play'}
        >
          {playing ? '❚❚' : '▶'}
        </button>
        <p className="timeline__label" aria-live="polite">
          <strong>{timeLabel}</strong>
          {departLabel && <span> · {departLabel}</span>}
          <span className="muted"> · +{hour} h</span>
          <span className="timeline__truck"> · {truckLabel(route, instant)}</span>
        </p>
        <label className="timeline__toggle">
          <input
            type="checkbox"
            checked={showHeatmap}
            onChange={(e) => store.setShowHeatmap(e.target.checked)}
          />
          Heatmap
        </label>
      </div>

      <div className="timeline__track">
        <input
          type="range"
          min={0}
          max={last}
          step={1}
          value={hour}
          aria-label="Hours after departure"
          aria-valuetext={`${timeLabel}, ${hour} hours after the departure hour${departLabel ? `, ${departLabel}` : ''}`}
          onChange={(e) => {
            setPlaying(false)
            store.requestHour(Number(e.target.value))
          }}
        />
        <div className="timeline__marks" aria-hidden="true">
          {departIndex !== null && (
            <span className="timeline__mark timeline__mark--depart" style={{ '--at': departIndex / last } as CSSProperties}>
              Depart
            </span>
          )}
          {arriveIndex !== null && (
            <span className="timeline__mark timeline__mark--arrive" style={{ '--at': arriveIndex / last } as CSSProperties}>
              Arrive
            </span>
          )}
        </div>
      </div>

      <p className="timeline__status">
        {heatmap.loading && 'Loading the weather heatmap…'}
        {heatmap.pendingRetry && (
          <RetryCountdown key={heatmap.pendingRetry.attempt} delayMs={heatmap.pendingRetry.delayMs} onRetry={heatmap.retry} />
        )}
        {heatmap.error && (
          <span className="timeline__error">
            Heatmap unavailable: {heatmap.error.message}{' '}
            <button type="button" className="link-button" onClick={heatmap.retry}>
              Try again
            </button>
          </span>
        )}
        {!heatmap.loading && !heatmap.error && arriveIndex === null && route && 'Arrival is beyond the 48 h slider.'}
      </p>
    </section>
  )
}
