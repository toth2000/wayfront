import type {
  ApiErrorBody,
  HeatmapRequest,
  HeatmapResponse,
  PlaceSuggestion,
  PlanRequest,
  PlanResponse,
} from './types'

const BASE_URL = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '')
// Planning makes several upstream calls; the API gateway gives up at 29 s.
const PLAN_TIMEOUT_MS = 30_000
const HEATMAP_TIMEOUT_MS = 30_000
const PLACES_TIMEOUT_MS = 8_000

export class ApiError extends Error {
  readonly status: number
  /** Messages keyed by request field, for showing next to the matching input. */
  readonly fieldErrors: Record<string, string>

  constructor(message: string, status: number, fieldErrors: Record<string, string> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fieldErrors = fieldErrors
  }
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

function firstMessage(value: string[] | string | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value
}

function isErrorBody(value: unknown): value is ApiErrorBody {
  return typeof value === 'object' && value !== null && typeof (value as ApiErrorBody).error === 'string'
}

/** The caller's signal (if any) combined with a timeout. */
function withTimeout(signal: AbortSignal | undefined, ms: number): AbortSignal {
  const timeout = AbortSignal.timeout(ms)
  return signal ? AbortSignal.any([signal, timeout]) : timeout
}

/**
 * Fetch JSON, turning every failure into an ApiError with a message fit for the UI.
 * A cancellation by the caller is rethrown as is, so it can be told apart and ignored.
 */
async function requestJson<T>(path: string, init: RequestInit & { timeoutMs: number }): Promise<T> {
  const { timeoutMs, signal, ...rest } = init
  let response: Response
  try {
    response = await fetch(`${BASE_URL}${path}`, { ...rest, signal: withTimeout(signal ?? undefined, timeoutMs) })
  } catch (err) {
    if (signal?.aborted) throw err
    if (err instanceof DOMException && err.name === 'TimeoutError') {
      throw new ApiError('The server took too long to answer. Please try again.', 0)
    }
    throw new ApiError('Could not reach the Wayfront server. Check your connection and try again.', 0)
  }

  const data: unknown = await response.json().catch(() => null)
  if (response.ok && data !== null) return data as T

  if (isErrorBody(data)) {
    const fieldErrors: Record<string, string> = {}
    for (const [field, messages] of Object.entries(data.details ?? {})) {
      const message = firstMessage(messages)
      if (message) fieldErrors[field] = message
    }
    throw new ApiError(data.error, response.status, fieldErrors)
  }
  throw new ApiError(`The server answered with an unexpected error (HTTP ${response.status}).`, response.status)
}

export function postPlan(request: PlanRequest): Promise<PlanResponse> {
  return requestJson<PlanResponse>('/api/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    timeoutMs: PLAN_TIMEOUT_MS,
  })
}

export function postHeatmap(request: HeatmapRequest, signal?: AbortSignal): Promise<HeatmapResponse> {
  return requestJson<HeatmapResponse>('/api/heatmap', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    timeoutMs: HEATMAP_TIMEOUT_MS,
    ...(signal ? { signal } : {}),
  })
}

export function getPlaces(query: string, signal?: AbortSignal, limit = 6): Promise<PlaceSuggestion[]> {
  const params = new URLSearchParams({ q: query, limit: String(limit) })
  return requestJson<PlaceSuggestion[]>(`/api/places?${params}`, {
    method: 'GET',
    timeoutMs: PLACES_TIMEOUT_MS,
    ...(signal ? { signal } : {}),
  })
}
