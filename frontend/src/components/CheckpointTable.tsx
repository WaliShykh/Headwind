import { memo, useMemo } from 'react'
import type { RouteOption } from '../api/types'
import { formatDayTime, formatLocalSecondary, zoneAbbr } from '../lib/format'
import { zoneAt } from '../lib/tz'
import { causesOf, describeDrivers, riskColor, riskLabel } from '../lib/risk'

interface Props {
  route: RouteOption
  intervalMi: number
  hovered: number | null
  current: number | null
  onHover: (index: number | null) => void
  onFocus: (index: number) => void
  tz: string
  zonesKnown: boolean
}

function CheckpointTableInner({ route, intervalMi, hovered, current, onHover, onFocus, tz, zonesKnown }: Props) {
  const placeZones = useMemo(
    () => route.checkpoints.map((c) => (zonesKnown ? zoneAt(c.lat, c.lon) : null)),
    [route.checkpoints, zonesKnown],
  )
  const tzName = zoneAbbr(tz, route.checkpoints[0]?.eta)
  return (
    <section className="checkpoints" aria-labelledby="cp-title">
      <div className="section-head">
        <h2 id="cp-title">Checkpoints on {route.label}</h2>
        <p className="muted">
          {route.hos
            ? `Every ${intervalMi} mi and where each stop is taken; each stretch uses the forecast for when you'll drive it.`
            : `Every ${intervalMi} mi, using the forecast for when you'll reach each one.`}{' '}
          Times are {tzName}, the trip's starting time zone.
        </p>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col" className="num">Mile</th>
              <th scope="col">Arrive ({tzName})</th>
              <th scope="col">Risk</th>
              <th scope="col" className="num">Wind</th>
              <th scope="col" className="num">Rain</th>
              <th scope="col" className="num">Snow</th>
            </tr>
          </thead>
          <tbody onMouseLeave={() => onHover(null)}>
            {route.checkpoints.map((c) => {
              const reasons = describeDrivers(c.drivers)
              const causes = causesOf(c.risk, c.drivers)
              const lead = (k: string) => (causes.includes(k) ? 'num lead' : 'num')
              return (
                <tr
                  key={c.index}
                  className={[hovered === c.index && 'hover', current === c.index && 'now'].filter(Boolean).join(' ') || undefined}
                  onMouseEnter={() => onHover(c.index)}
                  onClick={() => onFocus(c.index)}
                  title={reasons.join('\n') || undefined}
                >
                  <td className="num">
                    <span
                      className="now-dot"
                      title={current === c.index ? "The truck is on this stretch at the timeline's time" : undefined}
                      aria-hidden={current !== c.index}
                    />
                    {Math.round(c.mile)}
                  </td>
                  <td className="when">
                    {formatDayTime(c.eta, tz, { zone: false })}
                    {(() => {
                      const local = formatLocalSecondary(c.eta, tz, placeZones[c.index] ?? null)
                      return local && <span className="sub local">{local} local</span>
                    })()}
                    {c.depart && c.depart !== c.eta && (
                      <span className="sub leave">leave {formatDayTime(c.depart, tz, { zone: false })}</span>
                    )}
                  </td>
                  <td>
                    <span className="pill">
                      <i style={{ background: riskColor(c.risk) }} aria-hidden />
                      {riskLabel(c.risk)}
                    </span>
                    {causes.map((k) => (
                      <span key={k} className={`tag cause-${k}`}>
                        {k}
                      </span>
                    ))}
                    {c.dark && (
                      <svg className="moon" viewBox="0 0 12 12" width="11" height="11" role="img" aria-label="Driven in the dark">
                        <title>Driven in the dark</title>
                        <path d="M8.5 1.2A5 5 0 1 0 10.8 8 4 4 0 0 1 8.5 1.2z" fill="currentColor" />
                      </svg>
                    )}
                  </td>
                  {c.weather ? (
                    <>
                      <td className={lead('wind')}>
                        {c.weather.wind_mph.toFixed(1)}
                        {c.weather.gust_mph != null && <span className="sub"> / {c.weather.gust_mph.toFixed(1)}</span>}
                        {c.gusty && <span className="tag gust">gusty</span>}
                      </td>
                      <td className={lead('rain')}>{c.weather.rain_inhr ? c.weather.rain_inhr.toFixed(2) : '–'}</td>
                      <td className={lead('snow')}>{c.weather.snow_inhr ? c.weather.snow_inhr.toFixed(2) : '–'}</td>
                    </>
                  ) : (
                    <td className="num muted" colSpan={3}>
                      No forecast
                    </td>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export const CheckpointTable = memo(CheckpointTableInner)
