"""Travel times (OSRM, cached) and address lookup (US Census geocoder)."""
from __future__ import annotations

import math
import re

import requests

from .core import PlanError

OSRM = "https://router.project-osrm.org"
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"


def point_key(lat: float, lon: float) -> str:
    return f"{float(lat):.5f},{float(lon):.5f}"


def _estimate(a: tuple, b: tuple) -> int:
    """Straight line x 1.35 at 35 km/h, used only when OSRM is unreachable."""
    la, lb = math.radians(a[0]), math.radians(b[0])
    h = (math.sin((lb - la) / 2) ** 2
         + math.cos(la) * math.cos(lb) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2)
    return round(2 * 6371 * math.asin(math.sqrt(h)) * 1.35 / 35 * 3600)


def travel_matrix(store, settings: dict, customers: list[dict]) -> tuple[dict, bool]:
    """Minutes between all points. The bool says whether any value is an estimate."""
    pts = {"base": (settings["depot_lat"], settings["depot_lon"])}
    pts.update({c["id"]: (c["lat"], c["lon"]) for c in customers})
    key = {k: point_key(*p) for k, p in pts.items()}
    cache = store.travel()
    pairs = [(a, b) for a in pts for b in pts if a != b and key[a] != key[b]]
    if any((key[a], key[b]) not in cache for a, b in pairs):
        new = _osrm(list(pts.values()))
        if new:
            store.add_travel({k: v for k, v in new.items() if k not in cache})
            cache = {**new, **cache}
    out, estimated = {}, False
    for a in pts:
        for b in pts:
            if a == b:
                continue
            if key[a] == key[b]:
                sec = 0
            elif (key[a], key[b]) in cache:
                sec = cache[key[a], key[b]]
            else:
                sec, estimated = _estimate(pts[a], pts[b]), True
            out[a, b] = math.ceil(sec * float(settings["traffic"]) / 60)
    return out, estimated


def _osrm(points: list[tuple]) -> dict:
    points = list(dict.fromkeys(points))
    try:
        r = requests.get(f"{OSRM}/table/v1/driving/" + ";".join(f"{lon},{lat}" for lat, lon in points),
                         params={"annotations": "duration"}, timeout=20)
        r.raise_for_status()
        d = r.json()["durations"]
    except (requests.RequestException, KeyError, ValueError):
        return {}
    return {(point_key(*a), point_key(*b)): round(d[i][j])
            for i, a in enumerate(points) for j, b in enumerate(points)
            if a != b and d[i][j] is not None}


def route_shape(points: list[tuple]) -> list[tuple] | None:
    """Road geometry for the map, or None if the service is unavailable."""
    try:
        r = requests.get(f"{OSRM}/route/v1/driving/" + ";".join(f"{lon},{lat}" for lat, lon in points),
                         params={"overview": "full", "geometries": "geojson"}, timeout=15)
        r.raise_for_status()
        return [(lat, lon) for lon, lat in r.json()["routes"][0]["geometry"]["coordinates"]]
    except (requests.RequestException, KeyError, IndexError, ValueError):
        return None


def geocode(address: str) -> tuple[float, float]:
    """Look up a US address. Rejects near-misses such as 401 S for 401 N."""
    try:
        r = requests.get(CENSUS, params={"address": address, "benchmark": "Public_AR_Current", "format": "json"},
                         timeout=15)
        r.raise_for_status()
        matches = r.json()["result"]["addressMatches"]
    except (requests.RequestException, KeyError, ValueError):
        raise PlanError("The address service did not answer. Enter latitude and longitude instead.") from None
    for hit in matches:
        if same_street(address, hit["matchedAddress"]):
            return round(hit["coordinates"]["y"], 6), round(hit["coordinates"]["x"], 6)
    raise PlanError(f"No exact match for '{address}'. Check it, or enter latitude and longitude.")


def same_street(asked: str, found: str) -> bool:
    long = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W"}

    def head(text):
        words = [long.get(w, w) for w in re.findall(r"[A-Z0-9]+", text.upper())]
        number = words[0] if words else ""
        direction = words[1] if len(words) > 1 and words[1] in "NSEW" else ""
        return number, direction
    a, b = head(asked), head(found)
    return a[0] == b[0] and (not a[1] or a[1] == b[1])
