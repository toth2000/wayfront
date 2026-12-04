import type { PlanResponse } from '../api/types'
import { formatDateTime, mileDecimals } from '../utils/format'
import { RouteSummary } from './RouteSummary'

interface Props {
  plan: PlanResponse
  selectedRouteId: string | null
  onSelect: (id: string) => void
}

export function RouteList({ plan, selectedRouteId, onSelect }: Props) {
  const recommended = plan.routes.find((r) => r.id === plan.recommended_route_id)
  const zone = plan.origin_timezone
  const distanceDecimals = mileDecimals(plan.routes.map((r) => r.distance_mi))

  return (
    <section className="results" aria-labelledby="results-title">
      <h2 id="results-title" className="visually-hidden">
        Route options
      </h2>
      <p className="results__trip">
        {plan.routes.length} route{plan.routes.length === 1 ? '' : 's'} · leaving{' '}
        {formatDateTime(plan.departure_iso, zone)} · {plan.load_lbs.toLocaleString('en-US')} lb · checkpoints
        every {plan.interval_miles} mi
        <span className="muted"> · times at the origin ({zone})</span>
      </p>

      {recommended && (
        <div className="why">
          <h3>Why {recommended.name}</h3>
          <ul>
            {plan.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      )}

      {plan.warnings.length > 0 && (
        <ul className="notice notice--warning" aria-label="Warnings">
          {plan.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      <ul className="route-list">
        {plan.routes.map((route) => (
          <RouteSummary
            key={route.id}
            route={route}
            recommended={route.id === plan.recommended_route_id}
            fastest={route.id === plan.fastest_route_id}
            selected={route.id === selectedRouteId}
            timeZone={zone}
            distanceDecimals={distanceDecimals}
            onSelect={onSelect}
          />
        ))}
      </ul>
    </section>
  )
}
