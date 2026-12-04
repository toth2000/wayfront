import type { PickedPlace } from '../api/types'
import { upcomingHour } from './format'
import type { TripFormValues } from './validation'

// The points the recorded offline responses were made with, so the picked form of the trip
// plans offline too.
const ORIGIN: PickedPlace = { label: 'Denver, CO', lat: 39.7392364, lon: -104.984862 }
const DESTINATION: PickedPlace = { label: 'Chicago, IL', lat: 41.8755616, lon: -87.6244212 }
const ORIGIN_TIME_ZONE = 'America/Denver'

const picked = { origin: ORIGIN.label, originPick: ORIGIN, destination: DESTINATION.label, destinationPick: DESTINATION }

/** A long trip across several weather systems, leaving an hour after the next full hour. */
export function exampleTrip(now: Date = new Date()): TripFormValues {
  return {
    ...picked,
    departureLocal: upcomingHour(ORIGIN_TIME_ZONE, 1, now),
    loadLbs: '35000',
    intervalMiles: 50,
  }
}

/**
 * The trip whose API responses are recorded for offline development: the backend replays them
 * with its clock pinned to the recording time, so only this exact departure plans offline.
 * 14:00 in Denver is the recorded 21:00 UTC.
 */
export const RECORDED_TRIP: TripFormValues = {
  ...picked,
  departureLocal: '2026-12-03T14:00',
  loadLbs: '35000',
  intervalMiles: 50,
}

export function emptyTrip(now: Date = new Date()): TripFormValues {
  return {
    origin: '',
    originPick: null,
    destination: '',
    destinationPick: null,
    // Without an origin there is no zone yet; the browser's own is the best first guess.
    departureLocal: upcomingHour(Intl.DateTimeFormat().resolvedOptions().timeZone, 0, now),
    loadLbs: '',
    intervalMiles: 25,
  }
}
