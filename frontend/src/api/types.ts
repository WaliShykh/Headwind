export type RiskSlug = 'low' | 'moderate' | 'high' | 'severe' | 'no_travel'

export interface Place {
  label: string
  lat: number
  lon: number
}

export interface PlaceSuggestion extends Place {
  name: string
  context: string
  kind: string
}

export interface TripPlanRequest {
  origin: Place
  destination: Place
  departure: string
  load_lb: number
  interval_mi: 10 | 25 | 50
  addons?: AddonsRequest
}

export type AddonId = 'hos' | 'parking' | 'departure_window' | 'night'

export interface HosSettings {
  driven_today_h: number
  window_used_h: number
  since_break_h: number
  cycle_used_h: number
  cycle: '70_8' | '60_7'
  placement: 'weather' | 'latest'
}

export interface AddonsRequest {
  hos?: { enabled: boolean } & Partial<HosSettings>
  parking?: { enabled: boolean }
  departure_window?: { enabled: boolean }
  night?: { enabled: boolean }
}

export interface AddonInfo {
  id: AddonId
  version: number
  requires: AddonId[]
}

export interface ParkingPlace {
  osm_type: string
  osm_id: number
  lat: number
  lon: number
  kind: 'truck_stop' | 'services' | 'truck_parking' | 'truck_fuel' | 'rest_area'
  name: string
  brand: string
  fee: 'free' | 'paid' | 'conditional' | 'unknown'
  capacity_hgv: number | null
  opening_hours: string
  toilets: boolean
  shower: boolean
  hgv_confirmed: boolean
  route_mile: number
  off_route_mi: number
  mi_before_stop: number
  osm_url: string
}

export interface HosStop {
  kind: 'break' | 'rest' | 'restart'
  reason: 'break_8h' | 'limit_11h' | 'window_14h' | 'cycle' | 'already_at_limit'
  start: string
  end: string
  mile: number
  lat: number
  lon: number
  early_min: number
  parking?: ParkingPlace[]
}

export interface DepartureFigures {
  route_id: string
  no_travel_mi: number
  severe_mi: number
  high_or_unknown_mi: number
  avg_risk: number
  elapsed_s: number
}

export interface DepartureHour extends DepartureFigures {
  offset_h: number
  departure: string
  by_route?: DepartureFigures[]
}

export interface Driver {
  type: 'wind' | 'rain' | 'snow' | 'load_rule'
  level: RiskSlug
  value?: number
  rule?: string
}

export interface Checkpoint {
  index: number
  mile: number
  owned_mi: number
  lat: number
  lon: number
  eta: string
  data_status: 'ok' | 'unknown'
  risk: RiskSlug | null
  gusty: boolean
  weather: { wind_mph: number; gust_mph: number | null; rain_inhr: number; snow_inhr: number } | null
  drivers: Driver[]
  depart?: string
  kind?: 'interval' | 'stop' | 'destination'
  dark?: boolean
}

export interface RouteSummary {
  miles_by_level: Record<RiskSlug, number>
  unknown_mi: number
  avg_risk: number | null
  max_risk: RiskSlug | null
  incomplete: boolean
  rank: number
  recommended: boolean
}

export interface RouteOption {
  id: string
  label: string
  synthesized: boolean
  distance_mi: number
  duration_s: number
  geometry: string
  summary: RouteSummary
  checkpoints: Checkpoint[]
  hos?: { placement: HosSettings['placement']; driving_s: number; elapsed_s: number; arrival: string; stops: HosStop[] }
  night?: { dark_mi: number }
}

export interface Heatmap {
  start: string
  hours: number
  coverage_hours: number
  spacing_deg: number
  cells: HeatCell[]
}

export type HeatCell = [lat: number, lon: number, levels: number[], wind: number[], rain: number[], snow: number[]]

export type PlanWarning =
  | 'FEWER_ROUTES'
  | 'WEATHER_PARTIAL'
  | 'BEYOND_FORECAST'
  | 'HOS_CYCLE_RESTART'
  | 'HOS_BEYOND_TIMELINE'
  | 'HOS_PLACEMENT_SKIPPED'
  | 'DEPARTURE_WINDOW_PARTIAL'

export interface TripPlan {
  request_id: string
  cache_hit: boolean
  generated_at: string
  departure: string
  recommended_route_id: string
  recommendation: { reason: string; advisory: 'ALL_ROUTES_NO_TRAVEL' | 'INCOMPLETE_WEATHER' | null }
  warnings: PlanWarning[]
  routes: RouteOption[]
  heatmap: Heatmap
  bounds: [number, number, number, number]
  addons?: {
    enabled: AddonId[]
    departure_window?: DepartureHour[]
    parking_data?: { built?: string; license?: string }
    attribution?: string
  }
  meta: {
    plan_key: string
    computed_by_request_id: string
    interval_mi: number
    weather_grid_mi?: number
    load_lb: number
    routing_provider: string
    timings: Record<string, number>
  }
}
