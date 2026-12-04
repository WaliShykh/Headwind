# Design: weather-aware truck routing

Source spec: `fs-assessment-spotter.pdf`. This document describes the system as built. The README covers running it and the user-facing behaviour; this file explains the decisions behind it. The last section lists what changed from the first design, and why.

## 1. Shape of the service

- **Endpoints.** The service is a synchronous HTTP command, `POST /api/trip-plans`. The other endpoints are:
  - `GET /api/geocode?q=`: a cached proxy to Photon, for type-ahead place search.
  - `GET /api/health`: liveness.
  - `GET /api/ready`: the cache works and the UI build is present. It never calls upstream services, because their blips would flap the instance.
- **Deployment.** One web service: Django + DRF under gunicorn, with the React SPA served by WhiteNoise from the same origin (no CORS).
- **Load.** Under 5 requests per second. The limits are the public APIs' quotas and latency, not this process.
  - The Open-Meteo free tier allows 600 locations a minute, 5,000 an hour and 10,000 a day.
  - Measured on long routes: a cold plan takes 2–5 s, a cached one ~10 ms.
- **Concurrency.** Sync views, one pooled `httpx.Client`, and small thread pools for fan-out:
  - Weather: up to 4 batches at once.
  - Detours: waves of 3.
  - gunicorn runs 1 worker with 8 threads. Plan computation is CPU-bound under the GIL, so at most 2 uncached plans compute at once (`MAX_CONCURRENT_PLANS`); further ones get an immediate 503. The other threads stay free for cached plans, geocoding and health checks.
- **Pipeline.** validate → plan cache → routes (cached) → checkpoints + corridor grid → one batched weather fetch (cached per grid node) → pure domain compute → JSON.
- **Places.** The client always sends coordinates picked from suggestions; free text is never geocoded on submit.

## 2. Data model

No database: a plan is a pure function of (inputs, forecast), cached by request hash. Value objects, in `planner/domain/models.py`:

- `TripRequest(origin, destination, departure_utc, load_lb ∈ 0..80000, interval_mi ∈ {10, 25, 50})`
- `Route(points, cum_mi, cum_s, synthesized, profile, provider, id, display)`
- `CheckpointPlacement(index, mile, lat, lon, eta_offset_s, owned_mi)` → `Checkpoint(placement, eta_utc, weather?, assessment?)`
- `RouteSummary(miles_by_level, unknown_mi, avg_risk, max_risk, duration_s, distance_mi, incomplete, rank, recommended)`

### Invariants (each covered by tests)

- `RiskLevel`: Low 0 < Moderate 1 < High 2 < Severe 3 < No Travel 4.
- Checkpoint risk = max(wind, rain, snow), then `max(base, load floor)`. Load rules only ever raise a level.
- `Σ miles_by_level + unknown_mi == distance_mi`. Each checkpoint owns the stretch ahead of it, `[m_k, m_k+1)`, except the final stretch, which the last checkpoint and the destination split in half: the destination's sample (at arrival) covers the half driven just before arriving. No sampled checkpoint is left out of the miles.
- An ETA is the router's own cumulative drive time at that point, never distance ÷ a constant speed.
- Inputs: origin and destination at least 1 mi and at most 3,000 mi apart (great-circle), departure within [now − 1 h, now + 7 d] and carrying a UTC offset, coordinates finite.

### Risk boundaries

Ranges include their lower edge; at an edge shared in the spec's table the higher level wins; No Travel uses the spec's own operators.

| Metric | Low | Moderate | High | Severe | No Travel |
|---|---|---|---|---|---|
| Wind (mph, sustained) | < 25 | [25, 35) | [35, 45) | [45, 55) | ≥ 55 |
| Rain (in/hr) | < 0.10 | [0.10, 0.25) | [0.25, 0.50) | [0.50, 1.00] | > 1.00 |
| Snow (in/hr) | < 0.5 | [0.5, 1.0) | [1.0, 2.0) | [2.0, 3.0] | > 3.0 |

**Load rules** apply to sustained wind only, and "over" means strictly more than:
- ≥ 55 mph is No Travel for any load.
- 45–54 mph with a load over 30,000 lb is No Travel.
- 35–44 mph with a load over 40,000 lb is Severe.

**Gusts** are shown, with a "gusty" tag at 45 mph or more, and never change a level. The spec's thresholds are sustained-wind values.

### Weather values

- **Source:** Open-Meteo hourly `wind_speed_10m`, `wind_gusts_10m`, `rain + showers`, `snowfall`, in mph and inches, UTC. Units are checked on every response.
  - `showers` is convective rain (thunderstorms). Without it the heaviest rain rates would be missed.
- **Timing.** Wind is instantaneous at the top of the hour. Precipitation at hour T is the total for the hour before T, so it is read 30 minutes later than wind. Values are linearly interpolated to the checkpoint's ETA.
- **Rounding.** Values are rounded to the precision the UI shows (0.1 mph, 0.01 in/hr) *before* classification, so the number on screen is exactly the number that was judged.

### Recommendation

Sort key: `(no_travel_mi, severe_mi, high_mi + unknown_mi, avg_risk, seconds)`.

- **Average risk over the trip:** `avg_risk = Σ(level × miles) / trip_mi`, where `trip_mi` is the shortest route's length and is the same for every route (unforecast miles weigh 4). Dividing by each route's own length would reward a detour that adds safe miles: three routes with identical weather would rank by length, longest first.

- **No Travel miles first:** a No Travel mile is strictly worse than a Severe one, and the spec's list omits them.
- **Unforecast miles count as High:** a mile without a forecast isn't known to be safe. A route with gaps can't beat a known-clean one, and can't lose to a known No Travel route either.
- **No tolerance:** every value is compared exactly; only floating-point noise below 10⁻⁶ is ignored. Times are compared in whole seconds. The API returns the same precision, so `verify_plan.py` reproduces the decision exactly.
- **Reason:** `recommendation.reason` names the first key that differs from the runner-up.
- **Checked against the PDF alone.** `tests/domain/test_ranking_pdf.py` writes the PDF's four-item list with no code shared with `ranking.py` and checks 20,000 random route sets: whenever every mile has a forecast and none is No Travel, the app picks a route the PDF's list ranks first. Each criterion has a case where it alone decides, and each addition has its own test. `scripts/verify_plan.py` repeats the check on live plans.
- **Advisories:** `ALL_ROUTES_NO_TRAVEL` (suggest a later departure) and `INCOMPLETE_WEATHER`.

## 3. Upstream integration

### Routing

- **Valhalla** `POST /route`, `costing: truck`, `alternates: 2`.
  - `weight` is the **gross** vehicle weight: an assumed 35,000 lb tare plus the user's load, in tonnes.
  - Error codes 170–172, 442 and 443 mean "no route" (422). Code 154 is the server's 1,500 km straight-line limit.
- **Trips over the limit are truck-routed in legs.** OSRM (car) supplies up to three corridors; each is cut into legs of at most 85% of the limit (`leg_waypoints`: cut points on the corridor, with its heading so Valhalla snaps to the carriageway going the right way), the legs are truck-routed in parallel and joined. A corridor is all truck or dropped (never mixed), and dropped if the truck version is over 1.25× its length. Only the cut points are fixed; between them Valhalla routes freely. New York → Los Angeles: 12 legs, three truck routes, 11.7 s cold; up to 29% of a route's miles run more than 5 mi from its car corridor (farthest 76 mi).
- **No car fallback.** OSRM (car profile) only supplies long-trip corridors; its routes are never shown. Valhalla down, or no corridor truck-routed, is 502 `ROUTING_UNAVAILABLE`.
- **Compaction.** Provider routes are compacted once (vertices within 5 m of the line through their neighbours are dropped). Kept vertices keep their original cumulative distance and time, so length, duration and ETAs are unchanged. The 25 m display polyline is computed once with the route set and cached with it.
- **Duplicates:** two routes are duplicates when over 90% of one lies within 1 mi of the other.
- **Detours when fewer than 3 distinct routes remain:**
  - via points perpendicular to the fastest route (passed `through`, not stopped at);
  - accepted only within 1.5× its duration and 1.6× its distance;
  - tried in waves of 3.
  - A via point that breaks Valhalla's limit is routed as two legs, which are joined with any out-and-back spur trimmed.
  - Still fewer than 3: return what exists, with `FEWER_ROUTES`.

### Weather fetching

- **The corridor grid is the only set of locations fetched.** The 3 routes are sampled every 2 mi, and lattice nodes at spacing `k × 0.05°` within `max(12 mi, 1 grid step)` of a sample are kept.
  - k is the smallest of {2, 3, 4, 6, 8, 10, 14, 20, 30} that gives ≤ 180 nodes.
  - Each checkpoint is bilinearly interpolated from its 4 surrounding nodes.
  - The node spacing therefore grows with the corridor: measured 104 mi on New York → Los Angeles. The 10/25/50 mi interval controls how finely the route is scored against that field.
  - The spacing is reported in `meta.weather_grid_mi` (no warning).
- **Window.** A fixed 7 days from the departure date: it always covers the longest trip plus 48 h of heatmap, and still counts as one call per location. It is widened only if a trip needs more, and clamped to the 16-day forecast range.
  - Because the window is fixed, every plan departing that day shares cached weather per node.
- **Batching.** ≤ 100 locations per request, 4 requests at once.
- **Quota guard.** Before fetching, the uncached location count is reserved against per-minute, per-hour and per-day budgets (about 90% of the free tier). The counters live in the cache, so they're shared across workers when Redis is used.
  - Over budget: `WEATHER_RATE_LIMITED` without calling.
  - With an API key the guard is off.

### Time budget

- **Overall budget.** A plan must finish within `PLAN_BUDGET_S` (25 s); routing gets that minus `WEATHER_RESERVE_S` (8 s).
- **How it is enforced.** The deadline lives in a contextvar that is carried into worker threads. Every upstream timeout is capped by the time left. A call with under 1 s left isn't made, and a detour wave isn't started with under 4 s left.
- **Retries.** One jittered retry on 5xx and network errors. Timeouts are not retried, because a retry would double the wait. 4xx responses are never retried, and neither is Open-Meteo's 429.
- **Unreadable replies.** A reply that can't be parsed becomes an upstream error, so the error and degradation rules apply instead of a 500.

## 4. Caching and coalescing

| Cache | Key | TTL |
|---|---|---|
| `plans` | `plan:v1:<hash(coords 4 dp, departure to the minute, load, interval)>` | 10 min; 60 s if degraded |
| `default` | `routes:v1:<hash(o, d, load rounded to 1,000 lb)>` | 30 min; 2 min if fewer than 3 routes |
| `default` | `wx:v1:<node>:<start date>:<end date>` | 1 h |
| `default` | `geo:v1:<normalized q, bias>` | 24 h |
| `default` | `omq:<window>:<bucket>` (quota counters) | window + 60 s |

- **Caches.** LocMem by default (one worker), or Redis with `REDIS_URL` (any number of workers or instances).
  - Plans live in their own LocMem cache capped at 300 entries, so a flood of distinct plans can't exhaust memory. The default cache is capped at 12,000 entries.
- **Coalescing.** Identical in-flight requests share one computation (an in-process single-flight). Followers wait at most the plan budget + 5 s, then get `PLAN_TIMEOUT`. Coalescing is per process; with several workers the shared cache absorbs the rest.

## 5. Failure modes

| Failure | Response |
|---|---|
| Invalid input, missing UTC offset, NaN | 422 `VALIDATION_ERROR` with per-field details |
| No route between the points | 422 `ROUTE_NOT_FOUND` |
| Valhalla slow, down or unreadable | 502 `ROUTING_UNAVAILABLE` (no car fallback) |
| Fewer than 3 routes | detours → `FEWER_ROUTES` warning |
| Some weather batches fail | affected checkpoints `unknown`, `WEATHER_PARTIAL`, plan cached 60 s |
| All weather fails | 502 `WEATHER_UNAVAILABLE` |
| Weather quota (ours or Open-Meteo's) | 503 `WEATHER_RATE_LIMITED`, `Retry-After: 60` |
| ETA beyond forecast | checkpoint `unknown`, `BEYOND_FORECAST` |
| Too many uncached plans at once | 503 `BUSY`, `Retry-After: 5` |
| Coalesced wait exceeded | 504 `PLAN_TIMEOUT` |
| Client over its rate | 429 `RATE_LIMITED` (20 plans, 90 geocodes per minute per IP) |
| Anything else | 500 `INTERNAL` with the request id; never a stack trace or upstream body |

Envelope: `{"error": {"code", "message", "request_id", "details?"}}`. Errors outside DRF (middleware, plain views, 404s) use it too.

## 6. Security

- **Exposure.** Anonymous, read-only, no personal data stored. Upstream hosts are fixed in settings; nothing client-supplied reaches a URL host or path; redirects are not followed.
- **Rate-limit identity.** The client IP, taken from the last `X-Forwarded-For` hop added by the platform proxy (`TRUSTED_PROXIES=1` on Render). The client's own header values are ignored. Unset, it defaults to 0: the socket address, never a header, so a deployment that forgets the setting over-throttles (everyone behind the proxy shares one limit) instead of letting forged headers dodge it.
- **Request size.** JSON bodies over 16 KB get 413 `PAYLOAD_TOO_LARGE` before parsing. DRF's parser reads the stream directly, so Django's own upload limit never applied; a 20 MB body was being read and parsed.
- **Deploy hardening.** HTTPS redirect and HSTS are on in the deploy config. The container runs as non-root.

## 7. Observability

- **Logs** are JSON lines with `request_id` (from `X-Request-ID` or generated, carried into worker threads) and `rev` (the deployed commit).
- **Log events:**
  - `request`: one per API call, with status, duration, `plan_source` (cache / coalesced / computed) and `plan_key`.
  - `upstream_call`: provider, status, latency, attempt.
  - `routes_ready`, `detours_done`: why candidates were dropped.
  - `weather_ready`: cells, cache hits, fetched, failed.
  - `weather_quota_guard`.
  - `plan_ready`: the inputs, at cache-key precision, needed to re-run the plan, plus warnings and timings.
  - `app_error`: code, plus upstream provider/reason/status. Expected 4xx and 503s log at WARNING; outages and bugs at ERROR.
- **Response metadata:** `meta.timings` (routing, weather, compute incl. serialization), `meta.plan_key`, and `meta.computed_by_request_id`. A cached plan therefore still points at the request whose logs explain it.
- **In the UI:** the request reference is shown on errors. A plan's own reference stays in the API response and the logs; it isn't shown under the results.

## 8. Frontend

- **Stack:** React 19 + Vite + TypeScript, MapLibre GL with the OpenFreeMap Positron style, react-aria-components for the form controls (place search, date and time, load, segmented choices, switches), plain CSS tokens, light mode only. The map chunk is lazy-loaded. react-aria's screen-reader strings are trimmed to English at build time (`@react-aria/optimize-locales-plugin`).
- **Layout:** a left panel with the form, the verdict, the routes as one radio group (arrow keys move between them; each row has a strip coloured by risk along the trip) and the checkpoint table. The map fills the rest, with the timeline docked at the bottom. On mobile the map sits above the panel and the timeline below the map.
- **Add-ons:** with a plan on screen, switching an add-on on or off re-plans at once (editing the driver's clocks waits for Plan routes); switching Best time to leave on scrolls to it.
- **Screen sizes:** the timeline sizes itself by the room the map gets (a container query on the map area), not by the screen. Wide: one row. Under 860 px of map (tablets beside the panel, tablets in portrait): the reading gets its own line. Under 560 px (phones): no row labels and a full-width layer switch. Its height never changes during playback; the reading keeps two lines and is capped at two. From 901 to 1200 px the panel narrows to 420 px. The map refits the routes on resize or rotation unless the user has moved it, leaving room for the timeline's measured height.
- **Loading:** a placeholder of the results with an indeterminate bar while the first plan is worked out, a bar along the top of the map and an "Updating plan" pill on re-plans, a veil until the base map loads, and spinners in place search and the plan button. The planner reports no progress, so no bar shows a percentage.
- **Smoothness:** the form and route list are memoised, so timeline frames re-render only the dock and the map. The playhead moves by transform against its lane's width (container units), never by layout. Measured on a production build: 120 fps playback, worst frame 10.4 ms, on both Dallas → Houston and New York → Los Angeles.
- **Trip time.** Every time is read and shown in the origin's time zone, with its US abbreviation ("Fri 12:40 AM CST"), whatever zone the viewer's computer is in. The departure field is wall-clock time at the origin and its label names the zone ("CST, Dallas time"). The API still takes and returns UTC.
  - The point-to-zone lookup (`@photostructure/tz-lookup`, CC0) is its own 29 KB (gzip) chunk, fetched when an origin is picked or the browser is idle. Before an origin is picked, or if the lookup fails, the browser's zone is used and the label says so. While it is still loading, nothing is converted or shown in a stand-in zone: submitting waits for it (`zoneOf`), and a plan from a shared link stays behind the loading placeholder until the zone is known.
  - Daylight saving: a skipped time (02:30 on the spring-forward night) moves forward an hour, with a note under the field; a repeated time (01:30 on the fall-back night) means the first one.
  - The checkpoint table names the zone in its header, and a checkpoint in a zone with a different clock also shows its own time ("11:40 PM MST local").
  - Formatting is pinned to US English (12-hour clock, "CST" rather than "GMT-6"). Only `lib/tz.ts` and `lib/format.ts` may touch zones; a test fails on any other use of the browser's clock or locale, and `npm test` runs the suite with the machine set to Karachi and then to New York.
- **Heatmap:** a canvas the map stretches over the corridor, interpolated in space and time from the plan's grid (see §9.4). Scrubbing and playback repaint that canvas only; no map data is re-uploaded.

## 9. Changes from the first design, and why

1. **Weather on a corridor grid instead of per checkpoint.** The first design fetched ~430 locations a plan; two plans hit Open-Meteo's 429.
2. **Valhalla's 1,500 km limit** (error 154, every costing) led to the OSRM fallback for long trips and the split-leg detours. Long trips are now truck-routed leg by leg along the OSRM corridors (§3), and car routes are never shown.
3. **Detour limits tightened from 2× to 1.5× duration / 1.6× distance.** Looser detours weren't realistic options.
4. **A continuous field instead of map circles.** The first version drew each cell as a blurred circle (the built-in heatmap layer sums overlapping points and inflates the level). It looked patchy and stepped hour to hour. Cells now also carry wind, rain and snow, and the client interpolates them in space and time into one canvas, so each factor can be shown and playback is smooth. Unknown cells are `-1` and transparent.
5. **Changes after the production review** (security, accuracy, performance, testing and observability passes):
   - the time budget, the plan concurrency cap, and the separate plan cache;
   - the fixed weather window and the quota guard;
   - showers added to rain, the precipitation-hour fix, and rounding at display precision;
   - unforecast miles ranked as High (previously "incomplete" ranked first and could prefer a No Travel route);
   - gross weight sent to Valhalla;
   - route compaction and the cached display line (measured on synthetic 2,700 mi routes of 50,000 points: a warm plan went from 1.04 s to 0.125 s, and the cached route set from 5.7 MB to 0.46 MB);
   - the rate-limit identity fix, HSTS and HTTPS redirect, and the JSON 500 handler;
   - richer logs.

## 10. Add-ons

Optional features behind per-request toggles, kept apart from the brief's pipeline so the base plan can't change by accident.

- **Off means unchanged.** `Addons.cache_key()` is empty when nothing is on, so the plan key is not touched. No add-on field is added to the payload, and the grid, the weather window and the 49-hour heatmap stay as they were. A test compares the key with the pre-add-on formula, and another compares payload fields.
- **The add-on stages are pure.** HOS scheduling (`domain/hos.py`), the weather-aware stop search, the departure sweep, sun position and the parking lookup all run in-process on data the plan already holds. The single network lookup, a stop's town name, became its own endpoint after measuring: Photon's reverse geocoding took 2–3 s, and holding a plan for it tripled compute time.
- **HOS schedule.** A greedy schedule maps "driving seconds" (what the router measures) to wall-clock time by inserting stops at the latest legal moment. A separate `validate()` re-checks any schedule independently. It runs in 300 seeded random trips, and `make verify --hos` re-simulates it from the API output.
- **Stop placement.** Coordinate search over each stop's lead (15-minute steps, up to 3 h). A candidate must score strictly better on the route ranking key, so the result is never worse than greedy. It is skipped when the route has no High-or-worse miles, and capped at `ADDON_BUDGET_MS` (default 2 s): when the cap is hit, the remaining routes keep greedy stops and the plan warns `HOS_PLACEMENT_SKIPPED`. NYC→LA at a 10-mile interval: +0.37 s with HOS on, +0.64 s with every add-on on.
- **Grid with HOS.** A stop can fall anywhere, so the corners of every 2-mile corridor sample are fetched too, but only when HOS is on.
- **Parking data offline.** Decided after a calibration attempt: every public Overpass instance tried was at capacity, timed out, or returned an HTML error page with status 200, and overpass-api.de asks automated users to run their own instance. `scripts/build_parking_data.py` queries one state at a time with backoff, caches each state, writes the file atomically, and treats any non-JSON answer as a failure.
- **Parking lookup speed.** Each place is measured only against route segments in the 3 × 3 grid cells around it. Cells are at least the 3-mile corridor across, so the nearest segment is the same as a full scan whenever it is within reach; a seeded test checks identical output. On 40,000 synthetic places along a 2,500-mile route: 97 ms per route instead of 390 ms.
- **Parking legality.** Places are projected onto only the route segments inside the stop's window, so a looping route can't match a later pass. The search box is built from the window's ends plus its interior vertices. This was a bug caught by a test: compacted geometry can leave a long straight window with no vertex inside it.
