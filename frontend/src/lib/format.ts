const nf0 = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

export function formatMiles(mi: number): string {
  return `${nf0.format(mi)} mi`
}

export function formatDuration(seconds: number): string {
  const minutes = Math.round(seconds / 60)
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h === 0) return `${m} min`
  return m === 0 ? `${h} h` : `${h} h ${m} min`
}

export function formatLb(lb: number): string {
  return `${nf0.format(lb)} lb`
}

const formatters = new Map<string, Intl.DateTimeFormat>()
function fmt(tz: string, opts: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${tz}|${JSON.stringify(opts)}`
  let f = formatters.get(key)
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', { ...opts, timeZone: tz, hour12: true })
    formatters.set(key, f)
  }
  return f
}

type Parts = Partial<Record<Intl.DateTimeFormatPartTypes, string>>
function parts(d: Date, tz: string, opts: Intl.DateTimeFormatOptions): Parts {
  const out: Parts = {}
  for (const p of fmt(tz, opts).formatToParts(d)) out[p.type] = p.value
  return out
}

const toDate = (v: string | Date | number) => (v instanceof Date ? v : new Date(v))

export function formatDayTime(iso: string | Date | number, tz: string, { zone = true } = {}): string {
  const p = parts(toDate(iso), tz, { weekday: 'short', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })
  return `${p.weekday} ${p.hour}:${p.minute} ${p.dayPeriod}${zone ? ` ${p.timeZoneName}` : ''}`
}

export function formatDayDateTime(iso: string | Date | number, tz: string): string {
  const p = parts(toDate(iso), tz, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  })
  return `${p.weekday}, ${p.month} ${p.day}, ${p.hour}:${p.minute} ${p.dayPeriod} ${p.timeZoneName}`
}

export function formatClock(iso: string | Date | number, tz: string): string {
  const p = parts(toDate(iso), tz, { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })
  return `${p.hour}:${p.minute} ${p.dayPeriod} ${p.timeZoneName}`
}

export function zoneAbbr(tz: string, at: string | Date | number = Date.now()): string {
  return parts(toDate(at), tz, { timeZoneName: 'short' }).timeZoneName ?? tz
}

function offsetMin(d: Date, tz: string): number {
  const p = parts(d, tz, { year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' })
  const h = Number(p.hour) % 12 + (p.dayPeriod === 'PM' ? 12 : 0)
  const wall = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), h, Number(p.minute), Number(p.second))
  return Math.round((wall - Math.floor(d.getTime() / 1000) * 1000) / 60_000)
}

export function formatLocalSecondary(iso: string | Date | number, tripTz: string, placeTz: string | null): string | null {
  if (!placeTz || placeTz === tripTz) return null
  const d = toDate(iso)
  return offsetMin(d, placeTz) === offsetMin(d, tripTz) ? null : formatClock(d, placeTz)
}

export function formatRate(v: number, unit: string): string {
  return v === 0 ? '0' : `${v.toFixed(v < 0.1 ? 3 : 2)} ${unit}`
}
