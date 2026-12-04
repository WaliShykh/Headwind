import { memo } from 'react'
import { RadioButton, RadioField, SelectionIndicator } from 'react-aria-components'
import type { RouteOption } from '../api/types'
import { formatDayTime, formatDuration, formatMiles } from '../lib/format'
import { LEVELS, RISK_LABEL, riskColor } from '../lib/risk'
import { RiskStrip } from './RiskStrip'

interface Props {
  route: RouteOption
  departure: string
  tz: string
  order: number
}

function RouteCardInner({ route, departure, order, tz }: Props) {
  const s = route.summary
  const arrival = route.hos ? new Date(route.hos.arrival) : new Date(new Date(departure).getTime() + route.duration_s * 1000)
  const rests = route.hos?.stops.filter((st) => st.kind !== 'break').length ?? 0
  const breaks = (route.hos?.stops.length ?? 0) - rests
  const risky = LEVELS.filter((l) => l !== 'low' && s.miles_by_level[l] > 0).reverse()

  return (
    <RadioField value={route.id} className="rc-field">
      <RadioButton className="route-card reveal" style={{ '--i': order } as React.CSSProperties}>
      <SelectionIndicator className="rc-indicator" />
      <span className="rc-head">
        <span className="rc-name">{route.label}</span>
        {s.recommended && <span className="badge solid">Recommended</span>}
        {route.synthesized && (
          <span className="badge" title="Built by routing through a point beside the fastest route, to give a genuinely different option.">
            Detour
          </span>
        )}
        {s.incomplete && (
          <span className="badge warn" title="Some checkpoints have no forecast; they count as unknown.">
            Partial forecast
          </span>
        )}
      </span>

      <span className="rc-facts">
        <span>
          <span className="rc-k">Drive time</span>
          <span className="rc-v">{formatDuration(route.duration_s)}</span>
        </span>
        <span>
          <span className="rc-k">Distance</span>
          <span className="rc-v">{formatMiles(route.distance_mi)}</span>
        </span>
        <span>
          <span className="rc-k">Arrives</span>
          <span className="rc-v">{formatDayTime(arrival, tz)}</span>
        </span>
      </span>

      {(route.hos || route.night) && (
        <span className="rc-extra">
          {route.hos && (
            <span>
              {route.hos.stops.length === 0
                ? 'No stops needed'
                : [rests && `${rests} rest${rests > 1 ? 's' : ''}`, breaks && `${breaks} break${breaks > 1 ? 's' : ''}`].filter(Boolean).join(', ')}
              , {formatDuration(route.hos.elapsed_s)} door to door
            </span>
          )}
          {route.night && <span>{route.night.dark_mi > 0 ? `${formatMiles(route.night.dark_mi)} in the dark` : 'All in daylight'}</span>}
        </span>
      )}

      <RiskStrip checkpoints={route.checkpoints} distanceMi={route.distance_mi} />

      <span className="rc-risk">
        {risky.length === 0 && s.unknown_mi === 0 ? (
          'Low risk the whole way'
        ) : (
          <>
            {risky.map((l) => (
              <span key={l} className="rc-level">
                <i style={{ background: riskColor(l) }} aria-hidden />
                {RISK_LABEL[l]} {formatMiles(s.miles_by_level[l])}
              </span>
            ))}
            {s.unknown_mi > 0 && (
              <span className="rc-level">
                <i className="unknown" aria-hidden />
                Unknown {formatMiles(s.unknown_mi)}
              </span>
            )}
          </>
        )}
      </span>
      </RadioButton>
    </RadioField>
  )
}

export const RouteCard = memo(RouteCardInner)
