import type { AddonId, AddonsRequest, HosSettings, Place, TripPlanRequest } from '../api/types'

const INTERVALS = [10, 25, 50]

function placeParam(p: Place): string {
  return `${p.lat.toFixed(5)},${p.lon.toFixed(5)},${p.label}`
}

function parsePlace(v: string | null): Place | null {
  if (!v) return null
  const [lat, lon, ...rest] = v.split(',')
  const p = { lat: Number(lat), lon: Number(lon), label: rest.join(',').trim() }
  if (!Number.isFinite(p.lat) || !Number.isFinite(p.lon) || Math.abs(p.lat) > 90 || Math.abs(p.lon) > 180) return null
  return { ...p, label: p.label || `${p.lat.toFixed(3)}, ${p.lon.toFixed(3)}` }
}

export function toSearch(req: TripPlanRequest): string {
  const q = new URLSearchParams({
    from: placeParam(req.origin),
    to: placeParam(req.destination),
    leave: req.departure,
    load: String(req.load_lb),
    every: String(req.interval_mi),
  })
  const on = enabledAddons(req.addons)
  if (on.length) q.set('addons', on.join(','))
  const h = req.addons?.hos
  if (h?.enabled) {
    const s = { ...DEFAULT_HOS, ...h }
    q.set('hos', [s.driven_today_h, s.window_used_h, s.since_break_h, s.cycle_used_h, s.cycle, s.placement].join(','))
  }
  return `?${q}`
}

export const ADDON_IDS: AddonId[] = ['hos', 'parking', 'departure_window', 'night']

export const DEFAULT_HOS: HosSettings = {
  driven_today_h: 0,
  window_used_h: 0,
  since_break_h: 0,
  cycle_used_h: 0,
  cycle: '70_8',
  placement: 'weather',
}

export function enabledAddons(a: AddonsRequest | undefined): AddonId[] {
  return a ? ADDON_IDS.filter((id) => a[id]?.enabled) : []
}

export function hosProblems(s: HosSettings): Partial<Record<keyof HosSettings, string>> {
  const out: Partial<Record<keyof HosSettings, string>> = {}
  const quarter = (v: number) => Number.isFinite(v) && Math.round(v * 4) === v * 4
  if (!quarter(s.driven_today_h) || s.driven_today_h < 0 || s.driven_today_h > 11) out.driven_today_h = '0 to 11, in quarter hours.'
  if (!quarter(s.window_used_h) || s.window_used_h < 0 || s.window_used_h > 14) out.window_used_h = '0 to 14, in quarter hours.'
  else if (s.window_used_h < s.driven_today_h) out.window_used_h = 'Can’t be less than the hours driven today.'
  if (!quarter(s.since_break_h) || s.since_break_h < 0 || s.since_break_h > 8) out.since_break_h = '0 to 8, in quarter hours.'
  else if (s.since_break_h > s.driven_today_h) out.since_break_h = 'Can’t be more than the hours driven today.'
  const cap = s.cycle === '60_7' ? 60 : 70
  if (!quarter(s.cycle_used_h) || s.cycle_used_h < 0 || s.cycle_used_h > cap) out.cycle_used_h = `0 to ${cap}, in quarter hours.`
  if (s.cycle !== '70_8' && s.cycle !== '60_7') out.cycle = 'Pick a cycle.'
  if (s.placement !== 'weather' && s.placement !== 'latest') out.placement = 'Pick when to stop.'
  return out
}

export function validHos(s: HosSettings): HosSettings | null {
  return Object.keys(hosProblems(s)).length === 0 ? s : null
}

function parseAddons(q: URLSearchParams): AddonsRequest | undefined {
  const ids = (q.get('addons') ?? '').split(',').filter((id): id is AddonId => (ADDON_IDS as string[]).includes(id))
  if (!ids.length) return undefined
  const out: AddonsRequest = {}
  for (const id of ids) {
    if (id !== 'hos') out[id] = { enabled: true }
  }
  if (ids.includes('hos')) {
    const [d, w, b, c, cycle, placement] = (q.get('hos') ?? '').split(',')
    const s = validHos({
      driven_today_h: Number(d ?? 0),
      window_used_h: Number(w ?? 0),
      since_break_h: Number(b ?? 0),
      cycle_used_h: Number(c ?? 0),
      cycle: (cycle ?? '70_8') as HosSettings['cycle'],
      placement: (placement ?? 'weather') as HosSettings['placement'],
    })
    out.hos = { enabled: true, ...(s ?? DEFAULT_HOS) }
  }
  if (out.parking && !out.hos) delete out.parking
  return enabledAddons(out).length ? out : undefined
}

export function fromSearch(search: string): TripPlanRequest | null {
  const q = new URLSearchParams(search)
  const origin = parsePlace(q.get('from'))
  const destination = parsePlace(q.get('to'))
  const leave = q.get('leave')
  const rawLoad = q.get('load')?.trim()
  const load = rawLoad ? Number(rawLoad) : NaN
  const every = Number(q.get('every'))
  if (!origin || !destination || !leave || Number.isNaN(Date.parse(leave))) return null
  if (!Number.isInteger(load) || load < 0 || load > 80_000 || !INTERVALS.includes(every)) return null
  const addons = parseAddons(q)
  return {
    origin,
    destination,
    departure: new Date(leave).toISOString(),
    load_lb: load,
    interval_mi: every as TripPlanRequest['interval_mi'],
    ...(addons ? { addons } : {}),
  }
}
