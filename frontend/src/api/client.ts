import type {
  CorridorResponse,
  GeocodeResult,
  HealthResponse,
  PlanTripRequest,
  PlanTripResponse,
} from './types'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000').replace(
  /\/+$/,
  '',
)

export class ApiError extends Error {
  readonly status: number
  readonly detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

async function extractErrorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as Record<string, unknown>
    if (typeof body.detail === 'string') {
      return body.detail
    }
    const messages = Object.entries(body)
      .map(([key, val]) => `${key}: ${Array.isArray(val) ? val.join(', ') : String(val)}`)
      .join('; ')
    if (messages) {
      return messages
    }
  } catch {
    // Fall back to status text below when body is not JSON.
  }
  return response.statusText || `Request failed with status ${response.status}`
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, init)
  if (!response.ok) {
    throw new ApiError(response.status, await extractErrorDetail(response))
  }
  return (await response.json()) as T
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/api/health/', { signal })
}

export function geocodePlaces(query: string, signal?: AbortSignal): Promise<GeocodeResult[]> {
  const params = new URLSearchParams({ q: query })
  return requestJson<GeocodeResult[]>(`/api/geocode/?${params.toString()}`, { signal })
}

export function planTrip(
  payload: PlanTripRequest,
  signal?: AbortSignal,
): Promise<PlanTripResponse> {
  return requestJson<PlanTripResponse>('/api/plan-trip/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
}

export function fetchCorridor(
  planId: string,
  signal?: AbortSignal,
): Promise<CorridorResponse> {
  return requestJson<CorridorResponse>(`/api/plans/${encodeURIComponent(planId)}/corridor/`, {
    signal,
  })
}
