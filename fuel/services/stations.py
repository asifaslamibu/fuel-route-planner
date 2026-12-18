"""In-memory, numpy-backed index of geocoded fuel stations.

Loaded from the DB once per process and reused by every request, so matching
stations to a route is a vectorised computation, not thousands of DB queries.
"""
import threading
from dataclasses import dataclass

import numpy as np

from fuel.models import FuelStation

EARTH_RADIUS_MILES = 3958.7613

_lock = threading.Lock()
_index = None


@dataclass
class StationIndex:
    ids: np.ndarray
    lat: np.ndarray
    lon: np.ndarray
    price: np.ndarray
    records: list  # dicts with display fields, aligned with arrays


def invalidate():
    global _index
    with _lock:
        _index = None


def get_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                rows = list(
                    FuelStation.objects.exclude(lat__isnull=True)
                    .values("opis_id", "name", "address", "city", "state", "price", "lat", "lon")
                )
                _index = StationIndex(
                    ids=np.array([r["opis_id"] for r in rows], dtype=np.int64),
                    lat=np.array([r["lat"] for r in rows], dtype=np.float64),
                    lon=np.array([r["lon"] for r in rows], dtype=np.float64),
                    price=np.array([float(r["price"]) for r in rows], dtype=np.float64),
                    records=rows,
                )
    return _index


def stations_along_route(route_lat, route_lon, route_cum_miles, corridor_miles):
    """Find stations within ``corridor_miles`` of the route polyline.

    Returns a list of dicts sorted by distance along the route, each with
    ``miles_from_start`` and ``off_route_miles`` added.
    """
    idx = get_index()
    if len(idx.ids) == 0:
        return []

    # 1) bounding-box prefilter (cheap) ------------------------------------
    pad_lat = corridor_miles / 69.0
    pad_lon = corridor_miles / (69.0 * max(np.cos(np.radians(np.max(np.abs(route_lat)))), 0.2))
    mask = (
        (idx.lat >= route_lat.min() - pad_lat) & (idx.lat <= route_lat.max() + pad_lat)
        & (idx.lon >= route_lon.min() - pad_lon) & (idx.lon <= route_lon.max() + pad_lon)
    )
    cand = np.nonzero(mask)[0]
    if cand.size == 0:
        return []

    # 2) nearest route point for each candidate (equirectangular projection,
    #    accurate to well under 1% at these distances) in chunks -------------
    lat0 = np.radians(route_lat.mean())
    rx = np.radians(route_lon) * np.cos(lat0) * EARTH_RADIUS_MILES
    ry = np.radians(route_lat) * EARTH_RADIUS_MILES
    sx = np.radians(idx.lon[cand]) * np.cos(lat0) * EARTH_RADIUS_MILES
    sy = np.radians(idx.lat[cand]) * EARTH_RADIUS_MILES

    best_d = np.empty(cand.size)
    best_i = np.empty(cand.size, dtype=np.int64)
    chunk = max(1, 4_000_000 // max(rx.size, 1))
    for s in range(0, cand.size, chunk):
        dx = sx[s:s + chunk, None] - rx[None, :]
        dy = sy[s:s + chunk, None] - ry[None, :]
        d2 = dx * dx + dy * dy
        j = np.argmin(d2, axis=1)
        best_i[s:s + chunk] = j
        best_d[s:s + chunk] = np.sqrt(d2[np.arange(j.size), j])

    keep = best_d <= corridor_miles
    out = []
    for k in np.nonzero(keep)[0]:
        rec = dict(idx.records[cand[k]])
        rec["price"] = float(rec["price"])
        rec["miles_from_start"] = float(route_cum_miles[best_i[k]])
        rec["off_route_miles"] = float(best_d[k])
        out.append(rec)
    out.sort(key=lambda r: (r["miles_from_start"], r["price"]))
    return out
