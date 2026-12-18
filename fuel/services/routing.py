import numpy as np
import requests
from django.conf import settings

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344


class RoutingError(RuntimeError):
    pass


class NoRouteError(RoutingError):
    pass


def fetch_route(start, finish):
    coords = f"{start[1]},{start[0]};{finish[1]},{finish[0]}"
    try:
        response = requests.get(
            f"{settings.OSRM_BASE_URL}/route/v1/driving/{coords}",
            params={"overview": "full", "geometries": "polyline6", "steps": "false"},
            headers={"User-Agent": settings.HTTP_USER_AGENT},
            timeout=settings.HTTP_TIMEOUT,
        )
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RoutingError(f"Routing service unavailable: {exc}") from exc

    if data.get("code") in ("NoRoute", "NoSegment"):
        raise NoRouteError("No drivable route between these locations.")
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError(data.get("message") or f"No route found ({data.get('code')}).")

    route = data["routes"][0]
    return {
        "coordinates": decode_polyline(route["geometry"]),
        "encoded_polyline": route["geometry"],
        "distance_miles": route["distance"] / METERS_PER_MILE,
        "duration_hours": route["duration"] / 3600,
    }


def decode_polyline(encoded, precision=6):
    values, result, shift = [], 0, 0
    for char in encoded:
        byte = ord(char) - 63
        result |= (byte & 0x1F) << shift
        shift += 5
        if byte < 0x20:
            values.append(~(result >> 1) if result & 1 else result >> 1)
            result, shift = 0, 0

    points = np.cumsum(np.asarray(values, dtype=np.int64).reshape(-1, 2), axis=0)
    points = points / 10 ** precision
    return points[:, ::-1]  # [lon, lat]


def resample(line, total_miles, step_miles=1.0):
    """Evenly spaced points along the route, distances scaled to the road distance."""
    lon, lat = line[:, 0], line[:, 1]
    segments = haversine(lat[:-1], lon[:-1], lat[1:], lon[1:])
    cumulative = np.concatenate([[0.0], np.cumsum(segments)])
    length = cumulative[-1]
    if length <= 0:
        return lat[:1], lon[:1], np.zeros(1)

    grid = np.append(np.arange(0.0, length, step_miles), length)
    return (
        np.interp(grid, cumulative, lat),
        np.interp(grid, cumulative, lon),
        grid * (total_miles / length),
    )


def haversine(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))
