import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '../api/client'
import { heatmapRetryDelayMs, pendingHeatmapRetry, shouldRetryHeatmap } from './heatmapRetry'

const busy = new ApiError('Weather service busy, try again shortly.', 503)
const queryKey = ['heatmap', 'test']

function setup(answers: Array<'busy' | 'ok'>) {
  const client = new QueryClient()
  const queryFn = vi.fn(async () => {
    if (answers.shift() === 'busy') throw busy
    return 'frames'
  })
  const observer = new QueryObserver<string, ApiError>(client, {
    queryKey,
    queryFn,
    retry: shouldRetryHeatmap,
    retryDelay: heatmapRetryDelayMs,
  })
  const unsubscribe = observer.subscribe(() => {})
  const pending = () => {
    const r = observer.getCurrentResult()
    return pendingHeatmapRetry(r.isFetching, r.failureCount, r.failureReason)
  }
  return { client, observer, queryFn, pending, unsubscribe }
}

describe('heatmap query with automatic retries', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('waits 20 s after a busy answer, then 40 s, then shows the error', async () => {
    const { observer, queryFn, pending, unsubscribe } = setup(['busy', 'busy', 'busy'])
    await vi.advanceTimersByTimeAsync(0)
    expect(pending()).toEqual({ attempt: 1, delayMs: 20_000 })

    await vi.advanceTimersByTimeAsync(19_999)
    expect(queryFn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(queryFn).toHaveBeenCalledTimes(2)
    expect(pending()).toEqual({ attempt: 2, delayMs: 40_000 })

    await vi.advanceTimersByTimeAsync(40_000)
    expect(queryFn).toHaveBeenCalledTimes(3)
    expect(pending()).toBeNull()
    expect(observer.getCurrentResult().error).toBe(busy)
    unsubscribe()
  })

  it('a manual retry during the wait fetches at once', async () => {
    const { client, observer, queryFn, pending, unsubscribe } = setup(['busy', 'ok'])
    await vi.advanceTimersByTimeAsync(0)
    expect(pending()).not.toBeNull()

    await client.cancelQueries({ queryKey })
    await observer.refetch()
    expect(queryFn).toHaveBeenCalledTimes(2)
    expect(observer.getCurrentResult().data).toBe('frames')
    expect(pending()).toBeNull()
    unsubscribe()
  })
})
