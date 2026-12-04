import { describe, expect, it } from 'vitest'

import { ApiError } from '../api/client'
import { heatmapRetryDelayMs, pendingHeatmapRetry, shouldRetryHeatmap } from './heatmapRetry'

const busy = new ApiError('Weather service busy, try again shortly.', 503)
const timeout = new ApiError('The weather service did not answer in time.', 504)

describe('heatmap retries', () => {
  it('retries a busy weather provider twice, then gives up', () => {
    expect(shouldRetryHeatmap(0, busy)).toBe(true)
    expect(shouldRetryHeatmap(1, busy)).toBe(true)
    expect(shouldRetryHeatmap(2, busy)).toBe(false)
  })

  it('does not retry other failures', () => {
    expect(shouldRetryHeatmap(0, timeout)).toBe(false)
    expect(shouldRetryHeatmap(0, new Error('boom'))).toBe(false)
  })

  it('waits 20 s, then 40 s', () => {
    expect(heatmapRetryDelayMs(0)).toBe(20_000)
    expect(heatmapRetryDelayMs(1)).toBe(40_000)
  })

  it('reports the wait in progress after each busy failure', () => {
    expect(pendingHeatmapRetry(true, 1, busy)).toEqual({ attempt: 1, delayMs: 20_000 })
    expect(pendingHeatmapRetry(true, 2, busy)).toEqual({ attempt: 2, delayMs: 40_000 })
  })

  it('reports no wait before a failure, after giving up or for other errors', () => {
    expect(pendingHeatmapRetry(true, 0, null)).toBeNull()
    expect(pendingHeatmapRetry(false, 3, busy)).toBeNull()
    expect(pendingHeatmapRetry(true, 1, timeout)).toBeNull()
  })
})
