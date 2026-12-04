from __future__ import annotations

import math

# Dark = after civil dusk and before civil dawn (sun more than 6° below the
# horizon): headlights needed, the usual line for "night driving".
DARK_BELOW_DEG = -6.0


def elevation_deg(lat: float, lon: float, epoch_s: float) -> float:
    n = epoch_s / 86400.0 + 2440587.5 - 2451545.0
    mean_lon = math.radians((280.460 + 0.9856474 * n) % 360)
    anomaly = math.radians((357.528 + 0.9856003 * n) % 360)
    ecl_lon = mean_lon + math.radians(1.915 * math.sin(anomaly) + 0.020 * math.sin(2 * anomaly))
    obliquity = math.radians(23.439 - 0.0000004 * n)
    ra = math.atan2(math.cos(obliquity) * math.sin(ecl_lon), math.cos(ecl_lon))
    dec = math.asin(math.sin(obliquity) * math.sin(ecl_lon))
    gmst_h = (18.697374558 + 24.06570982441908 * n) % 24
    hour_angle = math.radians(gmst_h * 15 + lon) - ra
    phi = math.radians(lat)
    s = math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(hour_angle)
    return math.degrees(math.asin(max(-1.0, min(1.0, s))))


def is_dark(lat: float, lon: float, epoch_s: float) -> bool:
    return elevation_deg(lat, lon, epoch_s) < DARK_BELOW_DEG
