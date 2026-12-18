import re
from functools import lru_cache

import requests
from django.conf import settings

from fuel.models import City

US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
    "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}
STATE_CODES = set(US_STATES.values())

US_BOUNDS = (18.0, 72.0, -180.0, -66.0)

ABBREVIATIONS = [
    (r"^ST\.? ", "SAINT "), (r"^STE\.? ", "SAINTE "), (r"^FT\.? ", "FORT "),
    (r"^MT\.? ", "MOUNT "), (r"^PT\.? ", "PORT "), (r"\bN\.? ", "NORTH "),
    (r"\bS\.? ", "SOUTH "), (r"\bE\.? ", "EAST "), (r"\bW\.? ", "WEST "),
]

COORDS_RE = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*")


class GeocodeError(ValueError):
    pass


def normalize_city(name):
    value = re.sub(r"\s+", " ", name.upper().strip())
    for pattern, replacement in ABBREVIATIONS:
        value = re.sub(pattern, replacement, value)
    return re.sub(r"[^A-Z ]", "", value).strip()


def normalize_state(state):
    value = state.upper().strip().rstrip(".")
    if value in STATE_CODES:
        return value
    return US_STATES.get(value)


def in_usa(lat, lon):
    lat_min, lat_max, lon_min, lon_max = US_BOUNDS
    return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def lookup_city(city, state):
    state = normalize_state(state)
    if not state:
        return None
    name = normalize_city(city)
    cities = City.objects.filter(state=state)
    return (
        cities.filter(norm_name=name).values_list("lat", "lon").first()
        or cities.filter(norm_name__startswith=name).values_list("lat", "lon").first()
    )


@lru_cache(maxsize=1024)
def nominatim_search(query):
    response = requests.get(
        settings.NOMINATIM_URL,
        params={"q": query, "format": "json", "limit": 1, "countrycodes": "us"},
        headers={"User-Agent": settings.HTTP_USER_AGENT},
        timeout=settings.HTTP_TIMEOUT,
    )
    response.raise_for_status()
    results = response.json()
    if not results:
        return None
    return float(results[0]["lat"]), float(results[0]["lon"])


def geocode(query):
    query = (query or "").strip()
    if not query:
        raise GeocodeError("Location must not be empty.")

    match = COORDS_RE.fullmatch(query)
    if match:
        lat, lon = float(match.group(1)), float(match.group(2))
        source = "coordinates"
    else:
        lat, lon, source = resolve_place(query)

    if not in_usa(lat, lon):
        raise GeocodeError(f"Location '{query}' is not within the USA.")
    return {"query": query, "lat": lat, "lon": lon, "source": source}


def resolve_place(query):
    parts = [p.strip() for p in query.split(",") if p.strip()]
    if parts and parts[-1].upper() in {"USA", "US", "UNITED STATES"}:
        parts = parts[:-1]

    if len(parts) == 2:
        found = lookup_city(parts[0], parts[1])
        if found:
            return found[0], found[1], "local"

    try:
        found = nominatim_search(query)
    except requests.RequestException as exc:
        raise GeocodeError(f"Geocoding failed for '{query}': {exc}") from exc
    if not found:
        raise GeocodeError(f"Could not find location '{query}'.")
    return found[0], found[1], "nominatim"
