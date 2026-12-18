import threading
from dataclasses import dataclass

import numpy as np

from fuel.models import FuelStation

from .routing import EARTH_RADIUS_MILES

_lock = threading.Lock()
_index = None


@dataclass
class StationIndex:
    lat: np.ndarray
    lon: np.ndarray
    records: list


def invalidate():
    global _index
    with _lock:
        _index = None


def get_index():
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                rows = list(
                    FuelStation.objects.filter(lat__isnull=False).values(
                        "opis_id", "name", "address", "city", "state", "price", "lat", "lon"
                    )
                )
                _index = StationIndex(
                    lat=np.array([r["lat"] for r in rows], dtype=float),
                    lon=np.array([r["lon"] for r in rows], dtype=float),
                    records=rows,
                )
    return _index


def stations_along_route(route_lat, route_lon, route_miles, corridor_miles):
    index = get_index()
    if not index.records:
        return []

    pad_lat = corridor_miles / 69.0
    pad_lon = corridor_miles / (69.0 * max(np.cos(np.radians(np.abs(route_lat).max())), 0.2))
    in_box = (
        (index.lat >= route_lat.min() - pad_lat) & (index.lat <= route_lat.max() + pad_lat)
        & (index.lon >= route_lon.min() - pad_lon) & (index.lon <= route_lon.max() + pad_lon)
    )
    candidates = np.nonzero(in_box)[0]
    if candidates.size == 0:
        return []

    # Flat projection is accurate enough for a few-mile corridor.
    cos_lat = np.cos(np.radians(route_lat.mean()))
    rx = np.radians(route_lon) * cos_lat * EARTH_RADIUS_MILES
    ry = np.radians(route_lat) * EARTH_RADIUS_MILES
    sx = np.radians(index.lon[candidates]) * cos_lat * EARTH_RADIUS_MILES
    sy = np.radians(index.lat[candidates]) * EARTH_RADIUS_MILES

    nearest = np.empty(candidates.size, dtype=np.int64)
    distance = np.empty(candidates.size)
    chunk = max(1, 4_000_000 // rx.size)
    for start in range(0, candidates.size, chunk):
        end = start + chunk
        d2 = (sx[start:end, None] - rx) ** 2 + (sy[start:end, None] - ry) ** 2
        best = d2.argmin(axis=1)
        nearest[start:end] = best
        distance[start:end] = np.sqrt(d2[np.arange(best.size), best])

    result = []
    for k in np.nonzero(distance <= corridor_miles)[0]:
        station = dict(index.records[candidates[k]])
        station["price"] = float(station["price"])
        station["miles_from_start"] = float(route_miles[nearest[k]])
        station["off_route_miles"] = float(distance[k])
        result.append(station)

    result.sort(key=lambda s: (s["miles_from_start"], s["price"]))
    return result
