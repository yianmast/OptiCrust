"""Runs Stage 1 and Stage 2 and passes ready times back when baking cannot keep up."""
from __future__ import annotations

import hashlib
import json
from typing import Callable

from .baking import solve_baking
<<<<<<< Updated upstream
from .core import SECOND, PlanError, build_demand, clock, least_first_boxes, parse_time, split_demand
=======
from .core import (CAR_LOAD_MIN, EXPEDITE, SECOND, PlanError, build_demand, clock, least_first_boxes, parse_time,
                   real_id, split_demand)
>>>>>>> Stashed changes
from .routing import car_ok, solve_routes
from .verify import verify_plan

MAX_ROUNDS = 5


def input_hash(inputs: dict) -> str:
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()[:12]


def make_plan(inputs: dict, matrix: dict, progress: Callable[[str], None] = lambda _: None) -> dict:
    """inputs: settings, families, products, customers, orders (all plain lists/dicts).

    matrix: {(from, to): minutes} with 'base' and customer ids as keys.
    """
    s = inputs["settings"]
    whole = build_demand(inputs["customers"], inputs["orders"], inputs["products"], inputs["families"])
    if not whole:
        raise PlanError("There are no orders for this day.")
    customers = [c for c in inputs["customers"] if c["id"] in whole]
    least_first = {c["id"]: least_first_boxes(whole[c["id"]], inputs["products"], inputs["families"])
                   for c in customers if c["can_split"]}
    keys = ["base"] + [c["id"] for c in customers]
    travel = [[0 if a == b else matrix[a, b] for b in keys] for a in keys]

    ready: list[int] = []
    log = []
    routes = bake = jobs = flags = None
    for round_no in range(1, MAX_ROUNDS + 1):
        progress(f"Round {round_no}: planning routes")
        routes = solve_routes(customers, whole, travel, s, ready, least_first)
        by_id, demand, drive = _deliveries(routes, customers, whole, matrix, inputs)
        flags = _flags(routes, by_id, drive, s)
        jobs = _jobs(routes, flags, demand, s)
        if not jobs:
            raise PlanError("No customer can be reached with the current van hours and windows.")
        progress(f"Round {round_no}: scheduling ovens and packing")
        bake = solve_baking(jobs, by_id, drive, inputs["products"], inputs["families"], s)
        if bake:
            log.append({"round": round_no, "ready": list(ready), "result": "feasible"})
            break
        early = solve_baking(jobs, by_id, drive, inputs["products"], inputs["families"], s, earliest_only=True)
        if early is None:
            raise PlanError("The ovens cannot finish this order. Check oven start times and bake settings.")
        new = [t["depart"] for t, j in zip(early["trips"], jobs) if j["kind"] == "van"]
        merged = [max(a, b) for a, b in zip(_pad(ready, len(new)), _pad(new, len(ready)))]
        log.append({"round": round_no, "ready": list(ready),
                    "result": "baking too late; trips can leave at " + ", ".join(clock(x) for x in new)})
        if merged == ready:
            break
        ready = merged
    if bake is None:
        raise PlanError("Baking and delivery could not be matched. Try an earlier oven start, a longer bake "
                        "solve time, or fewer orders. " + " | ".join(x["result"] for x in log))

    plan = {
        "inputs": inputs, "input_hash": input_hash(inputs), "demand": demand,
        "deliveries": list(by_id.values()), "matrix": [[a, b, t] for (a, b), t in drive.items()],
        "jobs": jobs, "flags": flags, "bake": bake, "rounds": log,
    }
    plan["checks"] = verify_plan(plan)
    plan["kpis"] = _kpis(plan)
    return plan


def _deliveries(routes: dict, customers: list[dict], whole: dict, matrix: dict, inputs: dict) -> tuple:
    """Customers, demand and drive times with each split or partial order as two deliveries."""
    people, demand = {c["id"]: c for c in customers}, dict(whole)
    parts = [(cid, n, SECOND, " (1st delivery)", " (2nd delivery)") for cid, n in routes["split"].items()]
    parts += [(cid, n, EXPEDITE, " (partial)", " (rest)") for cid, n in routes["partial"].items()]
    for cid, boxes, suffix, name1, name2 in parts:
        c, second = people[cid], cid + suffix
        demand[cid], demand[second] = split_demand(whole[cid], boxes, inputs["products"], inputs["families"])
        close = max(c["window_close"], inputs["settings"]["second_by"], key=parse_time)
        people[cid] = {**c, "name": c["name"] + name1}
        people[second] = {**c, "id": second, "name": c["name"] + name2, "window_close": close}
    keys = ["base", *people]
    drive = {(a, b): 0 if real_id(a) == real_id(b) else matrix[real_id(a), real_id(b)] for a in keys for b in keys if a != b}
    return people, demand, drive


def _pad(x: list[int], n: int) -> list[int]:
    return x + [-10_000] * (n - len(x))


def _flags(routes: dict, by_id: dict, matrix: dict, s: dict) -> list[dict]:
    """Stops the fleet cannot make. Late windows close to base can go by car.

    The rest of a partial order always has to be expedited, however far it is.
    """
    out = []
    for cid in routes["partial"]:
        rest = cid + EXPEDITE
        out.append(dict(customer=rest, car=True, expedite=True, drive_min=matrix["base", rest],
                        latest_leave=car_ok(by_id[rest], matrix["base", rest], s)[1]))
    for cid in routes["unserved"]:
        drive = matrix["base", cid]
        car, latest = car_ok(by_id[cid], drive, s)
        out.append(dict(customer=cid, car=car, drive_min=drive, latest_leave=latest))
    return out


def _jobs(routes, flags, demand, s) -> list[dict]:
    groups = [("van", t["stops"], t) for t in routes["trips"]]
    car = [f for f in flags if f["car"]]
    if car:
        groups.append(("car", [f["customer"] for f in car], None))
    jobs = []
    for kind, stops, t in groups:
        job = dict(kind=kind, stops=stops, units={}, boxes={}, products={})
        for cid in stops:
            for field in ("units", "boxes", "products"):
                for k, v in demand[cid][field].items():
                    job[field][k] = job[field].get(k, 0) + v
        job["total_boxes"] = sum(job["boxes"].values())
        if kind == "car":
<<<<<<< Updated upstream
            job["depart"] = parse_time(s["car_after"])
=======
            leave = [f["latest_leave"] for f in car]
            job.update(depart=min(parse_time(s["car_after"]), *leave), load_min=CAR_LOAD_MIN)
>>>>>>> Stashed changes
        else:
            job["drive_min"] = t["drive_min"]
        jobs.append(job)
    return jobs


def _kpis(plan: dict) -> dict:
    bake, jobs = plan["bake"], plan["jobs"]
    fams = {f["id"]: f for f in plan["inputs"]["families"]}
    end = {x["id"]: x["end"] for x in bake["loads"]}
    age, stale = {}, []
    for p in bake["packs"]:
        a = bake["trips"][p["trip"]]["depart"] - end[p["load"]]
        n, tot = age.get(p["family"], (0, 0))
        age[p["family"]] = (n + p["units"], tot + p["units"] * a)
        if a > int(fams[p["family"]]["max_age_min"]):
            stale.append(dict(load=p["load"], family=p["family"], age=a))
    van = [j for j in jobs if j["kind"] == "van"]
    return dict(
        stops=sum(len(j["stops"]) for j in van), trips=len(van),
        boxes=sum(j["total_boxes"] for j in jobs),
        drive_min=sum(j["drive_min"] for j in van),
        packers=bake["packers"], bake_start=min(x["fill"] for x in bake["loads"]),
        first_depart=min((t["depart"] for t, j in zip(bake["trips"], jobs) if j["kind"] == "van"), default=None),
        last_back=max((t["back"] for t in bake["trips"] if t["back"] is not None), default=None),
        avg_age={f: round(t / n) for f, (n, t) in age.items()}, stale=stale,
        door_openings=len(bake["openings"]), splits=sum(c["id"].endswith(SECOND) for c in plan["deliveries"]),
        partial=sum(c["id"].endswith(EXPEDITE) for c in plan["deliveries"]),
    )
