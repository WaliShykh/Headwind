# Headwind: weather-aware truck routing

Headwind helps a truck driver pick the safest of three routes. For every checkpoint along each route it looks up the forecast wind, rain and snow **at the time the truck will actually be there**, applies the risk and load-weight rules, and recommends a route. A 0–48 h forecast heatmap covers the whole trip corridor.

![Minneapolis to Dallas with a 42,000 lb load: three routes on the map with summary tags, the recommended route coloured by risk at each checkpoint, the forecast risk field over Oklahoma and Texas, and the timeline at the trip's worst stretch](docs/images/plan.png)

| | |
|---|---|
| **Stack** | Django 5 + DRF (API) · React 19 + Vite + TypeScript (UI) · MapLibre GL (map) |
| **Data** | Valhalla truck routing (OSRM corridors for long trips) · Open-Meteo forecasts · Photon place search · OpenFreeMap tiles. None needs an API key. |
| **Design notes** | [docs/DESIGN.md](docs/DESIGN.md): decisions, failure modes and what changed along the way |

## What the brief asks, and where it is

| Requirement | How Headwind does it |
|---|---|
| Origin, destination, departure, load | One form with type-ahead place search. Times are read and shown in the origin's time zone. Load is 0–80,000 lb. |
| 3 route options from a routing API | Valhalla truck routes; detours fill in when the router returns fewer than three distinct ones ([§1](#1-routes)). |
| Weather every 10 / 25 / 50 mi at each checkpoint's ETA | Checkpoints at the chosen interval, each judged at its own ETA from the router's segment times ([§2](#2-checkpoints-and-etas), [§3](#3-weather)). |
| Risk and load rules | The spec's table and load rules, tested at every edge ([§4](#4-risk-rules)). |
| Recommend the best route | The spec's four criteria in order, with the reason shown ([§5](#5-recommendation)). |
| Routes, checkpoints, risk, ETAs and summaries on a map | Every route on the map with a summary tag; the selected route is coloured by risk with its checkpoints, popups and an ETA table. |
| Heatmap with a 0–48 h slider | A continuous forecast field over the corridor, driven by a timeline with a truck moving along the route ([§6](#6-heatmap-and-timeline)). |

## Run locally

Requires **Python 3.12+** and **Node 20.19+**. `make install` runs `python3`, so make sure that is 3.12 or newer (macOS ships 3.9).

```bash
make install     # backend venv + npm ci
make dev-api     # API on http://127.0.0.1:8000
make dev-web     # UI with hot reload on http://localhost:5173 (proxies /api to :8000)
```

- **Production build:** `make build`, then `make dev-api` serves the built app at http://127.0.0.1:8000.
- **Docker:** `docker build -t headwind . && docker run -p 8000:8000 -e DJANGO_SECRET_KEY=change-me headwind`

### Tests and checks

```bash
make test     # backend (pytest) + frontend (vitest); the frontend runs twice, as if in Karachi and in New York
make lint     # ruff check + ruff format --check, oxlint
make verify   # plan a real trip on the running app and re-check it against the spec
```

- **No network in tests.** Upstream APIs are mocked with `respx`, including outages, timeouts, quota errors and malformed replies.
- **Rules tested at their edges.** Every risk threshold and load limit, the driving-hour limits at exactly 8, 11, 14 and 70 h and one second past them, and 300 seeded random trips re-checked by an independent validator. Deliberately breaking any rule makes at least one test fail.
- **Live check.** `scripts/verify_plan.py` re-checks every checkpoint's risk, the mile totals, ETAs, the recommendation and the heatmap of a real plan against its own implementation of the spec. `--crosscheck` compares checkpoints with Open-Meteo directly, `--hos 0,0,0,0` re-simulates the driving-hour limits, `--parking` checks every parking suggestion is reachable, and `--base https://…` points it at a deployed copy.
- **CI.** `.github/workflows/ci.yml` runs lint, tests, the frontend build and the Docker build on every push.

## Architecture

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

## How it works

### 1. Routes
- **Valhalla, truck costing**, with two alternates. It is sent the **gross** weight (load plus an assumed 35,000 lb tractor-trailer), so it avoids roads whose weight limits the truck would break.
- **Long trips are truck-routed in legs.** The public Valhalla server refuses requests over 1,500 km in straight-line distance. For those, OSRM supplies up to three corridors; each is cut into legs about 700 mi apart, every leg is truck-routed, and the legs are joined. A corridor is all truck or dropped, never a mix. Between cut points Valhalla picks its own roads (measured on New York → Los Angeles: 12 legs in about 12 s cold, with up to 29% of a route's miles more than 5 mi from the car road).
- **Truck routes only.** Car routes are never shown. If Valhalla is down, or no corridor can be truck-routed, the plan fails with `ROUTING_UNAVAILABLE`.
- **Three distinct routes.** Routes sharing more than 90% of their length count as one. If fewer than three remain, the server builds detours through via-points beside the fastest route, keeping each only within 1.5× its time and 1.6× its distance.

### 2. Checkpoints and ETAs
- **Placement:** at mile 0, I, 2I, … for the chosen interval I, plus one at the destination.
- **Miles counted:** each checkpoint covers the stretch ahead of it. The destination shares the final stretch: the last checkpoint covers its first half, the destination (at arrival time) the second. Miles at each risk level add up exactly to the route length.
- **ETA:** from the router's own per-segment travel times, so slow city miles and fast interstate miles land at the right time.

### 3. Weather
- **What:** Open-Meteo hourly wind, gusts, rain plus showers (thunderstorm rain is reported separately, and that's where the heavy rates are) and snowfall, in mph and inches. The units are checked on every reply.
- **Where:** at the nodes of a grid laid over the corridor (at most 180 nodes). Each checkpoint is interpolated from the 4 nodes around it. Spacing grows with trip length (104 mi on New York → Los Angeles) and is reported in `meta.weather_grid_mi`.
- **When:** interpolated between the forecast hours around the ETA. Wind is a top-of-the-hour value; rain and snow at hour T fell during the hour before T, so they are read half an hour later.
- **Rounding:** values are rounded to what the UI shows (0.1 mph, 0.01 in/hr) before they are judged, so the number on screen is exactly the number that was classified.

### 4. Risk rules
Ranges include their lower edge. Where two ranges share an edge in the spec's table, the higher level wins.

| Condition | Low | Moderate | High | Severe | No travel |
|---|---|---|---|---|---|
| Wind (sustained, mph) | < 25 | 25 – < 35 | 35 – < 45 | 45 – < 55 | ≥ 55 |
| Rain (in/hr) | < 0.10 | 0.10 – < 0.25 | 0.25 – < 0.50 | 0.50 – 1.00 | > 1.00 |
| Snow (in/hr) | < 0.5 | 0.5 – < 1.0 | 1.0 – < 2.0 | 2.0 – 3.0 | > 3.0 |

- **Load rules** only ever raise a level, and "over" means strictly more than:
  - wind ≥ 55 mph is No travel for any load;
  - wind 45–54 mph with over 30,000 lb is No travel;
  - wind 35–44 mph with over 40,000 lb is Severe.
- **A checkpoint's risk** is the worst of wind, rain and snow after the load rules. Its popup and table row say which one decided it.
- **Gusts** are shown, with a "gusty" tag at 45 mph or more, but never change a level: the spec's thresholds are for sustained wind.

### 5. Recommendation
![The recommendation with its reason, the three route cards with drive time, distance, arrival and a risk strip each, and the start of the checkpoint table](docs/images/routes.png)

Routes are compared on these keys, in order:

1. Fewest **No travel** miles *(addition: a No travel mile is worse than a Severe one, and the spec's list doesn't mention them)*
2. Fewest Severe miles
3. Fewest High miles, **counting miles without a forecast as High** *(addition: an unforecast mile isn't known to be safe)*
4. Lowest average risk over the trip
5. Shortest travel time

- **Average risk** is a route's risk-miles (Low 0 … No travel 4; unforecast miles 4) divided by the trip length, which is the same for every route (the shortest route's). Dividing by each route's own length would let a longer route dilute identical weather with extra safe miles and win on length alone.
- **No tolerance.** Values are compared exactly (only floating-point noise below a millionth is ignored), so 0.04 Severe miles lose to none.
- **Checked against the spec.** A test implements the spec's four criteria on its own, sharing no code with the app, and checks 20,000 random sets of routes: whenever every mile has a forecast and none is No travel, the app picks the route the spec's list puts first. The two additions act only where the list is silent.
- **Explained.** The UI names the first key that separates the best route from the runner-up, e.g. *"fewer Severe miles (0 vs 10)"*, with as many decimals as it takes to show the difference. If every route has No travel miles, it suggests leaving later.

### 6. Heatmap and timeline
- **Data:** for each hour from the departure hour to +48 h, every grid node's risk level (same rules and load as the checkpoints) and the wind, rain and snow behind it. All 49 hours arrive with the plan, so scrubbing never calls the network.
- **Map:** a continuous field, interpolated in space and between hours and coloured by the spec's bands, so playback glides instead of stepping. Layers: Risk (load rules included), Wind, Rain and Snow. It is drawn into a single canvas.
- **Timeline (the spec's 0–48 h slider):** an axis from the departure hour drives the field and a truck moving along the selected route by its checkpoint ETAs. Two rows show the level that truck meets each hour and the share of the corridor at Moderate or worse. Jump to departure, the worst stretch or arrival; drag, use the arrow keys (Shift for 6 h), or press Space to play.
- **Route summaries:** each route has a tag on the map with its drive time, distance and miles by risk level, placed where it is clearest of the other routes and their tags.
- **Leave later?** appears when the recommended route has High or worse miles. It makes real plans for departures 3, 6 and 12 hours later, reusing the cached routes and forecast.
- **Share:** the trip's inputs live in the address, so a link reopens the same plan.
- **Time zones:** every time is in the **origin's zone**, labelled the US way ("Fri 12:40 AM CST"), wherever the viewer is. Someone in Karachi planning Dallas → Houston types and reads Dallas time.
  - The departure label names the zone. Until an origin is picked, or if the zone lookup fails, it uses the browser's zone and says so; while the lookup is loading, planning waits for it.
  - A checkpoint in another zone also shows its own clock ("11:40 PM MST local").
  - Daylight saving: a time skipped in spring moves on an hour (with a note); a time that happens twice in the fall means the first one.

### 7. Add-ons (off by default)
Everything above is the brief and works with every add-on off. With all four off, the request, cache key and response are exactly what they would be without add-ons (a test pins this).

- **Driving-hour limits** (US FMCSA, property-carrying, 49 CFR 395.3): a 30-minute break after 8 h of driving, at most 11 h of driving within a 14-hour window before a 10-hour rest, and 70 h in 8 days (or 60 in 7) before a 34-hour restart. You enter where your clocks stand at departure.
  - Weather follows the stops: the stretch after a 10-hour rest is judged 10 hours later. Each stop gets a checkpoint with an arrival and a leave time.
  - If the route meets High or worse, each stop is also tried up to 3 h earlier (2 h for a break) in 15-minute steps, and kept only if the route scores strictly better; arrival may slip at most 6 h, and the search is capped at 2 s. "Stop at the limit" turns this off.
  - Ranking then uses door-to-door time in place of drive time, and the timeline runs to arrival + 6 h (up to 120 h).
  - Not modelled: the sleeper-berth split, the adverse-driving extension, and on-duty time that isn't driving. It is a planning aid, not a logbook.
- **Truck parking at stops** (needs driving-hour limits and the dataset below): up to 5 truck stops, plazas, lots, truck fuel stations or rest areas per stop, each within 3 mi of the route and reachable by the planned stop (its route mile plus 1.3 × its distance off the route). Fee status comes only from OpenStreetMap's `fee` tags; nothing is guessed.
- **Best time to leave:** for each of the next 24 departure hours, every route's High-or-worse miles and average risk, computed from the forecast already fetched. Pick an hour to re-plan; it replaces "Leave later?".
- **Night driving:** which stretches are driven between civil dusk and dawn, and the miles in the dark per route, shown on the route, the timeline and the checkpoint table.

**Parking dataset.** The public Overpass servers are a shared, volunteer-run resource, so the app never calls them. A script builds a bundled file once, and lookups are in memory:

```bash
make parking-data                 # all 48 states + DC; polite, resumable (~20 s between states)
make parking-data STATES=TX,OK    # some states
OVERPASS_URL=http://localhost:12345/api/interpreter make parking-data   # your own instance
```

It writes `backend/planner/data/truck_parking.json.gz`; the add-on is offered only when that file exists. Data © OpenStreetMap contributors (ODbL), credited wherever it is shown.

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

- **departure** must carry a UTC offset and be within now − 1 h … now + 7 d. The API is UTC throughout.
- **load_lb** is 0 (empty truck) to 80,000; **interval_mi** is 10, 25 or 50.
- **Response:**
  - `routes[]`: geometry, summary (`miles_by_level`, `avg_risk`, `rank`) and checkpoints with ETA, weather, risk and the reasons for it;
  - `recommended_route_id`, `recommendation.reason`, `warnings[]`;
  - `heatmap.cells`: `[lat, lon, levels[], wind_mph[], rain[], snow[]]`, one value per hour. Wind is whole mph rounded down, so its colour band always matches the checkpoints; rain and snow are in hundredths of an inch per hour; `-1` means no forecast;
  - `meta`: `timings`, `plan_key`, `computed_by_request_id`, `weather_grid_mi`.
- **Add-ons** (optional): `"addons": {"hos": {"enabled": true, "driven_today_h": 0, "window_used_h": 0, "since_break_h": 0, "cycle_used_h": 0, "cycle": "70_8", "placement": "weather"}, "parking": {"enabled": true}, "departure_window": {"enabled": true}, "night": {"enabled": true}}`. An unknown add-on, an impossible clock, parking without driving-hour limits, or an add-on this server doesn't offer is a 422 with field details. Output appears only for add-ons that are on.

**Errors** always have the shape `{"error": {"code", "message", "request_id", "details?"}}`:

| Status | Code | When |
|---|---|---|
| 400 / 415 | `BAD_REQUEST` / `UNSUPPORTED_MEDIA_TYPE` | body isn't JSON |
| 413 | `PAYLOAD_TOO_LARGE` | body over 16 KB (a full request is under 1 KB) |
| 422 | `VALIDATION_ERROR` | a bad field (details per field), or a trip under 1 mi or over 3,000 mi |
| 422 | `ROUTE_NOT_FOUND` | no drivable route between the points |
| 429 | `RATE_LIMITED` | over 20 plans a minute from one client (`Retry-After`) |
| 502 | `ROUTING_UNAVAILABLE` / `WEATHER_UNAVAILABLE` | upstream down, slow or unreadable after a retry |
| 503 | `WEATHER_RATE_LIMITED` | Open-Meteo quota used up, ours or theirs (`Retry-After: 60`) |
| 503 | `BUSY` | too many uncached plans at once (`Retry-After: 5`) |
| 504 | `PLAN_TIMEOUT` | an identical in-flight plan took too long |

**Other endpoints:** `GET /api/geocode?q=` (place suggestions) · `GET /api/addons` (add-ons this deployment offers) · `GET /api/places/town?lat=&lon=` (nearest town to a stop) · `GET /api/health` (liveness) · `GET /api/ready` (readiness: cache works, UI build present; the deploy health check).

## Engineering notes

- **Layers.** `planner/domain` is pure Python with no I/O (rules, geometry, checkpoints, ranking, grid); `providers` holds the HTTP clients; `services` handles orchestration, caching, time budgets and quotas; `api` holds serializers, views and the error envelope.
- **Time budget.** A plan must finish within 25 s, with 8 s kept for weather. Every upstream timeout is capped by the time left. Timeouts aren't retried (that would double the wait); 5xx and network errors get one jittered retry.
- **Load protection.** At most 2 uncached plans compute at once (the work is CPU-bound); more get an immediate `BUSY`, so threads stay free for cached plans and health checks. Each client gets 20 plans a minute, keyed on the address the platform's proxy saw, never on a client-supplied header. A quota guard keeps the app within ~90% of Open-Meteo's free limits and refuses *before* calling.
- **Caching.** Plans 10 min; routes 30 min; weather 1 h per grid node over a fixed 7-day window, so every plan departing that day shares it. Degraded results are kept only 1–2 min. Identical concurrent requests are merged into one computation.
- **Observability.** JSON logs carry a `request_id` (also into worker threads) and `rev` (the deployed commit): one line per request, saying whether the plan was cached, merged or computed; one per upstream call; and `plan_ready` with everything needed to re-run the plan. A response's `meta.computed_by_request_id` leads back to the logs that produced it.
- **Scaling.** Stateless apart from its cache. With `REDIS_URL` set, add workers or instances freely: the cache and quota counters are then shared. Without it they live in process memory, which is fine for the single worker the deploy runs. The real ceiling is the free upstream services.
- **Security.** Anonymous and read-only, with no personal data. Upstream hosts are fixed in settings and nothing the client sends reaches a URL. Input is strictly validated, including non-finite numbers and missing time zones. Errors never leak stack traces or upstream bodies. The UI is same-origin, so CORS stays off; HTTPS redirect and HSTS are on in the deploy config, and the container runs as non-root.

## Deploy (Render)

`render.yaml` defines one Docker web service with readiness at `/api/ready` and the proxy, HTTPS and HSTS settings. In Render choose **New → Blueprint** and pick this repo. `.env.example` lists every setting; the optional ones:

| Variable | Effect |
|---|---|
| `REDIS_URL` | Shared cache and quota counters, for more workers or instances |
| `OPEN_METEO_URL` | Base URL for weather requests; point it at the weather proxy below on Render |
| `OPEN_METEO_API_KEY` | Paid endpoint, which lifts the free quota and the app's guard |
| `PLAN_BUDGET_S`, `MAX_CONCURRENT_PLANS`, `HEATMAP_MAX_CELLS` | Tuning |

**Weather proxy.** Open-Meteo's free tier is limited per IP, and Render's outbound IPs are shared with many other apps, so from Render every weather request is refused with 429 before the app makes its first call (tested in the Oregon and Frankfurt regions). `ops/weather-proxy/` is a Cloudflare Worker that forwards only `GET /v1/forecast` to Open-Meteo, from Cloudflare's IPs. Deploy it with `cd ops/weather-proxy && npx wrangler deploy`, then set `OPEN_METEO_URL` on the Render service to the Worker's URL (`render.yaml` asks for it when the blueprint is created). An `OPEN_METEO_API_KEY` avoids the problem too, without the proxy.

## Known limits

- **Free public services.** Valhalla, OSRM, Photon and Open-Meteo have no uptime guarantee. Open-Meteo's free tier (600 locations a minute, 5,000 an hour, 10,000 a day, non-commercial) allows roughly 3 cold plans a minute and ~50 distinct trips a day; re-plans of a cached corridor are free. Commercial use needs an API key.
- **Weather resolution.** Checkpoints are interpolated from the corridor grid, whose nodes are further apart on longer trips (104 mi on New York → Los Angeles). Wind is the 10 m model wind, not road-level, and hourly rain and snow totals are treated as rates.
- **Continuous driving by default.** Without the driving-hour add-on, ETAs assume no stops, as the brief does, so real arrivals on trips over ~11 h are later.
- **Travel times have no live traffic**; they are the router's typical truck speeds.
- **Map scope.** Only the selected route's checkpoints are drawn; select another route to see its own.
- **Assumed tare weight.** Routing assumes a 35,000 lb empty tractor-trailer.
- **Time-zone borders** are simplified, so a place within a few miles of a zone line can get the neighbouring zone.
- **Parking data** is only as good as OpenStreetMap: coverage is uneven and most places have no fee tag.
- **Cold start.** Render's free tier sleeps when idle; the first request after a while takes about 30–60 s.
- **Long trips on the hosted demo.** Trips beyond Valhalla's 1,500 km straight-line limit are routed in legs ([§1](#1-routes)), and the geometry work for them is CPU-bound. On Render's free instance (0.1 CPU) it runs 20–30× slower than on a laptop, so roughly 1,000 mi is the practical ceiling there: longer trips, such as New York → Los Angeles, use up the routing budget before the truck legs are requested and fail with `ROUTING_UNAVAILABLE`. Run locally (2.6 s of CPU for New York → Los Angeles) or on a larger instance for coast-to-coast trips. Trips within the limit, such as Minneapolis → Dallas, are unaffected.
