import 'maplibre-gl/dist/maplibre-gl.css'

import type { ExpressionSpecification } from 'maplibre-gl'
// MapLibre builds its worker's URL at runtime, which bundlers cannot follow; hand it the
// bundled file's URL instead so the worker is emitted and found in production.
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Map, {
  type LayerProps,
  Layer,
  type MapLayerMouseEvent,
  type MapRef,
  Marker,
  NavigationControl,
  Popup,
  Source,
} from 'react-map-gl/maplibre'

import type { ApiError } from '../api/client'
import type { PlanResponse } from '../api/types'
import type { HeatmapFrames } from '../utils/heatmapData'
import { sliderHours } from '../utils/heatmapData'
import { pendingHeatmapRetry } from '../utils/heatmapRetry'
import { checkpointFeatures, riskSegmentFeatures, routeFeatures, routesBounds } from '../utils/mapData'
import { LEVEL_COLOR, UNKNOWN_COLOR } from '../utils/risk'
import { TimelineStore } from '../utils/timeline'
import { CheckpointPopup } from './CheckpointPopup'
import { CorridorLayers } from './CorridorLayers'
import { HeatmapSlider, type HeatmapStatus } from './HeatmapSlider'
import { Legend } from './Legend'

const MAP_STYLE = 'https://tiles.openfreemap.org/styles/positron'
const INITIAL_VIEW = { longitude: -96.5, latitude: 39.3, zoom: 3.4 }

const SELECTED_CASING = '#1f2937'
const MUTED_ROUTE = '#8792a2'

const levelColor: ExpressionSpecification = [
  'match',
  ['get', 'level'],
  'low', LEVEL_COLOR.low,
  'moderate', LEVEL_COLOR.moderate,
  'high', LEVEL_COLOR.high,
  'severe', LEVEL_COLOR.severe,
  'no_travel', LEVEL_COLOR.no_travel,
  UNKNOWN_COLOR,
]

// A wide invisible line makes the thin routes easy to click and tap.
const routeHitLayer: LayerProps = {
  id: 'route-hit',
  type: 'line',
  paint: { 'line-color': '#000', 'line-opacity': 0, 'line-width': 16 },
  layout: { 'line-cap': 'round', 'line-join': 'round' },
}

const mutedRouteLayer: LayerProps = {
  id: 'route-muted',
  type: 'line',
  filter: ['!', ['get', 'selected']],
  paint: { 'line-color': MUTED_ROUTE, 'line-width': 4, 'line-opacity': 0.75 },
  layout: { 'line-cap': 'round', 'line-join': 'round' },
}

const selectedCasingLayer: LayerProps = {
  id: 'route-selected-casing',
  type: 'line',
  paint: { 'line-color': SELECTED_CASING, 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 7, 10, 11] },
  layout: { 'line-cap': 'round', 'line-join': 'round' },
}

const selectedRiskLayer: LayerProps = {
  id: 'route-selected-risk',
  type: 'line',
  paint: { 'line-color': levelColor, 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 4, 10, 7] },
  layout: { 'line-cap': 'round', 'line-join': 'round' },
}

// GPU circles rather than DOM markers: a 10 mi spacing puts 100+ checkpoints on a route.
const checkpointLayer: LayerProps = {
  id: 'checkpoints',
  type: 'circle',
  paint: {
    'circle-color': levelColor,
    // Small at continental zoom so the risk-colored line stays visible between dense checkpoints.
    'circle-radius': ['interpolate', ['linear'], ['zoom'], 3, 2.5, 6, 4, 10, 7],
    'circle-stroke-color': '#ffffff',
    'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 3, 0.75, 8, 1.5],
  },
}

const INTERACTIVE_LAYERS = ['checkpoints', 'route-hit']

export interface HeatmapQuery {
  data: HeatmapFrames | undefined
  isFetching: boolean
  error: ApiError | null
  failureCount: number
  failureReason: ApiError | null
  refetch: () => unknown
}

interface Props {
  plan: PlanResponse | null
  selectedRouteId: string | null
  onSelectRoute: (id: string) => void
  heatmap: HeatmapQuery
}

export default function RouteMap({ plan, selectedRouteId, onSelectRoute, heatmap }: Props) {
  const mapRef = useRef<MapRef>(null)
  const [mapLoaded, setMapLoaded] = useState(false)
  const [hovering, setHovering] = useState(false)
  // Tied to the plan and route it was opened on, so it closes by itself when either changes.
  const [popup, setPopup] = useState<{ plan: PlanResponse; routeId: string; index: number } | null>(null)

  const routes = useMemo(() => plan?.routes ?? [], [plan])
  const selected = routes.find((r) => r.id === selectedRouteId)

  const routeData = useMemo(() => routeFeatures(routes, selectedRouteId), [routes, selectedRouteId])
  const segmentData = useMemo(() => riskSegmentFeatures(selected), [selected])
  const checkpointData = useMemo(() => checkpointFeatures(selected), [selected])

  // A new plan starts the slider again at its departure hour.
  const timeline = useMemo(() => (plan ? new TimelineStore() : null), [plan])
  useEffect(() => () => timeline?.dispose(), [timeline])
  const hours = useMemo(() => (plan ? sliderHours(plan.departure_iso) : []), [plan])
  const retryHeatmap = heatmap.refetch
  const pendingRetry = pendingHeatmapRetry(heatmap.isFetching, heatmap.failureCount, heatmap.failureReason)
  const retryAttempt = pendingRetry?.attempt
  const retryDelayMs = pendingRetry?.delayMs
  const heatmapStatus = useMemo<HeatmapStatus>(
    () => ({
      loading: heatmap.isFetching && retryAttempt === undefined,
      error: heatmap.isFetching ? null : heatmap.error,
      pendingRetry: retryAttempt === undefined || retryDelayMs === undefined ? null : { attempt: retryAttempt, delayMs: retryDelayMs },
      retry: () => void retryHeatmap(),
    }),
    [heatmap.isFetching, heatmap.error, retryAttempt, retryDelayMs, retryHeatmap],
  )

  useEffect(() => {
    const map = mapRef.current
    const bounds = routesBounds(routes)
    if (!map || !mapLoaded || !bounds) return
    const narrow = map.getContainer().clientWidth < 600
    map.fitBounds(bounds, { padding: narrow ? 32 : { top: 60, bottom: 60, left: 60, right: 60 }, duration: 700 })
  }, [routes, mapLoaded])

  const handleClick = useCallback(
    (event: MapLayerMouseEvent) => {
      const feature = event.features?.[0]
      if (!feature) {
        setPopup(null)
      } else if (feature.layer.id === 'checkpoints' && plan && selectedRouteId) {
        setPopup({ plan, routeId: selectedRouteId, index: Number(feature.properties.index) })
      } else if (feature.layer.id === 'route-hit') {
        onSelectRoute(String(feature.properties.id))
      }
    },
    [onSelectRoute, plan, selectedRouteId],
  )

  const popupCheckpoint =
    popup && popup.plan === plan && popup.routeId === selectedRouteId ? selected?.checkpoints[popup.index] : undefined

  return (
    <div className="map-wrap">
      <Map
        ref={mapRef}
        initialViewState={INITIAL_VIEW}
        mapStyle={MAP_STYLE}
        workerUrl={workerUrl}
        interactiveLayerIds={INTERACTIVE_LAYERS}
        onClick={handleClick}
        onMouseEnter={() => setHovering(true)}
        onMouseLeave={() => setHovering(false)}
        onLoad={() => setMapLoaded(true)}
        cursor={hovering ? 'pointer' : 'grab'}
        attributionControl={{ compact: true }}
        style={{ position: 'absolute', inset: 0 }}
      >
        <NavigationControl position="top-left" showCompass={false} />

        <Source id="routes" type="geojson" data={routeData}>
          <Layer {...routeHitLayer} />
          <Layer {...mutedRouteLayer} />
        </Source>
        <Source id="selected-route" type="geojson" data={segmentData}>
          <Layer {...selectedCasingLayer} />
          <Layer {...selectedRiskLayer} />
        </Source>
        <Source id="checkpoints" type="geojson" data={checkpointData}>
          <Layer {...checkpointLayer} />
        </Source>

        {timeline && (
          <CorridorLayers
            store={timeline}
            hours={hours}
            heatmap={heatmap.data}
            route={selected}
            levelColor={levelColor}
            beforeId={routeHitLayer.id ?? 'route-hit'}
          />
        )}

        {plan && (
          <>
            <Marker longitude={plan.origin.lon} latitude={plan.origin.lat} anchor="bottom">
              <div className="pin pin--start" title={plan.origin.name}>Start</div>
            </Marker>
            <Marker longitude={plan.destination.lon} latitude={plan.destination.lat} anchor="bottom">
              <div className="pin pin--end" title={plan.destination.name}>End</div>
            </Marker>
          </>
        )}

        {plan && popupCheckpoint && (
          <Popup
            longitude={popupCheckpoint.lon}
            latitude={popupCheckpoint.lat}
            anchor="bottom"
            offset={10}
            maxWidth="300px"
            onClose={() => setPopup(null)}
            closeOnClick={false}
          >
            <CheckpointPopup checkpoint={popupCheckpoint} timeZone={plan.origin_timezone} />
          </Popup>
        )}
      </Map>
      <Legend />
      {plan && timeline && (
        <HeatmapSlider
          store={timeline}
          hours={hours}
          departureIso={plan.departure_iso}
          route={selected}
          timeZone={plan.origin_timezone}
          heatmap={heatmapStatus}
        />
      )}
    </div>
  )
}
