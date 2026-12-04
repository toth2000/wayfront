import type { RouteResult } from '../api/types'
import { formatDateTime, formatDuration, formatMiles, type MileDecimals, mileDecimals } from '../utils/format'
import { LEVEL_COLOR, LEVEL_LABEL, LEVELS, levelTextColor, nearestLevel, UNKNOWN_LABEL } from '../utils/risk'

interface Props {
  route: RouteResult
  recommended: boolean
  fastest: boolean
  selected: boolean
  timeZone: string
  /** Shared by every card, so distances that differ never read the same. */
  distanceDecimals: MileDecimals
  onSelect: (id: string) => void
}

function RiskBar({ route }: { route: RouteResult }) {
  const total = route.distance_mi || 1
  const parts = [
    ...LEVELS.map((level) => ({
      key: level,
      label: LEVEL_LABEL[level],
      miles: route.miles_per_level[level],
      color: LEVEL_COLOR[level],
    })),
    { key: 'unknown', label: UNKNOWN_LABEL, miles: route.unknown_miles, color: undefined },
  ].filter((p) => p.miles > 0.05)
  const decimals = mileDecimals(parts.map((p) => p.miles))

  return (
    <div className="risk-bar-wrap">
      <div className="risk-bar" role="img" aria-label={parts.map((p) => `${p.label} ${formatMiles(p.miles, decimals)}`).join(', ')}>
        {parts.map((p) => (
          <span
            key={p.key}
            className={p.color ? 'risk-bar__part' : 'risk-bar__part risk-bar__part--unknown'}
            style={{ width: `${(p.miles / total) * 100}%`, background: p.color }}
            title={`${p.label}: ${formatMiles(p.miles, decimals)}`}
          />
        ))}
      </div>
      <ul className="risk-bar__key">
        {parts.map((p) => (
          <li key={p.key}>
            <span className={p.color ? 'swatch' : 'swatch swatch--unknown'} style={{ background: p.color }} />
            {p.label} {formatMiles(p.miles, decimals)}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function RouteSummary({ route, recommended, fastest, selected, timeZone, distanceDecimals, onSelect }: Props) {
  const avgLevel = route.avg_risk === null ? null : nearestLevel(route.avg_risk)
  const classes = ['route-card', selected && 'is-selected', route.blocked && 'is-blocked'].filter(Boolean).join(' ')

  return (
    <li className={classes}>
      {/* A div, not a button: the card holds headings and lists, which a button may not contain. */}
      <div
        role="button"
        tabIndex={0}
        className="route-card__button"
        aria-pressed={selected}
        onClick={() => onSelect(route.id)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            onSelect(route.id)
          }
        }}
      >
        <div className="route-card__head">
          <h3>{route.name}</h3>
          <div className="badges">
            {recommended && <span className="badge badge--recommended">Recommended</span>}
            {fastest && <span className="badge badge--fastest">Fastest</span>}
            {route.blocked && (
              <span className="badge badge--blocked" title="At least one checkpoint is No Travel">
                Blocked
              </span>
            )}
            {route.synthetic && (
              <span
                className="badge badge--detour"
                title="Found by routing through a detour waypoint, because the routing service returned fewer than 3 alternatives"
              >
                Detour
              </span>
            )}
          </div>
        </div>

        <dl className="route-card__stats">
          <div>
            <dt>Distance</dt>
            <dd>{formatMiles(route.distance_mi, distanceDecimals)}</dd>
          </div>
          <div>
            <dt>Drive time</dt>
            <dd>{formatDuration(route.duration_s)}</dd>
          </div>
          <div>
            <dt>Arrives</dt>
            <dd>{formatDateTime(route.eta_arrival, timeZone)}</dd>
          </div>
          <div>
            <dt>Avg risk</dt>
            <dd>
              {route.avg_risk === null || avgLevel === null ? (
                'n/a'
              ) : (
                <>
                  {route.avg_risk.toFixed(2)}{' '}
                  <span
                    className="level-chip"
                    style={{ background: LEVEL_COLOR[avgLevel], color: levelTextColor(avgLevel) }}
                  >
                    ≈ {LEVEL_LABEL[avgLevel]}
                  </span>
                </>
              )}
            </dd>
          </div>
        </dl>

        <RiskBar route={route} />

        {route.unknown_checkpoints > 0 && (
          <p className="route-card__note">
            {route.unknown_checkpoints} checkpoint{route.unknown_checkpoints === 1 ? '' : 's'} beyond the forecast
            horizon; {formatMiles(route.unknown_miles, mileDecimals([route.unknown_miles]))} counted as unknown, never as Low.
          </p>
        )}
      </div>
    </li>
  )
}
