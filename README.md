# Fuel Route Planner API (Django 6.1)

Give it a start and a finish location in the USA. It returns the driving route, the cheapest places to refuel along the way, and the total fuel cost. The vehicle has a 500-mile range and gets 10 MPG.

- **One external routing call per request** ([OSRM](https://project-osrm.org/) public API, free, no key).
- **No geocoding calls** for `"City, ST"` or `"lat,lon"` input. These are resolved from a bundled US cities table. Only free-form addresses fall back to Nominatim.
- **Fast:** after the OSRM call, station matching and optimisation take about 150 ms for a coast-to-coast route. Repeat requests come from cache in about 30 ms.

## Quick start

```bash
python -m venv venv
venv\Scripts\activate            # Windows  (source venv/bin/activate on Linux/macOS)
pip install -r requirements.txt
python manage.py migrate
python manage.py load_stations   # imports fuel CSV + geocodes stations (~2 s, one-off)
python manage.py runserver
```

Open http://127.0.0.1:8000/ to see the interactive map, or import `postman_collection.json` into Postman.

## Deploy (Render)

The repo includes `render.yaml` and `build.sh`. In Render, choose **New > Blueprint**, select this repository, and deploy. The build installs dependencies, runs migrations and loads the station data. No API keys are needed.

## API

### `GET /api/route/` (or `POST` with a JSON body)

| Param            | Required | Description |
|------------------|----------|-------------|
| `start`          | yes      | `"Chicago, IL"`, `"Chicago, Illinois"`, `"41.88,-87.63"` or a free-form address |
| `finish`         | yes      | same |
| `start_full`     | no       | `true`: the vehicle leaves with a full, already-paid tank. Default `false` (see assumptions). |
| `corridor_miles` | no       | How far from the route a station may be (default 3, range 0.5–25) |

```
GET /api/route/?start=New York, NY&finish=Los Angeles, CA
```

```jsonc
{
  "start":  {"query": "New York, NY", "lat": 40.71, "lon": -74.0, "source": "local"},
  "finish": {"query": "Los Angeles, CA", "lat": 34.05, "lon": -118.24, "source": "local"},
  "vehicle": {"max_range_miles": 500, "mpg": 10, "start_full": false},
  "summary": {
    "distance_miles": 2800.6, "duration_hours": 49.83,
    "fuel_stops": 15, "total_gallons": 280.06,
    "total_fuel_cost": 857.69, "avg_price_per_gallon": 3.063,
    "stations_considered": 287
  },
  "fuel_stops": [
    {"stop_number": 1, "name": "...", "address": "I-80, EXIT 25", "city": "Budd Lake", "state": "NJ",
     "lat": 40.87, "lon": -74.73, "price_per_gallon": 3.119,
     "miles_from_start": 46.1, "gallons": 6.51, "cost": 20.3}
    // ...
  ],
  "route": {                      // GeoJSON Feature, ready for Leaflet/Mapbox
    "type": "Feature",
    "properties": {"distance_miles": 2800.6, "encoded_polyline6": "..."},
    "geometry": {"type": "LineString", "coordinates": [[-74.0, 40.71], ...]}
  },
  "meta": {"cached": false, "external_api_calls": 1, "compute_ms": 1650.2},
  "map_url": "http://127.0.0.1:8000/api/route/map/?start=...&finish=..."
}
```

Errors: `400` bad input or location outside the USA, `422` no drivable route, or no feasible plan (a gap of more than 500 miles with no station), `502` routing service failure.

### `GET /api/route/map/`

Takes the same parameters and returns an HTML Leaflet map. It shows the route, the numbered fuel stops (click one for price, gallons and cost) and a summary panel.

## How it works

```
fuel/
  management/commands/load_stations.py  CSV -> DB, geocode stations by city/state (offline)
  services/geocode.py    start/finish -> lat/lon (local table first, Nominatim fallback)
  services/routing.py    1 OSRM call (polyline6), decode, resample route every 1 mile
  services/stations.py   in-memory numpy index; stations within N miles of the route
  services/optimizer.py  greedy optimal refuelling plan
  services/planner.py    orchestration + caching
  views.py               JSON API + map view
```

1. **Station data.** The CSV has no coordinates. `load_stations` dedupes by OPIS ID (keeping the cheapest price) and places each station at its city's centroid from the bundled US cities dataset (`data/us_cities.csv`). About 98% of stations match. This runs once, so no request ever geocodes stations.
2. **Routing.** One OSRM request with `overview=full&geometries=polyline6`. This is about 5× smaller than GeoJSON on the wire. The route is resampled to evenly spaced 1-mile points.
3. **Matching.** A bounding-box prefilter, then a vectorised numpy nearest-point search. Each nearby station gets a "miles from start" position along the route.
4. **Optimisation** (the classic gas-station greedy, which is optimal for a fixed route). At each stop:
   - If a cheaper station is within range, buy only enough fuel to reach it.
   - Otherwise, fill up (or buy just enough to finish) and go on to the cheapest station in range.
5. **Caching.** Results are cached per (start, finish, options) for an hour.

## Assumptions

- **Start tank.** By default the vehicle starts empty, with only a small reserve. It refuels at the cheapest station within the first 50 miles, and the reserve it used to get there is billed at that station. So `total_fuel_cost` is the price of all `distance / 10` gallons for the trip. Pass `start_full=true` to count only fuel bought on the road.
- **Station locations.** Station positions are city centroids, so a station counts as "on the route" if its city is within the corridor (default 3 miles). The small detour to reach a station is not added to the mileage.
- **Stop count.** The plan minimises cost, not the number of stops. It can therefore suggest a short top-up just before a cheaper station.

## Tests

```bash
python manage.py test fuel
```

The tests cover the optimizer's correctness, polyline decoding and resampling, local geocoding, and the API end to end with the routing call mocked. The end-to-end test also checks that exactly one routing call is made and that the cache works.
