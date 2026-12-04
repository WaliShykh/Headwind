import type { AddonInfo, PlaceSuggestion, TripPlan, TripPlanRequest } from './types'

export class ApiError extends Error {
  code: string
  status: number
  requestId?: string
  details?: Record<string, unknown>
  retryAfter?: number

  constructor(code: string, message: string, status: number, extra: Partial<ApiError> = {}) {
    super(message)
    this.code = code
    this.status = status
    Object.assign(this, extra)
  }
}

export function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, { ...init, headers: { Accept: 'application/json', ...(init.headers ?? {}) } })
  } catch (err) {
    if (isAbort(err)) throw err
    throw new ApiError('NETWORK', "Can't reach the planner. Check your connection and try again.", 0)
  }
  let body: unknown = null
  try {
    body = await res.json()
  } catch {
  }
  if (!res.ok) {
    const e = (body as { error?: { code?: string; message?: string; request_id?: string; details?: Record<string, unknown> } })?.error
    const retry = Number(res.headers.get('Retry-After'))
    throw new ApiError(e?.code ?? 'HTTP_' + res.status, e?.message ?? `The planner returned an error (${res.status}).`, res.status, {
      requestId: e?.request_id ?? res.headers.get('X-Request-ID') ?? undefined,
      details: e?.details,
      retryAfter: Number.isFinite(retry) && retry > 0 ? retry : undefined,
    })
  }
  return body as T
}

const PLAN_TIMEOUT_MS = 45_000

export async function planTrip(body: TripPlanRequest, signal?: AbortSignal): Promise<TripPlan> {
  const ctrl = new AbortController()
  let timedOut = false
  const timer = window.setTimeout(() => {
    timedOut = true
    ctrl.abort()
  }, PLAN_TIMEOUT_MS)
  const forward = () => ctrl.abort()
  signal?.addEventListener('abort', forward, { once: true })
  try {
    return await request<TripPlan>('/api/trip-plans', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: ctrl.signal,
    })
  } catch (err) {
    if (timedOut && isAbort(err)) {
      throw new ApiError('TIMEOUT', 'The planner took too long to answer. Try again.', 0)
    }
    throw err
  } finally {
    window.clearTimeout(timer)
    signal?.removeEventListener('abort', forward)
  }
}

export async function searchPlaces(q: string, signal?: AbortSignal): Promise<PlaceSuggestion[]> {
  const res = await request<{ results: PlaceSuggestion[] }>(`/api/geocode?q=${encodeURIComponent(q)}`, { signal })
  return res.results
}

export async function getAddons(): Promise<AddonInfo[]> {
  try {
    return (await request<{ addons: AddonInfo[] }>('/api/addons')).addons
  } catch {
    return []
  }
}

export async function townNear(lat: number, lon: number, signal?: AbortSignal): Promise<string | null> {
  const res = await request<{ name: string | null }>(`/api/places/town?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}`, { signal })
  return res.name
}
