import { describe, expect, it } from 'vitest'
import type { Checkpoint, Heatmap, RouteOption } from '../api/types'
import { bandOf, buildGrid, colourOf, valuesAt } from '../map/field'
import { RouteTrack, corridorByHour, darkByHour, routeLevelsByHour, truckAt, tripSpan, worstMoment } from './timeline'
import { DEFAULT_HOS, fromSearch, hosProblems, toSearch } from './share'

describe('field bands follow the spec thresholds', () => {
  it.each([
    ['wind', 24.9, 0], ['wind', 25, 1], ['wind', 35, 2], ['wind', 45, 3], ['wind', 54.9, 3], ['wind', 55, 4],
    ['rain', 9, 0], ['rain', 10, 1], ['rain', 25, 2], ['rain', 50, 3], ['rain', 100, 3], ['rain', 101, 4],
    ['snow', 49, 0], ['snow', 50, 1], ['snow', 100, 2], ['snow', 200, 3], ['snow', 300, 3], ['snow', 301, 4],
    ['risk', 0.4, 0], ['risk', 2, 2], ['risk', 3.6, 4],
  ] as const)('%s %d is level %d', (layer, v, lvl) => {
    expect(bandOf(layer, v)).toBe(lvl)
  })

  it('leaves dry, calm air clear and is continuous across a band edge', () => {
    const px = [0, 0, 0, 0]
    colourOf('rain', 0, px)
    expect(px[3]).toBe(0)
    const below = [0, 0, 0, 0]
    const above = [0, 0, 0, 0]
    colourOf('wind', 24.999, below)
    colourOf('wind', 25, above)
    below.forEach((v, i) => expect(Math.abs(v - above[i])).toBeLessThan(1))
  })
})

const heat = (cells: Heatmap['cells'], hours = 2): Heatmap => ({
  start: '2026-01-01T00:00:00Z', hours, coverage_hours: hours, spacing_deg: 0.5, cells,
})

describe('buildGrid / valuesAt', () => {
  it('places cells on a padded grid and interpolates between hours', () => {
    const g = buildGrid(heat([[40, -100, [0, 4], [10, 50], [0, 0], [0, 0]], [40, -99.5, [1, 1], [30, 30], [0, 0], [0, 0]]]))
    expect([g.nx, g.ny]).toEqual([4, 3])
    const v = valuesAt(g, 'wind', 0.5)
    expect(v[1 * g.nx + 1]).toBeCloseTo(30)
    expect(v[1 * g.nx + 2]).toBeCloseTo(30)
    expect(Number.isNaN(v[0])).toBe(true)
  })

  it('treats hours without a forecast as empty', () => {
    const g = buildGrid(heat([[40, -100, [2, -1], [40, -1], [0, -1], [0, -1]]]))
    expect(valuesAt(g, 'risk', 0.4)[1 * g.nx + 1]).toBe(2)
    expect(Number.isNaN(valuesAt(g, 'risk', 0.6)[1 * g.nx + 1])).toBe(true)
  })
})

const cp = (index: number, mile: number, owned: number, eta: string, risk: Checkpoint['risk']): Checkpoint => ({
  index, mile, owned_mi: owned, lat: 0, lon: 0, eta, data_status: 'ok', risk, gusty: false, weather: null, drivers: [],
})

const route = {
  id: 'r1', label: 'Route A', synthesized: false, distance_mi: 100, duration_s: 7200, geometry: '',
  checkpoints: [
    cp(0, 0, 50, '2026-01-01T01:00:00Z', 'low'),
    cp(1, 50, 50, '2026-01-01T02:00:00Z', 'severe'),
    cp(2, 100, 0, '2026-01-01T03:00:00Z', 'low'),
  ],
} as unknown as RouteOption

const split = {
  ...route,
  checkpoints: [
    cp(0, 0, 50, '2026-01-01T01:00:00Z', 'low'),
    cp(1, 50, 25, '2026-01-01T02:00:00Z', 'low'),
    { ...cp(2, 100, 25, '2026-01-01T03:00:00Z', 'no_travel'), kind: 'destination' as const },
  ],
} as unknown as RouteOption

describe('timeline', () => {
  it('the destination owns the last half of the final stretch', () => {
    const before = truckAt(split, Date.parse('2026-01-01T02:15:00Z'))
    expect(before.mile).toBeCloseTo(62.5)
    expect(before.checkpoint?.index).toBe(1)
    const last = truckAt(split, Date.parse('2026-01-01T02:45:00Z'))
    expect(last.mile).toBeCloseTo(87.5)
    expect(last.checkpoint?.index).toBe(2)
    expect(routeLevelsByHour(split, '2026-01-01T01:00:00Z', 3)).toEqual(['low', 'low', 'no_travel'])
  })

  it('places the truck by the checkpoint ETAs', () => {
    expect(truckAt(route, Date.parse('2026-01-01T00:30:00Z')).phase).toBe('waiting')
    const mid = truckAt(route, Date.parse('2026-01-01T02:30:00Z'))
    expect(mid.phase).toBe('driving')
    expect(mid.mile).toBeCloseTo(75)
    expect(mid.checkpoint?.risk).toBe('severe')
    expect(truckAt(route, Date.parse('2026-01-01T03:00:00Z')).phase).toBe('arrived')
  })

  it('gives the worst level met in each hour, and off when not driving', () => {
    expect(routeLevelsByHour(route, '2026-01-01T00:00:00Z', 5)).toEqual(['off', 'low', 'severe', 'severe', 'off'])
  })

  it('jumps into the worst stretch, even a short one off the hour centre', () => {
    const short = {
      ...route,
      checkpoints: [
        cp(0, 0, 40, '2026-01-01T01:00:00Z', 'low'),
        cp(1, 40, 10, '2026-01-01T02:35:00Z', 'moderate'),
        cp(2, 50, 50, '2026-01-01T02:55:00Z', 'low'),
        cp(3, 100, 0, '2026-01-01T04:00:00Z', 'low'),
      ],
    } as unknown as RouteOption
    const at = worstMoment(short)!
    expect(new Date(at).toISOString()).toBe('2026-01-01T02:45:00.000Z')
    expect(truckAt(short, at).checkpoint?.risk).toBe('moderate')
    expect(worstMoment({ ...route, checkpoints: route.checkpoints.map((c) => ({ ...c, risk: 'low' })) } as RouteOption)).toBeNull()
  })

  it('marks the hours driven mostly in the dark (night add-on)', () => {
    const night = { ...route, checkpoints: route.checkpoints.map((c) => ({ ...c, dark: c.index === 1 })) } as RouteOption
    expect(darkByHour(night, '2026-01-01T00:00:00Z', 5)).toEqual([false, false, true, true, false])
    expect(darkByHour(route, '2026-01-01T00:00:00Z', 5)).toEqual([false, false, false, false, false])
  })

  it('shares the corridor by level among cells with a forecast', () => {
    const rows = corridorByHour(heat([[40, -100, [3, -1], [], [], []], [40, -99.5, [0, 0], [], [], []]]))
    expect(rows[0]).toEqual({ share: [0, 0, 0.5, 0], known: 2 })
    expect(rows[1]).toEqual({ share: [0, 0, 0, 0], known: 1 })
  })
})

describe('share links', () => {
  const req = {
    origin: { label: 'Dallas, Texas', lat: 32.7763, lon: -96.7969 },
    destination: { label: 'Houston, Texas', lat: 29.7589, lon: -95.3677 },
    departure: '2026-01-01T15:00:00.000Z',
    load_lb: 42000,
    interval_mi: 25 as const,
  }

  it('round-trips a request, labels with commas included', () => {
    expect(fromSearch(toSearch(req))).toEqual(req)
  })

  it('rejects incomplete or out-of-range links', () => {
    expect(fromSearch('?from=1,2,A&to=3,4,B&leave=2026-01-01T00:00:00Z&load=90000&every=25')).toBeNull()
    expect(fromSearch('?from=1,2,A&to=3,4,B&leave=2026-01-01T00:00:00Z&load=-1&every=25')).toBeNull()
    expect(fromSearch('?from=1,2,A&to=3,4,B&leave=2026-01-01T00:00:00Z&load=0&every=25')?.load_lb).toBe(0)
    expect(fromSearch('?from=1,2,A&to=3,4,B&leave=2026-01-01T00:00:00Z&load=&every=25')).toBeNull()
    expect(fromSearch('?from=1,2,A&to=3,4,B&leave=2026-01-01T00:00:00Z&every=25')).toBeNull()
    expect(fromSearch('?from=1,2,A&leave=2026-01-01T00:00:00Z&load=1&every=25')).toBeNull()
    expect(fromSearch('?from=x,2,A&to=3,4,B&leave=2026-01-01T00:00:00Z&load=1&every=25')).toBeNull()
  })
})

const withRest = {
  ...route,
  checkpoints: [
    cp(0, 0, 50, '2026-01-01T01:00:00Z', 'low'),
    { ...cp(1, 50, 50, '2026-01-01T02:00:00Z', 'severe'), depart: '2026-01-01T12:00:00Z', kind: 'stop' },
    cp(2, 100, 0, '2026-01-01T13:00:00Z', 'low'),
  ],
  hos: {
    placement: 'latest', driving_s: 7200, elapsed_s: 43200, arrival: '2026-01-01T13:00:00Z',
    stops: [{ kind: 'rest', reason: 'limit_11h', start: '2026-01-01T02:00:00Z', end: '2026-01-01T12:00:00Z', mile: 50, lat: 0, lon: 0, early_min: 0 }],
  },
} as unknown as RouteOption

describe('timeline with driving-hour stops', () => {
  it('parks the truck at the stop, then drives the next stretch after it', () => {
    const parked = truckAt(withRest, Date.parse('2026-01-01T07:00:00Z'))
    expect(parked.phase).toBe('stopped')
    expect(parked.mile).toBe(50)
    expect(parked.stop?.kind).toBe('rest')
    const after = truckAt(withRest, Date.parse('2026-01-01T12:30:00Z'))
    expect(after.phase).toBe('driving')
    expect(after.mile).toBeCloseTo(75)
    expect(after.checkpoint?.risk).toBe('severe')
  })

  it('marks the parked hours as rest, not risk', () => {
    const row = routeLevelsByHour(withRest, '2026-01-01T00:00:00Z', 14)
    expect(row.slice(0, 4)).toEqual(['off', 'low', 'low', 'rest'])
    expect(row.slice(4, 12).every((c) => c === 'rest')).toBe(true)
    expect(row[12]).toBe('severe')
  })

  it('gives the trip span to arrival, stops included', () => {
    expect(tripSpan(withRest).to - tripSpan(withRest).from).toBe(12 * 3600_000)
  })
})

describe('share links with add-ons', () => {
  const base = {
    origin: { label: 'A', lat: 1, lon: 2 },
    destination: { label: 'B', lat: 3, lon: 4 },
    departure: '2026-01-01T15:00:00.000Z',
    load_lb: 42000,
    interval_mi: 25 as const,
  }
  const hos = { enabled: true, driven_today_h: 2.5, window_used_h: 3, since_break_h: 2.5, cycle_used_h: 40, cycle: '60_7', placement: 'latest' } as const

  it('round-trips add-ons and driver clocks', () => {
    const req = { ...base, addons: { hos, parking: { enabled: true }, night: { enabled: true } } }
    expect(fromSearch(toSearch(req))).toEqual(req)
  })

  it('leaves add-ons out when none are on', () => {
    expect(toSearch({ ...base, addons: { night: { enabled: false } } })).not.toContain('addons')
  })

  it('falls back to fresh clocks for invalid ones and drops parking without stops', () => {
    const q = toSearch(base) + '&addons=hos,night&hos=12,3,0,0,70_8,weather'
    expect(fromSearch(q)?.addons?.hos).toEqual({ enabled: true, ...DEFAULT_HOS })
    expect(fromSearch(toSearch(base) + '&addons=parking')?.addons).toBeUndefined()
  })
})

describe('driver clock rules (same as the server)', () => {
  const ok = { ...DEFAULT_HOS, driven_today_h: 8, window_used_h: 9, since_break_h: 8, cycle_used_h: 60 }
  it.each([
    [{}, []],
    [{ driven_today_h: 11.25, window_used_h: 12 }, ['driven_today_h']],
    [{ driven_today_h: 8.1 }, ['driven_today_h']],
    [{ window_used_h: 7.75 }, ['window_used_h']],
    [{ since_break_h: 8.25 }, ['since_break_h']],
    [{ cycle: '60_7', cycle_used_h: 60.25 }, ['cycle_used_h']],
    [{ cycle_used_h: 70 }, []],
  ] as const)('%o -> %o', (patch, fields) => {
    expect(Object.keys(hosProblems({ ...ok, ...patch }))).toEqual(fields)
  })
})

describe('RouteTrack.progress', () => {
  it('places a road mile where the map draws it on a north-south route', () => {
    const ns = { distance_mi: 843, geometry: '_gegE~h`oQyuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?yuf@?{uf@?yuf@?' } as unknown as RouteOption
    const t = new RouteTrack(ns)
    expect(t.progress(0)).toBe(0)
    expect(t.progress(843)).toBeCloseTo(1)
    expect(t.progress(421.5)).toBeCloseTo(0.478, 3)
  })
})
