"""Cheapest refuelling plan along a fixed route.

Classic greedy for the "gas station problem" on a line (optimal for a fixed
route with a fixed tank):

* At a station, look ahead within one full tank of range.
* If a cheaper station is reachable, buy only enough fuel to get there.
* Otherwise, fill the tank (or buy just enough to reach the destination)
  and continue to the cheapest station in range.

Fuel is tracked in miles of range; gallons = miles / mpg.
"""
from dataclasses import dataclass, field


class NoFeasiblePlan(RuntimeError):
    pass


@dataclass
class Plan:
    stops: list = field(default_factory=list)
    total_gallons: float = 0.0
    total_cost: float = 0.0


def plan_fuel_stops(stations, total_miles, max_range=500.0, mpg=10.0,
                    start_full=False, start_reserve_miles=50.0) -> Plan:
    """``stations``: dicts with ``miles_from_start`` and ``price`` sorted by position.

    start_full=False (default): the vehicle leaves with an empty tank (just a
    reserve to reach a nearby station). Its first stop is the cheapest station
    within ``start_reserve_miles``, and the fuel burned getting there is
    bought at that stop. The reported cost then covers the whole trip:
    total_miles / mpg gallons.

    start_full=True: the vehicle leaves with a full, already-paid tank. Only
    fuel bought on the road is counted.
    """
    stations = [s for s in stations if 0 <= s["miles_from_start"] <= total_miles]
    plan = Plan()

    def buy(st, miles):
        if miles <= 1e-9:
            return
        gallons = miles / mpg
        cost = gallons * st["price"]
        if plan.stops and plan.stops[-1]["opis_id"] == st["opis_id"]:
            stop = plan.stops[-1]
        else:
            stop = {**st, "gallons": 0.0, "cost": 0.0}
            plan.stops.append(stop)
        stop["gallons"] += gallons
        stop["cost"] += cost
        plan.total_gallons += gallons
        plan.total_cost += cost

    if start_full:
        if total_miles <= max_range:
            return plan
        reachable = [i for i, s in enumerate(stations) if s["miles_from_start"] <= max_range]
        if not reachable:
            raise NoFeasiblePlan(
                f"No fuel station within {max_range:.0f} miles of the start.")
        i = min(reachable, key=lambda k: (stations[k]["price"], -stations[k]["miles_from_start"]))
        fuel = max_range - stations[i]["miles_from_start"]
    else:
        near = [i for i, s in enumerate(stations) if s["miles_from_start"] <= start_reserve_miles]
        if not near:
            raise NoFeasiblePlan(
                f"No fuel station within {start_reserve_miles:.0f} miles of the start "
                "(try start_full=true).")
        i = min(near, key=lambda k: (stations[k]["price"], stations[k]["miles_from_start"]))
        # Pay for the reserve fuel burned reaching the first stop.
        buy(stations[i], stations[i]["miles_from_start"])
        fuel = 0.0

    while True:
        cur = stations[i]
        pos = cur["miles_from_start"]
        remaining = total_miles - pos
        reach = pos + max_range

        cheaper = None
        best_in_range = None
        for j in range(i + 1, len(stations)):
            s = stations[j]
            if s["miles_from_start"] > reach:
                break
            if s["miles_from_start"] <= pos:
                continue
            if cheaper is None and s["price"] < cur["price"]:
                cheaper = j
                break
            if best_in_range is None or s["price"] <= stations[best_in_range]["price"]:
                best_in_range = j

        if cheaper is not None and stations[cheaper]["miles_from_start"] < total_miles:
            need = stations[cheaper]["miles_from_start"] - pos
            buy(cur, max(0.0, need - fuel))
            fuel = max(fuel, need) - need
            i = cheaper
            continue

        if remaining <= max_range:
            buy(cur, max(0.0, remaining - fuel))
            break

        if best_in_range is None:
            raise NoFeasiblePlan(
                f"No fuel station within {max_range:.0f} miles after "
                f"mile {pos:.0f} ({cur['city']}, {cur['state']}).")
        buy(cur, max_range - fuel)
        fuel = max_range - (stations[best_in_range]["miles_from_start"] - pos)
        i = best_in_range

    return plan
