"""Load US cities and fuel stations into the database.

Station rows in the CSV have no coordinates, so each one is placed at the
centroid of its city using the bundled US cities dataset. This is done once,
offline, so the API never needs to geocode stations at request time.
"""
import csv
from collections import defaultdict
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from fuel.models import City, FuelStation
from fuel.services.geocode import normalize_city, normalize_state
from fuel.services import stations as station_index


class Command(BaseCommand):
    help = "Import US cities and fuel prices (geocoding stations by city/state)."

    def add_arguments(self, parser):
        parser.add_argument("--fuel-csv", default=str(settings.FUEL_CSV_PATH))
        parser.add_argument("--cities-csv", default=str(settings.US_CITIES_CSV_PATH))

    @transaction.atomic
    def handle(self, *args, **opts):
        # ---- cities ----
        City.objects.all().delete()
        cities, lookup = [], {}
        with open(opts["cities_csv"], newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                norm = normalize_city(row["CITY"])
                c = City(
                    name=row["CITY"],
                    norm_name=norm,
                    state=row["STATE_CODE"],
                    lat=float(row["LATITUDE"]),
                    lon=float(row["LONGITUDE"]),
                )
                cities.append(c)
                lookup.setdefault((c.state, norm), (c.lat, c.lon))
        City.objects.bulk_create(cities, batch_size=2000)
        self.stdout.write(f"Loaded {len(cities)} cities")

        # prefix index for fuzzy fallback
        by_state = defaultdict(list)
        for (st, norm), ll in lookup.items():
            by_state[st].append((norm, ll))

        def locate(city, state):
            st = normalize_state(state)
            if not st:
                return None
            norm = normalize_city(city)
            if (st, norm) in lookup:
                return lookup[(st, norm)]
            for cand, ll in by_state[st]:
                if cand.startswith(norm) or norm.startswith(cand):
                    return ll
            return None

        # ---- stations (dedupe by OPIS id, keep cheapest price) ----
        best = {}
        with open(opts["fuel_csv"], newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                oid = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"].strip())
                if oid not in best or price < best[oid]["price"]:
                    best[oid] = {
                        "name": row["Truckstop Name"].strip(),
                        "address": row["Address"].strip(),
                        "city": row["City"].strip(),
                        "state": row["State"].strip().upper(),
                        "rack_id": int(row["Rack ID"]) if row["Rack ID"].strip() else None,
                        "price": price,
                    }

        FuelStation.objects.all().delete()
        stations, missing = [], 0
        for oid, d in best.items():
            ll = locate(d["city"], d["state"])
            if ll is None:
                missing += 1
            stations.append(
                FuelStation(opis_id=oid, lat=ll[0] if ll else None,
                            lon=ll[1] if ll else None, **d)
            )
        FuelStation.objects.bulk_create(stations, batch_size=2000)
        station_index.invalidate()
        self.stdout.write(self.style.SUCCESS(
            f"Loaded {len(stations)} unique stations "
            f"({len(stations) - missing} geocoded, {missing} without coordinates)"
        ))
