import { lazy, Suspense, useState } from 'react'

import type { PlanResponse } from './api/types'
import { MapErrorBoundary } from './components/MapErrorBoundary'
import { RouteList } from './components/RouteList'
import { TripForm } from './components/TripForm'
import { WeatherAttribution } from './components/WeatherAttribution'
import { useHeatmap } from './hooks/useHeatmap'
import { useTripPlan } from './hooks/useTripPlan'

// MapLibre is most of the JavaScript; loading it separately lets the form appear at once.
const RouteMap = lazy(() => import('./components/RouteMap'))

export default function App() {
  const planMutation = useTripPlan()
  const [plan, setPlan] = useState<PlanResponse | null>(null)
  // Needs the plan's corridor, so it starts the moment the plan arrives; the routes show meanwhile.
  const heatmap = useHeatmap(plan)
  // The chosen route belongs to the plan it was chosen on; a new plan starts on its recommendation.
  const [choice, setChoice] = useState<{ plan: PlanResponse; routeId: string } | null>(null)

  const selectedRouteId = plan && choice?.plan === plan ? choice.routeId : (plan?.recommended_route_id ?? null)
  const selectRoute = (routeId: string): void => {
    if (plan) setChoice({ plan, routeId })
  }

  return (
    <div className="app">
      <header className="app-header">
        <h1>Haulcast</h1>
        <p className="tagline">Weather-aware truck routing</p>
      </header>

      <main className="app-main">
        <div className="map-pane">
          <MapErrorBoundary>
            <Suspense fallback={<div className="map-fallback">Loading map…</div>}>
              <RouteMap plan={plan} selectedRouteId={selectedRouteId} onSelectRoute={selectRoute} heatmap={heatmap} />
            </Suspense>
          </MapErrorBoundary>
        </div>

        <aside className="panel" aria-label="Trip planner">
          <TripForm
            pending={planMutation.isPending}
            error={planMutation.error}
            onSubmit={(request) => planMutation.mutate(request, { onSuccess: setPlan })}
          />

          <div className={planMutation.isPending ? 'panel__results is-stale' : 'panel__results'}>
            {plan ? (
              <RouteList plan={plan} selectedRouteId={selectedRouteId} onSelect={selectRoute} />
            ) : (
              <p className="hint">
                Enter a trip to compare up to three routes. Each one is scored for wind, rain and snow at the time the
                truck reaches every checkpoint.
              </p>
            )}
          </div>

          <footer className="panel__footer">
            <WeatherAttribution />
          </footer>
        </aside>
      </main>
    </div>
  )
}
