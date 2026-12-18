import hashlib
import json
import time

from django.conf import settings
from django.core.cache import cache

from .geocode import geocode
from .optimizer import plan_fuel_stops
from .routing import fetch_route, resample
from .stations import stations_along_route


def cache_key(*parts):
    return "route:" + hashlib.sha1(json.dumps(parts).encode()).hexdigest()


def build_trip(start, finish, start_full=False, corridor_miles=None):
    corridor = corridor_miles or settings.ROUTE_CORRIDOR_MILES
    key = cache_key(start.strip().lower(), finish.strip().lower(), start_full, corridor)
    started = time.perf_counter()
    cached = cache.get(key)
    if cached:
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        return {**cached, "meta": {"cached": True, "external_api_calls": 0, "compute_ms": elapsed}}

    origin = geocode(start)
    destination = geocode(finish)
    api_calls = sum(p["source"] == "nominatim" for p in (origin, destination))

    route = fetch_route((origin["lat"], origin["lon"]), (destination["lat"], destination["lon"]))
    api_calls += 1

    lat, lon, miles = resample(route["coordinates"], route["distance_miles"])
    candidates = stations_along_route(lat, lon, miles, corridor)
    plan = plan_fuel_stops(
        candidates,
        route["distance_miles"],
        max_range=settings.VEHICLE_MAX_RANGE_MILES,
        mpg=settings.VEHICLE_MPG,
        start_full=start_full,
        start_reserve_miles=settings.START_RESERVE_MILES,
    )

    result = {
        "start": origin,
        "finish": destination,
        "vehicle": {
            "max_range_miles": settings.VEHICLE_MAX_RANGE_MILES,
            "mpg": settings.VEHICLE_MPG,
            "start_full": start_full,
        },
        "summary": {
            "distance_miles": round(route["distance_miles"], 1),
            "duration_hours": round(route["duration_hours"], 2),
            "fuel_stops": len(plan.stops),
            "total_gallons": round(plan.total_gallons, 2),
            "total_fuel_cost": round(plan.total_cost, 2),
            "avg_price_per_gallon": (
                round(plan.total_cost / plan.total_gallons, 3) if plan.total_gallons else None
            ),
            "stations_considered": len(candidates),
        },
        "fuel_stops": [serialize_stop(n, s) for n, s in enumerate(plan.stops, start=1)],
        "route": {
            "type": "Feature",
            "properties": {
                "distance_miles": round(route["distance_miles"], 1),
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
            "compute_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    }
    cache.set(key, result)
    return result


def serialize_stop(number, stop):
    return {
        "stop_number": number,
        "opis_id": stop["opis_id"],
        "name": stop["name"],
        "address": stop["address"],
        "city": stop["city"],
        "state": stop["state"],
        "lat": stop["lat"],
        "lon": stop["lon"],
        "price_per_gallon": round(stop["price"], 3),
        "miles_from_start": round(stop["miles_from_start"], 1),
        "gallons": round(stop["gallons"], 2),
        "cost": round(stop["cost"], 2),
    }
