import type { IntervalMiles, PickedPlace, PlaceInput, PlanRequest } from '../api/types'
import { normalizeLocalInput } from './format'

export const INTERVALS: readonly IntervalMiles[] = [10, 25, 50]
export const LEGAL_GROSS_LIMIT_LBS = 80_000

export interface TripFormValues {
  origin: string
  /** The suggestion picked for ``origin``, if its text has not been edited since. */
  originPick: PickedPlace | null
  destination: string
  destinationPick: PickedPlace | null
  departureLocal: string
  loadLbs: string
  intervalMiles: IntervalMiles
}

export type TripField = 'origin' | 'destination' | 'departureLocal' | 'loadLbs' | 'intervalMiles'
export type FieldMessages = Partial<Record<TripField, string>>

export interface TripValidation {
  errors: FieldMessages
  warnings: FieldMessages
  request: PlanRequest | null
}

/** Request field names as the API reports them, mapped to form fields. */
export const API_FIELD: Record<string, TripField> = {
  origin: 'origin',
  destination: 'destination',
  departure_local: 'departureLocal',
  departure_iso: 'departureLocal',
  load_lbs: 'loadLbs',
  interval_miles: 'intervalMiles',
}

/** The picked place while the field still shows its label; otherwise the text, to geocode. */
export function placeInput(text: string, pick: PickedPlace | null): PlaceInput {
  const trimmed = text.trim()
  return pick && pick.label === trimmed ? { label: pick.label, lat: pick.lat, lon: pick.lon } : trimmed
}

function sameQuery(a: string, b: string): boolean {
  const norm = (s: string): string => s.split(/\s+/).filter(Boolean).join(' ').toLowerCase()
  return norm(a) === norm(b)
}

/**
 * Checks what can be checked without the server. The departure window (now to 7 days ahead)
 * depends on the origin's time zone, which only the server knows after geocoding.
 */
export function validateTrip(values: TripFormValues): TripValidation {
  const errors: FieldMessages = {}
  const warnings: FieldMessages = {}

  const origin = values.origin.trim()
  const destination = values.destination.trim()
  if (!origin) errors.origin = 'Enter a starting place, e.g. "Denver, CO".'
  if (!destination) errors.destination = 'Enter a destination, e.g. "Chicago, IL".'
  if (origin && destination && sameQuery(origin, destination)) {
    errors.destination = 'Destination must be different from the origin.'
  }

  const departure = normalizeLocalInput(values.departureLocal)
  if (!values.departureLocal.trim()) errors.departureLocal = 'Choose a departure date and time.'
  else if (!departure) errors.departureLocal = 'Use a date and time like 2026-12-04 14:00.'

  const load = Number(values.loadLbs.trim())
  if (!values.loadLbs.trim()) errors.loadLbs = 'Enter the load weight in pounds.'
  else if (!Number.isFinite(load) || load <= 0) errors.loadLbs = 'Load must be a positive number of pounds.'
  else if (load > LEGAL_GROSS_LIMIT_LBS) {
    warnings.loadLbs = `Over the ${LEGAL_GROSS_LIMIT_LBS.toLocaleString('en-US')} lb US federal gross limit; routes are scored as entered.`
  }

  if (!INTERVALS.includes(values.intervalMiles)) errors.intervalMiles = 'Choose 10, 25 or 50 miles.'

  const request =
    Object.keys(errors).length === 0 && departure
      ? {
          origin: placeInput(origin, values.originPick),
          destination: placeInput(destination, values.destinationPick),
          departure_local: departure,
          load_lbs: load,
          interval_miles: values.intervalMiles,
        }
      : null
  return { errors, warnings, request }
}
