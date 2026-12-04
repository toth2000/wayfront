import { type FormEvent, useId, useState } from 'react'

import type { ApiError } from '../api/client'
import type { IntervalMiles, PlaceSuggestion, PlanRequest } from '../api/types'
import { emptyTrip, exampleTrip, RECORDED_TRIP } from '../utils/exampleTrip'
import {
  API_FIELD,
  type FieldMessages,
  INTERVALS,
  type TripField,
  type TripFormValues,
  validateTrip,
} from '../utils/validation'
import { PlaceCombobox } from './PlaceCombobox'

type PlaceField = 'origin' | 'destination'
const PICK_KEY = { origin: 'originPick', destination: 'destinationPick' } as const

interface Props {
  pending: boolean
  error: ApiError | null
  onSubmit: (request: PlanRequest) => void
}

// Development replays recorded API responses, which only exist for the recorded trip.
const initialValues = (): TripFormValues => (import.meta.env.DEV ? RECORDED_TRIP : emptyTrip())

function serverFieldErrors(error: ApiError | null): FieldMessages {
  const out: FieldMessages = {}
  for (const [apiField, message] of Object.entries(error?.fieldErrors ?? {})) {
    const field = API_FIELD[apiField]
    if (field && !out[field]) out[field] = message
  }
  return out
}

export function TripForm({ pending, error, onSubmit }: Props) {
  const id = useId()
  const [values, setValues] = useState<TripFormValues>(initialValues)
  const [touched, setTouched] = useState<Partial<Record<TripField, boolean>>>({})
  const [submitted, setSubmitted] = useState(false)
  // Server errors stay next to their field until that field is edited.
  const [edited, setEdited] = useState<{ error: ApiError | null; fields: Set<TripField> }>({
    error: null,
    fields: new Set(),
  })

  const { errors, warnings, request } = validateTrip(values)
  const fromServer = serverFieldErrors(error)
  const editedFields = edited.error === error ? edited.fields : new Set<TripField>()

  const messageFor = (field: TripField): string | undefined => {
    if ((submitted || touched[field]) && errors[field]) return errors[field]
    if (!editedFields.has(field)) return fromServer[field]
    return undefined
  }

  const update = <K extends TripField>(field: K, value: TripFormValues[K]): void => {
    setValues((v) => ({ ...v, [field]: value }))
    setEdited({ error, fields: new Set(editedFields).add(field) })
  }

  // Typing over a picked place forgets it, so the text is geocoded instead.
  const typePlace = (field: PlaceField, text: string): void => {
    update(field, text)
    setValues((v) => (v[PICK_KEY[field]]?.label === text.trim() ? v : { ...v, [PICK_KEY[field]]: null }))
  }

  const pickPlace = (field: PlaceField, place: PlaceSuggestion): void => {
    update(field, place.label)
    setValues((v) => ({ ...v, [PICK_KEY[field]]: { label: place.label, lat: place.lat, lon: place.lon } }))
  }

  const handleSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    setSubmitted(true)
    if (request && !pending) onSubmit(request)
  }

  const fillExample = (): void => {
    setValues(exampleTrip())
    setTouched({})
    setSubmitted(false)
  }

  const showBanner = error !== null && Object.keys(fromServer).length === 0

  const field = (name: TripField) => {
    const message = messageFor(name)
    const warning = message ? undefined : warnings[name]
    const describedBy = message || warning ? `${id}-${name}-msg` : undefined
    return {
      inputProps: {
        id: `${id}-${name}`,
        'aria-invalid': message ? true : undefined,
        'aria-describedby': describedBy,
        onBlur: () => setTouched((t) => ({ ...t, [name]: true })),
      },
      message: message ? (
        <p id={describedBy} className="field__error">
          {message}
        </p>
      ) : warning ? (
        <p id={describedBy} className="field__warning">
          {warning}
        </p>
      ) : null,
    }
  }

  const origin = field('origin')
  const destination = field('destination')
  const departure = field('departureLocal')
  const load = field('loadLbs')
  const interval = field('intervalMiles')

  return (
    <form className="trip-form" onSubmit={handleSubmit} noValidate aria-busy={pending}>
      <div className="field">
        <label htmlFor={origin.inputProps.id}>Origin</label>
        <PlaceCombobox
          id={origin.inputProps.id}
          value={values.origin}
          placeholder="US city or address"
          invalid={origin.inputProps['aria-invalid'] === true}
          describedBy={origin.inputProps['aria-describedby']}
          onBlur={origin.inputProps.onBlur}
          onTextChange={(text) => typePlace('origin', text)}
          onPick={(place) => pickPlace('origin', place)}
        />
        {origin.message}
      </div>

      <div className="field">
        <label htmlFor={destination.inputProps.id}>Destination</label>
        <PlaceCombobox
          id={destination.inputProps.id}
          value={values.destination}
          placeholder="US city or address"
          invalid={destination.inputProps['aria-invalid'] === true}
          describedBy={destination.inputProps['aria-describedby']}
          onBlur={destination.inputProps.onBlur}
          onTextChange={(text) => typePlace('destination', text)}
          onPick={(place) => pickPlace('destination', place)}
        />
        {destination.message}
      </div>

      <div className="field-row">
        <div className="field">
          <label htmlFor={departure.inputProps.id}>Departure (local time at origin)</label>
          <input
            {...departure.inputProps}
            type="datetime-local"
            value={values.departureLocal}
            onChange={(e) => update('departureLocal', e.target.value)}
          />
          {departure.message}
        </div>

        <div className="field field--narrow">
          <label htmlFor={load.inputProps.id}>Load (lb)</label>
          <input
            {...load.inputProps}
            type="number"
            inputMode="numeric"
            min={1}
            step="any"
            value={values.loadLbs}
            placeholder="e.g. 35,000"
            onChange={(e) => update('loadLbs', e.target.value)}
          />
          {load.message}
        </div>
      </div>

      <fieldset className="field">
        <legend>Weather checkpoint every</legend>
        <div className="segmented" role="radiogroup" aria-describedby={interval.inputProps['aria-describedby']}>
          {INTERVALS.map((miles) => (
            <label key={miles} className={values.intervalMiles === miles ? 'is-active' : undefined}>
              <input
                type="radio"
                name={`${id}-interval`}
                value={miles}
                checked={values.intervalMiles === miles}
                onChange={() => update('intervalMiles', miles as IntervalMiles)}
              />
              {miles} mi
            </label>
          ))}
        </div>
        {interval.message}
      </fieldset>

      {showBanner && (
        <div className="notice notice--error" role="alert">
          {error.message}
        </div>
      )}

      <div className="trip-form__actions">
        <button type="submit" className="btn btn--primary" disabled={pending}>
          {pending ? (
            <>
              <span className="spinner" aria-hidden="true" /> Planning routes…
            </>
          ) : (
            'Plan routes'
          )}
        </button>
        <button type="button" className="btn btn--ghost" onClick={fillExample} disabled={pending}>
          Try an example trip
        </button>
      </div>
    </form>
  )
}
