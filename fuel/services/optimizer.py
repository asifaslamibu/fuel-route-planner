from dataclasses import dataclass, field


class NoFeasiblePlan(RuntimeError):
    pass


@dataclass
class Plan:
    stops: list = field(default_factory=list)
    total_gallons: float = 0.0
    total_cost: float = 0.0

    def buy(self, station, miles, mpg):
        if miles <= 1e-9:
            return
        gallons = miles / mpg
        cost = gallons * station["price"]
        if self.stops and self.stops[-1]["opis_id"] == station["opis_id"]:
            stop = self.stops[-1]
        else:
            stop = {**station, "gallons": 0.0, "cost": 0.0}
            self.stops.append(stop)
        stop["gallons"] += gallons
        stop["cost"] += cost
        self.total_gallons += gallons
        self.total_cost += cost


def plan_fuel_stops(stations, total_miles, max_range=500.0, mpg=10.0,
                    start_full=False, start_reserve_miles=50.0):
    """
    Greedy refuelling along a fixed route: if a cheaper station is within range,
    buy just enough to reach it; otherwise fill up and move to the cheapest
    station in range. Fuel is tracked in miles.
    """
    stations = [s for s in stations if 0 <= s["miles_from_start"] <= total_miles]
    plan = Plan()

    if start_full:
        if total_miles <= max_range:
            return plan
        reachable = [i for i, s in enumerate(stations) if s["miles_from_start"] <= max_range]
        if not reachable:
            raise NoFeasiblePlan(f"No fuel station within {max_range:.0f} miles of the start.")
        current = min(reachable, key=lambda i: (stations[i]["price"], -stations[i]["miles_from_start"]))
        fuel = max_range - stations[current]["miles_from_start"]
    else:
        nearby = [i for i, s in enumerate(stations) if s["miles_from_start"] <= start_reserve_miles]
        if not nearby:
            raise NoFeasiblePlan(
                f"No fuel station within {start_reserve_miles:.0f} miles of the start "
                "(try start_full=true)."
            )
        current = min(nearby, key=lambda i: (stations[i]["price"], stations[i]["miles_from_start"]))
        # Empty tank at the start: charge the reserve used to get to the first stop.
        plan.buy(stations[current], stations[current]["miles_from_start"], mpg)
        fuel = 0.0

    while True:
        station = stations[current]
        position = station["miles_from_start"]
        remaining = total_miles - position
        cheaper, cheapest = find_next(stations, current, position + max_range)

        if cheaper is not None:
            distance = stations[cheaper]["miles_from_start"] - position
            plan.buy(station, distance - fuel, mpg)
            fuel = max(fuel, distance) - distance
            current = cheaper
            continue

        if remaining <= max_range:
            plan.buy(station, remaining - fuel, mpg)
            return plan

        if cheapest is None:
            raise NoFeasiblePlan(
                f"No fuel station within {max_range:.0f} miles after mile {position:.0f} "
                f"({station['city']}, {station['state']})."
            )
        plan.buy(station, max_range - fuel, mpg)
        fuel = max_range - (stations[cheapest]["miles_from_start"] - position)
        current = cheapest


def find_next(stations, current, reach):
    """Return (first cheaper station in range, cheapest station in range)."""
    position = stations[current]["miles_from_start"]
    price = stations[current]["price"]
    cheapest = None
    for i in range(current + 1, len(stations)):
        station = stations[i]
        if station["miles_from_start"] > reach:
            break
        if station["miles_from_start"] <= position:
            continue
        if station["price"] < price:
            return i, cheapest
        if cheapest is None or station["price"] <= stations[cheapest]["price"]:
            cheapest = i
    return None, cheapest
