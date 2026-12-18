"""Routing via the free public OSRM API: exactly one HTTP call per route."""
import numpy as np
import requests
from django.conf import settings

from .stations import EARTH_RADIUS_MILES

METERS_PER_MILE = 1609.344


class RoutingError(RuntimeError):
    pass


def fetch_route(start, finish) -> dict:
    """``start``/``finish`` are (lat, lon). Returns geometry + totals."""
    coords = f"{start[1]},{start[0]};{finish[1]},{finish[0]}"
    url = f"{settings.OSRM_BASE_URL}/route/v1/driving/{coords}"
    try:
        resp = requests.get(
            url,
            params={"overview": "full", "geometries": "polyline6", "steps": "false"},
            headers={"User-Agent": settings.HTTP_USER_AGENT},
            timeout=settings.HTTP_TIMEOUT,
        )
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise RoutingError(f"Routing service unavailable: {exc}") from exc

    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError(data.get("message") or f"No route found ({data.get('code')}).")

    route = data["routes"][0]
    line = decode_polyline(route["geometry"], precision=6)  # [lon, lat]
    return {
        "coordinates": line,
        "encoded_polyline": route["geometry"],
        "distance_miles": route["distance"] / METERS_PER_MILE,
        "duration_hours": route["duration"] / 3600.0,
    }


def decode_polyline(encoded: str, precision: int = 6) -> np.ndarray:
    """Decode a Google-style encoded polyline into an (N, 2) array of [lon, lat].

    polyline6 is ~5x smaller on the wire than GeoJSON, which makes the single
    OSRM call noticeably faster.
    """
    values, result, shift, byte = [], 0, 0, 0
    for ch in encoded:
        byte = ord(ch) - 63
        result |= (byte & 0x1F) << shift
        shift += 5
        if byte < 0x20:
            values.append(~(result >> 1) if result & 1 else result >> 1)
            result, shift = 0, 0
    arr = np.cumsum(np.asarray(values, dtype=np.int64).reshape(-1, 2), axis=0)
    arr = arr / (10 ** precision)
    return arr[:, ::-1]  # (lat, lon) -> (lon, lat)


def resample(line: np.ndarray, total_miles: float, step_miles: float = 1.0):
    """Resample the route polyline to evenly spaced points.

    Returns (lat, lon, cumulative_miles). Even spacing keeps station matching
    accurate on long straight segments and bounds the work on dense
    geometries (a coast-to-coast route has ~3k points instead of ~50k).
    Cumulative distance is scaled to OSRM's road distance.
    """
    lon, lat = line[:, 0], line[:, 1]
    seg = haversine(lat[:-1], lon[:-1], lat[1:], lon[1:])
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    if cum[-1] <= 0:
        return lat[:1], lon[:1], np.zeros(1)
    grid = np.append(np.arange(0.0, cum[-1], step_miles), cum[-1])
    r_lat = np.interp(grid, cum, lat)
    r_lon = np.interp(grid, cum, lon)
    return r_lat, r_lon, grid * (total_miles / cum[-1])


def haversine(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))
