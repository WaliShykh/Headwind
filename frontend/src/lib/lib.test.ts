import { describe, expect, it } from 'vitest'
import type { Checkpoint } from '../api/types'
import { routeGradient } from '../map/expressions'
import { formatDuration, formatMiles } from './format'
import { defaultDepartureWall } from './tz'
import { decodePolyline } from './polyline'
import { RISK_COLOR, describeDrivers } from './risk'

describe('decodePolyline', () => {
  it('decodes the reference example into [lon, lat]', () => {
    expect(decodePolyline('_p~iF~ps|U_ulLnnqC_mqNvxq`@')).toEqual([
      [-120.2, 38.5],
      [-120.95, 40.7],
      [-126.453, 43.252],
    ])
  })
})

const cp = (mile: number, owned: number, risk: Checkpoint['risk']): Checkpoint => ({
  index: 0, mile, owned_mi: owned, lat: 0, lon: 0, eta: '', data_status: risk ? 'ok' : 'unknown',
  risk, gusty: false, weather: null, drivers: [],
})

describe('routeGradient', () => {
  it('steps colour at each owning checkpoint, ignoring the 0-mile destination', () => {
    const g = routeGradient([cp(0, 25, 'low'), cp(25, 25, 'severe'), cp(50, 20, 'low'), cp(70, 0, 'high')], 70)
    expect(g).toEqual(['step', ['line-progress'], RISK_COLOR.low, 25 / 70, RISK_COLOR.severe, 50 / 70, RISK_COLOR.low])
  })

  it('falls back to a solid colour for single-segment routes', () => {
    const g = routeGradient([cp(0, 8, 'high'), cp(8, 0, 'low')], 8)
    expect(g[0]).toBe('interpolate')
  })

  it('cuts the line off where it has been drawn to', () => {
    const g = routeGradient([cp(0, 25, 'low'), cp(25, 25, 'severe'), cp(50, 20, 'low'), cp(70, 0, 'high')], 70, 0.5)
    expect(g).toEqual(['step', ['line-progress'], RISK_COLOR.low, 25 / 70, RISK_COLOR.severe, 0.5, 'rgba(0,0,0,0)'])
  })
})

describe('format', () => {
  it('formats durations and miles', () => {
    expect(formatDuration(56671)).toBe('15 h 45 min')
    expect(formatDuration(2700)).toBe('45 min')
    expect(formatDuration(7200)).toBe('2 h')
    expect(formatMiles(1017.3)).toBe('1,017 mi')
  })

  it('defaults departure to the next whole hour at least 30 min away', () => {
    expect(defaultDepartureWall(new Date('2026-01-01T16:45:00Z'), 'America/Chicago')).toBe('2026-01-01T12:00')
  })

  it('describes load-rule escalations in plain language', () => {
    expect(describeDrivers([{ type: 'load_rule', level: 'severe', rule: 'wind_35_44_over_40000' }])[0]).toContain(
      'over 40,000 lb',
    )
  })
})
