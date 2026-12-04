import { memo, useState } from 'react'
import type { HosStop, ParkingPlace, RouteOption } from '../api/types'
import { formatDayTime } from '../lib/format'
import { useTowns } from '../lib/useTowns'

interface Props {
  route: RouteOption
  attribution?: string
  parkingOn: boolean
  currentStart: string | null
  onFocusStop: (stop: HosStop) => void
  tz: string
}

const STOP_TITLE: Record<HosStop['kind'], string> = {
  break: '30-minute break',
  rest: '10-hour rest',
  restart: '34-hour restart',
}

const REASON: Record<HosStop['reason'], string> = {
  break_8h: 'After 8 hours of driving',
  limit_11h: 'At the 11-hour driving limit',
  window_14h: 'At the end of the 14-hour duty window',
  cycle: 'At the weekly on-duty limit',
  already_at_limit: 'Your clocks are already at a limit',
}

const KIND: Record<ParkingPlace['kind'], string> = {
  truck_stop: 'Truck stop',
  services: 'Service plaza',
  truck_parking: 'Truck parking',
  truck_fuel: 'Fuel, trucks welcome',
  rest_area: 'Rest area',
}

const FEE: Record<ParkingPlace['fee'], string> = {
  free: 'Free',
  paid: 'Paid',
  conditional: 'Fee at some times',
  unknown: 'Fee not listed',
}

function Parking({ places }: { places: ParkingPlace[] }) {
  const [all, setAll] = useState(false)
  if (!places.length) {
    return <p className="park-none">No mapped truck parking within 60 mi before this stop. Plan it with your dispatcher.</p>
  }
  const shown = all ? places : places.slice(0, 2)
  return (
    <>
      <ul className="park-list">
        {shown.map((p) => (
          <li key={`${p.osm_type}${p.osm_id}`}>
            <div className="park-head">
              <a href={p.osm_url} target="_blank" rel="noreferrer">
                {p.name || p.brand || KIND[p.kind]}
              </a>
              <span className={`fee fee-${p.fee}`}>{FEE[p.fee]}</span>
            </div>
            <p className="park-meta">
              {KIND[p.kind]}, {p.mi_before_stop < 0.5 ? 'at the stop' : `${p.mi_before_stop.toFixed(1)} mi before it`}
              {p.off_route_mi >= 0.2 && `, ${p.off_route_mi.toFixed(1)} mi off the route`}
              {p.capacity_hgv != null && `, ${p.capacity_hgv} truck spaces`}
              {p.shower && ', showers'}
              {p.opening_hours === '24/7' && ', open 24/7'}
            </p>
          </li>
        ))}
      </ul>
      {places.length > 2 && (
        <button type="button" className="link-button park-more" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `${places.length - 2} more nearby`}
        </button>
      )}
    </>
  )
}

function StopsPanelInner({ route, attribution, parkingOn, currentStart, onFocusStop, tz }: Props) {
  const hos = route.hos!
  const town = useTowns(hos.stops)
  const rests = hos.stops.filter((s) => s.kind !== 'break').length
  const breaks = hos.stops.length - rests

  return (
    <section className="stops" aria-labelledby="stops-title">
      <div className="section-head">
        <h2 id="stops-title">Stops on {route.label}</h2>
        <p className="muted">
          {hos.stops.length === 0
            ? 'No break or rest needed: the trip fits in your remaining hours.'
            : `${breaks ? `${breaks} break${breaks > 1 ? 's' : ''}` : ''}${breaks && rests ? ' and ' : ''}${rests ? `${rests} rest${rests > 1 ? 's' : ''}` : ''}, arriving ${formatDayTime(hos.arrival, tz)}.`}
        </p>
      </div>
      {hos.stops.length > 0 && (
        <ol className="stop-list">
          {hos.stops.map((s) => {
            const near = town(s.lat, s.lon)
            return (
              <li key={s.start} className={`stop stop-${s.kind}${currentStart === s.start ? ' now' : ''}`}>
                <button type="button" className="stop-main" onClick={() => onFocusStop(s)}>
                  <span className="stop-icon" aria-hidden>
                    {s.kind === 'break' ? '½' : s.kind === 'rest' ? '10' : '34'}
                  </span>
                  <span className="stop-text">
                    <strong>{STOP_TITLE[s.kind]}</strong>
                    <span>
                      Mile {Math.round(s.mile)}
                      {near && <>, near {near}</>}
                    </span>
                    <span className="muted">
                      {formatDayTime(s.start, tz)} to {formatDayTime(s.end, tz)}. {REASON[s.reason]}
                      {s.early_min > 0 && `, taken ${s.early_min >= 60 ? `${(s.early_min / 60).toFixed(s.early_min % 60 ? 1 : 0)} h` : `${s.early_min} min`} early to sit out worse weather ahead`}
                      .
                    </span>
                  </span>
                </button>
                {parkingOn && s.parking && <Parking places={s.parking} />}
              </li>
            )
          })}
        </ol>
      )}
      {parkingOn && attribution && <p className="table-note muted">{attribution}. Fees as mapped; check before you rely on a space.</p>}
    </section>
  )
}

export const StopsPanel = memo(StopsPanelInner)
