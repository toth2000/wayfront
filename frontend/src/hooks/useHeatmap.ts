import { useQuery } from '@tanstack/react-query'

import { type ApiError, postHeatmap } from '../api/client'
import type { HeatmapRequest, PlanResponse } from '../api/types'
import { type HeatmapFrames, heatmapFrames } from '../utils/heatmapData'

/**
 * The corridor heatmap for a plan, requested as soon as the plan (and so its corridor) is known.
 * All 49 frames are turned into map data once, here, so moving the slider does no work.
 */
export function useHeatmap(plan: PlanResponse | null) {
  // The departure is sent as is: the server floors it to the hour, and a floored time could
  // fall before "now" and fail the departure window check.
  const request: HeatmapRequest | null = plan
    ? { bbox: plan.corridor_bbox, start_hour_utc: plan.departure_iso, load_lbs: plan.load_lbs }
    : null

  return useQuery<HeatmapFrames, ApiError>({
    queryKey: ['heatmap', request],
    queryFn: async ({ signal }) => heatmapFrames(await postHeatmap(request as HeatmapRequest, signal)),
    enabled: request !== null,
    // A forecast for a given corridor and hour does not change within a session.
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
  })
}
