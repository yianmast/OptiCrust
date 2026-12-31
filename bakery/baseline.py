"""A simple plan to compare OptiCrust with: what a careful dispatcher might do by hand.

Routes: the vehicle leaves at 2:00 AM and always drives to the nearest shop that is open
and can still be served on time. If none is open yet, it goes to the one that opens
first. When nothing else fits, it returns, reloads and goes again.
Baking: everything goes into the ovens in one go, first the bread for trip 1, then for
trip 2, following the same rules for ovens, loading, cooling and packing as OptiCrust.
It starts either when the ovens open (7:00 PM) or, for a tougher comparison, at the
latest time that still has every trip packed when the vehicle leaves.

Compare a week with:  python -m bakery.baseline
"""
from __future__ import annotations

import sys
from datetime import date, timedelta

from .baking import _simple_loads
from .core import DAY, build_demand, clock, parse_time
from .planner import _jobs, make_plan
from .starter import _pack, _ranked, _run_ovens
from .store import Store
from .travel import travel_matrix

LEAVE = 2 * 60      # most shops can be entered from 2:00 AM


def nearest_routes(customers: list[dict], demand: dict, matrix: dict, vehicle: dict, ready=lambda trip: LEAVE) -> dict:
    """Trips by the nearest-shop rule. ready(trip number) is when that trip may leave."""
    left = {c["id"]: c for c in customers}
    trips, free = [], LEAVE
    for number in range(int(vehicle["max_trips"])):
        now, here, room, stops, arrive, drive = max(free, ready(number)), "base", int(vehicle["capacity"]), [], [], 0
        depart = now
        while left:
            fits = [c for c in left.values() if demand[c["id"]]["total_boxes"] <= room]
            if not fits:
                break

            def at(c):
                return max(now + matrix[here, c["id"]], parse_time(c["window_open"]))
            on_time = [c for c in fits if at(c) + c["service_min"] <= parse_time(c["window_close"])]
            choice = on_time or fits            # better late than never
            is_open = [c for c in choice if now + matrix[here, c["id"]] >= parse_time(c["window_open"])]
            nxt = (min(is_open, key=lambda c: matrix[here, c["id"]]) if is_open
                   else min(choice, key=lambda c: (parse_time(c["window_open"]), matrix[here, c["id"]])))
            arrive.append(at(nxt))
            drive += matrix[here, nxt["id"]]
            now, here = at(nxt) + nxt["service_min"], nxt["id"]
            room -= demand[here]["total_boxes"]
            stops.append(here)
            del left[here]
        if not stops:
            break
        drive += matrix[here, "base"]
        back = now + matrix[here, "base"]
        trips.append(dict(stops=stops, arrive=arrive, depart=depart, back=back, drive_min=drive,
                          vehicle=vehicle["id"], number=number))
        free = back + int(vehicle["load_min"])
    return {"trips": trips, "missed": list(left)}


def simple_plan(inputs: dict, matrix: dict, best_start: bool = False) -> dict:
    """Results of the simple plan, measured like those of OptiCrust."""
    s = inputs["settings"]
    vehicle = max(s["vehicles"], key=lambda v: v["capacity"])
    demand = build_demand(inputs["customers"], inputs["orders"], inputs["products"], inputs["families"])
    customers = [c for c in inputs["customers"] if c["id"] in demand]
    routes = nearest_routes(customers, demand, matrix, vehicle)
    for _ in range(5):                  # if the bread is not ready, the vehicle waits and the route is made again
        jobs = _jobs({"trips": routes["trips"]}, [], demand, {**s, "vehicles": [vehicle]})
        times = [(t["depart"], t["arrive"], t["back"]) for t in routes["trips"]]
        loads = _run_ovens(_ranked(_simple_loads(jobs, inputs["products"], inputs["families"]), times), {}, s, True)
        packed = _pack(loads, 1)
        leave = {t["number"]: packed[r] + vehicle["load_min"] for r, t in enumerate(routes["trips"])}
        if all(t["depart"] >= leave[t["number"]] for t in routes["trips"]):
            break
        routes = nearest_routes(customers, demand, matrix, vehicle, lambda n: max(LEAVE, leave.get(n, -DAY)))
    if best_start:
        items = _ranked(_simple_loads(jobs, inputs["products"], inputs["families"]), times)
        good, bad = min(x["a"] for x in loads), min(t["depart"] for t in routes["trips"])
        while bad - good > 1:
            at = (good + bad) // 2
            tried = _run_ovens(items, {(x["trip"], x["oven"]): at for x in items}, s, True)
            packed = _pack(tried, 1)
            if all(packed[r] + vehicle["load_min"] <= t["depart"] for r, t in enumerate(routes["trips"])):
                good, loads = at, tried
            else:
                bad = at
    by_id = {c["id"]: c for c in customers}
    late = [c for t in routes["trips"] for c, a in zip(t["stops"], t["arrive"])
            if a + by_id[c]["service_min"] > parse_time(by_id[c]["window_close"])]
    ages = [(routes["trips"][x["trip"]]["depart"] - x["e"], x["units"]) for x in loads]
    return _measure(len(customers), len(late) + len(routes["missed"]), sum(t["drive_min"] for t in routes["trips"]),
                    ages, min(x["a"] for x in loads), sum(t["back"] - t["depart"] for t in routes["trips"]))


def opticrust(inputs: dict, matrix: dict) -> dict:
    plan = make_plan(inputs, matrix)
    if plan["checks"]:
        raise RuntimeError(plan["checks"])
    bake, end = plan["bake"], {x["id"]: x["end"] for x in plan["bake"]["loads"]}
    ages = [(bake["trips"][p["trip"]]["depart"] - end[p["load"]], p["units"]) for p in bake["packs"]]
    k = plan["kpis"]
    shops = len({o["customer_id"] for o in inputs["orders"] if o["quantity"] > 0})
    road = sum(t["back"] - t["depart"] for t in bake["trips"] if t["back"] is not None)
    return _measure(shops, len({f["customer"].split("#")[0] for f in plan["flags"]}), k["drive_min"], ages, k["bake_start"], road)


def _measure(shops, late, drive, ages, start, road) -> dict:
    return dict(shops=shops, late=late, drive=drive, start=start, road=road, units=sum(u for _, u in ages),
                age=sum(a * u for a, u in ages) / sum(u for _, u in ages), oldest=max(a for a, _ in ages))


def compare(day: date, growth: float = 1.0) -> tuple[dict, dict, dict]:
    """Simple plan from 7:00 PM, simple plan with the best start, and OptiCrust."""
    store = Store()
    inputs = store.inputs(day)
    if growth != 1:
        inputs["orders"] = [{**o, "quantity": int(o["quantity"] * growth) // 2 * 2} for o in inputs["orders"]]
    matrix, _ = travel_matrix(store, inputs["settings"], inputs["customers"])
    return simple_plan(inputs, matrix), simple_plan(inputs, matrix, best_start=True), opticrust(inputs, matrix)


NAMES = ("Simple, 7 PM", "Simple, best start", "OptiCrust")


def main(cases: list[str]) -> None:
    """Cases are weekday numbers (0 is Monday), or 'big' for a Saturday with 25% larger orders."""
    monday = date(2027, 1, 4)
    for case in cases:
        day = monday + timedelta(days=5 if case == "big" else int(case))
        for name, r in zip(NAMES, compare(day, 1.25 if case == "big" else 1.0)):
            print(f"{case if case == 'big' else format(day, '%a'):4}{name:20} shops {r['shops']}  late or incomplete {r['late']}  "
                  f"drive {r['drive']}  road {r['road']}  age {r['age']:.0f}  oldest {r['oldest']}  start {clock(r['start'])}",
                  flush=True)


if __name__ == "__main__":
    main(sys.argv[1:] or [*map(str, range(7)), "big"])
