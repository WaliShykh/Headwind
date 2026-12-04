import { fromDate, parseDateTime, toZoned } from '@internationalized/date'
import { useEffect, useState } from 'react'

export const BROWSER_TZ: string = (() => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
})()

export function isZone(tz: unknown): tz is string {
  if (typeof tz !== 'string' || !tz) return false
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz })
    return true
  } catch {
    return false
  }
}

type Lookup = (lat: number, lon: number) => string
let lookup: Lookup | null = null
let loading: Promise<boolean> | null = null

export function loadTz(): Promise<boolean> {
  if (lookup) return Promise.resolve(true)
  loading ??= import('@photostructure/tz-lookup')
    .then((m) => {
      const fn = (m as { default?: unknown }).default ?? m
      if (typeof fn !== 'function') return false
      lookup = fn as Lookup
      return true
    })
    .catch(() => false)
    .then((ok) => {
      if (!ok) loading = null
      return ok
    })
  return loading
}

export function setLookupForTests(fn: Lookup | null): void {
  lookup = fn
  loading = null
}

export function zoneAt(lat: number, lon: number): string | null {
  if (!lookup || !Number.isFinite(lat) || !Number.isFinite(lon)) return null
  try {
    const tz = lookup(lat, lon)
    return isZone(tz) && !tz.startsWith('Etc/') ? tz : null
  } catch {
    return null
  }
}

export interface TripZone {
  tz: string
  source: 'origin' | 'browser'
  pending: boolean
}

type Place = { lat: number; lon: number }

function zoneOfLoaded(place: Place | null | undefined): TripZone {
  const tz = place ? zoneAt(place.lat, place.lon) : null
  return tz ? { tz, source: 'origin', pending: false } : { tz: BROWSER_TZ, source: 'browser', pending: false }
}

export async function zoneOf(place: Place): Promise<TripZone> {
  await loadTz()
  return zoneOfLoaded(place)
}

export function usePlaceZone(place: Place | null | undefined): TripZone {
  const [status, setStatus] = useState<'waiting' | 'loaded' | 'failed'>(lookup ? 'loaded' : 'waiting')
  const hasPlace = !!place
  useEffect(() => {
    if (lookup) return
    let live = true
    const start = () => void loadTz().then((ok) => live && setStatus(ok ? 'loaded' : 'failed'))
    if (hasPlace) start()
    else if (typeof requestIdleCallback === 'function') {
      const id = requestIdleCallback(start)
      return () => {
        live = false
        cancelIdleCallback(id)
      }
    } else start()
    return () => {
      live = false
    }
  }, [hasPlace])
  if (place && !lookup && status !== 'failed') return { tz: BROWSER_TZ, source: 'browser', pending: true }
  return zoneOfLoaded(place)
}

export type DepartureInput = { kind: 'default' } | { kind: 'wall'; wall: string } | { kind: 'instant'; at: string }

export function departureWall(input: DepartureInput, tz: string, shownAt: number): string {
  if (input.kind === 'wall') return input.wall
  if (input.kind === 'instant') return instantToWall(new Date(input.at), tz)
  return defaultDepartureWall(new Date(shownAt), tz)
}

export function departureInstant(input: DepartureInput, tz: string, shownAt: number): Date | null {
  if (input.kind === 'instant') return new Date(input.at)
  const wall = departureWall(input, tz, shownAt)
  return wall ? wallToInstant(wall, tz) : null
}

export function wallToInstant(wall: string, tz: string): Date | null {
  try {
    return toZoned(parseDateTime(wall), tz, 'compatible').toDate()
  } catch {
    return null
  }
}

export function instantToWall(d: Date, tz: string): string {
  return fromDate(d, tz).toString().slice(0, 16)
}

export function defaultDepartureWall(now: Date, tz: string, minAheadMin = 30): string {
  const soon = fromDate(new Date(now.getTime() + minAheadMin * 60_000), tz)
  const hour = soon.set({ minute: 0, second: 0, millisecond: 0 }).add({ hours: 1 })
  return hour.toString().slice(0, 16)
}

export function isSkippedWall(wall: string, tz: string): boolean {
  const d = wallToInstant(wall, tz)
  return d !== null && instantToWall(d, tz) !== wall
}
