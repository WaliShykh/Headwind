import { memo, useMemo, useState } from 'react'
import { parseDateTime } from '@internationalized/date'
import {
  Button,
  Calendar,
  CalendarCell,
  CalendarGrid,
  DateInput,
  DatePicker,
  DateSegment,
  Dialog,
  Group,
  Heading,
  Input,
  Label,
  NumberField,
  Popover,
  Text,
} from 'react-aria-components'
import type { AddonInfo, AddonsRequest, Place, TripPlanRequest } from '../api/types'
import { zoneAbbr } from '../lib/format'
import { departureInstant, departureWall, instantToWall, isSkippedWall, usePlaceZone, zoneOf } from '../lib/tz'
import type { DepartureInput } from '../lib/tz'
import { DEFAULT_HOS, enabledAddons, hosProblems, validHos } from '../lib/share'
import { AddonsPanel } from './AddonsPanel'
import { PlaceInput } from './PlaceInput'
import { Segmented, Spinner } from './ui'

export type FieldErrors = Partial<Record<'origin' | 'destination' | 'departure' | 'load_lb' | 'interval_mi', string>>

interface Props {
  busy: boolean
  serverErrors: FieldErrors
  onSubmit: (req: TripPlanRequest) => void
  sync?: { req: TripPlanRequest; nonce: number } | null
  offered?: AddonInfo[]
  addonErrors?: Record<string, string>
  applyAddonsNow?: boolean
}

const INTERVALS = [10, 25, 50] as const
const INTERVAL_OPTIONS = INTERVALS.map((v) => ({ value: v, label: `${v} mi` }))

function toPickerValue(v: string) {
  try {
    return v ? parseDateTime(v) : null
  } catch {
    return null
  }
}
const MAX_LOAD = 80_000

function departureError(dep: Date | null, now: number): string | undefined {
  if (!dep || Number.isNaN(dep.getTime())) return 'Choose a departure date and time.'
  if (dep.getTime() < now - 3600_000 || dep.getTime() > now + 7 * 24 * 3600_000)
    return 'Departure must be within the next 7 days.'
  return undefined
}

const NO_ADDONS: AddonInfo[] = []

function TripFormInner({ busy, serverErrors, onSubmit, sync, offered = NO_ADDONS, addonErrors, applyAddonsNow }: Props) {
  const [origin, setOrigin] = useState<Place | null>(null)
  const [destination, setDestination] = useState<Place | null>(null)
  const [departureField, setDepartureField] = useState<DepartureInput>({ kind: 'default' })
  const [load, setLoad] = useState('42000')
  const [interval, setInterval] = useState<(typeof INTERVALS)[number]>(25)
  const [addons, setAddons] = useState<AddonsRequest>({})
  const [touched, setTouched] = useState(false)
  // "Now" for the departure-range check: set when the form opens and on each
  // submit, so rendering stays pure.
  const [checkedAt, setCheckedAt] = useState(() => Date.now())

  const [syncedNonce, setSyncedNonce] = useState<number | null>(null)
  if (sync && sync.nonce !== syncedNonce) {
    setSyncedNonce(sync.nonce)
    setOrigin(sync.req.origin)
    setDestination(sync.req.destination)
    setDepartureField({ kind: 'instant', at: sync.req.departure })
    setLoad(String(sync.req.load_lb))
    setInterval(sync.req.interval_mi)
    setAddons(sync.req.addons ?? {})
  }

  const zone = usePlaceZone(origin)
  const tz = zone.tz
  const departure = departureWall(departureField, tz, checkedAt)

  const bounds = useMemo(
    () => ({
      min: instantToWall(new Date(checkedAt - 60 * 60_000), tz),
      max: instantToWall(new Date(checkedAt + 7 * 24 * 3600_000 - 60_000), tz),
    }),
    [checkedAt, tz],
  )

  const local: FieldErrors = {}
  if (!origin) local.origin = 'Pick a starting point from the suggestions.'
  if (!destination) local.destination = 'Pick a destination from the suggestions.'
  const loadNum = load.trim() ? Number(load) : NaN
  if (!load.trim()) local.load_lb = 'Enter the load weight (0 for an empty truck).'
  else if (!Number.isInteger(loadNum) || loadNum < 0 || loadNum > MAX_LOAD) local.load_lb = 'Enter a whole number from 0 (empty) to 80,000 lb.'
  const depDate = useMemo(() => departureInstant(departureField, tz, checkedAt), [departureField, tz, checkedAt])
  const skipped = departureField.kind === 'wall' && isSkippedWall(departure, tz)
  const depError = departureError(depDate, checkedAt)
  if (depError) local.departure = depError

  const offeredIds = new Set(offered.map((a) => a.id))
  const toSend = (a: AddonsRequest): AddonsRequest =>
    Object.fromEntries(
      enabledAddons(a)
        .filter((id) => offeredIds.has(id))
        .map((id) => [id, a[id]]),
    )
  const sendAddons = toSend(addons)
  const invalidHos = (a: AddonsRequest) => !!a.hos && !validHos({ ...DEFAULT_HOS, ...a.hos })
  const hosInvalid = invalidHos(sendAddons)
  const shown: FieldErrors = { ...(touched ? local : {}), ...serverErrors }

  // The typed time is read in the origin's zone. If the lookup is still
  // loading, wait for it rather than read the time in the browser's zone.
  async function tripZone(): Promise<string> {
    return zone.pending && origin ? (await zoneOf(origin)).tz : tz
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setTouched(true)
    const now = Date.now()
    setCheckedAt(now)
    const req = request(sendAddons, now, await tripZone())
    if (req && !hosInvalid) onSubmit(req)
  }

  function request(a: AddonsRequest, now: number, z: string): TripPlanRequest | null {
    const dep = z === tz ? depDate : departureInstant(departureField, z, checkedAt)
    const { departure: _readInStandInZone, ...others } = local
    if (Object.keys(others).length || departureError(dep, now) || !origin || !destination || !dep) return null
    return {
      origin,
      destination,
      departure: dep.toISOString(),
      load_lb: loadNum,
      interval_mi: interval,
      ...(enabledAddons(a).length ? { addons: a } : {}),
    }
  }

  // Switching an add-on on or off while a plan is shown re-plans right away.
  // Editing the driver's clocks doesn't (that waits for "Plan routes").
  async function changeAddons(next: AddonsRequest) {
    setAddons(next)
    if (!applyAddonsNow) return
    const before = enabledAddons(sendAddons).join()
    const sent = toSend(next)
    if (enabledAddons(sent).join() === before || invalidHos(sent)) return
    const req = request(sent, Date.now(), await tripZone())
    if (req) onSubmit(req)
  }

  function swap() {
    setOrigin(destination)
    setDestination(origin)
  }

  return (
    <form className="trip-form" onSubmit={submit} noValidate>
      <div className="places">
        <PlaceInput end="origin" label="From" placeholder="City, address or depot" value={origin} onChange={setOrigin} error={shown.origin} />
        <PlaceInput end="destination" label="To" placeholder="City, address or depot" value={destination} onChange={setDestination} error={shown.destination} />
        <Button className="swap" onPress={swap} aria-label="Swap start and destination">
          <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden>
            <path d="M6 3v13M6 16l-3-3M6 16l3-3M14 17V4M14 4l-3 3M14 4l3 3" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </Button>
      </div>
      <DatePicker
        className="field"
        value={toPickerValue(departure)}
        onChange={(v) => setDepartureField({ kind: 'wall', wall: v ? v.toString().slice(0, 16) : '' })}
        minValue={toPickerValue(bounds.min) ?? undefined}
        maxValue={toPickerValue(bounds.max) ?? undefined}
        granularity="minute"
        isInvalid={!!shown.departure}
      >
        <Label className="field-label">
          Departure{' '}
          <span className="hint" data-tz-source={zone.pending ? 'pending' : zone.source}>
            {zone.pending && origin
              ? `${origin.label.split(',')[0]} time`
              : zone.source === 'origin' && origin
                ? `${zoneAbbr(tz, depDate ?? checkedAt)}, ${origin.label.split(',')[0]} time`
                : `${zoneAbbr(tz, depDate ?? checkedAt)}, your browser’s time`}
          </span>
        </Label>
        <Group className="input dt-group">
          <DateInput className="dt-input">{(seg) => <DateSegment segment={seg} className="dt-seg" />}</DateInput>
          <Button className="icon-btn dt-btn" aria-label="Choose a date">
            <svg viewBox="0 0 20 20" width="17" height="17" aria-hidden>
              <rect x="3" y="4.5" width="14" height="12.5" rx="2.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
              <path d="M3 8.5h14M7 2.8v3.4M13 2.8v3.4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </Button>
        </Group>
        {shown.departure && (
          <Text slot="errorMessage" className="field-error">
            {shown.departure}
          </Text>
        )}
        {skipped && depDate && !shown.departure && (
          <Text slot="description" className="field-hint">
            Clocks go forward that night, so that time doesn’t exist; using {instantToWall(depDate, tz).slice(11)} instead.
          </Text>
        )}
        <Popover className="pop cal-pop" placement="bottom end" offset={8}>
          <Dialog className="cal-dialog" aria-label="Departure date">
            <Calendar className="cal">
              <header className="cal-head">
                <Button slot="previous" className="icon-btn" aria-label="Previous month">
                  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden>
                    <path d="M10 3.5L5.5 8l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </Button>
                <Heading className="cal-title" />
                <Button slot="next" className="icon-btn" aria-label="Next month">
                  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden>
                    <path d="M6 3.5L10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </Button>
              </header>
              <CalendarGrid className="cal-grid">{(date) => <CalendarCell date={date} className="cal-cell" />}</CalendarGrid>
            </Calendar>
          </Dialog>
        </Popover>
      </DatePicker>

      <div className="row">
        <NumberField
          className="field"
          value={Number.isFinite(loadNum) && load !== '' ? loadNum : NaN}
          onChange={(v) => setLoad(Number.isNaN(v) ? '' : String(v))}
          minValue={0}
          maxValue={MAX_LOAD}
          formatOptions={{ style: 'unit', unit: 'pound', maximumFractionDigits: 0 }}
          isInvalid={!!shown.load_lb}
        >
          <Label className="field-label">Load weight</Label>
          <Input className="input" />
          {shown.load_lb && (
            <Text slot="errorMessage" className="field-error">
              {shown.load_lb}
            </Text>
          )}
        </NumberField>
        <Segmented label="Check the weather every" value={interval} options={INTERVAL_OPTIONS} onChange={setInterval} />
      </div>

      <AddonsPanel offered={offered} value={addons} onChange={changeAddons} errors={hosInvalid && touched ? hosProblems({ ...DEFAULT_HOS, ...addons.hos }) : addonErrors} />

      <button type="submit" className="primary" disabled={busy} aria-busy={busy}>
        {busy ? (
          <>
            <Spinner /> Planning routes…
          </>
        ) : (
          'Plan routes'
        )}
      </button>
    </form>
  )
}

export const TripForm = memo(TripFormInner)

