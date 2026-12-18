import csv
from collections import defaultdict
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from fuel.models import City, FuelStation
from fuel.services import stations as station_index
from fuel.services.geocode import normalize_city, normalize_state


class Command(BaseCommand):
    help = "Import US cities and fuel prices. Stations are placed at their city's coordinates."

    def add_arguments(self, parser):
        parser.add_argument("--fuel-csv", default=str(settings.FUEL_CSV_PATH))
        parser.add_argument("--cities-csv", default=str(settings.US_CITIES_CSV_PATH))

    @transaction.atomic
    def handle(self, *args, **options):
        cities = self.load_cities(options["cities_csv"])
        stations = self.read_stations(options["fuel_csv"])

        locate = CityLocator(cities)
        FuelStation.objects.all().delete()
        objects, missing = [], 0
        for opis_id, data in stations.items():
            coords = locate(data["city"], data["state"])
            if coords is None:
                missing += 1
                coords = (None, None)
            objects.append(FuelStation(opis_id=opis_id, lat=coords[0], lon=coords[1], **data))
        FuelStation.objects.bulk_create(objects, batch_size=2000)
        station_index.invalidate()

        self.stdout.write(self.style.SUCCESS(
            f"Loaded {len(objects)} stations ({len(objects) - missing} with coordinates, {missing} without)"
        ))

    def load_cities(self, path):
        City.objects.all().delete()
        cities = []
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                cities.append(City(
                    name=row["CITY"],
                    norm_name=normalize_city(row["CITY"]),
                    state=row["STATE_CODE"],
                    lat=float(row["LATITUDE"]),
                    lon=float(row["LONGITUDE"]),
                ))
        City.objects.bulk_create(cities, batch_size=2000)
        self.stdout.write(f"Loaded {len(cities)} cities")
        return cities

    def read_stations(self, path):
        # The CSV repeats some stations; keep the cheapest price per OPIS id.
        stations = {}
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                opis_id = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"].strip())
                if opis_id in stations and stations[opis_id]["price"] <= price:
                    continue
                stations[opis_id] = {
                    "name": row["Truckstop Name"].strip(),
                    "address": row["Address"].strip(),
                    "city": row["City"].strip(),
                    "state": row["State"].strip().upper(),
                    "rack_id": int(row["Rack ID"]) if row["Rack ID"].strip() else None,
                    "price": price,
                }
        return stations


class CityLocator:
    def __init__(self, cities):
        self.exact = {}
        self.by_state = defaultdict(list)
        for city in cities:
            key = (city.state, city.norm_name)
            if key not in self.exact:
                self.exact[key] = (city.lat, city.lon)
                self.by_state[city.state].append((city.norm_name, (city.lat, city.lon)))

    def __call__(self, city, state):
        state = normalize_state(state)
        if not state:
            return None
        name = normalize_city(city)
        if (state, name) in self.exact:
            return self.exact[(state, name)]
        for candidate, coords in self.by_state[state]:
            if candidate.startswith(name) or name.startswith(candidate):
                return coords
        return None
