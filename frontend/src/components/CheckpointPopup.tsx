import type { Checkpoint, Driver } from '../api/types'
import { formatDateTime, formatTime, formatUtcHour } from '../utils/format'
import { describeDrivers, levelColor, levelLabel, levelTextColor } from '../utils/risk'

interface Props {
  checkpoint: Checkpoint
  timeZone: string
}

interface Row {
  label: string
  value: string
  driver?: Driver
  note?: string
}

function amount(value: number | null, unit: string, digits: number): string {
  return value === null ? '—' : `${value.toFixed(digits)} ${unit}`
}

export function CheckpointPopup({ checkpoint: c, timeZone }: Props) {
  const rows: Row[] = [
    { label: 'Wind', value: amount(c.wind_mph, 'mph', 0), driver: 'wind' },
    { label: 'Gusts', value: amount(c.gust_mph, 'mph', 0), note: 'info only' },
    { label: 'Rain', value: amount(c.rain_in_hr, 'in/hr', 2), driver: 'rain' },
    { label: 'Snow', value: amount(c.snow_in_hr, 'in/hr', 2), driver: 'snow' },
  ]

  return (
    <div className="cp-popup">
      <div className="cp-popup__head">
        <span className="level-badge" style={{ background: levelColor(c.level), color: levelTextColor(c.level) }}>
          {levelLabel(c.level)}
        </span>
        <span className="cp-popup__mile">Mile {c.mile.toLocaleString('en-US', { maximumFractionDigits: 1 })}</span>
      </div>

      <dl className="cp-popup__times">
        <dt>ETA</dt>
        <dd>{formatDateTime(c.eta, timeZone)}</dd>
        <dt>Forecast</dt>
        <dd>
          {c.forecast_hour
            ? `${formatTime(c.forecast_hour, timeZone)} (${formatUtcHour(c.forecast_hour)})`
            : 'Beyond the forecast horizon'}
        </dd>
      </dl>

      {c.level !== null && (
        <table className="cp-popup__weather">
          <tbody>
            {rows.map((row) => {
              const drives = row.driver !== undefined && c.drivers.includes(row.driver)
              return (
                <tr key={row.label} className={drives ? 'is-driver' : undefined}>
                  <th scope="row">{row.label}</th>
                  <td>
                    {row.value}
                    {row.note && <span className="muted"> ({row.note})</span>}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}

      <p className="cp-popup__why">{describeDrivers(c.level, c.drivers, c.wind_mph)}</p>
    </div>
  )
}
