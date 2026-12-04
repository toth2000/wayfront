import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'

import { type ApiError, postHeatmap } from '../api/client'
import type { HeatmapRequest, PlanResponse } from '../api/types'
import { type HeatmapFrames, heatmapFrames } from '../utils/heatmapData'
import { heatmapRetryDelayMs, shouldRetryHeatmap } from '../utils/heatmapRetry'

/**
 * The corridor heatmap for a plan, requested as soon as the plan (and so its corridor) is known.
 * All 49 frames are turned into map data once, here, so moving the slider does no work.
 */
export function useHeatmap(plan: PlanResponse | null) {
  // The departure is sent as is: the server floors it to the hour, and a floored time could
  // fall before "now" and fail the departure window check.
  const request = useMemo<HeatmapRequest | null>(
    () => (plan ? { bbox: plan.corridor_bbox, start_hour_utc: plan.departure_iso, load_lbs: plan.load_lbs } : null),
    [plan],
  )
  const queryKey = useMemo(() => ['heatmap', request], [request])
  const queryClient = useQueryClient()

  const query = useQuery<HeatmapFrames, ApiError>({
    queryKey,
    queryFn: async ({ signal }) => heatmapFrames(await postHeatmap(request as HeatmapRequest, signal)),
    enabled: request !== null,
    // A forecast for a given corridor and hour does not change within a session.
    staleTime: Infinity,
    // Only a busy weather provider is retried; the routes stay usable meanwhile.
    retry: shouldRetryHeatmap,
    retryDelay: heatmapRetryDelayMs,
    refetchOnWindowFocus: false,
  })

  // A plain refetch while a retry is waiting only joins that wait, so cancel it first.
  const { refetch } = query
  const retryNow = useCallback(async () => {
    await queryClient.cancelQueries({ queryKey })
    return refetch()
  }, [queryClient, queryKey, refetch])

  return {
    data: query.data,
    isFetching: query.isFetching,
    error: query.error,
    failureCount: query.failureCount,
    failureReason: query.failureReason,
    refetch: retryNow,
  }
}
