import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { SelectionIndicator, ToggleButton, ToggleButtonGroup } from 'react-aria-components'
import type { Heatmap, RouteOption } from '../api/types'
import { formatClock, formatDayDateTime, formatDayTime, formatDuration } from '../lib/format'
import { LEVELS, RISK_COLOR, RISK_LABEL, causesOf, riskColor, riskLabel } from '../lib/risk'
import { corridorByHour, darkByHour, type HourCell, hourOf, routeLevelsByHour, truckAt, tripSpan, worstMoment } from '../lib/timeline'
import type { FieldLayer } from '../map/field'

interface Props {
  heatmap: Heatmap
  route: RouteOption | null
  departure: string
  destinationLabel: string
  hour: number
  onHour: (h: number) => void
  layer: FieldLayer
  onLayer: (l: FieldLayer) => void
  tz: string
}

const HOURS_PER_SECOND = 4
const DRIVE_SECONDS = 6
const HOUR = 3600_000

const LAYERS: { id: FieldLayer; label: string }[] = [
  { id: 'risk', label: 'Risk' },
  { id: 'wind', label: 'Wind' },
  { id: 'rain', label: 'Rain' },
  { id: 'snow', label: 'Snow' },
]

const KEY: Record<Exclude<FieldLayer, 'risk'>, { note: string; ranges: string[] }> = {
  wind: { note: 'Sustained wind, mph. Load rules not applied.', ranges: ['<25', '25–34', '35–44', '45–54', '≥55'] },
  rain: { note: 'Rain, in/hr. A shared edge takes the higher level.', ranges: ['<0.10', '0.10–0.25', '0.25–0.50', '0.50–1.00', '>1.00'] },
  snow: { note: 'Snow, in/hr. A shared edge takes the higher level.', ranges: ['<0.5', '0.5–1.0', '1.0–2.0', '2.0–3.0', '>3.0'] },
}

const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

function TimeDockInner({ heatmap, route, departure, destinationLabel, hour, onHour, layer, onLayer, tz }: Props) {
  const max = heatmap.hours - 1
  const cols = heatmap.hours
  const start = useMemo(() => Date.parse(heatmap.start), [heatmap.start])
  const at = start + hour * HOUR
  const [playing, setPlaying] = useState(false)
  const [peek, setPeek] = useState<number | null>(null)
  const track = useRef<HTMLDivElement>(null)

  const hourRef = useRef(hour)
  useEffect(() => {
    hourRef.current = hour
  }, [hour])
  const driveRef = useRef<[number, number]>([0, 0])
  useEffect(() => {
    if (!playing) return
    let raf = 0
    let last = performance.now()
    const tick = (now: number) => {
      const h = hourRef.current
      const driving = h >= driveRef.current[0] && h < driveRef.current[1]
      const pace = driving ? Math.min(HOURS_PER_SECOND, Math.max(0.5, (driveRef.current[1] - driveRef.current[0]) / DRIVE_SECONDS)) : HOURS_PER_SECOND
      const next = h + ((now - last) / 1000) * (reducedMotion() ? 1 : pace)
      last = now
      if (next >= max) {
        onHour(max)
        setPlaying(false)
        return
      }
      onHour(next)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing, max, onHour])

  const togglePlay = useCallback(() => {
    if (!playing && hourRef.current >= max - 0.01) onHour(0)
    setPlaying(!playing)
  }, [playing, max, onHour])

  const truckRow = useMemo(() => (route ? routeLevelsByHour(route, heatmap.start, cols) : []), [route, heatmap.start, cols])
  const darkRow = useMemo(() => (route ? darkByHour(route, heatmap.start, cols) : []), [route, heatmap.start, cols])
  const hasNight = darkRow.some(Boolean)
  const corridor = useMemo(() => corridorByHour(heatmap), [heatmap])
  const peak = Math.max(0.25, ...corridor.map((c) => c.share.reduce((a, b) => a + b, 0)))
  const depHour = hourOf(heatmap.start, departure)
  // Arrival from the route's own times: with driving-hour stops it is later
  // than departure + drive time.
  const arrHour = route ? hourOf(heatmap.start, tripSpan(route).to) : Infinity
  useEffect(() => {
    driveRef.current = [depHour, arrHour]
  }, [depHour, arrHour])
  const worstHour = useMemo(() => {
    const at = route ? worstMoment(route) : null
    return at === null ? -1 : hourOf(heatmap.start, at)
  }, [route, heatmap.start])
  // The PDF's 0–48 hour scale, counted from the departure hour; a multi-day
  // trip (driving-hour stops) gets a longer scale in whole days.
  const ticks = useMemo(() => {
    const step = max > 48 ? 24 : 12
    return Array.from({ length: Math.floor(max / step) + 1 }, (_, i) => i * step)
  }, [max])
  const truck = route ? truckAt(route, at) : null

  const x = (h: number) => `${((h + 0.5) / cols) * 100}%`

  const hourFromPointer = (clientX: number) => {
    const r = track.current!.getBoundingClientRect()
    return Math.min(max, Math.max(0, ((clientX - r.left) / r.width) * cols - 0.5))
  }
  const onPointerDown = (e: React.PointerEvent) => {
    if (e.button !== 0) return
    e.currentTarget.setPointerCapture(e.pointerId)
    setPlaying(false)
    onHour(hourFromPointer(e.clientX))
  }
  const onPointerMove = (e: React.PointerEvent) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      setPeek(null)
      onHour(hourFromPointer(e.clientX))
    } else if (e.pointerType === 'mouse') setPeek(Math.round(hourFromPointer(e.clientX) * 4) / 4)
  }
  const onKeyDown = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 6 : 1
    const h = hourRef.current
    const keys: Record<string, number> = {
      ArrowRight: Math.floor(h + 1e-6) + step,
      ArrowUp: Math.floor(h + 1e-6) + step,
      ArrowLeft: Math.ceil(h - 1e-6) - step,
      ArrowDown: Math.ceil(h - 1e-6) - step,
      PageUp: h + 6,
      PageDown: h - 6,
      Home: 0,
      End: max,
    }
    if (e.key === ' ') {
      e.preventDefault()
      togglePlay()
      return
    }
    if (!(e.key in keys)) return
    e.preventDefault()
    setPlaying(false)
    onHour(Math.min(max, Math.max(0, keys[e.key])))
  }
  const jump = (h: number) => {
    setPlaying(false)
    onHour(Math.min(max, Math.max(0, h)))
  }

  const sinceDep = (at - Date.parse(departure)) / 1000
  const relative =
    Math.abs(sinceDep) < 60
      ? 'At departure'
      : sinceDep < 0
        ? `${formatDuration(-sinceDep)} before departure`
        : `${formatDuration(sinceDep)} after departure`
  const valueText = `${formatDayDateTime(at, tz)}, ${relative.toLowerCase()}`

  return (
    <section className="dock" aria-label="Forecast timeline">
      <div className="dock-head">
        <button
          type="button"
          className="play"
          onClick={togglePlay}
          aria-label={playing ? 'Pause the forecast' : 'Play the forecast'}
        >
          {playing ? (
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden>
              <rect x="3" y="2" width="3.5" height="12" rx="1" fill="currentColor" />
              <rect x="9.5" y="2" width="3.5" height="12" rx="1" fill="currentColor" />
            </svg>
          ) : (
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden>
              <path d="M4.5 2.5v11l9-5.5z" fill="currentColor" />
            </svg>
          )}
        </button>
        <div className="dock-when">
          <strong>{formatDayDateTime(at, tz)}</strong>
          <span>{relative}</span>
        </div>
        {route && truck && (
          <p className="dock-truck" aria-live="polite">
            {truck.phase === 'waiting' && <>Truck waiting to leave at {formatClock(departure, tz)}</>}
            {truck.phase === 'arrived' && <>Arrived at {destinationLabel.split(',')[0]}</>}
            {truck.phase === 'stopped' && (
              <>
                <i className="parked" aria-hidden />
                <span>
                  <b>
                    {truck.stop?.kind === 'break' ? 'On a 30-minute break' : truck.stop?.kind === 'restart' ? 'On a 34-hour restart' : 'Resting 10 hours'}
                  </b>{' '}
                  at mile {Math.round(truck.mile)}
                  {truck.stop && <span className="dock-wx">, back on the road {formatClock(truck.stop.end, tz)}</span>}
                </span>
              </>
            )}
            {truck.phase === 'driving' && truck.checkpoint && (
              <>
                <i style={{ background: riskColor(truck.checkpoint.risk) }} aria-hidden />
                <span>
                  <b>{riskLabel(truck.checkpoint.risk)}</b>
                  {causesOf(truck.checkpoint.risk, truck.checkpoint.drivers).length > 0 &&
                    ` from ${causesOf(truck.checkpoint.risk, truck.checkpoint.drivers).join(' and ')}`}{' '}
                  at mile {Math.round(truck.mile)} of{' '}
                  {Math.round(route.distance_mi)}
                  {truck.checkpoint.dark && ', in the dark'}
                  {truck.checkpoint.weather && (
                    <span className="dock-wx">
                      , wind {Math.round(truck.checkpoint.weather.wind_mph)} mph
                      {truck.checkpoint.weather.rain_inhr > 0 && `, rain ${truck.checkpoint.weather.rain_inhr.toFixed(2)} in/hr`}
                      {truck.checkpoint.weather.snow_inhr > 0 && `, snow ${truck.checkpoint.weather.snow_inhr.toFixed(2)} in/hr`}
                    </span>
                  )}
                </span>
              </>
            )}
          </p>
        )}
        <ToggleButtonGroup
          className="layers"
          aria-label="Map shows"
          selectionMode="single"
          disallowEmptySelection
          selectedKeys={[layer]}
          onSelectionChange={(keys) => {
            const k = [...keys][0]
            if (k) onLayer(k as FieldLayer)
          }}
        >
          {LAYERS.map((l) => (
            <ToggleButton key={l.id} id={l.id} className="seg-option">
              <SelectionIndicator className="seg-indicator" />
              <span className="seg-text">{l.label}</span>
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
      </div>

      <div className="tl">
        <div className="tl-labels" aria-hidden>
          <span>{route ? route.label : 'Route'}</span>
          <span>Corridor</span>
        </div>
        <div
          ref={track}
          className="tl-track"
          style={{ '--cols': cols, '--p': (hour + 0.5) / cols } as React.CSSProperties}
          role="slider"
          tabIndex={0}
          aria-label="Forecast time"
          aria-valuemin={0}
          aria-valuemax={max}
          aria-valuenow={Math.round(hour * 10) / 10}
          aria-valuetext={valueText}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerLeave={() => setPeek(null)}
          onKeyDown={onKeyDown}
        >
          <div className="tl-row truck-row">
            {truckRow.map((c: HourCell, h) => (
              <span
                key={h}
                className={[c === 'off' || c === 'unknown' || c === 'rest' ? c : '', darkRow[h] ? 'dark' : ''].join(' ').trim() || undefined}
                style={c !== 'off' && c !== 'unknown' && c !== 'rest' ? { background: RISK_COLOR[c] } : undefined}
              />
            ))}
          </div>
          <div className="tl-row corridor-row">
            {corridor.map((c, h) => (
              <span key={h} className={c.known === 0 ? 'unknown' : undefined}>
                {[3, 2, 1, 0].map((i) =>
                  c.share[i] > 0 ? (
                    <i key={i} style={{ height: `${(c.share[i] / peak) * 100}%`, background: RISK_COLOR[LEVELS[i + 1]] }} />
                  ) : null,
                )}
              </span>
            ))}
          </div>
          {heatmap.coverage_hours < cols && (
            <div className="tl-beyond" style={{ left: `${(heatmap.coverage_hours / cols) * 100}%` }} title="Past the end of the forecast" />
          )}
          <div className="tl-axis" aria-hidden>
            {ticks.map((h) => (
              <span key={h} className="tl-tick" style={{ left: x(h) }}>
                {Math.abs(h - arrHour) < 3 ? '' : `${h} h`}
              </span>
            ))}
            {arrHour <= max && (
              <span className="tl-arrive" style={{ left: x(arrHour) }}>
                Arrive
              </span>
            )}
          </div>
          <div className="tl-lane" aria-hidden>
            {peek != null && Math.abs(peek - hour) > 0.4 && (
              <div className="tl-peek" style={{ '--p': (peek + 0.5) / cols } as React.CSSProperties}>
                <span>{formatDayTime(start + peek * HOUR, tz)}</span>
              </div>
            )}
            <div className="tl-head">
              <span />
            </div>
          </div>
        </div>
      </div>

      <div className="dock-foot">
        <div className="jumps">
          <button type="button" onClick={() => jump(depHour)}>
            Departure
          </button>
          <button type="button" onClick={() => jump(worstHour)} disabled={worstHour < 0}>
            {worstHour < 0 ? 'No risky stretch' : 'Worst stretch'}
          </button>
          <button type="button" onClick={() => jump(arrHour)} disabled={arrHour > max}>
            Arrival
          </button>
        </div>
        <div className="key">
          <ul aria-label="Map colours">
            {LEVELS.map((l, i) => (
              <li key={l}>
                <i style={{ background: RISK_COLOR[l] }} aria-hidden />
                {layer === 'risk' ? RISK_LABEL[l] : KEY[layer].ranges[i]}
              </li>
            ))}
            {hasNight && (
              <li className="key-night">
                <i aria-hidden />
                Driving in the dark
              </li>
            )}
          </ul>
        </div>
      </div>
    </section>
  )
}

export const TimeDock = memo(TimeDockInner)
