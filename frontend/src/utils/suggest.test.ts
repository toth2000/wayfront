import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { PlaceSuggestion } from '../api/types'
import { createSuggester, moveActive, type SuggestState } from './suggest'

const place = (label: string): PlaceSuggestion => ({ label, name: label, state: 'CO', lat: 39.7, lon: -105 })

/** A fake fetch whose answers the test releases by hand. */
function controllable() {
  const calls: { query: string; signal: AbortSignal; resolve: (items: PlaceSuggestion[]) => void; reject: (e: unknown) => void }[] = []
  const fetchPlaces = vi.fn(
    (query: string, signal: AbortSignal) =>
      new Promise<PlaceSuggestion[]>((resolve, reject) => calls.push({ query, signal, resolve, reject })),
  )
  return { calls, fetchPlaces }
}

function setup() {
  const { calls, fetchPlaces } = controllable()
  const states: SuggestState[] = []
  const suggester = createSuggester(fetchPlaces, (s) => states.push(s))
  const last = (): SuggestState | undefined => states.at(-1)
  return { calls, fetchPlaces, suggester, states, last }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('createSuggester', () => {
  it('waits for 3 characters', () => {
    const { fetchPlaces, suggester, last } = setup()
    suggester.update('de')
    suggester.update('  de  ')
    vi.advanceTimersByTime(1000)
    expect(fetchPlaces).not.toHaveBeenCalled()
    expect(last()?.status).toBe('idle')
  })

  it('debounces typing into one call 300 ms after the last keystroke', () => {
    const { fetchPlaces, suggester } = setup()
    suggester.update('den')
    vi.advanceTimersByTime(200)
    suggester.update('denv')
    vi.advanceTimersByTime(299)
    expect(fetchPlaces).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(fetchPlaces).toHaveBeenCalledTimes(1)
    expect(fetchPlaces.mock.calls[0]?.[0]).toBe('denv')
  })

  it('normalizes whitespace before searching', () => {
    const { fetchPlaces, suggester } = setup()
    suggester.update('  san   antonio ')
    vi.advanceTimersByTime(300)
    expect(fetchPlaces.mock.calls[0]?.[0]).toBe('san antonio')
  })

  it('shows loading, then the results', async () => {
    const { calls, suggester, last } = setup()
    suggester.update('den')
    vi.advanceTimersByTime(300)
    expect(last()).toEqual({ status: 'loading', query: 'den', items: [] })
    calls[0]?.resolve([place('Denver, CO')])
    await vi.runAllTimersAsync()
    expect(last()).toEqual({ status: 'done', query: 'den', items: [place('Denver, CO')] })
  })

  it('aborts the request in flight when the text changes, and ignores its late answer', async () => {
    const { calls, suggester, last } = setup()
    suggester.update('den')
    vi.advanceTimersByTime(300)
    suggester.update('denv')
    expect(calls[0]?.signal.aborted).toBe(true)
    vi.advanceTimersByTime(300)
    calls[1]?.resolve([place('Denver, CO')])
    calls[0]?.resolve([place('Denton, TX')])
    await vi.runAllTimersAsync()
    expect(last()).toEqual({ status: 'done', query: 'denv', items: [place('Denver, CO')] })
  })

  it('answers a repeated query from its cache without a call or a delay', async () => {
    const { calls, fetchPlaces, suggester, last } = setup()
    suggester.update('Den')
    vi.advanceTimersByTime(300)
    calls[0]?.resolve([place('Denver, CO')])
    await vi.runAllTimersAsync()
    suggester.update('denv')
    suggester.update('DEN ')
    expect(last()).toEqual({ status: 'done', query: 'DEN', items: [place('Denver, CO')] })
    vi.advanceTimersByTime(1000)
    expect(fetchPlaces).toHaveBeenCalledTimes(1)
  })

  it('reports a failed lookup as an error', async () => {
    const { calls, suggester, last } = setup()
    suggester.update('den')
    vi.advanceTimersByTime(300)
    calls[0]?.reject(new Error('503'))
    await vi.runAllTimersAsync()
    expect(last()?.status).toBe('error')
  })

  it('cancel drops the pending lookup and the one in flight', async () => {
    const { calls, fetchPlaces, suggester, states } = setup()
    suggester.update('den')
    suggester.cancel()
    vi.advanceTimersByTime(1000)
    expect(fetchPlaces).not.toHaveBeenCalled()

    suggester.update('chi')
    vi.advanceTimersByTime(300)
    suggester.cancel()
    expect(calls[0]?.signal.aborted).toBe(true)
    const before = states.length
    calls[0]?.resolve([place('Chicago, IL')])
    await vi.runAllTimersAsync()
    expect(states.length).toBe(before)
  })
})

describe('moveActive', () => {
  it('starts at the first or last option', () => {
    expect(moveActive(-1, 1, 4)).toBe(0)
    expect(moveActive(-1, -1, 4)).toBe(3)
  })

  it('wraps around both ends', () => {
    expect(moveActive(3, 1, 4)).toBe(0)
    expect(moveActive(0, -1, 4)).toBe(3)
    expect(moveActive(1, 1, 4)).toBe(2)
  })

  it('has nothing to highlight in an empty list', () => {
    expect(moveActive(-1, 1, 0)).toBe(-1)
  })
})
