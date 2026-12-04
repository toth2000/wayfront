import { useMutation } from '@tanstack/react-query'

import { ApiError, postPlan } from '../api/client'
import type { PlanRequest, PlanResponse } from '../api/types'

export function useTripPlan() {
  // A plan is a deliberate action with its own inputs, not cached server state: a mutation.
  return useMutation<PlanResponse, ApiError, PlanRequest>({
    mutationFn: postPlan,
    retry: false,
  })
}
