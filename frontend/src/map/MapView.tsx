import {
  type CanvasSource,
  type ExpressionSpecification,
  type GeoJSONSource,
  type IControl,
  Map as MLMap,
  type MapLayerMouseEvent,
  Marker,
  NavigationControl,
  Popup,
  setWorkerUrl,
} from 'maplibre-gl'
// maplibre v6 resolves its worker next to its own module by default, which
// breaks once bundled. Ship the (self-contained) worker as a hashed asset.
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import type { FeatureCollection, LineString } from 'geojson'
import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { Checkpoint, Place, RouteOption, TripPlan } from '../api/types'
import { formatDayTime, formatDuration, formatMiles } from '../lib/format'
import { LEVELS, RISK_LABEL, describeDrivers, riskColor, riskLabel } from '../lib/risk'
import { decodePolyline } from '../lib/polyline'
import { RouteTrack, truckAt } from '../lib/timeline'
import { nightCasing, routeGradient, solidGradient } from './expressions'
import { buildGrid, type FieldLayer, FieldPainter } from './field'

setWorkerUrl(workerUrl)

const STYLE_URL = 'https://tiles.openfreemap.org/styles/positron'
const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] }
const PETROL = '#0F4C5C'
const DRAW_MS = { plan: 1100, select: 550 }
const HOUR = 3600_000

interface Props {
  plan: TripPlan | null
  pending: { origin: Place; destination: Place } | null
  selectedId: string | null
  hour: number
  layer: FieldLayer
  hoveredCheckpoint: number | null
  focusCheckpoint: { index: number; nonce: number } | null
  onSelectRoute: (id: string) => void
  onHoverCheckpoint: (index: number | null) => void
  tz: string
}

const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
const easeInOut = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2)

function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
}

const STOP_TAG = { break: '½', rest: '10', restart: '34' } as const
const STOP_NAME = { break: '30-minute break', rest: '10-hour rest', restart: '34-hour restart' } as const
const FEE_TEXT = { free: 'Free parking', paid: 'Paid parking', conditional: 'Fee at some times', unknown: 'Fee not listed' } as const

function stopFeatures(route: RouteOption, tz: string): FeatureCollection {
  const features: FeatureCollection['features'] = []
  for (const s of route.hos?.stops ?? []) {
    for (const p of s.parking ?? []) {
      features.push({
        type: 'Feature',
        properties: {
          kind: 'parking',
          fee: p.fee,
          html: `<div class="pp"><strong>${escapeHtml(p.name || p.brand || 'Truck parking')}</strong><p class="pp-eta">${FEE_TEXT[p.fee]}, ${p.mi_before_stop.toFixed(1)} mi before the ${STOP_NAME[s.kind].toLowerCase()}</p><p class="pp-muted">© OpenStreetMap contributors</p></div>`,
        },
        geometry: { type: 'Point', coordinates: [p.lon, p.lat] },
      })
    }
    features.push({
      type: 'Feature',
      properties: {
        kind: s.kind,
        tag: STOP_TAG[s.kind],
        html: `<div class="pp"><strong>${STOP_NAME[s.kind]}</strong><p class="pp-eta">Mile ${Math.round(s.mile)}, ${escapeHtml(formatDayTime(s.start, tz))} to ${escapeHtml(formatDayTime(s.end, tz))}</p></div>`,
      },
      geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
    })
  }
  return { type: 'FeatureCollection', features }
}

function popupHtml(cp: Checkpoint, routeLabel: string, tz: string): string {
  const w = cp.weather
  const reasons = describeDrivers(cp.drivers)
  const rows = w
    ? `<dl>
        <dt>Wind</dt><dd>${w.wind_mph.toFixed(1)} mph${w.gust_mph != null ? `, gusts ${w.gust_mph.toFixed(1)}` : ''}</dd>
        <dt>Rain</dt><dd>${w.rain_inhr.toFixed(2)} in/hr</dd>
        <dt>Snow</dt><dd>${w.snow_inhr.toFixed(2)} in/hr</dd>
      </dl>`
    : '<p class="pp-muted">No forecast for this time.</p>'
  return `
    <div class="pp">
      <div class="pp-head">
        <span class="pp-dot" style="background:${riskColor(cp.risk)}"></span>
        <strong>${escapeHtml(riskLabel(cp.risk))}</strong>
        <span class="pp-muted">${escapeHtml(routeLabel)}, mile ${Math.round(cp.mile)}</span>
      </div>
      <p class="pp-eta">Arrive ${escapeHtml(formatDayTime(cp.eta, tz))}</p>
      ${rows}
      ${reasons.length ? `<ul>${reasons.map((r) => `<li>${escapeHtml(r)}</li>`).join('')}</ul>` : ''}
      ${cp.gusty ? '<p class="pp-gust">Gusty: take care with high-sided loads.</p>' : ''}
    </div>`
}

function routeFeatures(routes: RouteOption[]): FeatureCollection<LineString> {
  return {
    type: 'FeatureCollection',
    features: routes.map((r) => ({
      type: 'Feature',
      properties: { id: r.id, label: r.label.replace('Route ', '') },
      geometry: { type: 'LineString', coordinates: decodePolyline(r.geometry) },
    })),
  }
}

function riskLine(r: RouteOption): string {
  const m = r.summary.miles_by_level
  const parts = LEVELS.filter((l) => l !== 'low' && m[l] > 0)
    .reverse()
    .map((l) => `${RISK_LABEL[l]} ${formatMiles(m[l])}`)
  if (r.summary.unknown_mi > 0) parts.push(`Unknown ${formatMiles(r.summary.unknown_mi)}`)
  return parts.length ? parts.join(', ') : 'Low risk the whole way'
}

function routeTags(fc: FeatureCollection<LineString>, routes: RouteOption[]): FeatureCollection {
  const lines = fc.features.map((f) => f.geometry.coordinates as [number, number][])
  const thin = (c: [number, number][]) => c.filter((_, i) => i % Math.max(1, Math.ceil(c.length / 1500)) === 0)
  const others = lines.map((_, i) => lines.filter((__, j) => j !== i).flatMap(thin))
  const lats = lines.flat().map((p) => p[1])
  const span = Math.max(1e-6, Math.max(...lats) - Math.min(...lats))
  const placed: [number, number][] = []
  // A tag is a few lines of text to the right of its point: keep it off the tags
  // already placed, or routes sharing most of their road stack theirs in one spot.
  const clashes = (p: [number, number]) =>
    placed.some((t) => Math.abs(p[1] - t[1]) < 0.09 * span && Math.abs(p[0] - t[0]) * Math.cos((p[1] * Math.PI) / 180) < 0.35 * span)
  return {
    type: 'FeatureCollection',
    features: routes.map((r, i) => {
      const c = lines[i]
      let best = c[Math.floor(c.length / 2)]
      let bestD = -Infinity
      for (let k = 0; k <= 20; k++) {
        const p = c[Math.floor((c.length - 1) * (0.3 + 0.02 * k))]
        const kx = Math.cos((p[1] * Math.PI) / 180)
        let d = Infinity
        for (const q of others[i]) d = Math.min(d, ((p[0] - q[0]) * kx) ** 2 + (p[1] - q[1]) ** 2)
        if (clashes(p)) d -= 1e6
        if (d > bestD) {
          bestD = d
          best = p
        }
      }
      placed.push(best)
      return {
        type: 'Feature',
        properties: {
          id: r.id,
          name: r.label,
          facts: `${formatDuration(r.duration_s)}, ${formatMiles(r.distance_mi)}`,
          risk: riskLine(r),
        },
        geometry: { type: 'Point', coordinates: best },
      }
    }),
  }
}

function truckElement(): HTMLDivElement {
  const el = document.createElement('div')
  el.className = 'truck'
  el.innerHTML = `<svg viewBox="0 0 28 28" width="28" height="28" aria-hidden="true">
      <circle cx="14" cy="14" r="12.5" fill="#fff"/>
      <circle cx="14" cy="14" r="10" fill="${PETROL}"/>
      <path d="M14 7.5l5 11-5-2.6-5 2.6z" fill="#fff"/>
    </svg>`
  return el
}

function bottomPad(map: MLMap): number {
  const box = map.getContainer().getBoundingClientRect()
  const dock = map.getContainer().closest('.stage')?.querySelector('.dock')
  if (!dock || getComputedStyle(dock).position !== 'absolute') return 40
  return Math.max(40, Math.round(box.bottom - dock.getBoundingClientRect().top) + 28)
}

const userMoved = new WeakMap<MLMap, boolean>()

const isNarrow = () => window.matchMedia('(max-width: 900px)').matches

function tagPlacement(narrow: boolean): Record<string, unknown> {
  return narrow
    ? {
        'text-variable-anchor': ['left', 'right', 'top', 'bottom'],
        'text-radial-offset': 0.9,
        'text-justify': 'auto',
        'text-anchor': undefined,
        'text-offset': undefined,
        'text-allow-overlap': false,
        'text-ignore-placement': false,
      }
    : {
        'text-variable-anchor': undefined,
        'text-radial-offset': undefined,
        'text-justify': 'left',
        'text-anchor': 'left',
        'text-offset': [0.9, 0],
        'text-allow-overlap': true,
        'text-ignore-placement': true,
      }
}

function fit(map: MLMap, b: TripPlan['bounds'], duration = 900) {
  userMoved.set(map, false)
  const mobile = window.matchMedia('(max-width: 900px)').matches
  map.fitBounds(
    [
      [b[0], b[1]],
      [b[2], b[3]],
    ],
    {
      padding: mobile ? { top: 40, right: 50, bottom: 40, left: 40 } : { top: 70, right: 80, bottom: bottomPad(map), left: 80 },
      duration: reducedMotion() ? 0 : duration,
      maxZoom: 10,
    },
  )
}

class FitControl implements IControl {
  private el?: HTMLDivElement
  private readonly onFit: () => void
  constructor(onFit: () => void) {
    this.onFit = onFit
  }
  onAdd() {
    this.el = document.createElement('div')
    this.el.className = 'maplibregl-ctrl maplibregl-ctrl-group'
    this.el.innerHTML = `<button type="button" class="fit-btn" aria-label="Show all routes" title="Show all routes">
      <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </button>`
    this.el.querySelector('button')!.addEventListener('click', this.onFit)
    return this.el
  }
  onRemove() {
    this.el?.remove()
  }
}

export function MapView({
  plan,
  pending,
  selectedId,
  hour,
  layer,
  hoveredCheckpoint,
  focusCheckpoint,
  onSelectRoute,
  onHoverCheckpoint,
  tz,
}: Props) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MLMap | null>(null)
  const popupRef = useRef<Popup | null>(null)
  const truckRef = useRef<Marker | null>(null)
  const fieldCanvas = useRef<HTMLCanvasElement | null>(null)
  const painterRef = useRef<FieldPainter | null>(null)
  const [ready, setReady] = useState(false)
  const [mapError, setMapError] = useState(false)
  const lines = useRef<globalThis.Map<string, FeatureCollection<LineString>>>(new globalThis.Map())
  const handlers = useRef({ onSelectRoute, onHoverCheckpoint })
  const boundsRef = useRef<TripPlan['bounds'] | null>(null)
  useEffect(() => {
    handlers.current = { onSelectRoute, onHoverCheckpoint }
  }, [onSelectRoute, onHoverCheckpoint])
  const selectedRef = useRef<RouteOption | null>(null)
  const planKeyRef = useRef<string | null>(null)
  const planRef = useRef(plan)
  useEffect(() => {
    planRef.current = plan
  }, [plan])

  const selected = useMemo(() => plan?.routes.find((r) => r.id === selectedId) ?? null, [plan, selectedId])
  const track = useMemo(() => (selected ? new RouteTrack(selected) : null), [selected])

  useEffect(() => {
    if (!container.current) return
    const map = new MLMap({
      container: container.current,
      style: STYLE_URL,
      center: [-96, 38.5],
      zoom: 3.6,
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
    })
    mapRef.current = map
    map.touchZoomRotate.disableRotation()
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    map.addControl(
      new FitControl(() => boundsRef.current && fit(map, boundsRef.current, 700)),
      'top-right',
    )
    popupRef.current = new Popup({ closeButton: false, closeOnClick: false, offset: 12, maxWidth: '280px' })

    let resizeTimer: number | undefined
    let tagsNarrow = isNarrow()
    map.on('resize', () => {
      window.clearTimeout(resizeTimer)
      resizeTimer = window.setTimeout(() => {
        if (map.getLayer('route-tags')) {
          const n = isNarrow()
          if (n !== tagsNarrow) {
            tagsNarrow = n
            for (const [k, v] of Object.entries(tagPlacement(n))) map.setLayoutProperty('route-tags', k as never, v as never)
          }
        }
        if (boundsRef.current && !userMoved.get(map)) fit(map, boundsRef.current, 0)
      }, 180)
    })
    map.on('movestart', (e) => {
      if ((e as { originalEvent?: Event }).originalEvent) userMoved.set(map, true)
    })

    map.on('error', (e) => {
      if (!map.isStyleLoaded()) setMapError(true)
      console.warn('map error', e.error?.message)
    })

    map.on('load', () => {
      const firstSymbol = map.getStyle().layers.find((l) => l.type === 'symbol')?.id
      const width = (lo: number, hi: number) => ['interpolate', ['linear'], ['zoom'], 4, lo, 10, hi] as never

      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 8
      fieldCanvas.current = canvas
      map.addSource('field', {
        type: 'canvas',
        canvas,
        animate: false,
        coordinates: [
          [-100, 41],
          [-99, 41],
          [-99, 40],
          [-100, 40],
        ],
      })
      map.addLayer(
        {
          id: 'field',
          type: 'raster',
          source: 'field',
          layout: { visibility: 'none' },
          paint: { 'raster-opacity': 0, 'raster-opacity-transition': { duration: 700 }, 'raster-fade-duration': 0, 'raster-resampling': 'linear' },
        },
        firstSymbol,
      )

      map.addSource('pending', { type: 'geojson', data: EMPTY })
      map.addLayer({
        id: 'pending',
        type: 'line',
        source: 'pending',
        layout: { 'line-cap': 'butt' },
        paint: { 'line-color': PETROL, 'line-width': 2.5, 'line-dasharray': [0, 4, 3], 'line-opacity': 0.8 },
      })

      map.addSource('routes', { type: 'geojson', data: EMPTY })
      map.addLayer({
        id: 'routes-alt',
        type: 'line',
        source: 'routes',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': '#7D8B97',
          'line-width': width(3, 6),
          'line-opacity': 0,
          'line-opacity-transition': { duration: 500 },
        },
      })
      map.addLayer({
        id: 'routes-hit',
        type: 'line',
        source: 'routes',
        paint: { 'line-color': '#000', 'line-width': 18, 'line-opacity': 0 },
      })

      map.addSource('selected', { type: 'geojson', data: EMPTY, lineMetrics: true })
      map.addLayer({
        id: 'selected-casing',
        type: 'line',
        source: 'selected',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-width': width(8, 13), 'line-gradient': solidGradient('#ffffff') },
      })
      map.addLayer({
        id: 'selected-line',
        type: 'line',
        source: 'selected',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-width': width(4.5, 8), 'line-gradient': solidGradient(PETROL) },
      })

      map.addSource('checkpoints', { type: 'geojson', data: EMPTY })
      const hovered: ExpressionSpecification = ['boolean', ['feature-state', 'hover'], false]
      map.addLayer({
        id: 'checkpoints',
        type: 'circle',
        source: 'checkpoints',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, ['case', hovered, 7, 3.5], 10, ['case', hovered, 10, 6]],
          'circle-color': ['get', 'color'],
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': ['case', hovered, 3, 1.5],
          'circle-opacity': 0,
          'circle-stroke-opacity': 0,
          'circle-opacity-transition': { duration: 400 },
          'circle-stroke-opacity-transition': { duration: 400 },
        },
      })

      map.addSource('stops', { type: 'geojson', data: EMPTY })
      map.addLayer({
        id: 'parking',
        type: 'circle',
        source: 'stops',
        filter: ['==', ['get', 'kind'], 'parking'],
        minzoom: 5,
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 5, 4, 10, 8],
          'circle-color': ['match', ['get', 'fee'], 'free', '#2F7D4F', 'paid', '#8A5A00', '#5B6B78'],
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 1.5,
        },
      })
      map.addLayer({
        id: 'parking-label',
        type: 'symbol',
        source: 'stops',
        filter: ['==', ['get', 'kind'], 'parking'],
        minzoom: 7,
        layout: {
          'text-field': 'P',
          'text-font': ['Noto Sans Bold'],
          'text-size': 10,
          'text-allow-overlap': true,
          'text-ignore-placement': true,
        },
        paint: { 'text-color': '#ffffff' },
      })
      map.addLayer({
        id: 'stops',
        type: 'circle',
        source: 'stops',
        filter: ['!=', ['get', 'kind'], 'parking'],
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, 8, 10, 12],
          'circle-color': '#15222D',
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 2,
        },
      })
      map.addLayer({
        id: 'stops-label',
        type: 'symbol',
        source: 'stops',
        filter: ['!=', ['get', 'kind'], 'parking'],
        layout: {
          'text-field': ['get', 'tag'],
          'text-font': ['Noto Sans Bold'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 4, 9, 10, 12],
          'text-allow-overlap': true,
          'text-ignore-placement': true,
        },
        paint: { 'text-color': '#ffffff' },
      })

      map.addSource('ends', { type: 'geojson', data: EMPTY })
      map.addLayer({
        id: 'ends',
        type: 'circle',
        source: 'ends',
        paint: {
          'circle-radius': 7,
          'circle-color': ['match', ['get', 'kind'], 'origin', '#ffffff', PETROL],
          'circle-stroke-color': PETROL,
          'circle-stroke-width': 3,
        },
      })
      const narrow = isNarrow()
      tagsNarrow = narrow
      map.addSource('route-tags', { type: 'geojson', data: EMPTY })
      map.addLayer({
        id: 'route-tags',
        type: 'symbol',
        source: 'route-tags',
        layout: {
          'text-field': [
            'format',
            ['get', 'name'],
            { 'font-scale': 1, 'text-font': ['literal', ['Noto Sans Bold']] },
            '\n',
            {},
            ['get', 'facts'],
            { 'font-scale': 0.88 },
            '\n',
            {},
            ['get', 'risk'],
            { 'font-scale': 0.88 },
          ],
          'text-font': ['Noto Sans Regular'],
          'text-size': 12.5,
          ...Object.fromEntries(Object.entries(tagPlacement(narrow)).filter(([, v]) => v !== undefined)),
        },
        paint: {
          'text-color': '#15222D',
          'text-halo-color': '#ffffff',
          'text-halo-width': 2,
          'text-opacity': 0,
          'text-opacity-transition': { duration: 400 },
        },
      })

      map.on('click', 'routes-hit', (e: MapLayerMouseEvent) => {
        const id = e.features?.[0]?.properties?.id
        if (id) handlers.current.onSelectRoute(String(id))
      })
      map.on('mouseenter', 'routes-hit', () => (map.getCanvas().style.cursor = 'pointer'))
      map.on('mouseleave', 'routes-hit', () => (map.getCanvas().style.cursor = ''))
      map.on('mousemove', 'checkpoints', (e: MapLayerMouseEvent) => {
        const f = e.features?.[0]
        if (f?.id != null) handlers.current.onHoverCheckpoint(Number(f.id))
      })
      map.on('mouseleave', 'checkpoints', () => handlers.current.onHoverCheckpoint(null))
      for (const id of ['parking', 'stops']) {
        map.on('click', id, (e: MapLayerMouseEvent) => {
          const f = e.features?.[0]
          if (!f || f.geometry.type !== 'Point') return
          popupRef.current
            ?.setLngLat(f.geometry.coordinates as [number, number])
            .setHTML(String(f.properties?.html ?? ''))
            .addTo(map)
        })
        map.on('mouseenter', id, () => (map.getCanvas().style.cursor = 'pointer'))
        map.on('mouseleave', id, () => (map.getCanvas().style.cursor = ''))
      }

      setReady(true)
    })

    return () => {
      popupRef.current?.remove()
      truckRef.current?.remove()
      map.remove()
      mapRef.current = null
    }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !ready) return
    const cps = plan?.routes[0]?.checkpoints
    const ends: [number, number][] | null = pending
      ? [
          [pending.origin.lon, pending.origin.lat],
          [pending.destination.lon, pending.destination.lat],
        ]
      : cps
        ? [
            [cps[0].lon, cps[0].lat],
            [cps[cps.length - 1].lon, cps[cps.length - 1].lat],
          ]
        : null
    ;(map.getSource('ends') as GeoJSONSource).setData({
      type: 'FeatureCollection',
      features: (ends ?? []).map((c, i) => ({
        type: 'Feature',
        properties: { kind: i === 0 ? 'origin' : 'dest' },
        geometry: { type: 'Point', coordinates: c },
      })),
    })
  }, [plan, pending, ready])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !ready) return
    const src = map.getSource('pending') as GeoJSONSource
    if (!pending) {
      src.setData(EMPTY)
      return
    }
    const a: [number, number] = [pending.origin.lon, pending.origin.lat]
    const b: [number, number] = [pending.destination.lon, pending.destination.lat]
    src.setData({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [a, b] } })
    const cps = planRef.current?.routes[0]?.checkpoints
    const near = (p: { lat: number; lon: number }, q: [number, number]) => Math.abs(p.lon - q[0]) + Math.abs(p.lat - q[1]) < 0.1
    if (!cps || !near(cps[0], a) || !near(cps[cps.length - 1], b)) {
      fit(map, [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])])
    }
    if (reducedMotion()) return
    const steps = [
      [0, 4, 3], [0.5, 4, 2.5], [1, 4, 2], [1.5, 4, 1.5], [2, 4, 1], [2.5, 4, 0.5], [3, 4, 0],
      [0, 0.5, 3, 3.5], [0, 1, 3, 3], [0, 1.5, 3, 2.5], [0, 2, 3, 2], [0, 2.5, 3, 1.5], [0, 3, 3, 1], [0, 3.5, 3, 0.5],
    ]
    let i = 0
    const id = window.setInterval(() => {
      i = (i + 1) % steps.length
      map.setPaintProperty('pending', 'line-dasharray', steps[i])
    }, 60)
    return () => window.clearInterval(id)
  }, [pending, ready])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !ready) return
    const routes = plan?.routes ?? []
    const fc = routeFeatures(routes)
    lines.current = new globalThis.Map(fc.features.map((f) => [f.properties!.id as string, { type: 'FeatureCollection', features: [f] }]))
    ;(map.getSource('routes') as GeoJSONSource).setData(fc)
    ;(map.getSource('route-tags') as GeoJSONSource).setData(plan ? routeTags(fc, routes) : EMPTY)
    boundsRef.current = plan?.bounds ?? null

    const src = map.getSource('field') as CanvasSource
    if (plan && plan.heatmap.cells.length > 0) {
      painterRef.current = new FieldPainter(buildGrid(plan.heatmap), fieldCanvas.current!)
      src.setCoordinates(painterRef.current.corners)
      map.setLayoutProperty('field', 'visibility', 'visible')
      map.setPaintProperty('field', 'raster-opacity', 0)
      requestAnimationFrame(() => map.setPaintProperty('field', 'raster-opacity', 1))
    } else {
      painterRef.current = null
      map.setLayoutProperty('field', 'visibility', 'none')
    }

    if (plan) fit(map, plan.bounds)
  }, [plan, ready])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !ready) return
    const route = selected
    selectedRef.current = route
    popupRef.current?.remove()
    const isNewPlan = planKeyRef.current !== (plan?.meta.plan_key ?? null)
    planKeyRef.current = plan?.meta.plan_key ?? null

    ;(map.getSource('selected') as GeoJSONSource).setData(route ? (lines.current.get(route.id) ?? EMPTY) : EMPTY)
    map.setFilter('routes-alt', route ? ['!=', ['get', 'id'], route.id] : null)
    ;(map.getSource('checkpoints') as GeoJSONSource).setData({
      type: 'FeatureCollection',
      features: (route?.checkpoints ?? []).map((c) => ({
        type: 'Feature',
        id: c.index,
        properties: { color: riskColor(c.risk) },
        geometry: { type: 'Point', coordinates: [c.lon, c.lat] },
      })),
    })
    ;(map.getSource('stops') as GeoJSONSource).setData(route ? stopFeatures(route, tz) : EMPTY)
    if (!route) return

    const along = new RouteTrack(route)
    const progress = (mi: number) => along.progress(mi)
    const setDrawn = (p: number) => {
      map.setPaintProperty('selected-line', 'line-gradient', routeGradient(route.checkpoints, route.distance_mi, p, progress))
      map.setPaintProperty('selected-casing', 'line-gradient', nightCasing(route.checkpoints, route.distance_mi, p, progress))
    }
    const showRest = (on: boolean) => {
      map.setPaintProperty('checkpoints', 'circle-opacity', on ? 1 : 0)
      map.setPaintProperty('checkpoints', 'circle-stroke-opacity', on ? 1 : 0)
      if (isNewPlan || on) {
        map.setPaintProperty('routes-alt', 'line-opacity', on ? 0.75 : 0)
        map.setPaintProperty('route-tags', 'text-opacity', on ? 1 : 0)
      }
    }
    if (reducedMotion()) {
      setDrawn(1)
      showRest(true)
      return
    }
    // One orchestrated moment: the route draws from origin to destination
    // (in step with the cards' strips), then checkpoints and alternatives appear.
    const duration = isNewPlan ? DRAW_MS.plan : DRAW_MS.select
    showRest(false)
    setDrawn(0)
    let raf = 0
    const t0 = performance.now()
    const tick = (now: number) => {
      const t = Math.min(1, (now - t0) / duration)
      setDrawn(t >= 1 ? 1 : easeInOut(t))
      if (t < 1) raf = requestAnimationFrame(tick)
      else showRest(true)
    }
    raf = requestAnimationFrame(tick)
    return () => {
      cancelAnimationFrame(raf)
      setDrawn(1)
      showRest(true)
    }
  }, [selected, plan, ready, tz])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !ready || !plan) return
    const raf = requestAnimationFrame(() => {
      const painter = painterRef.current
      if (painter) {
        painter.paint(layer, hour)
        const src = map.getSource('field') as CanvasSource
        src.play()
        map.once('render', () => src.pause())
      }
    })
    return () => cancelAnimationFrame(raf)
  }, [hour, layer, plan, ready])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !ready) return
    if (!plan || !selected || !track || pending) {
      truckRef.current?.remove()
      truckRef.current = null
      return
    }
    const at = Date.parse(plan.heatmap.start) + hour * HOUR
    const state = truckAt(selected, at)
    const { lngLat, bearing } = track.at(state.mile)
    if (!truckRef.current) {
      truckRef.current = new Marker({ element: truckElement(), rotationAlignment: 'map' }).setLngLat(lngLat).addTo(map)
    }
    truckRef.current.setLngLat(lngLat).setRotation(bearing)
    truckRef.current.getElement().classList.toggle('parked', state.phase !== 'driving')
  }, [hour, plan, selected, track, pending, ready])

  useEffect(() => {
    const map = mapRef.current
    const route = selectedRef.current
    if (!map || !ready) return
    map.removeFeatureState({ source: 'checkpoints' })
    if (hoveredCheckpoint == null || !route) {
      popupRef.current?.remove()
      return
    }
    const cp = route.checkpoints.find((c) => c.index === hoveredCheckpoint)
    if (!cp) return
    map.setFeatureState({ source: 'checkpoints', id: cp.index }, { hover: true })
    popupRef.current?.setLngLat([cp.lon, cp.lat]).setHTML(popupHtml(cp, route.label, tz)).addTo(map)
  }, [hoveredCheckpoint, ready, selectedId, plan, tz])

  useEffect(() => {
    const map = mapRef.current
    const route = selectedRef.current
    if (!map || !ready || !focusCheckpoint || !route) return
    const cp = route.checkpoints.find((c) => c.index === focusCheckpoint.index)
    if (cp) map.easeTo({ center: [cp.lon, cp.lat], zoom: Math.max(map.getZoom(), 8), duration: reducedMotion() ? 0 : 700 })
  }, [focusCheckpoint, ready])

  return (
    <div className="map-wrap">
      <div ref={container} className="map" aria-label="Route map" role="region" />
      <div className={`map-veil${ready || mapError ? ' gone' : ''}`} aria-hidden={ready || mapError}>
        <p className="map-loading-note">
          <span className="spinner" aria-hidden /> Loading the map
        </p>
      </div>
      {mapError && <p className="map-error">The base map couldn't load. Routes and weather still appear in the panel.</p>}
    </div>
  )
}
