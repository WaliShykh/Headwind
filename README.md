# Headwind: weather-aware truck routing

Headwind gives a truck driver three routes between two places. For each route it checks the forecast wind, rain and snow at every checkpoint, at the time the truck will actually reach it. It applies the risk and load-weight rules and recommends the safest route. A 0–48 h forecast heatmap covers the whole trip corridor.

**Stack:** Django 5 + DRF (API), React 19 + Vite + TypeScript (UI), MapLibre GL (map).
**Data:** Valhalla truck routing (OSRM corridors for long trips), Open-Meteo forecasts, Photon place search, OpenFreeMap tiles. None of them need an API key.

```
┌───────────── browser ─────────────┐        ┌──────────────── Django (one service) ───────────────┐
│ TripForm ─ Photon type-ahead ─────┼──GET──▶│ /api/geocode   → Photon (cached 24 h)               │
│                                   │        │                                                     │
│ "Plan routes" ────────────────────┼──POST─▶│ /api/trip-plans            (25 s budget, cached)    │
│                                   │        │   1 routes      Valhalla truck, in legs if long      │
│ Route cards · risk strips         │◀───────┤                 + detours to reach 3                │
│ Checkpoint table · map · timeline │  JSON  │   2 checkpoints every 10/25/50 mi, ETA from router   │
│ (timeline = repaint, no fetch)    │        │   3 corridor grid ≤180 nodes → Open-Meteo (batched)  │
└───────────────────────────────────┘        │   4 risk rules → summaries → ranking → heatmap       │
                                             │ WhiteNoise serves the built SPA at /                 │
                                             └─────────────────────────────────────────────────────┘
```

Design decisions, failure modes and what changed along the way are in [docs/DESIGN.md](docs/DESIGN.md).

## Run locally

Requirements: Python 3.12+ and Node 20.19+.

```bash
make install     # backend venv + npm ci
make dev-api     # API on http://127.0.0.1:8000
make dev-web     # UI with hot reload on http://localhost:5173 (proxies /api to :8000)
```

- **Production build:** `make build`, then `make dev-api`, which serves the built app at http://127.0.0.1:8000.
- **Production image:**

  ```bash
  docker build -t headwind . && docker run -p 8000:8000 -e DJANGO_SECRET_KEY=change-me headwind
  ```

### Tests and lint

```bash
make test    # 590 backend tests (pytest) + 73 frontend tests (vitest), the frontend run twice: machine in Karachi, then New York
make lint    # ruff check + ruff format --check, oxlint
```

- **No network:** the backend tests never touch it. Upstream APIs are mocked with `respx`, including their failure modes: outages, timeouts, quota errors and malformed replies.
- **CI:** `.github/workflows/ci.yml` runs lint, tests, the frontend build and the Docker build on every push.
- **Live check:** `make verify` (or `python3 scripts/verify_plan.py --help`) plans a real trip on the running app. It re-checks every checkpoint's risk, the mile totals, the ETAs, the recommendation and the heatmap against an independent implementation of the spec's rules. `--crosscheck` also compares a few checkpoints with Open-Meteo directly. `--hos 0,0,0,0` (hours driven today, on duty, since a break, used this cycle) plans with driving-hour limits and re-simulates the FMCSA limits from the stop times alone; add `--parking` to check every parking suggestion is reachable before its stop. Use `--base https://…` to check a deployed copy.
- **The rules are tested at their edges:** exactly 8, 11, 14 and 70 hours, and one second more, plus 300 seeded random trips that an independent validator re-checks. Deliberately breaking each rule (a mutation check) fails at least one test.

## How it works

### 1. Routes
- **Primary router: Valhalla** with `truck` costing and `alternates: 2`.
  - It is sent the **gross** vehicle weight: the load plus an assumed 35,000 lb tractor-trailer.
  - So it avoids roads whose weight limits the truck would break.
- **Long trips, truck-routed in legs.** The public Valhalla server refuses requests over 1,500 km in straight-line distance. For those trips OSRM supplies up to three corridors, each is cut into legs that fit, and every leg is truck-routed and joined. A corridor is all truck or dropped, never a mix.
  - The truck route only has to pass the cut points (about 700 mi apart); between them Valhalla picks its own roads. New York → Los Angeles, measured: three truck routes from 12 legs in about 12 s cold, with up to 29% of a route's miles more than 5 mi from the car road (up to 76 mi away).
- **Truck routes only.** Car routes are never shown. If Valhalla is down, slow or unreadable, or no long-trip corridor can be truck-routed, the plan fails with `ROUTING_UNAVAILABLE` instead.
- **Duplicates.** Routes that share more than 90% of their length count as one.
- **Detours to reach three routes.** If fewer than three distinct routes are left, the server builds detours:
  - via-points perpendicular to the fastest route, which the truck passes through without stopping;
  - each kept only within 1.5× the fastest route's time and 1.6× its distance.

### 2. Checkpoints and ETAs
- **Placement:** checkpoints sit at mile 0, I, 2I, … plus one at the destination.
- **Miles counted:** each checkpoint covers the stretch ahead of it. The destination has no stretch ahead, so it shares the final one: the last checkpoint covers its first half and the destination, at its arrival time, the second half. Every sampled checkpoint counts, and miles at each risk level add up exactly to the route length.
- **ETA:** taken from the router's own per-segment travel times, so slow city miles and fast interstate miles land at the right time.

### 3. Weather
- **Where it's fetched:** Open-Meteo hourly wind, gusts, rain plus showers (thunderstorm rain is reported separately, and it's where the heavy rates are), and snowfall. Units are mph and inches, UTC; they are checked on every reply.
- **Grid.** Weather is fetched at the nodes of a grid laid over the trip corridor, at most 180 nodes. Each checkpoint is interpolated from the 4 nodes around it.
  - On long trips the nodes are far apart (measured: 104 mi on New York → Los Angeles). The spacing is reported in `meta.weather_grid_mi`.
- **Timing at a checkpoint:** interpolated between the forecast hours around its ETA.
  - Wind is a value at the top of the hour.
  - Rain and snow at hour T fell during the hour before T, so they are read half an hour later than wind.
- **Rounding:** values are rounded to what the UI shows (0.1 mph, 0.01 in/hr) before they are judged, so the number on screen is exactly the number that was classified.

### 4. Risk rules
Ranges include their lower edge. Where two ranges share an edge in the spec's table, the higher level wins. No Travel uses the spec's own operators.

| Condition | Low | Moderate | High | Severe | No travel |
|---|---|---|---|---|---|
| Wind (sustained, mph) | < 25 | 25 – < 35 | 35 – < 45 | 45 – < 55 | ≥ 55 |
| Rain (in/hr) | < 0.10 | 0.10 – < 0.25 | 0.25 – < 0.50 | 0.50 – 1.00 | > 1.00 |
| Snow (in/hr) | < 0.5 | 0.5 – < 1.0 | 1.0 – < 2.0 | 2.0 – 3.0 | > 3.0 |

- **Load rules.** They only ever raise a level, and "over" means strictly more than:
  - Wind ≥ 55 mph is No travel for any load.
  - Wind 45–54 mph with a load over 30,000 lb is No travel.
  - Wind 35–44 mph with a load over 40,000 lb is Severe.
- **Checkpoint risk** is the worst of wind, rain and snow after the load rules. The checkpoint popup and the table show why.
- **Gusts** are shown, with a "gusty" tag at 45 mph or more, but never change a level. The spec's thresholds are for sustained wind.

### 5. Recommendation
Routes are compared on these keys in order:

1. Fewest **No travel** miles *(addition: a No travel mile is worse than a Severe one, and the spec's list doesn't mention them)*
2. Fewest Severe miles
3. Fewest High miles, **counting miles without a forecast as High** *(addition: an unforecast mile isn't known to be safe)*
4. Lowest average risk over the trip: each route's risk-miles (Low 0 … No travel 4, unforecast 4) divided by the same trip length, the shortest route's. A plain per-route average would let a longer route dilute the same bad weather with extra safe miles and win on length alone.
5. Shortest drive time

- **No tolerance:** values are compared exactly (only floating-point noise below a millionth is ignored), so 0.04 Severe miles lose to none. The reason text shows as many decimals as it takes to show the difference.
- **Checked against the PDF.** A test writes the PDF's four rules on their own, sharing no code with the app, and checks 20,000 random sets of routes: whenever every mile has a forecast and none is No travel, the app picks the route the PDF's list puts first. The two additions only act where the PDF's list is silent.
- **Explanation:** the UI names the first key that differs between the best route and the runner-up, e.g. *"fewer Severe miles (0 vs 10)"*.
- **When every route is bad:** if every route has No travel miles, the UI suggests leaving later.

### 6. Heatmap and timeline
- **What each cell carries:** for each hour from the departure hour to +48 h, the risk level (same rules and load as the checkpoints) and the wind, rain and snow behind it. All 49 hours arrive with the plan.
- **On the map:** a continuous field. Grid values are interpolated in space and between hours and coloured by the spec's bands, so playback glides instead of stepping. Layers: Risk (load rules included), Wind, Rain, Snow. The field is drawn into one canvas; scrubbing never uploads map data or calls the network.
- **The timeline (the spec's 0–48 h forecast slider):** an axis marked 0, 12, 24, 36 and 48 h from the departure hour drives the field, a truck moving along the selected route (positioned from the server's checkpoint ETAs), and two rows: the level that truck meets each hour, and the share of the corridor at Moderate or worse. Jump to departure, the worst stretch or arrival; drag, or use the arrow keys (Shift for 6 h) and Space to play.
- **Route summaries on the map:** each route carries a tag with its drive time, distance and miles by risk level, placed where it is clearest of the other routes. The colour key for Wind, Rain and Snow uses the spec's table as written; where two bands share an edge, the higher level applies.
- **Leave later?** appears only when the recommended route has High, Severe or No travel miles. It plans the same trip 3, 6 and 12 hours later, one request at a time. These are real plans from the server, reusing its cached routes and forecast, not estimates.
- **Share:** the trip's inputs are kept in the address, so a link reopens the same plan.
- **Time zones.** Every time is in the **origin's time zone**, labelled the US way ("Fri 12:40 AM CST"), whoever is looking. Someone in New York or Karachi planning Dallas → Houston types and reads Dallas time.
  - The departure field's label names the zone ("CST, Dallas time"). Before an origin is picked, or if the zone lookup fails to load, it uses the browser's zone and says so. A trip is never sent or shown in a stand-in zone: if the lookup is still loading, planning waits for it.
  - The checkpoint table names the zone in its header; a checkpoint in another zone also shows its own clock ("11:40 PM MST local").
  - Daylight saving: a time skipped by the spring-forward moves on an hour (with a note); a time that happens twice in the fall means the first one.

### 7. Add-ons (off by default)
Everything above is the brief, and works with no add-on switched on. Four optional add-ons sit under **Add-ons** in the form. Each is a toggle; with all of them off, the request, the cached plan, its key and the response are exactly what they were before add-ons existed (a test pins this).

- **Driving-hour limits.** US FMCSA rules for property-carrying drivers (49 CFR 395.3): a 30-minute break once more than 8 h of driving have passed, at most 11 h of driving and a 14-hour on-duty window before a 10-hour rest, and 70 h in 8 days (or 60 in 7) before a 34-hour restart. You enter where your clocks stand at departure.
  - **Weather follows the stops.** The stretch after a 10-hour rest is driven 10 hours later, so its weather is looked up for then. Each stop gets a checkpoint, and each checkpoint has an arrival and a leave time.
  - **Stop to dodge weather.** By default, if the route meets High or worse, each stop is also tried up to 3 h earlier (2 h for a break), in 15-minute steps. An earlier stop is kept only if the route then scores strictly better. Arrival may slip at most 6 h, and the search is capped at 2 s of compute. "Stop at the limit" turns this off.
  - **Ranking** uses arrival time, stops included, in place of drive time. A route that drives 53 minutes longer but forces a second 10-hour rest arrives 11 hours later, and ranks that way.
  - **The timeline** runs to arrival + 6 h (49 to 120 h). The truck waits at each stop, the parked hours are hatched, and the readout says when it's back on the road.
  - **Not modelled:** the sleeper-berth split, the adverse-driving extension (it covers conditions not known at dispatch, and a forecast is known), and on-duty time that isn't driving. It's a planning aid, not a logbook.
- **Truck parking at stops** (needs driving-hour limits, and the dataset below). Lists up to 5 truck stops, service plazas, truck parking lots, truck fuel stations and rest areas for each stop.
  - **Reachable:** each place lies within 3 mi of the route and 60 mi before the stop, and is legal to stop at: its route mile plus 1.3 × its distance off the route is no later than the planned stop.
  - **Ranking:** a truck stop or truck lot within 25 mi of the stop comes first, then the nearest place.
  - **Free or paid** comes only from OpenStreetMap's `fee` tags: Free, Paid, "Fee at some times", or "Fee not listed" (most places). Nothing is guessed.
  - **Town names** are looked up after the plan is shown, so a slow geocoder never delays it.
- **Photon is capped for the whole app** (`PHOTON_PER_MIN`, default 120 calls a minute, search and stop towns together). Every user shares the server's IP, so one busy client can't get it throttled for everyone. Over the cap, place search answers `GEOCODER_UNAVAILABLE` without calling.
- **Best time to leave.** For each of the next 24 departure hours: every route's High-or-worse miles and average risk (and which route is best), computed from the forecast already fetched, with no extra calls. The page shows the selected route's hours: bar height is the average risk, colour the worst level met. Pick an hour to re-plan; the same route stays selected. It replaces "Leave later?" when on.
- **Night driving.** Which stretches are driven after civil dusk and before civil dawn (sun more than 6° below the horizon), from a standard solar-position formula, and the miles in the dark per route. Shown as a navy edge on the selected route's night stretches, a navy rail under the timeline's night hours, "in the dark" in the timeline's reading, and a moon in the checkpoint table.

**The parking dataset.** The public Overpass servers that serve OpenStreetMap queries are a shared, volunteer-run resource meant for people, not for a backend calling them on every plan. Under load they answer "at capacity" or return error pages. So the app never calls Overpass. A script builds a bundled file once, and lookups are in memory:

```bash
make parking-data                 # all 48 states + DC; polite, resumable (~20 s between states)
make parking-data STATES=TX,OK    # some states
OVERPASS_URL=http://localhost:12345/api/interpreter make parking-data   # your own instance
```

The script writes `backend/planner/data/truck_parking.json.gz`. The parking add-on is offered only when that file exists. The data is © OpenStreetMap contributors under the ODbL, and the attribution is shown wherever it is used.

## API

`POST /api/trip-plans`

```json
{
  "origin": {"lat": 41.8781, "lon": -87.6298, "label": "Chicago"},
  "destination": {"lat": 39.7392, "lon": -104.9903, "label": "Denver"},
  "departure": "2026-12-04T14:00:00Z",
  "load_lb": 42000,
  "interval_mi": 25
}
```

- **Departure** must carry a UTC offset. The UI shows every time in the origin's time zone (see Time zones below); the API is UTC throughout.
- **Load** is 0 (empty truck) to 80,000 lb.
- **Response fields:**
  - `routes[]`: geometry, summary, and checkpoints with ETA, weather, risk and reasons.
  - `recommended_route_id`, `recommendation.reason`, `warnings[]`.
  - `heatmap`: `cells: [lat, lon, levels[], wind_mph[], rain[], snow[]]`, one value per hour; wind in whole mph rounded down (so the colour band always matches the checkpoints' classification), rain and snow in hundredths of an inch per hour; `-1` means no forecast.
  - `meta`: `timings`, `plan_key`, `computed_by_request_id`, `weather_grid_mi`.
- **Add-ons (optional):** `"addons": {"hos": {"enabled": true, "driven_today_h": 0, "window_used_h": 0, "since_break_h": 0, "cycle_used_h": 0, "cycle": "70_8", "placement": "weather"}, "parking": {"enabled": true}, "departure_window": {"enabled": true}, "night": {"enabled": true}}`. Hours are rounded to quarter hours; driven ≤ 11, on duty ≤ 14 and ≥ driven, since a break ≤ 8 and ≤ driven, cycle ≤ 70 (60). An unknown add-on, a bad clock, parking without HOS, or an add-on this server doesn't offer is a 422 with field details. Output appears only for add-ons that are on: `routes[].hos` (stops, door-to-door time, arrival), checkpoint `depart`/`kind`, `routes[].night` and checkpoint `dark`, and a top-level `addons` block (`departure_window`, parking attribution). Each `departure_window` hour has the best route's figures at the top level and every route's under `by_route` (add-on version 2).
- **Error envelope:** every error returns `{"error": {"code", "message", "request_id", "details?"}}`.

| Status | Code | When |
|---|---|---|
| 400 / 415 | `BAD_REQUEST` / `UNSUPPORTED_MEDIA_TYPE` | body isn't JSON |
| 413 | `PAYLOAD_TOO_LARGE` | body over 16 KB (a full request is under 1 KB) |
| 422 | `VALIDATION_ERROR` | bad field (details per field), departure outside now−1 h … now+7 d or missing its offset, trip < 1 mi or > 3,000 mi |
| 422 | `ROUTE_NOT_FOUND` | no drivable route between the points |
| 429 | `RATE_LIMITED` | over 20 plans a minute from one client (`Retry-After`) |
| 502 | `ROUTING_UNAVAILABLE` / `WEATHER_UNAVAILABLE` | upstream down, slow or unreadable after retry |
| 503 | `WEATHER_RATE_LIMITED` | Open-Meteo quota used up, ours or theirs (`Retry-After: 60`) |
| 503 | `BUSY` | too many uncached plans at once (`Retry-After: 5`) |
| 504 | `PLAN_TIMEOUT` | an identical in-flight plan took too long |

Other endpoints:
- `GET /api/geocode?q=`: place suggestions.
- `GET /api/addons`: the add-ons this deployment offers (set with `ADDONS_ENABLED`; parking only when its dataset is installed).
- `GET /api/places/town?lat=&lon=`: the nearest town to a stop, cached a day.
- `GET /api/health`: liveness.
- `GET /api/ready`: readiness (cache works, UI build present); used as the deploy health check.

## Engineering notes

- **Layering.**
  - `planner/domain` is pure Python with no I/O: rules, geometry, checkpoints, ranking and the grid.
  - `providers` holds the HTTP clients.
  - `services` handles orchestration, caching, time budgets and quotas.
  - `api` holds serializers, views and the error envelope.
- **Time budget.** A plan must finish within 25 s, and routing must leave 8 s for weather.
  - Every upstream timeout is capped by the time left, and detours stop when time runs short.
  - Timeouts are not retried, because a retry would double the wait. 5xx and network errors get one jittered retry.
- **Load protection.**
  - At most 2 uncached plans compute at once (the work is CPU-bound in Python); more get an immediate `BUSY`. Threads stay free for cached plans and health checks.
  - Each client gets 20 plans a minute, keyed on the IP the platform proxy saw, never a client-supplied header.
  - A quota guard keeps the app within ~90% of Open-Meteo's free limits per minute, hour and day, and refuses *before* calling.
- **Caching.**
  - Plans: 10 min, in a separate cache capped at 300 entries.
  - Routes: 30 min, compacted to points within 5 m of the line, with the map line precomputed.
  - Weather: 1 h per grid node, for a fixed 7-day window, so every plan departing that day shares it.
  - Degraded results are kept only 1–2 min.
  - Identical concurrent requests are merged into one computation.
- **Observability.**
  - JSON logs with `request_id` (carried into worker threads) and `rev` (the deployed commit).
  - One `request` line per call, recording whether the plan came from cache, was merged or was computed.
  - One line per upstream call; `detours_done` explains a short route list.
  - `plan_ready` holds the inputs needed to re-run a plan.
  - A cached plan's `meta.computed_by_request_id` (in the API response) leads back to the logs that produced it.
- **Scaling.** The service is stateless apart from its cache. With `REDIS_URL` set, add gunicorn workers or instances freely: the cache and the quota counters are then shared. The real ceiling is the free upstream services, not this app.
- **Security.**
  - The app is anonymous and read-only, with no personal data.
  - Upstream hosts are fixed in settings, and nothing the client sends reaches a URL.
  - Input is strictly validated, including non-finite numbers and missing timezones.
  - Errors never leak stack traces or upstream bodies.
  - The UI is served from the same origin, so CORS stays off. HTTPS redirect and HSTS are on in the deploy config, and the container runs as non-root.

## Deploy (Render)

`render.yaml` defines one Docker web service, with readiness at `/api/ready` and the proxy, HTTPS and HSTS settings. Push the repo to GitHub, then in Render choose **New → Blueprint** and pick the repo. `.env.example` lists every setting. The optional ones:

| Variable | Effect |
|---|---|
| `REDIS_URL` | Shared cache, for more workers or instances |
| `OPEN_METEO_API_KEY` | Paid endpoint, which lifts the free quota and the app's guard |
| `PLAN_BUDGET_S`, `MAX_CONCURRENT_PLANS`, `HEATMAP_MAX_CELLS` | Tuning |

## Known limits

- **Free public services.**
  - Valhalla, OSRM, Photon and Open-Meteo have no uptime guarantee.
  - Open-Meteo's free tier allows 600 locations a minute, 5,000 an hour and 10,000 a day, and is for non-commercial use. A cold plan uses ~100–190 locations, so expect roughly 3 cold plans a minute and ~50 distinct trips a day. Re-plans of a cached corridor are free.
  - Commercial use needs an API key.
- **No car fallback.** Routes are always truck routes. If the public Valhalla server is down, there is no plan (`ROUTING_UNAVAILABLE`) rather than a car route.
- **Weather resolution.**
  - Weather comes from the corridor grid, whose nodes are further apart the longer the trip (104 mi on New York → Los Angeles); the plan warns when that is coarser than the checkpoint interval.
  - Wind is the 10 m model wind, not road-level. Hourly rain and snow totals are treated as rates.
- **Driving-hour limits are an add-on.** Without it, ETAs assume continuous driving, as the brief does: on trips longer than ~11 h real arrivals are later. With it, see the modelling notes in §7.
- **Parking data is only as good as OpenStreetMap.** Coverage of truck parking is uneven and most places carry no fee tag. Check before relying on a space.
- **Assumed tare weight.** Routing assumes a 35,000 lb empty tractor-trailer.
- **Map scope.** Only the selected route's checkpoints are drawn; select another route to see its own.
- **Time zones.** All times are in the origin's zone, whatever zone the viewer is in. The zone lookup uses simplified borders, so a place within a few miles of a zone line can get the neighbouring zone.
- **Cold start.** Render's free tier sleeps when idle, so the first request after a while takes about 30–60 s.
