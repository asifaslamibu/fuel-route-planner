"""Orchestrates geocoding -> routing (1 API call) -> station matching -> optimisation."""
import hashlib
import json
import time

from django.conf import settings
from django.core.cache import cache

from . import geocode as geo
from .optimizer import plan_fuel_stops
from .routing import fetch_route, resample
from .stations import stations_along_route


def _cache_key(*parts):
    raw = json.dumps(parts, sort_keys=True).encode()
    return "route:" + hashlib.sha1(raw).hexdigest()


def build_trip(start: str, finish: str, start_full: bool = False,
               corridor_miles: float | None = None) -> dict:
    corridor = corridor_miles or settings.ROUTE_CORRIDOR_MILES
    key = _cache_key(start.strip().lower(), finish.strip().lower(), start_full, corridor)
    cached = cache.get(key)
    if cached:
        return {**cached, "meta": {**cached["meta"], "cached": True, "external_api_calls": 0}}

    t0 = time.perf_counter()
    a = geo.geocode(start)
    b = geo.geocode(finish)
    api_calls = sum(1 for p in (a, b) if p["source"] == "nominatim")

    route = fetch_route((a["lat"], a["lon"]), (b["lat"], b["lon"]))
    api_calls += 1

    lat, lon, cum = resample(route["coordinates"], route["distance_miles"])
    candidates = stations_along_route(lat, lon, cum, corridor)

    plan = plan_fuel_stops(
        candidates,
        route["distance_miles"],
        max_range=settings.VEHICLE_MAX_RANGE_MILES,
        mpg=settings.VEHICLE_MPG,
        start_full=start_full,
        start_reserve_miles=settings.START_RESERVE_MILES,
    )

    stops = [
        {
            "stop_number": n,
            "opis_id": s["opis_id"],
            "name": s["name"],
            "address": s["address"],
            "city": s["city"],
            "state": s["state"],
            "lat": s["lat"],
            "lon": s["lon"],
            "price_per_gallon": round(s["price"], 3),
            "miles_from_start": round(s["miles_from_start"], 1),
            "gallons": round(s["gallons"], 2),
            "cost": round(s["cost"], 2),
        }
        for n, s in enumerate(plan.stops, start=1)
    ]

    result = {
        "start": a,
        "finish": b,
        "vehicle": {
            "max_range_miles": settings.VEHICLE_MAX_RANGE_MILES,
            "mpg": settings.VEHICLE_MPG,
            "start_full": start_full,
        },
        "summary": {
            "distance_miles": round(route["distance_miles"], 1),
            "duration_hours": round(route["duration_hours"], 2),
            "fuel_stops": len(stops),
            "total_gallons": round(plan.total_gallons, 2),
            "total_fuel_cost": round(plan.total_cost, 2),
            "avg_price_per_gallon": (
                round(plan.total_cost / plan.total_gallons, 3) if plan.total_gallons else None
            ),
            "stations_considered": len(candidates),
        },
        "fuel_stops": stops,
        "route": {
            "type": "Feature",
            "properties": {
                "distance_miles": round(route["distance_miles"], 1),
                # Exact OSRM geometry (polyline, precision 6) for clients that
                # want full detail; the GeoJSON below is resampled every mile
                # to keep the response small.
                "encoded_polyline6": route["encoded_polyline"],
            },
            "geometry": {
                "type": "LineString",
                "coordinates": [[round(x, 5), round(y, 5)] for x, y in zip(lon.tolist(), lat.tolist())],
            },
        },
        "meta": {
            "cached": False,
            "external_api_calls": api_calls,
            "compute_ms": round((time.perf_counter() - t0) * 1000, 1),
        },
    }
    cache.set(key, result)
    return result
