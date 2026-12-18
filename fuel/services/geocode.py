"""Geocoding helpers.

Locations are resolved locally whenever possible (``"lat,lon"`` or ``"City, ST"``
looked up in the bundled US cities table). Only free-form addresses fall back
to Nominatim, so a typical request makes zero geocoding API calls.
"""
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

# Rough bounding box of the USA incl. Alaska & Hawaii.
US_BBOX = (18.0, 72.0, -180.0, -66.0)  # lat_min, lat_max, lon_min, lon_max

_ABBREV = [
    (r"^ST\.? ", "SAINT "), (r"^STE\.? ", "SAINTE "), (r"^FT\.? ", "FORT "),
    (r"^MT\.? ", "MOUNT "), (r"^PT\.? ", "PORT "), (r"\bN\.? ", "NORTH "),
    (r"\bS\.? ", "SOUTH "), (r"\bE\.? ", "EAST "), (r"\bW\.? ", "WEST "),
]


class GeocodeError(ValueError):
    pass


def normalize_city(name: str) -> str:
    s = re.sub(r"\s+", " ", name.upper().strip())
    for pat, rep in _ABBREV:
        s = re.sub(pat, rep, s)
    return re.sub(r"[^A-Z ]", "", s).strip()


def normalize_state(state: str) -> str | None:
    s = state.upper().strip().rstrip(".")
    if s in STATE_CODES:
        return s
    return US_STATES.get(s)


def in_usa(lat: float, lon: float) -> bool:
    lat_min, lat_max, lon_min, lon_max = US_BBOX
    return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def lookup_city(city: str, state: str):
    """Return (lat, lon) for a US city from the local table, or None."""
    st = normalize_state(state)
    if not st:
        return None
    norm = normalize_city(city)
    row = City.objects.filter(state=st, norm_name=norm).values_list("lat", "lon").first()
    if row:
        return row
    # Tolerate small differences e.g. "Oklahoma City" vs "Oklahoma"
    row = (
        City.objects.filter(state=st, norm_name__startswith=norm)
        .values_list("lat", "lon")
        .first()
    )
    return row


@lru_cache(maxsize=1024)
def _nominatim(query: str):
    resp = requests.get(
        settings.NOMINATIM_URL,
        params={"q": query, "format": "json", "limit": 1, "countrycodes": "us"},
        headers={"User-Agent": settings.HTTP_USER_AGENT},
        timeout=settings.HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"])


def geocode(query: str) -> dict:
    """Resolve a location string to coordinates.

    Returns {"query", "lat", "lon", "source"} where source is one of
    "coordinates", "local", "nominatim".
    """
    if not query or not query.strip():
        raise GeocodeError("Location must not be empty.")
    q = query.strip()

    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", q)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        source = "coordinates"
    else:
        lat = lon = None
        parts = [p.strip() for p in q.split(",") if p.strip()]
        # "City, ST" or "City, State" (optionally trailing ", USA")
        if parts and parts[-1].upper() in {"USA", "US", "UNITED STATES"}:
            parts = parts[:-1]
        if len(parts) == 2:
            hit = lookup_city(parts[0], parts[1])
            if hit:
                lat, lon = hit
        source = "local"
        if lat is None:
            try:
                hit = _nominatim(q)
            except requests.RequestException as exc:
                raise GeocodeError(f"Geocoding service failed for '{q}': {exc}") from exc
            if not hit:
                raise GeocodeError(f"Could not find location '{q}'.")
            lat, lon = hit
            source = "nominatim"

    if not in_usa(lat, lon):
        raise GeocodeError(f"Location '{q}' is not within the USA.")
    return {"query": q, "lat": lat, "lon": lon, "source": source}
