import type { ExpressionSpecification, MapSourceDataEvent } from 'maplibre-gl'
import { useEffect, useMemo } from 'react'
import { type LayerProps, Layer, Marker, Source, useMap } from 'react-map-gl/maplibre'

import type { RouteResult } from '../api/types'
import type { HeatFrame, HeatmapFrames } from '../utils/heatmapData'
import { measureFrameSwitch, type TimelineStore, useTimeline } from '../utils/timeline'
import { truckPosition } from '../utils/truckPosition'

const SOURCE_ID = 'heatmap'
const EMPTY: HeatFrame = { type: 'FeatureCollection', features: [] }

// A geojson tile's buffer is clipped at 512 px (one tile), and a circle reaching past it is
// cut at the tile edge. Circles stop growing at this radius; deep zooms show separate dots.
const MAX_RADIUS_PX = 480
// A 512 px world: pixels per degree of longitude at zoom 0.
const PX_PER_DEG_Z0 = 512 / 360
// Radius relative to the grid step: neighbours overlap so blurred circles merge into a field.
const RADIUS_PER_STEP = 1

/**
 * Exact level colors, not density blending: a heatmap layer would add up neighbouring scores
 * into colors that do not match the legend. Low is faint so the riskier areas stand out.
 */
function heatLayer(levelColor: ExpressionSpecification, lonSpacingDeg: number, visible: boolean): LayerProps {
  const r0 = lonSpacingDeg * PX_PER_DEG_Z0 * RADIUS_PER_STEP
  const zoomAtMax = Math.log2(MAX_RADIUS_PX / r0)
  return {
    id: 'heatmap',
    type: 'circle',
    layout: { visibility: visible ? 'visible' : 'none' },
    paint: {
      'circle-color': levelColor,
      'circle-radius': ['interpolate', ['exponential', 2], ['zoom'], 0, r0, zoomAtMax, MAX_RADIUS_PX],
      'circle-blur': 1,
      'circle-opacity': ['match', ['get', 'level'], 'low', 0.18, 0.6],
    },
  }
}

interface Props {
  store: TimelineStore
  hours: readonly string[]
  heatmap: HeatmapFrames | undefined
  route: RouteResult | undefined
  levelColor: ExpressionSpecification
  /** The layer the heatmap is drawn under, so routes stay on top. */
  beforeId: string
}

/** The heatmap frame and the truck at the slider hour. Rendered inside the map. */
export function CorridorLayers({ store, hours, heatmap, route, levelColor, beforeId }: Props) {
  const { current: map } = useMap()
  const hour = useTimeline(store, (s) => s.hour)
  const showHeatmap = useTimeline(store, (s) => s.showHeatmap)

  const spacing = heatmap?.lonSpacingDeg ?? 0.1
  const layer = useMemo(() => heatLayer(levelColor, spacing, showHeatmap), [levelColor, spacing, showHeatmap])
  const frame = heatmap?.frames[hour] ?? EMPTY

  const instant = hours[hour]
  const truck = useMemo(
    () => (route && instant ? truckPosition(route, Date.parse(instant)) : null),
    [route, instant],
  )

  useEffect(() => {
    if (!import.meta.env.DEV || !map) return
    const raw = map.getMap()
    const onData = (event: MapSourceDataEvent): void => {
      if (event.sourceId !== SOURCE_ID || !event.isSourceLoaded) return
      measureFrameSwitch('heatmap-data')
      raw.once('render', () => measureFrameSwitch('heatmap-frame'))
    }
    raw.on('sourcedata', onData)
    return () => {
      raw.off('sourcedata', onData)
    }
  }, [map])

  return (
    <>
      <Source id={SOURCE_ID} type="geojson" data={frame} buffer={512}>
        <Layer {...layer} beforeId={beforeId} />
      </Source>
      {truck?.state === 'en_route' && (
        <Marker longitude={truck.lngLat[0]} latitude={truck.lngLat[1]} anchor="center">
          <div className="truck" title={`Truck at mile ${Math.round(truck.mile)}`} aria-hidden="true" />
        </Marker>
      )}
    </>
  )
}
