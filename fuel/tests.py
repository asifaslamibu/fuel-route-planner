from unittest import mock

import numpy as np
from django.core.cache import cache
from django.test import TestCase, SimpleTestCase

from fuel.models import City, FuelStation
from fuel.services import stations as station_index
from fuel.services.geocode import geocode, GeocodeError, normalize_city
from fuel.services.optimizer import plan_fuel_stops, NoFeasiblePlan
from fuel.services.routing import decode_polyline, resample


def st(pos, price, oid=None):
    return {"opis_id": oid or int(pos * 10 + 1), "miles_from_start": pos, "price": price,
            "city": "X", "state": "TX"}


class OptimizerTests(SimpleTestCase):
    def test_total_gallons_cover_whole_trip(self):
        stations = [st(0, 3.0), st(300, 3.5), st(450, 2.5), st(800, 3.0)]
        plan = plan_fuel_stops(stations, 1000, max_range=500, mpg=10)
        self.assertAlmostEqual(plan.total_gallons, 100.0)

    def test_buys_only_enough_to_reach_cheaper_station(self):
        stations = [st(0, 3.0), st(450, 2.0)]
        plan = plan_fuel_stops(stations, 900, max_range=500, mpg=10)
        first, second = plan.stops
        self.assertAlmostEqual(first["gallons"], 45.0)
        self.assertAlmostEqual(second["gallons"], 45.0)
        self.assertAlmostEqual(plan.total_cost, 45 * 3.0 + 45 * 2.0)

    def test_fills_up_when_current_is_cheapest(self):
        stations = [st(0, 2.0), st(400, 4.0), st(700, 3.0)]
        plan = plan_fuel_stops(stations, 900, max_range=500, mpg=10)
        self.assertAlmostEqual(plan.stops[0]["gallons"], 50.0)  # full tank at $2
        self.assertAlmostEqual(plan.total_gallons, 90.0)
        # Optimal: 500 mi @2.00, then cheapest in range (400 @4.00 vs nothing
        # else in 0-500) -> 400; it buys just enough to reach 700 @3.00.
        self.assertAlmostEqual(plan.total_cost, 50 * 2 + 20 * 4 + 20 * 3)

    def test_gap_larger_than_range_raises(self):
        with self.assertRaises(NoFeasiblePlan):
            plan_fuel_stops([st(0, 3.0), st(600, 3.0)], 1000, max_range=500, mpg=10)

    def test_start_full_short_trip_costs_nothing(self):
        plan = plan_fuel_stops([st(10, 3.0)], 400, start_full=True)
        self.assertEqual(plan.stops, [])
        self.assertEqual(plan.total_cost, 0)

    def test_empty_start_requires_nearby_station(self):
        with self.assertRaises(NoFeasiblePlan):
            plan_fuel_stops([st(120, 3.0)], 400, start_reserve_miles=50)


class PolylineTests(SimpleTestCase):
    def test_decode_known_polyline5(self):
        # Example from Google's polyline spec.
        pts = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
        np.testing.assert_allclose(pts, [[-120.2, 38.5], [-120.95, 40.7], [-126.453, 43.252]])

    def test_resample_scales_to_road_distance(self):
        line = np.array([[-100.0, 40.0], [-99.0, 40.0]])
        lat, lon, cum = resample(line, total_miles=60.0, step_miles=1.0)
        self.assertAlmostEqual(cum[-1], 60.0)
        self.assertTrue(np.all(np.diff(cum) > 0))


class GeocodeTests(TestCase):
    def setUp(self):
        City.objects.create(name="Saint Louis", norm_name="SAINT LOUIS", state="MO",
                            lat=38.63, lon=-90.2)

    def test_local_lookup_handles_abbreviations(self):
        self.assertEqual(normalize_city("St. Louis"), "SAINT LOUIS")
        r = geocode("St. Louis, Missouri")
        self.assertEqual(r["source"], "local")
        self.assertAlmostEqual(r["lat"], 38.63)

    def test_coordinates(self):
        self.assertEqual(geocode("41.88, -87.63")["source"], "coordinates")

    def test_outside_usa_rejected(self):
        with self.assertRaises(GeocodeError):
            geocode("51.5, -0.12")  # London


class RouteAPITests(TestCase):
    """End-to-end through the view with the OSRM call mocked."""

    def setUp(self):
        cache.clear()
        City.objects.create(name="A", norm_name="A", state="TX", lat=32.0, lon=-100.0)
        City.objects.create(name="B", norm_name="B", state="TX", lat=32.0, lon=-90.0)
        # Stations on the line lat=32 every ~100 miles, alternating price.
        for k, lon in enumerate(np.arange(-100.0, -90.0, 1.0)):
            FuelStation.objects.create(opis_id=k + 1, name=f"S{k}", address="I-10", city="C",
                                       state="TX", price=3.0 + (k % 2) * 0.5,
                                       lat=32.0, lon=float(lon))
        station_index.invalidate()

    def _fake_route(self, start, finish):
        line = np.array([[start[1], start[0]], [finish[1], finish[0]]])
        return {"coordinates": line, "encoded_polyline": "", "distance_miles": 590.0,
                "duration_hours": 9.0}

    def test_route_endpoint(self):
        with mock.patch("fuel.services.planner.fetch_route", side_effect=self._fake_route) as m:
            r = self.client.get("/api/route/", {"start": "A, TX", "finish": "B, TX"})
            self.assertEqual(r.status_code, 200, r.content)
            d = r.json()
            self.assertEqual(m.call_count, 1)
            self.assertEqual(d["meta"]["external_api_calls"], 1)
            self.assertAlmostEqual(d["summary"]["total_gallons"], 59.0, places=1)
            self.assertTrue(all(s["price_per_gallon"] == 3.0 for s in d["fuel_stops"]))
            self.assertIn("map_url", d)

            # Second identical request is served from cache: no routing call.
            r2 = self.client.get("/api/route/", {"start": "A, TX", "finish": "B, TX"})
            self.assertTrue(r2.json()["meta"]["cached"])
            self.assertEqual(m.call_count, 1)

    def test_post_json(self):
        with mock.patch("fuel.services.planner.fetch_route", side_effect=self._fake_route):
            r = self.client.post("/api/route/", {"start": "A, TX", "finish": "B, TX"},
                                 content_type="application/json")
        self.assertEqual(r.status_code, 200)

    def test_missing_params(self):
        r = self.client.get("/api/route/", {"start": "A, TX"})
        self.assertEqual(r.status_code, 400)

    def test_map_page(self):
        with mock.patch("fuel.services.planner.fetch_route", side_effect=self._fake_route):
            r = self.client.get("/api/route/map/", {"start": "A, TX", "finish": "B, TX"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "trip-data")
