import { describe, expect, it } from 'vitest'

import { exampleTrip, RECORDED_TRIP } from './exampleTrip'
import { placeInput, type TripFormValues, validateTrip } from './validation'

const valid: TripFormValues = { ...RECORDED_TRIP }

describe('validateTrip', () => {
  it('builds the API request from valid values', () => {
    // The origin text no longer matches its pick exactly, so it is sent as text.
    const { errors, request } = validateTrip({ ...valid, origin: '  Denver, CO ', originPick: null })
    expect(errors).toEqual({})
    expect(request).toEqual({
      origin: 'Denver, CO',
      destination: { label: 'Chicago, IL', lat: 41.8755616, lon: -87.6244212 },
      departure_local: '2026-12-03T14:00',
      load_lbs: 35000,
      interval_miles: 50,
    })
  })

  it('requires every field', () => {
    const { errors, request } = validateTrip({ ...valid, origin: ' ', destination: '', departureLocal: '', loadLbs: '' })
    expect(Object.keys(errors).sort()).toEqual(['departureLocal', 'destination', 'loadLbs', 'origin'])
    expect(request).toBeNull()
  })

  it('treats origin and destination that differ only in case and spacing as the same', () => {
    const { errors } = validateTrip({ ...valid, destination: 'denver,   co' })
    expect(errors.destination).toMatch(/different from the origin/)
  })

  it.each(['0', '-5', 'abc'])('rejects load %s', (loadLbs) => {
    expect(validateTrip({ ...valid, loadLbs }).errors.loadLbs).toMatch(/positive/)
  })

  it('warns, but does not block, above the legal gross limit', () => {
    const { errors, warnings, request } = validateTrip({ ...valid, loadLbs: '85000' })
    expect(errors).toEqual({})
    expect(warnings.loadLbs).toMatch(/80,000 lb/)
    expect(request?.load_lbs).toBe(85000)
  })
})

describe('exampleTrip', () => {
  it('leaves an hour after the next full hour, Denver time', () => {
    const trip = exampleTrip(new Date('2026-12-04T18:20:00Z'))
    expect(trip).toMatchObject({ origin: 'Denver, CO', destination: 'Chicago, IL', loadLbs: '35000', intervalMiles: 50 })
    expect(trip.departureLocal).toBe('2026-12-04T13:00')
    expect(validateTrip(trip).request).not.toBeNull()
  })
})

describe('placeInput', () => {
  const denver = { label: 'Denver, CO', lat: 39.74, lon: -104.98 }

  it('sends the picked place while the field shows its label', () => {
    expect(placeInput('Denver, CO ', denver)).toEqual(denver)
  })

  it('falls back to the typed text once it is edited', () => {
    expect(placeInput('Denver, CO 80202', denver)).toBe('Denver, CO 80202')
    expect(placeInput(' Boulder, CO ', null)).toBe('Boulder, CO')
  })
})

describe('picked example trips', () => {
  it('send coordinates for both ends', () => {
    const request = validateTrip(RECORDED_TRIP).request
    expect(request?.origin).toEqual({ label: 'Denver, CO', lat: 39.7392364, lon: -104.984862 })
    expect(request?.destination).toEqual({ label: 'Chicago, IL', lat: 41.8755616, lon: -87.6244212 })
    expect(validateTrip(exampleTrip()).request?.origin).toHaveProperty('lat')
  })
})
