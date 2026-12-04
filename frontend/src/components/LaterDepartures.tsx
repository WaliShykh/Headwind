import { useEffect, useRef, useState } from 'react'
import { ApiError, isAbort, planTrip } from '../api/client'
import type { RouteOption, TripPlan, TripPlanRequest } from '../api/types'
import { formatDayTime, formatMiles } from '../lib/format'
import { RISK_COLOR } from '../lib/risk'

interface Props {
  plan: TripPlan
  request: TripPlanRequest
  onUse: (plan: TripPlan, request: TripPlanRequest) => void
  tz: string
}

const SHIFTS_H = [3, 6, 12]
const MAX_AHEAD_MS = 7 * 24 * 3600_000 - 60_000

type Row =
  | { shift: number; state: 'loading' }
  | { shift: number; state: 'done'; plan: TripPlan; request: TripPlanRequest }
  | { shift: number; state: 'error'; message: string }

const best = (p: TripPlan): RouteOption => p.routes.find((r) => r.id === p.recommended_route_id)!
const riskyMiles = (r: RouteOption) => {
  const m = r.summary.miles_by_level
  return m.high + m.severe + m.no_travel
}

function Miles({ route }: { route: RouteOption }) {
  const m = route.summary.miles_by_level
  const parts = (['no_travel', 'severe', 'high'] as const).filter((l) => m[l] > 0)
  if (parts.length === 0) return <span className="ld-clear">None</span>
  return (
    <span className="ld-miles">
      {parts.map((l) => (
        <span key={l}>
          <i style={{ background: RISK_COLOR[l] }} aria-hidden />
          {formatMiles(m[l])}
        </span>
      ))}
    </span>
  )
}

export function LaterDepartures({ plan, request, onUse, tz }: Props) {
  const [rows, setRows] = useState<Row[] | null>(null)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  async function compare() {
    abort.current?.abort()
    const ctrl = new AbortController()
    abort.current = ctrl
    const base = Date.parse(request.departure)
    const shifts = SHIFTS_H.filter((h) => base + h * 3600_000 - Date.now() <= MAX_AHEAD_MS)
    setRows(shifts.map((shift) => ({ shift, state: 'loading' })))
    for (const shift of shifts) {
      const req = { ...request, departure: new Date(base + shift * 3600_000).toISOString() }
      let row: Row
      try {
        row = { shift, state: 'done', plan: await planTrip(req, ctrl.signal), request: req }
      } catch (err) {
        if (isAbort(err)) return
        row = { shift, state: 'error', message: err instanceof ApiError && err.code === 'BUSY' ? 'Planner busy' : 'Couldn’t plan' }
      }
      setRows((rs) => rs?.map((r) => (r.shift === shift ? row : r)) ?? null)
    }
  }

  const now = best(plan)
  const better = rows?.find((r) => r.state === 'done' && riskyMiles(best(r.plan)) < riskyMiles(now))

  return (
    <section className="later" aria-labelledby="later-title">
      <div className="section-head">
        <h2 id="later-title">Leave later?</h2>
        <p className="muted">
          {riskyMiles(now) > 0
            ? `${now.label} has ${formatMiles(riskyMiles(now))} at High or worse. See whether waiting helps.`
            : 'See how the trip looks if you set off later.'}
        </p>
      </div>
      {!rows ? (
        <button type="button" className="secondary" onClick={compare}>
          Compare leaving 3, 6 and 12 hours later
        </button>
      ) : (
        <table className="ld-table">
          <thead>
            <tr>
              <th scope="col">Leave</th>
              <th scope="col">Best route</th>
              <th scope="col">High or worse</th>
              <th scope="col">
                <span className="sr-only">Action</span>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr className="current">
              <td>{formatDayTime(plan.departure, tz)}</td>
              <td>{now.label}</td>
              <td>
                <Miles route={now} />
              </td>
              <td className="ld-act muted">Current</td>
            </tr>
            {rows.map((r) => (
              <tr key={r.shift} className={r === better ? 'better' : undefined}>
                <td>
                  {formatDayTime(Date.parse(request.departure) + r.shift * 3600_000, tz)}
                  <span className="sub"> +{r.shift} h</span>
                </td>
                {r.state === 'loading' && (
                  <td colSpan={3}>
                    <span className="spinner small" aria-hidden /> <span className="muted">Planning</span>
                  </td>
                )}
                {r.state === 'error' && (
                  <td colSpan={3} className="muted">
                    {r.message}
                  </td>
                )}
                {r.state === 'done' && (
                  <>
                    <td>{best(r.plan).label}</td>
                    <td>
                      <Miles route={best(r.plan)} />
                    </td>
                    <td className="ld-act">
                      <button type="button" className="link-button" onClick={() => onUse(r.plan, r.request)}>
                        Switch
                      </button>
                    </td>
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
