import type { PlaceSuggestion } from '../api/types'

export const SUGGEST_DELAY_MS = 300
export const SUGGEST_MIN_CHARS = 3
const CACHE_SIZE = 50

export type SuggestStatus = 'idle' | 'loading' | 'done' | 'error'

export interface SuggestState {
  status: SuggestStatus
  /** The normalized query the state belongs to. */
  query: string
  items: PlaceSuggestion[]
}

export const IDLE: SuggestState = { status: 'idle', query: '', items: [] }

export type FetchPlaces = (query: string, signal: AbortSignal) => Promise<PlaceSuggestion[]>

export function normalizeQuery(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(' ')
}

export interface Suggester {
  /** Call on every keystroke with the field's text. */
  update(text: string): void
  /** Drop any pending or in-flight lookup (a suggestion was picked, or the field unmounted). */
  cancel(): void
}

/**
 * Turns keystrokes into at most one place lookup per pause in typing.
 *
 * Waits ``delayMs`` after the last keystroke and for ``minChars`` characters; a newer
 * keystroke aborts the request in flight, and late answers to old queries are ignored, so
 * results never arrive out of order. Answers are cached for the session, so editing back to
 * an earlier query is instant and costs no call.
 */
export function createSuggester(
  fetchPlaces: FetchPlaces,
  onState: (state: SuggestState) => void,
  { delayMs = SUGGEST_DELAY_MS, minChars = SUGGEST_MIN_CHARS } = {},
): Suggester {
  const cache = new Map<string, PlaceSuggestion[]>()
  let timer: ReturnType<typeof setTimeout> | undefined
  let inFlight: AbortController | undefined

  const stop = (): void => {
    clearTimeout(timer)
    timer = undefined
    inFlight?.abort()
    inFlight = undefined
  }

  const remember = (key: string, items: PlaceSuggestion[]): void => {
    cache.delete(key)
    cache.set(key, items)
    if (cache.size > CACHE_SIZE) cache.delete(cache.keys().next().value as string)
  }

  const lookup = async (query: string, key: string): Promise<void> => {
    const controller = new AbortController()
    inFlight = controller
    onState({ status: 'loading', query, items: [] })
    try {
      const items = await fetchPlaces(query, controller.signal)
      if (controller !== inFlight) return
      remember(key, items)
      onState({ status: 'done', query, items })
    } catch {
      if (controller !== inFlight) return
      onState({ status: 'error', query, items: [] })
    } finally {
      if (controller === inFlight) inFlight = undefined
    }
  }

  return {
    update(text) {
      stop()
      const query = normalizeQuery(text)
      if (query.length < minChars) {
        onState(IDLE)
        return
      }
      const key = query.toLowerCase()
      const cached = cache.get(key)
      if (cached) {
        onState({ status: 'done', query, items: cached })
        return
      }
      timer = setTimeout(() => {
        timer = undefined
        void lookup(query, key)
      }, delayMs)
    },
    cancel: stop,
  }
}

/** The next highlighted option for an arrow key: wraps around, -1 means none. */
export function moveActive(active: number, delta: 1 | -1, count: number): number {
  if (count === 0) return -1
  if (active < 0) return delta === 1 ? 0 : count - 1
  return (active + delta + count) % count
}
