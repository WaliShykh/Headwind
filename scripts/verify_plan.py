#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import math
import sys
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta

LEVELS = ["low", "moderate", "high", "severe", "no_travel"]


def wind_level(mph: float) -> int:
    if mph >= 55:
        return 4
    if mph >= 45:
        return 3
    if mph >= 35:
        return 2
    if mph >= 25:
        return 1
    return 0


def rain_level(x: float) -> int:
    if x > 1.00:
        return 4
    if x >= 0.50:
        return 3
    if x >= 0.25:
        return 2
    if x >= 0.10:
        return 1
    return 0


def snow_level(x: float) -> int:
    if x > 3.0:
        return 4
    if x >= 2.0:
        return 3
    if x >= 1.0:
        return 2
    if x >= 0.5:
        return 1
    return 0


def expected_level(w: dict, load_lb: int) -> int:
    level = max(
        wind_level(w["wind_mph"]),
        rain_level(w["rain_inhr"]),
        snow_level(w["snow_inhr"]),
    )
    wind = w["wind_mph"]
    if wind >= 55 or wind >= 45 and load_lb > 30_000:
        level = max(level, 4)
    elif wind >= 35 and load_lb > 40_000:
        level = max(level, 3)
    return level


def ranking_key(route: dict) -> tuple:
    s = route["summary"]
    m = s["miles_by_level"]
    return (
        m["no_travel"],
        m["severe"],
        round(m["high"] + s["unknown_mi"], 6),
        s["avg_risk"],
        route["hos"]["elapsed_s"] if "hos" in route else route["duration_s"],
    )


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passes = 0

    def check(self, ok: bool, what: str) -> None:
        if ok:
            self.passes += 1
        else:
            self.failures.append(what)


def parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


H = 3600.0
STOP_MIN_S = {"break": 0.5 * H, "rest": 10 * H, "restart": 34 * H}


def verify_hos(r: Report, route: dict, departure: datetime, clocks: list[float]) -> None:
    name, hos = route["label"], route["hos"]
    driven, window, since_break, cycle = (h * H for h in clocks)
    cycle_cap = 70 * H
    t = departure
    for stop in hos["stops"] + [{"kind": "end", "start": route["checkpoints"][-1]["eta"], "end": None}]:
        run = (parse_ts(stop["start"]) - t).total_seconds()
        r.check(
            run >= -1,
            f"{name}: stop at {stop['start']} starts before the previous one ends",
        )
        driven, window, since_break, cycle = (
            driven + run,
            window + run,
            since_break + run,
            cycle + run,
        )
        r.check(
            since_break <= 8 * H + 60,
            f"{name}: {since_break / H:.2f} h driving without a 30-min break before {stop['start']}",
        )
        r.check(
            driven <= 11 * H + 60,
            f"{name}: {driven / H:.2f} h driving since a 10-h rest before {stop['start']}",
        )
        r.check(
            window <= 14 * H + 60,
            f"{name}: {window / H:.2f} h on duty, past the 14-h window, before {stop['start']}",
        )
        r.check(
            cycle <= cycle_cap + 60,
            f"{name}: weekly limit passed before {stop['start']}",
        )
        if stop["kind"] == "end":
            break
        dur = (parse_ts(stop["end"]) - parse_ts(stop["start"])).total_seconds()
        r.check(
            dur >= STOP_MIN_S[stop["kind"]] - 1,
            f"{name}: {stop['kind']} of only {dur / H:.2f} h",
        )
        if stop["kind"] == "break":
            since_break, window = 0.0, window + dur
        else:
            driven = window = since_break = 0.0
            if stop["kind"] == "restart":
                cycle = 0.0
        t = parse_ts(stop["end"])
        here = [c for c in route["checkpoints"] if c.get("kind") == "stop" and abs(c["mile"] - stop["mile"]) <= 0.2]
        r.check(
            len(here) == 1 and here[0]["depart"] == stop["end"],
            f"{name}: no checkpoint leaving when the stop at mile {stop['mile']} ends",
        )
        for p in stop.get("parking", []):
            reach = p["route_mile"] + 1.3 * p["off_route_mi"]
            r.check(
                reach <= stop["mile"] + 0.2 and 0 <= p["mi_before_stop"] <= 60.1 and p["off_route_mi"] <= 3.05,
                f"{name}: parking {p['osm_url']} is not reachable before the stop at mile {stop['mile']}",
            )
    stops_s = sum((parse_ts(s["end"]) - parse_ts(s["start"])).total_seconds() for s in hos["stops"])
    r.check(
        abs(hos["elapsed_s"] - (hos["driving_s"] + stops_s)) <= 2,
        f"{name}: door to door != driving + stops",
    )
    r.check(
        abs(hos["driving_s"] - route["duration_s"]) <= 1,
        f"{name}: driving time differs from the route's",
    )
    cps = route["checkpoints"]
    for a, b in zip(cps, cps[1:]):
        r.check(
            parse_ts(a["eta"]) <= parse_ts(a["depart"]) <= parse_ts(b["eta"]),
            f"{name}: mile {a['mile']} leaves out of order",
        )


def verify(plan: dict, load_lb: int, interval: int, clocks: list[float] | None = None) -> Report:
    r = Report()
    departure = parse_ts(plan["departure"])
    for route in plan["routes"]:
        name, cps = route["label"], route["checkpoints"]
        if clocks is not None:
            verify_hos(r, route, departure, clocks)

        for c in cps:
            if c["weather"] is None:
                r.check(
                    c["risk"] is None,
                    f"{name} mile {c['mile']}: no weather but risk {c['risk']}",
                )
                continue
            want = LEVELS[expected_level(c["weather"], load_lb)]
            r.check(
                c["risk"] == want,
                f"{name} mile {c['mile']}: risk {c['risk']}, spec says {want} for {c['weather']}",
            )

        m = route["summary"]["miles_by_level"]
        total = sum(m.values()) + route["summary"]["unknown_mi"]
        r.check(
            abs(total - route["distance_mi"]) <= 0.6,
            f"{name}: miles sum {total:.1f} != length {route['distance_mi']}",
        )

        miles = [c["mile"] for c in cps if c.get("kind", "interval") != "stop"]
        spacing_ok = all(abs(b - a - interval) <= 0.2 for a, b in zip(miles[:-2], miles[1:-1]))
        r.check(
            miles[0] == 0 and spacing_ok,
            f"{name}: checkpoints not every {interval} mi: {miles[:5]}...",
        )
        r.check(
            abs(miles[-1] - route["distance_mi"]) <= 0.2,
            f"{name}: last checkpoint not at destination",
        )
        etas = [parse_ts(c["eta"]) for c in cps]
        r.check(
            abs((etas[0] - departure).total_seconds()) <= 1,
            f"{name}: first ETA is not the departure time",
        )
        r.check(all(b >= a for a, b in zip(etas, etas[1:])), f"{name}: ETAs go backwards")
        total_s = route["hos"]["elapsed_s"] if "hos" in route else route["duration_s"]
        arrive = departure + timedelta(seconds=total_s)
        r.check(
            abs((etas[-1] - arrive).total_seconds()) <= 60,
            f"{name}: last ETA != departure + travel time",
        )

    best = min(plan["routes"], key=ranking_key)
    r.check(
        ranking_key(best) == ranking_key(next(x for x in plan["routes"] if x["id"] == plan["recommended_route_id"])),
        f"recommended {plan['recommended_route_id']} but {best['id']} ranks best by the spec's order",
    )
    # The PDF's own four criteria, nothing else. They decide alone whenever no
    # route has No Travel or unforecast miles (the app's two documented
    # additions); then the recommendation must be one the PDF ranks first.
    summaries = [x["summary"] for x in plan["routes"]]
    if all(s["miles_by_level"]["no_travel"] == 0 and s["unknown_mi"] == 0 for s in summaries):

        def pdf_key(route: dict) -> tuple:
            s, m = route["summary"], route["summary"]["miles_by_level"]
            travel = route["hos"]["elapsed_s"] if "hos" in route else route["duration_s"]
            return (m["severe"], m["high"], s["avg_risk"], travel)

        chosen = next(x for x in plan["routes"] if x["id"] == plan["recommended_route_id"])
        r.check(
            pdf_key(chosen) == min(pdf_key(x) for x in plan["routes"]),
            "recommendation differs from the PDF's list (Severe, High, average risk, time)",
        )

    h = plan["heatmap"]
    want_h = 49
    if clocks is not None:
        want_h = min(
            120,
            max(
                49,
                math.ceil(max(x["hos"]["elapsed_s"] for x in plan["routes"]) / 3600) + 6,
            ),
        )
    r.check(
        h["hours"] == want_h and all(len(c[2]) == want_h for c in h["cells"]),
        f"heatmap is not {want_h} hours per cell",
    )
    r.check(
        all(v in (-1, 0, 1, 2, 3, 4) for c in h["cells"] for v in c[2]),
        "heatmap has invalid levels",
    )
    pairs = [
        (
            lvl,
            expected_level({"wind_mph": w, "rain_inhr": ra / 100, "snow_inhr": sn / 100}, load_lb),
        )
        for c in h["cells"]
        for lvl, w, ra, sn in zip(c[2], c[3], c[4], c[5])
        if lvl >= 0
    ]
    agree = sum(a == b for a, b in pairs) / max(1, len(pairs))
    r.check(
        agree >= 0.98,
        f"heatmap levels match their own weather in only {agree:.1%} of cell-hours",
    )

    def possible(w: float, ra: float, sn: float) -> set[int]:
        return {
            expected_level(
                {
                    "wind_mph": w + dw,
                    "rain_inhr": max(0, ra + dr) / 100,
                    "snow_inhr": max(0, sn + ds) / 100,
                },
                load_lb,
            )
            for dw in (-0.5, -0.01, 0, 0.49)
            for dr in (-0.5, 0, 0.49)
            for ds in (-0.5, 0, 0.49)
        }

    off = [
        (c[0], c[1], t, lvl)
        for c in h["cells"]
        for t, (lvl, w, ra, sn) in enumerate(zip(c[2], c[3], c[4], c[5]))
        if lvl >= 0 and lvl not in possible(w, ra, sn)
    ]
    r.check(not off, f"heatmap levels no weather within rounding explains: {off[:3]}")
    return r


def crosscheck(plan: dict, n: int = 4) -> None:
    route = next(x for x in plan["routes"] if x["id"] == plan["recommended_route_id"])
    cps = route["checkpoints"]
    picks = [cps[i * (len(cps) - 1) // max(1, n - 1)] for i in range(n)]
    print(f"\nCross-check against Open-Meteo directly ({route['label']}):")
    print(f"  {'mile':>6}  {'ETA (UTC)':<17} {'app wind':>9} {'raw wind':>9} {'app rain':>9} {'raw rain':>9}")
    for c in picks:
        eta = parse_ts(c["eta"])
        hour = eta.replace(minute=0, second=0) + (timedelta(hours=1) if eta.minute >= 30 else timedelta())
        q = urllib.parse.urlencode(
            {
                "latitude": c["lat"],
                "longitude": c["lon"],
                "hourly": "wind_speed_10m,rain,showers",
                "wind_speed_unit": "mph",
                "precipitation_unit": "inch",
                "timezone": "UTC",
                "start_date": hour.date().isoformat(),
                "end_date": (hour + timedelta(hours=1)).date().isoformat(),
            }
        )
        with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{q}", timeout=15) as resp:
            hourly = json.load(resp)["hourly"]
        i = hourly["time"].index(hour.strftime("%Y-%m-%dT%H:00"))
        rain_i = min(i + 1, len(hourly["rain"]) - 1)
        raw_rain = (hourly["rain"][rain_i] or 0) + (hourly["showers"][rain_i] or 0)
        w = c["weather"] or {}
        print(
            f"  {c['mile']:>6.0f}  {hour:%Y-%m-%d %H:%M} {w.get('wind_mph', '–'):>9} {hourly['wind_speed_10m'][i]:>9} "
            f"{w.get('rain_inhr', '–'):>9} {raw_rain:>9.2f}"
        )
    print("  Small differences are expected: the app interpolates in time and over a grid around the route.")


def main() -> int:
    ap = argparse.ArgumentParser(description="Plan a trip on the running API and check it against the PDF's rules.")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument(
        "--from",
        dest="origin",
        default="32.7763,-96.7969",
        help="lat,lon (default Dallas)",
    )
    ap.add_argument(
        "--to",
        dest="dest",
        default="29.7589,-95.3677",
        help="lat,lon (default Houston)",
    )
    ap.add_argument("--load", type=int, default=42_000)
    ap.add_argument("--interval", type=int, default=10, choices=[10, 25, 50])
    ap.add_argument("--hours-ahead", type=int, default=2, help="departure, hours from now")
    ap.add_argument(
        "--crosscheck",
        action="store_true",
        help="compare a few checkpoints with Open-Meteo directly",
    )
    ap.add_argument(
        "--hos",
        metavar="D,W,B,C",
        help="plan with driving-hour limits: hours driven today, on duty, "
        "since a break, used this cycle (e.g. 0,0,0,0) and check the stops",
    )
    ap.add_argument(
        "--parking",
        action="store_true",
        help="with --hos: ask for truck parking and check it",
    )
    a = ap.parse_args()
    clocks = [float(x) for x in a.hos.split(",")] if a.hos else None

    (olat, olon), (dlat, dlon) = (
        map(float, a.origin.split(",")),
        map(float, a.dest.split(",")),
    )
    dep = (datetime.now(UTC) + timedelta(hours=a.hours_ahead)).replace(minute=0, second=0, microsecond=0)
    body = {
        "origin": {"lat": olat, "lon": olon},
        "destination": {"lat": dlat, "lon": dlon},
        "departure": dep.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "load_lb": a.load,
        "interval_mi": a.interval,
    }
    if clocks:
        d, w, b, c = clocks
        body["addons"] = {
            "hos": {
                "enabled": True,
                "driven_today_h": d,
                "window_used_h": w,
                "since_break_h": b,
                "cycle_used_h": c,
            }
        }
        if a.parking:
            body["addons"]["parking"] = {"enabled": True}
    req = urllib.request.Request(
        f"{a.base}/api/trip-plans",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            plan = json.load(resp)
    except urllib.error.HTTPError as e:
        print("API error:", e.code, e.read().decode()[:400])
        return 2

    print(
        f"Plan {plan['meta']['computed_by_request_id']}: {len(plan['routes'])} routes via "
        f"{plan['meta']['routing_provider']}, warnings {plan['warnings'] or 'none'}"
    )
    for x in sorted(plan["routes"], key=lambda x: x["summary"]["rank"]):
        m = x["summary"]["miles_by_level"]
        print(
            f"  #{x['summary']['rank']} {x['label']:<8} {x['distance_mi']:>7.1f} mi  {x['duration_s'] / 3600:4.1f} h  "
            + "  ".join(f"{k} {v:g}" for k, v in m.items() if v)
            + (f"  unknown {x['summary']['unknown_mi']:g}" if x["summary"]["unknown_mi"] else "")
        )
    print(f"  Recommended: {plan['recommended_route_id']} ({plan['recommendation']['reason']})")

    for x in plan["routes"]:
        if "hos" in x:
            stops = ", ".join(f"{s['kind']} @ mi {s['mile']:.0f}" for s in x["hos"]["stops"]) or "none"
            print(f"  {x['label']}: {x['hos']['elapsed_s'] / 3600:.1f} h door to door; stops: {stops}")
    rep = verify(plan, a.load, a.interval, clocks)
    print(f"\n{rep.passes} checks passed, {len(rep.failures)} failed")
    for f in rep.failures[:20]:
        print("  FAIL", f)
    if a.crosscheck:
        crosscheck(plan)
    return 1 if rep.failures else 0


if __name__ == "__main__":
    sys.exit(main())
