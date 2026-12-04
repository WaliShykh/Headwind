import { afterEach, describe, expect, it } from 'vitest'
import { formatClock, formatDayDateTime, formatDayTime, formatLocalSecondary, zoneAbbr } from './format'
import {
  BROWSER_TZ,
  defaultDepartureWall,
  departureInstant,
  departureWall,
  instantToWall,
  isSkippedWall,
  setLookupForTests,
  wallToInstant,
  zoneAt,
  zoneOf,
} from './tz'

const CHI = 'America/Chicago'
const iso = (wall: string, tz: string) => wallToInstant(wall, tz)?.toISOString()

describe('typed departure -> instant, in the origin zone', () => {
  it.each([
    ['America/Chicago', '2026-12-04T08:00', '2026-12-04T14:00:00.000Z'],
    ['America/Chicago', '2026-07-04T08:00', '2026-07-04T13:00:00.000Z'],
    ['America/Los_Angeles', '2026-12-04T08:00', '2026-12-04T16:00:00.000Z'],
    ['America/Phoenix', '2026-07-04T08:00', '2026-07-04T15:00:00.000Z'],
    ['America/Phoenix', '2026-12-04T08:00', '2026-12-04T15:00:00.000Z'],
    ['America/Denver', '2026-12-04T08:00', '2026-12-04T15:00:00.000Z'],
    ['America/Denver', '2026-07-04T08:00', '2026-07-04T14:00:00.000Z'],
  ])('%s %s is %s', (tz, wall, want) => {
    expect(iso(wall, tz)).toBe(want)
  })

  it('a viewer in New York planning from LA gets LA time, not New York time', () => {
    expect(iso('2026-12-04T08:00', 'America/Los_Angeles')).toBe('2026-12-04T16:00:00.000Z')
  })

  it('spring forward: a skipped time moves forward by the gap', () => {
    expect(iso('2026-03-08T02:30', CHI)).toBe('2026-03-08T08:30:00.000Z')
    expect(isSkippedWall('2026-03-08T02:30', CHI)).toBe(true)
    expect(isSkippedWall('2026-03-08T01:59', CHI)).toBe(false)
    expect(iso('2026-03-08T01:59', CHI)).toBe('2026-03-08T07:59:00.000Z')
  })

  it('fall back: a repeated time means the earlier one', () => {
    expect(iso('2026-11-01T01:30', CHI)).toBe('2026-11-01T06:30:00.000Z')
    expect(iso('2026-11-01T02:30', CHI)).toBe('2026-11-01T08:30:00.000Z')
  })

  it('round-trips every non-skipped wall time', () => {
    for (const wall of ['2026-01-15T00:00', '2026-06-30T23:59', '2026-11-01T01:30', '2026-03-08T03:00']) {
      expect(instantToWall(wallToInstant(wall, CHI)!, CHI)).toBe(wall)
    }
  })

  it('unparseable input is null, not an exception', () => {
    expect(wallToInstant('', CHI)).toBeNull()
    expect(wallToInstant('tomorrow', CHI)).toBeNull()
  })

  it('default departure is the next whole hour, 30+ min ahead, in the zone', () => {
    const now = new Date('2026-12-04T14:40:00Z')
    expect(defaultDepartureWall(now, CHI)).toBe('2026-12-04T10:00')
    expect(defaultDepartureWall(now, 'America/Los_Angeles')).toBe('2026-12-04T08:00')
  })
})

describe('trip-time formatting (US English, zone always explicit)', () => {
  const t = '2026-12-04T06:40:00Z'
  it('day and time, with the zone name', () => {
    expect(formatDayTime(t, CHI)).toBe('Fri 12:40 AM CST')
    expect(formatDayTime(t, CHI, { zone: false })).toBe('Fri 12:40 AM')
    expect(formatDayTime('2026-07-04T18:05:00Z', CHI)).toBe('Sat 1:05 PM CDT')
    expect(formatDayDateTime(t, CHI)).toBe('Fri, Dec 4, 12:40 AM CST')
    expect(formatClock(t, 'America/Denver')).toBe('11:40 PM MST')
  })

  it('zone names follow DST; Arizona stays MST', () => {
    expect(zoneAbbr(CHI, '2026-12-04T12:00:00Z')).toBe('CST')
    expect(zoneAbbr(CHI, '2026-07-04T12:00:00Z')).toBe('CDT')
    expect(zoneAbbr('America/Phoenix', '2026-07-04T12:00:00Z')).toBe('MST')
  })

  it('shows a checkpoint’s own clock only when it differs from trip time', () => {
    expect(formatLocalSecondary(t, CHI, 'America/Denver')).toBe('11:40 PM MST')
    expect(formatLocalSecondary(t, CHI, CHI)).toBeNull()
    expect(formatLocalSecondary(t, CHI, 'America/Indiana/Knox')).toBeNull()
    expect(formatLocalSecondary(t, CHI, null)).toBeNull()
    expect(formatLocalSecondary('2026-12-04T18:00:00Z', 'America/Denver', 'America/Phoenix')).toBeNull()
    expect(formatLocalSecondary('2026-07-04T18:00:00Z', 'America/Denver', 'America/Phoenix')).toBe('11:00 AM MST')
  })
})

describe('zone lookup', () => {
  afterEach(() => setLookupForTests(null))

  it('is null until the lookup has loaded, then the place’s zone', () => {
    setLookupForTests(null)
    expect(zoneAt(32.78, -96.8)).toBeNull()
    setLookupForTests(() => 'America/Chicago')
    expect(zoneAt(32.78, -96.8)).toBe('America/Chicago')
  })

  it('rejects junk answers and ocean (Etc/) zones', () => {
    setLookupForTests(() => 'Not/AZone')
    expect(zoneAt(1, 2)).toBeNull()
    setLookupForTests(() => 'Etc/GMT+6')
    expect(zoneAt(1, 2)).toBeNull()
    setLookupForTests(() => {
      throw new Error('bad coords')
    })
    expect(zoneAt(1, 2)).toBeNull()
    expect(zoneAt(Number.NaN, 2)).toBeNull()
  })

  it('the real lookup knows US borders', async () => {
    const real = (await import('@photostructure/tz-lookup')).default as (a: number, b: number) => string
    setLookupForTests(real)
    expect(zoneAt(31.7619, -106.485)).toBe('America/Denver')
    expect(zoneAt(31.0399, -104.8307)).toBe('America/Chicago')
    expect(zoneAt(33.4484, -112.074)).toBe('America/Phoenix')
    expect(zoneAt(36.135, -111.2399)).toBe('America/Denver')
    expect(zoneAt(37.9716, -87.5711)).toBe('America/Chicago')
    expect(zoneAt(39.7684, -86.1581)).toBe('America/Indiana/Indianapolis')
  })

  it('the browser zone is a real zone (the fallback)', () => {
    expect(() => new Intl.DateTimeFormat('en-US', { timeZone: BROWSER_TZ })).not.toThrow()
  })
})

describe('no conversion before the origin zone is known', () => {
  afterEach(() => setLookupForTests(null))
  const dallas = { lat: 32.7763, lon: -96.7969 }

  it('zoneOf waits for the lookup instead of answering with the browser zone', async () => {
    setLookupForTests(null)
    expect(zoneAt(dallas.lat, dallas.lon)).toBeNull()
    expect(await zoneOf(dallas)).toEqual({ tz: 'America/Chicago', source: 'origin', pending: false })
  })

  it('a time typed before the lookup loaded is sent as origin time', async () => {
    setLookupForTests(null)
    const typed = { kind: 'wall' as const, wall: '2026-12-04T08:00' }
    const tz = (await zoneOf(dallas)).tz
    expect(departureInstant(typed, tz, 0)?.toISOString()).toBe('2026-12-04T14:00:00.000Z')
    expect(departureInstant(typed, 'Asia/Karachi', 0)?.toISOString()).toBe('2026-12-04T03:00:00.000Z')
  })

  it('no zone for the place falls back to the browser zone, labelled as such', async () => {
    setLookupForTests(() => 'Etc/GMT+6')
    expect(await zoneOf(dallas)).toEqual({ tz: BROWSER_TZ, source: 'browser', pending: false })
  })

  it('the default and shared-link departures follow the zone they are read in', () => {
    const shownAt = Date.parse('2026-12-04T14:40:00Z')
    expect(departureWall({ kind: 'default' }, 'America/Chicago', shownAt)).toBe('2026-12-04T10:00')
    const link = { kind: 'instant' as const, at: '2026-12-04T15:00:00Z' }
    expect(departureWall(link, 'America/Denver', shownAt)).toBe('2026-12-04T08:00')
    expect(departureInstant(link, 'Asia/Karachi', shownAt)?.toISOString()).toBe('2026-12-04T15:00:00.000Z')
  })
})
