import { ApiError } from '../api/client'

/**
 * Waits before each automatic retry of a heatmap the weather provider refused (HTTP 503).
 * A long plan can spend most of Open-Meteo's per-minute budget on its own, so the heatmap
 * asked for right after it is refused until that minute rolls over; retrying sooner would
 * only spend more of the budget.
 */
export const HEATMAP_RETRY_DELAYS_MS: readonly number[] = [20_000, 40_000]

function isBusy(error: unknown): boolean {
  return error instanceof ApiError && error.status === 503
}

/** TanStack Query's ``retry``: ``failureCount`` is the number of failures before this one. */
export function shouldRetryHeatmap(failureCount: number, error: unknown): boolean {
  return isBusy(error) && failureCount < HEATMAP_RETRY_DELAYS_MS.length
}

/** TanStack Query's ``retryDelay``, with the same ``failureCount``. */
export function heatmapRetryDelayMs(failureCount: number): number {
  return HEATMAP_RETRY_DELAYS_MS[failureCount] ?? HEATMAP_RETRY_DELAYS_MS.at(-1) ?? 0
}

export interface PendingRetry {
  /** Failures so far: a new value means a new wait. */
  attempt: number
  delayMs: number
}

/**
 * The automatic retry the query is waiting on, or null. The query reports ``failureCount``
 * after the failure (1 after the first), while it is still fetching.
 */
export function pendingHeatmapRetry(isFetching: boolean, failureCount: number, failureReason: unknown): PendingRetry | null {
  if (!isFetching || failureCount === 0 || !isBusy(failureReason)) return null
  return { attempt: failureCount, delayMs: heatmapRetryDelayMs(failureCount - 1) }
}
