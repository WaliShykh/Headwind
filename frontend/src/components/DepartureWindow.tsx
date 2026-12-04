import { memo } from 'react'
import type { DepartureHour } from '../api/types'
import { formatDayTime, formatMiles, formatRiskPair } from '../lib/format'
import { RISK_COLOR } from '../lib/risk'

interface Props {
  hours: DepartureHour[]
  routeId: string
  routeLabel: (id: string) => string
  onPick: (departure: string) => void
  tz: string
}

type Hour = Omit<DepartureHour, 'by_route'>

function forRoute(hours: DepartureHour[], routeId: string): Hour[] {
  return hours.map((e) => {
    const own = e.by_route?.find((b) => b.route_id === routeId)
    return own ? { ...own, offset_h: e.offset_h, departure: e.departure } : e
  })
}

const bad = (e: Hour) => e.no_travel_mi + e.severe_mi + e.high_or_unknown_mi
const keyOf = (e: Hour) => [e.no_travel_mi, e.severe_mi, e.high_or_unknown_mi, e.avg_risk]

function better(a: Hour, b: Hour): boolean {
  const ka = keyOf(a)
  const kb = keyOf(b)
  for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return ka[i] < kb[i]
  return false
}

function colour(e: Hour): string {
  if (e.no_travel_mi > 0) return RISK_COLOR.no_travel
  if (e.severe_mi > 0) return RISK_COLOR.severe
  if (e.high_or_unknown_mi > 0) return RISK_COLOR.high
  return RISK_COLOR.low
}

function DepartureWindowInner({ hours: all, routeId, routeLabel, onPick, tz }: Props) {
  const perRoute = all.some((e) => e.by_route)
  const hours = forRoute(all, routeId)
  if (!hours.length) return null
  const name = routeLabel(routeId)
  const best = hours.reduce((b, e) => (better(e, b) ? e : b), hours[0])
  const now = hours[0]
  // Bar height is the average risk, which every hour has (and which decides
  // between hours with the same High-or-worse miles); colour is the worst
  // level met. So a calm day still shows which hours are calmer.
  const peak = Math.max(0.05, ...hours.map((e) => e.avg_risk))
  const avg = (e: Hour) => e.avg_risk.toFixed(2)
  const later = `Leaving ${formatDayTime(best.departure, tz)} (${best.offset_h} h later)`

  let sentence: string
  if (best.offset_h === 0) {
    sentence =
      bad(now) === 0
        ? 'Leaving as planned is clear of High or worse and has the lowest average risk of the next 24 hours.'
        : 'Leaving as planned is already the best of the next 24 hours.'
  } else if (bad(best) < bad(now)) {
    sentence = `${later} cuts High-or-worse miles from ${formatMiles(bad(now))} to ${formatMiles(bad(best))}.`
  } else {
    // Same High-or-worse miles as planned: it won on average risk.
    const lead = hours.every((e) => bad(e) === 0) ? 'Every hour is clear of High or worse. ' : ''
    const tail = !lead && bad(now) === 0 ? ' Like leaving as planned, it avoids High or worse.' : ''
    const [x, y] = formatRiskPair(best.avg_risk, now.avg_risk)
    sentence = `${lead}${later} has the lowest average risk, ${x} against ${y} as planned.${tail}`
  }

  return (
    <section className="window" aria-labelledby="window-title">
      <div className="section-head">
        <h2 id="window-title">{perRoute ? `Best time to leave on ${name}` : 'Best time to leave'}</h2>
        <p className="muted">{sentence}</p>
      </div>
      <div className="window-bars" role="list">
        {hours.map((e) => (
          <button
            key={e.offset_h}
            type="button"
            role="listitem"
            className={`${e === best && e.offset_h > 0 ? 'best' : ''}${e.offset_h === 0 ? ' planned' : ''}`.trim() || undefined}
            onClick={() => onPick(e.departure)}
            disabled={e.offset_h === 0}
            title={`${formatDayTime(e.departure, tz)}: ${bad(e) ? `${formatMiles(bad(e))} High or worse` : 'no High or worse'}, average risk ${avg(e)}${perRoute ? '' : `, on ${routeLabel(e.route_id)}`}`}
            aria-label={`Leave ${formatDayTime(e.departure, tz)}: ${bad(e) ? `${formatMiles(bad(e))} High or worse` : 'no High or worse miles'}, average risk ${avg(e)}`}
          >
            <i style={{ height: `${10 + (e.avg_risk / peak) * 90}%`, background: colour(e) }} />
          </button>
        ))}
      </div>
      <div className="window-axis" aria-hidden>
        <span>As planned</span>
        <span>+12 h</span>
        <span>+23 h</span>
      </div>
      {best.offset_h > 0 && (
        <button type="button" className="secondary" onClick={() => onPick(best.departure)}>
          Plan leaving {formatDayTime(best.departure, tz)}
        </button>
      )}
    </section>
  )
}

export const DepartureWindow = memo(DepartureWindowInner)
