export type RiskLevel = 'low' | 'moderate' | 'high' | 'severe' | 'no_travel'
export type Driver = 'wind' | 'rain' | 'snow' | 'load'
export type IntervalMiles = 10 | 25 | 50

/** A place picked from the suggestions: its coordinates skip geocoding on the server. */
export interface PickedPlace {
  label: string
  lat: number
  lon: number
}

/** Typed text (geocoded on the server) or a picked place. */
export type PlaceInput = string | PickedPlace

export interface PlaceSuggestion extends PickedPlace {
  name: string
  /** Two-letter code, e.g. "CO". */
  state: string | null
}

export interface PlanRequest {
  origin: PlaceInput
  destination: PlaceInput
  /** Wall-clock time at the origin, `YYYY-MM-DDTHH:MM`, no offset. */
  departure_local: string
  load_lbs: number
  interval_miles: IntervalMiles
}

export interface Checkpoint {
  lat: number
  lon: number
  mile: number
  eta: string
  /** All weather fields are null when the ETA is beyond the forecast horizon. */
  forecast_hour: string | null
  wind_mph: number | null
  gust_mph: number | null
  rain_in_hr: number | null
  snow_in_hr: number | null
  level: RiskLevel | null
  score: number | null
  drivers: Driver[]
}

export interface RiskSegment {
  start_index: number
  end_index: number
  level: RiskLevel | null
}

export interface RouteResult {
  id: string
  name: string
  synthetic: boolean
  geometry: { type: 'LineString'; coordinates: [number, number][] }
  risk_segments: RiskSegment[]
  distance_mi: number
  duration_s: number
  eta_arrival: string
  miles_per_level: Record<RiskLevel, number>
  unknown_miles: number
  unknown_checkpoints: number
  avg_risk: number | null
  blocked: boolean
  checkpoints: Checkpoint[]
}

export interface Place {
  query: string
  name: string
  lat: number
  lon: number
}

export interface PlanResponse {
  routes: RouteResult[]
  recommended_route_id: string
  fastest_route_id: string
  reasons: string[]
  warnings: string[]
  /** [west, south, east, north] */
  corridor_bbox: [number, number, number, number]
  origin: Place
  destination: Place
  departure_iso: string
  origin_timezone: string
  load_lbs: number
  interval_miles: IntervalMiles
}

export interface HeatmapRequest {
  /** [west, south, east, north] */
  bbox: [number, number, number, number]
  /** Any instant in the first hour; the server starts at that full UTC hour. */
  start_hour_utc: string
  load_lbs: number
}

export interface HeatmapResponse {
  /** [lat, lon] per grid point. */
  grid: [number, number][]
  /** 49 UTC hours, 0..48 h after the departure hour. */
  hours: string[]
  /** frames[hour][point]: risk score 0..4, null where there is no forecast. */
  frames: (number | null)[][]
}

export interface ApiErrorBody {
  error: string
  details?: Record<string, string[] | string>
}
