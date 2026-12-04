import { type KeyboardEvent, useEffect, useState } from 'react'

import { getPlaces } from '../api/client'
import type { PlaceSuggestion } from '../api/types'
import { createSuggester, type FetchPlaces, IDLE, moveActive, normalizeQuery, type SuggestState } from '../utils/suggest'

interface Props {
  id: string
  value: string
  placeholder?: string
  invalid?: boolean
  describedBy?: string | undefined
  onTextChange: (text: string) => void
  onPick: (place: PlaceSuggestion) => void
  onBlur?: () => void
  fetchPlaces?: FetchPlaces
}

/** A text field with US place suggestions (ARIA 1.2 combobox with a listbox popup). */
export function PlaceCombobox({
  id,
  value,
  placeholder,
  invalid,
  describedBy,
  onTextChange,
  onPick,
  onBlur,
  fetchPlaces = getPlaces,
}: Props) {
  const [suggest, setSuggest] = useState<SuggestState>(IDLE)
  const [suggester] = useState(() => createSuggester(fetchPlaces, setSuggest))
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)

  useEffect(() => () => suggester.cancel(), [suggester])

  const listId = `${id}-listbox`
  const optionId = (i: number): string => `${id}-option-${i}`
  // Only show what belongs to the text in the field right now.
  const current = suggest.query === normalizeQuery(value) ? suggest : IDLE
  const items = current.items
  const showList = open && items.length > 0
  const message =
    !open || current.status === 'idle'
      ? null
      : current.status === 'loading'
        ? 'Searching US places…'
        : current.status === 'error'
          ? 'Suggestions are unavailable; you can still type a place.'
          : items.length === 0
            ? 'No US matches'
            : null

  const pick = (place: PlaceSuggestion): void => {
    suggester.cancel()
    setOpen(false)
    setActive(-1)
    onPick(place)
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    switch (event.key) {
      case 'ArrowDown':
      case 'ArrowUp': {
        if (items.length === 0) return
        event.preventDefault()
        if (!open) {
          setOpen(true)
          setActive(event.key === 'ArrowDown' ? 0 : items.length - 1)
        } else {
          setActive(moveActive(active, event.key === 'ArrowDown' ? 1 : -1, items.length))
        }
        return
      }
      case 'Enter': {
        const choice = showList && active >= 0 ? items[active] : undefined
        if (choice) {
          event.preventDefault() // picks the option instead of submitting the form
          pick(choice)
        }
        return
      }
      case 'Escape':
        if (open) {
          event.preventDefault()
          setOpen(false)
          setActive(-1)
        }
        return
    }
  }

  return (
    <div className="combobox">
      <input
        id={id}
        type="text"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={showList}
        aria-controls={listId}
        aria-activedescendant={showList && active >= 0 ? optionId(active) : undefined}
        aria-invalid={invalid ? true : undefined}
        aria-describedby={describedBy}
        autoComplete="off"
        spellCheck={false}
        value={value}
        placeholder={placeholder}
        onChange={(event) => {
          onTextChange(event.target.value)
          suggester.update(event.target.value)
          setOpen(true)
          setActive(-1)
        }}
        onKeyDown={handleKeyDown}
        onBlur={() => {
          setOpen(false)
          setActive(-1)
          onBlur?.()
        }}
      />
      <ul id={listId} role="listbox" className="combobox__list" hidden={!showList} aria-label="Suggested places">
        {items.map((place, i) => (
          <li
            key={`${place.label}|${place.lat}|${place.lon}`}
            id={optionId(i)}
            role="option"
            aria-selected={i === active}
            className={i === active ? 'is-active' : undefined}
            // Keep focus in the input so its blur does not close the list before the click.
            onMouseDown={(event) => event.preventDefault()}
            onMouseEnter={() => setActive(i)}
            onClick={() => pick(place)}
          >
            {place.label}
          </li>
        ))}
      </ul>
      <div className="combobox__status" role="status" aria-live="polite">
        {message}
      </div>
    </div>
  )
}
