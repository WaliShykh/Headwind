import { Suspense, lazy, memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { RadioGroup } from 'react-aria-components'
import { ApiError, getAddons, isAbort, planTrip } from './api/client'
import type { AddonInfo, HosStop, PlanWarning, RouteOption, TripPlan, TripPlanRequest } from './api/types'
import { CheckpointTable } from './components/CheckpointTable'
import { DepartureWindow } from './components/DepartureWindow'
import { LaterDepartures } from './components/LaterDepartures'
import { BusyBar, PlanningSkeleton } from './components/PlanningState'
import { usePlaceZone } from './lib/tz'
import { RouteCard } from './components/RouteCard'
import { StopsPanel } from './components/StopsPanel'
import { TimeDock } from './components/TimeDock'
import { type FieldErrors, TripForm } from './components/TripForm'
import { formatLb } from './lib/format'
import { fromSearch, toSearch } from './lib/share'
import { hourOf, truckAt } from './lib/timeline'
import type { FieldLayer } from './map/field'

// The map library is most of the bundle: load it in parallel with first paint.
const MapView = lazy(() => import('./map/MapView').then((m) => ({ default: m.MapView })))

const WARNING_TEXT: Partial<Record<PlanWarning, (plan: TripPlan) => string>> = {
  FEWER_ROUTES: (p) =>
    `Only ${p.routes.length === 1 ? 'one route' : `${p.routes.length} distinct routes`} could be found between these places.`,
  WEATHER_PARTIAL: () => 'Part of the forecast failed to load. Affected checkpoints show as unknown.',
  BEYOND_FORECAST: () => 'Part of the trip is past the end of the forecast and shows as unknown.',
  HOS_BEYOND_TIMELINE: () => 'With its stops this trip runs past the 5-day timeline; the last part isn’t shown on it.',
  DEPARTURE_WINDOW_PARTIAL: () => 'Only part of the next 24 hours could be compared.',
}

function toAddonErrors(err: ApiError | null): Record<string, string> | undefined {
  const hos = (err?.details?.addons as { hos?: Record<string, unknown> } | undefined)?.hos
  if (!hos) return undefined
  return Object.fromEntries(Object.entries(hos).map(([k, v]) => [k, String(Array.isArray(v) ? v[0] : v)]))
}

function toFieldErrors(err: ApiError | null): FieldErrors {
  if (!err || err.code !== 'VALIDATION_ERROR' || !err.details) return {}
  const out: FieldErrors = {}
  for (const [k, v] of Object.entries(err.details)) {
    const msg = Array.isArray(v) ? String(v[0]) : typeof v === 'object' && v ? Object.values(v).flat().map(String)[0] : String(v)
    if (k in { origin: 1, destination: 1, departure: 1, load_lb: 1, interval_mi: 1 }) out[k as keyof FieldErrors] = msg
  }
  return out
}

const hasRiskyMiles = (r: RouteOption) => {
  const m = r.summary.miles_by_level
  return m.high + m.severe + m.no_travel > 0
}

const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

function linkedRequest(): TripPlanRequest | null {
  const req = fromSearch(window.location.search)
  if (!req) return null
  const ahead = Date.parse(req.departure) - Date.now()
  return ahead > -3600_000 && ahead < 7 * 24 * 3600_000 ? req : null
}

const RouteList = memo(function RouteList({
  routes,
  departure,
  selectedId,
  onSelect,
  tz,
}: {
  routes: RouteOption[]
  departure: string
  selectedId: string | null
  onSelect: (id: string) => void
  tz: string
}) {
  return (
    <RadioGroup className="route-list" aria-label="Routes" value={selectedId} onChange={onSelect}>
      {routes.map((r, i) => (
        <RouteCard key={r.id} route={r} departure={departure} order={i} tz={tz} />
      ))}
    </RadioGroup>
  )
})

export default function App() {
  const [linked] = useState(linkedRequest)
  const [plan, setPlan] = useState<TripPlan | null>(null)
  const [busy, setBusy] = useState(linked !== null)
  const [error, setError] = useState<ApiError | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [hour, setHour] = useState(0)
  const [layer, setLayer] = useState<FieldLayer>('risk')
  const [hovered, setHovered] = useState<number | null>(null)
  const [focus, setFocus] = useState<{ index: number; nonce: number } | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const [lastReq, setLastReq] = useState<TripPlanRequest | null>(linked)
  const [planReq, setPlanReq] = useState<TripPlanRequest | null>(null)
  // Trip time: the shown plan's times are in the zone of the origin it was
  // planned from (editing the form afterwards doesn't relabel it).
  const tripZone = usePlaceZone(planReq?.origin)
  const tz = tripZone.tz
  // Times are never shown in the browser's stand-in zone: until the lookup
  // answers (milliseconds), the plan waits behind the loading placeholder.
  const zoneReady = !tripZone.pending
  const [formSync, setFormSync] = useState<{ req: TripPlanRequest; nonce: number } | null>(() =>
    linked ? { req: linked, nonce: 1 } : null,
  )
  const [offered, setOffered] = useState<AddonInfo[]>([])
  useEffect(() => {
    getAddons().then(setOffered)
  }, [])

  // A re-plan from "Best time to leave" keeps the route it was judged on
  // (route ids follow drive time, so they're the same routes at any hour).
  const keepRouteRef = useRef<{ id: string; departure: string } | null>(null)
  const show = useCallback((p: TripPlan, req: TripPlanRequest) => {
    setPlan(p)
    setPlanReq(req)
    const keep = keepRouteRef.current?.departure === req.departure ? keepRouteRef.current.id : null
    keepRouteRef.current = null
    setSelectedId(keep && p.routes.some((r) => r.id === keep) ? keep : p.recommended_route_id)
    setHour(Math.max(0, hourOf(p.heatmap.start, p.departure)))
    setHovered(null)
    window.history.replaceState(null, '', toSearch(req))
  }, [])

  const run = useCallback(
    (req: TripPlanRequest) => {
      abortRef.current?.abort()
      const ctrl = new AbortController()
      abortRef.current = ctrl
      planTrip(req, ctrl.signal)
        .then((p) => show(p, req))
        .catch((err) => {
          if (isAbort(err)) return
          setError(err instanceof ApiError ? err : new ApiError('UNKNOWN', 'Something went wrong.', 0))
        })
        .finally(() => {
          if (abortRef.current === ctrl) setBusy(false)
        })
      return ctrl
    },
    [show],
  )

  const submit = useCallback(
    (req: TripPlanRequest) => {
      setLastReq(req)
      setBusy(true)
      setError(null)
      run(req)
    },
    [run],
  )

  useEffect(() => {
    if (!linked) return
    const ctrl = run(linked)
    return () => ctrl.abort()
  }, [linked, run])

  const switchTo = useCallback(
    (p: TripPlan, req: TripPlanRequest) => {
      setFormSync({ req, nonce: Date.now() })
      setLastReq(req)
      show(p, req)
      requestAnimationFrame(() =>
        document.getElementById('results-title')?.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'center' }),
      )
    },
    [show],
  )

  const hadWindow = useRef<boolean | null>(null)
  useEffect(() => {
    if (!plan) return
    const has = !!plan.addons?.departure_window
    if (has && hadWindow.current === false) {
      requestAnimationFrame(() =>
        document.getElementById('window-title')?.closest('section')?.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' }),
      )
    }
    hadWindow.current = has
  }, [plan])

  const selected = plan?.routes.find((r) => r.id === selectedId) ?? null
  const recommended = plan?.routes.find((r) => r.id === plan.recommended_route_id) ?? null
  const orderedRoutes = useMemo(
    () => (plan ? [...plan.routes].sort((a, b) => a.summary.rank - b.summary.rank) : []),
    [plan],
  )
  const notices = useMemo(
    () => (plan ? plan.warnings.flatMap((w) => WARNING_TEXT[w]?.(plan) ?? []) : []),
    [plan],
  )
  const current =
    plan && selected ? (truckAt(selected, Date.parse(plan.heatmap.start) + hour * 3600_000).checkpoint?.index ?? null) : null

  const onFocusCheckpoint = useCallback((index: number) => setFocus({ index, nonce: Date.now() }), [])
  const onFocusStop = useCallback(
    (stop: HosStop) => {
      const route = plan?.routes.find((r) => r.id === selectedId)
      const cp = route?.checkpoints.find((c) => c.kind === 'stop' && Math.abs(c.mile - stop.mile) < 0.2)
      if (cp) setFocus({ index: cp.index, nonce: Date.now() })
    },
    [plan, selectedId],
  )
  const currentStop =
    plan && selected?.hos ? (truckAt(selected, Date.parse(plan.heatmap.start) + hour * 3600_000).stop?.start ?? null) : null
  const replanAt = useCallback(
    (departure: string) => {
      if (!planReq) return
      const req = { ...planReq, departure }
      keepRouteRef.current = selectedId ? { id: selectedId, departure } : null
      setFormSync({ req, nonce: Date.now() })
      submit(req)
    },
    [planReq, submit, selectedId],
  )
  const routeLabel = useCallback((id: string) => plan?.routes.find((r) => r.id === id)?.label ?? id, [plan])
  const fieldErrors = useMemo(() => toFieldErrors(error), [error])
  const addonErrors = useMemo(() => toAddonErrors(error), [error])
  const pending = useMemo(
    () => (busy && lastReq ? { origin: lastReq.origin, destination: lastReq.destination } : null),
    [busy, lastReq],
  )

  return (
    <div className="app">
      <aside className="panel">
        <header className="brand">
          <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden>
            <rect width="32" height="32" rx="8" fill="#0F4C5C" />
            <path d="M7 22c4-1 6-5 9-9s6-5 9-5" fill="none" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" />
            <circle cx="7" cy="22" r="2.4" fill="#fff" />
            <circle cx="25" cy="8" r="2.4" fill="#DFA126" />
          </svg>
          <div>
            <h1>Headwind</h1>
            <p>Pick the safest of three routes, judged by the weather you’ll meet on each stretch.</p>
          </div>
        </header>

        <TripForm
          busy={busy}
          serverErrors={fieldErrors}
          onSubmit={submit}
          sync={formSync}
          offered={offered}
          addonErrors={addonErrors}
          applyAddonsNow={!!plan}
        />

        {error && error.code !== 'VALIDATION_ERROR' && (
          <div className="notice error" role="alert">
            <p>{error.message}</p>
            <div className="notice-actions">
              {lastReq && (
                <button type="button" className="link-button" onClick={() => submit(lastReq)}>
                  Try again
                </button>
              )}
              {error.requestId && <span className="muted">Reference {error.requestId}</span>}
            </div>
          </div>
        )}

        {((busy && !plan) || (plan && !zoneReady)) && lastReq && (
          <PlanningSkeleton from={lastReq.origin.label.split(',')[0]} to={lastReq.destination.label.split(',')[0]} />
        )}

        {plan && zoneReady && recommended && (
          <section
            key={plan.meta.plan_key}
            className={`results${busy ? ' stale' : ''}`}
            aria-labelledby="results-title"
            aria-busy={busy}
          >
            <div className="verdict">
              <h2 id="results-title">Take {recommended.label}</h2>
              <p>
                {plan.recommendation.reason.charAt(0).toUpperCase() + plan.recommendation.reason.slice(1)}. Ranked for a{' '}
                {formatLb(plan.meta.load_lb)} load by No travel, Severe and High miles, then average risk, then{' '}
                {recommended.hos ? 'arrival time, stops included' : 'drive time'}.
              </p>
              {plan.recommendation.advisory === 'ALL_ROUTES_NO_TRAVEL' && (
                <p className="advisory">Every route crosses No travel conditions. Compare a later departure below.</p>
              )}
            </div>

            {notices.length > 0 && (
              <ul className="notice soft">
                {notices.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            )}

            <RouteList routes={orderedRoutes} departure={plan.departure} selectedId={selectedId} onSelect={setSelectedId} tz={tz} />

            {selected?.hos && (
              <StopsPanel
                route={selected}
                attribution={plan.addons?.attribution}
                parkingOn={!!plan.addons?.enabled.includes('parking')}
                currentStart={currentStop}
                onFocusStop={onFocusStop}
                tz={tz}
              />
            )}

            {plan.addons?.departure_window ? (
              selected && (
                <DepartureWindow hours={plan.addons.departure_window} routeId={selected.id} routeLabel={routeLabel} onPick={replanAt} tz={tz} />
              )
            ) : (
              planReq && hasRiskyMiles(recommended) && <LaterDepartures plan={plan} request={planReq} onUse={switchTo} tz={tz} />
            )}

            {selected && (
              <CheckpointTable
                route={selected}
                intervalMi={plan.meta.interval_mi}
                hovered={hovered}
                current={current}
                onHover={setHovered}
                onFocus={onFocusCheckpoint}
                tz={tz}
                zonesKnown={tripZone.source === 'origin'}
              />
            )}
          </section>
        )}
      </aside>

      <main className="stage">
        <Suspense
          fallback={
            <div className="map-wrap map-loading">
              <p className="map-loading-note">
                <span className="spinner" aria-hidden /> Loading the map
              </p>
            </div>
          }
        >
          <MapView
            plan={plan}
            pending={pending}
            selectedId={selectedId}
            hour={hour}
            layer={layer}
            hoveredCheckpoint={hovered}
            focusCheckpoint={focus}
            onSelectRoute={setSelectedId}
            onHoverCheckpoint={setHovered}
            tz={tz}
          />
        </Suspense>
        {plan && planReq && zoneReady ? (
          <TimeDock
            heatmap={plan.heatmap}
            route={selected}
            departure={plan.departure}
            destinationLabel={planReq.destination.label}
            hour={hour}
            onHour={setHour}
            layer={layer}
            onLayer={setLayer}
            tz={tz}
          />
        ) : plan ? null : (
          <div className="stage-empty">
            <p>
              {busy
                ? 'Finding routes and checking the forecast along each one…'
                : 'Plan a trip to compare three routes and watch the weather along them over the next 48 hours.'}
            </p>
          </div>
        )}
        {busy && <BusyBar label={plan ? 'Updating plan' : 'Planning routes'} className="stage-progress" />}
        {busy && plan && (
          <div className="stage-busy" role="status">
            <span className="spinner" aria-hidden /> Updating plan…
          </div>
        )}
      </main>
    </div>
  )
}
