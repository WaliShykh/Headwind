import type { Checkpoint, Heatmap, HosStop, RiskSlug, RouteOption } from '../api/types'
import { LEVELS } from './risk'
import { decodePolyline } from './polyline'

const HOUR = 3600_000

export interface TruckState {
  phase: 'waiting' | 'driving' | 'stopped' | 'arrived'
  mile: number
  checkpoint: Checkpoint | null
  stop?: HosStop
}

const leaveOf = (cp: Checkpoint) => Date.parse(cp.depart ?? cp.eta)

function stretches(route: RouteOption) {
  const cps = route.checkpoints
  const out: { cp: Checkpoint; from: number; to: number; startMile: number; endMile: number }[] = []
  for (let i = 0; i < cps.length - 1; i++) {
    if (cps[i].owned_mi <= 0) continue
    out.push({
      cp: cps[i],
      from: leaveOf(cps[i]),
      to: Date.parse(cps[i + 1].eta),
      startMile: cps[i].mile,
      endMile: cps[i + 1].mile,
    })
  }
  return out
}

function stopAt(route: RouteOption, at: number): HosStop | undefined {
  return route.hos?.stops.find((s) => Date.parse(s.start) <= at && at < Date.parse(s.end))
}

export function truckAt(route: RouteOption, at: number): TruckState {
  const cps = route.checkpoints
  const dep = Date.parse(cps[0].eta)
  const arr = Date.parse(cps[cps.length - 1].eta)
  if (at < dep) return { phase: 'waiting', mile: 0, checkpoint: null }
  if (at >= arr) return { phase: 'arrived', mile: route.distance_mi, checkpoint: null }
  for (const s of stretches(route)) {
    if (at < s.from) {
      return { phase: 'stopped', mile: s.startMile, checkpoint: null, stop: stopAt(route, at) }
    }
    if (at < s.to) {
      const f = s.to > s.from ? (at - s.from) / (s.to - s.from) : 0
      return { phase: 'driving', mile: s.startMile + (s.endMile - s.startMile) * f, checkpoint: s.cp }
    }
  }
  return { phase: 'arrived', mile: route.distance_mi, checkpoint: null }
}

export function worstMoment(route: RouteOption): number | null {
  let best: { at: number; lvl: number } | null = null
  for (const s of stretches(route)) {
    const lvl = s.cp.risk ? LEVELS.indexOf(s.cp.risk) : -1
    if (lvl > 0 && (!best || lvl > best.lvl)) best = { at: (s.from + s.to) / 2, lvl }
  }
  return best ? best.at : null
}

export function tripSpan(route: RouteOption): { from: number; to: number } {
  const cps = route.checkpoints
  return { from: Date.parse(cps[0].eta), to: Date.parse(cps[cps.length - 1].eta) }
}

export type HourCell = RiskSlug | 'unknown' | 'off' | 'rest'

export function routeLevelsByHour(route: RouteOption, heatmapStart: string, hours: number): HourCell[] {
  const start = Date.parse(heatmapStart)
  const ss = stretches(route)
  const stops = (route.hos?.stops ?? []).map((s) => [Date.parse(s.start), Date.parse(s.end)])
  const out: HourCell[] = []
  for (let h = 0; h < hours; h++) {
    const a = start + (h - 0.5) * HOUR
    const b = start + (h + 0.5) * HOUR
    let worst = -2
    for (const s of ss) {
      if (s.to <= a || s.from >= b) continue
      const lvl = s.cp.risk ? LEVELS.indexOf(s.cp.risk) : -1
      worst = Math.max(worst, lvl)
    }
    const parked = stops.some(([f, t]) => f < b && t > a)
    out.push(worst === -2 ? (parked ? 'rest' : 'off') : worst === -1 ? 'unknown' : LEVELS[worst])
  }
  return out
}

export function darkByHour(route: RouteOption, heatmapStart: string, hours: number): boolean[] {
  const start = Date.parse(heatmapStart)
  const ss = stretches(route)
  if (!ss.some((s) => s.cp.dark)) return Array(hours).fill(false)
  const out: boolean[] = []
  for (let h = 0; h < hours; h++) {
    const a = start + (h - 0.5) * HOUR
    const b = start + (h + 0.5) * HOUR
    let driving = 0
    let dark = 0
    for (const s of ss) {
      const t = Math.min(b, s.to) - Math.max(a, s.from)
      if (t <= 0) continue
      driving += t
      if (s.cp.dark) dark += t
    }
    out.push(driving > 0 && dark * 2 >= driving)
  }
  return out
}

export function corridorByHour(h: Heatmap): { share: [number, number, number, number]; known: number }[] {
  const out = []
  for (let t = 0; t < h.hours; t++) {
    const counts = [0, 0, 0, 0, 0]
    let known = 0
    for (const c of h.cells) {
      const v = c[2][t]
      if (v < 0) continue
      counts[v]++
      known++
    }
    const share = [1, 2, 3, 4].map((l) => (known ? counts[l] / known : 0)) as [number, number, number, number]
    out.push({ share, known })
  }
  return out
}

function miles(a: [number, number], b: [number, number]): number {
  const r = Math.PI / 180
  const dLat = (b[1] - a[1]) * r
  const dLon = (b[0] - a[0]) * r
  const s = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * r) * Math.cos(b[1] * r) * Math.sin(dLon / 2) ** 2
  return 3958.8 * 2 * Math.asin(Math.min(1, Math.sqrt(s)))
}

export class RouteTrack {
  readonly coords: [number, number][]
  private readonly cum: Float64Array
  private readonly scale: number

  constructor(route: RouteOption) {
    this.coords = decodePolyline(route.geometry) as [number, number][]
    this.cum = new Float64Array(this.coords.length)
    for (let i = 1; i < this.coords.length; i++) this.cum[i] = this.cum[i - 1] + miles(this.coords[i - 1], this.coords[i])
    const len = this.cum[this.coords.length - 1] || 1
    this.scale = len / Math.max(route.distance_mi, 1e-6)
  }

  at(mile: number): { lngLat: [number, number]; bearing: number } {
    const c = this.coords
    if (c.length < 2) return { lngLat: c[0] ?? [0, 0], bearing: 0 }
    const d = Math.min(Math.max(mile * this.scale, 0), this.cum[c.length - 1])
    let lo = 0
    let hi = c.length - 1
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1
      if (this.cum[mid] <= d) lo = mid
      else hi = mid
    }
    const seg = this.cum[hi] - this.cum[lo]
    const f = seg > 0 ? (d - this.cum[lo]) / seg : 0
    const a = c[lo]
    const b = c[hi]
    const lngLat: [number, number] = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f]
    const r = Math.PI / 180
    const y = Math.sin((b[0] - a[0]) * r) * Math.cos(b[1] * r)
    const x = Math.cos(a[1] * r) * Math.sin(b[1] * r) - Math.sin(a[1] * r) * Math.cos(b[1] * r) * Math.cos((b[0] - a[0]) * r)
    return { lngLat, bearing: (Math.atan2(y, x) * 180) / Math.PI }
  }
}

export function hourOf(heatmapStart: string, at: string | number): number {
  return ((typeof at === 'number' ? at : Date.parse(at)) - Date.parse(heatmapStart)) / HOUR
}
