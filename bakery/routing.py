"""Stage 1: multi-trip vehicle routing with time windows, for one van (CP-SAT).

The whole night is one circuit that visits the base once per possible trip:
base1 -> stops -> base2 -> stops -> ... -> base1. Leaving base2 requires being
back from trip 1 and reloaded. A skipped customer is a self-loop. A customer whose
order may be split has a second, optional visit on a later trip.

An earlier version used the OR-Tools routing heuristic. It tended to put late
windows on trip 1, which blocked trip 2 and dropped customers needlessly.
"""
from __future__ import annotations

import os

from ortools.sat.python import cp_model

from .core import SECOND, PlanError, parse_shift, parse_time

DROP = 100_000       # serving a customer always beats any driving saved
DROP_CAR = 90_000    # if someone must be left out, prefer one a car can reach
PARTIAL = 10_000     # delivering only part of an order beats missing the customer, but nothing else
PARTIAL_BOX = 20     # and as little as possible is left for the expedite
TRIP_COST = 100      # do not add a trip that saves almost nothing
DRIVE_COST = 10      # per driving minute; elapsed minutes cost 1


def car_ok(c: dict, drive: int, settings: dict) -> tuple[bool, int]:
    """Can this stop go by car, and when must the car leave at the latest?"""
    latest = (parse_time(c["window_close"]) - int(settings["buffer_min"]) - int(c["service_min"]) - drive)
    return latest >= parse_time(settings["car_after"]) and drive <= int(settings["car_max_drive"]), latest


def solve_routes(customers: list[dict], demand: dict, travel: list[list[int]], settings: dict,
                 ready: list[int] | None = None, least_first: dict[str, int] | None = None,
                 late: int = 0, work: float | None = None) -> dict:
    """travel is in minutes; index 0 is the base, index i is customers[i-1].

    ready[r] is the earliest departure of trip r, as reported by Stage 2.
    least_first has the smallest first delivery, in boxes, of each customer whose
    order may be split. The rest then arrives on another trip or, if the fleet has no
    room and settings["allow_partial"] is on, must be expedited.
    late is what leaving a minute later is worth, against 10 for a minute of driving.
    work limits the search by effort instead of time, so that equal inputs give equal routes.
    """
    cap, load = int(settings["van_capacity"]), int(settings["load_min"])
    least_first = {k: v for k, v in (least_first or {}).items() if v < demand[k]["total_boxes"]}
    for c in customers:
        total = demand[c["id"]]["total_boxes"]
<<<<<<< Updated upstream
        if max(least_first.get(c["id"], total), total - cap) > cap:
            raise PlanError(f"{c['name']} needs {total} boxes but the van holds {cap}. Allow split deliveries for "
                            "this customer, or divide the order across two customer entries.")
    trips, buffer = int(settings["max_trips"]), int(settings["buffer_min"])
=======
        least = least_first.get(c["id"], total)
        if least > cap or (total > 2 * cap and not settings["allow_partial"]):
            raise PlanError(f"{c['name']} needs {total} boxes but the largest vehicle holds {cap}. Allow split deliveries "
                            "for this customer, or divide the order across two customer entries.")
    buffer = int(settings["buffer_min"])
>>>>>>> Stashed changes
    first, last = parse_shift(settings["first_departure"]), parse_time(settings["last_return"])
    if first >= last:
        raise PlanError("The van's earliest departure must be before its latest return.")

    m = cp_model.CpModel()
    # nodes 0..trips-1 are the base at the start of each trip; the visits follow
    dep = [m.new_int_var(first, last, f"dep{r}") for r in range(trips)]
    end = m.new_int_var(first, last, "end")
    for r in range(trips):
        if ready and r < len(ready):
            m.add(dep[r] >= min(max(first, ready[r]), last))
        if r:
            m.add(dep[r] >= dep[r - 1])

    arcs, cost, visits = [], [], []
    partial, left = {}, {}
    for i, c in enumerate(customers, 1):
        total, service = demand[c["id"]]["total_boxes"], int(c["service_min"])
        close = parse_time(c["window_close"])
        parts = [(False, close)]
        if c["id"] in least_first and trips > 1:
            parts.append((True, max(close, parse_time(settings["second_by"]))))
        made = []
        for second, until in parts:
            v = dict(node=trips + len(visits), i=i, id=c["id"] + (SECOND if second else ""), service=service,
                     lo=max(parse_time(c["window_open"]), first + travel[0][i]),
                     hi=min(until - buffer - service, last - service - travel[i][0]))
            v["on"] = m.new_bool_var(f"on_{v['id']}")
            arcs.append((v["node"], v["node"], ~v["on"]))
            visits.append(v)
            made.append(v)
            v["least"] = v["boxes"] = total
        one = made[0]
        cost.append((DROP_CAR if car_ok(c, travel[0][i], settings)[0] else DROP) * (1 - one["on"]))
        if c["id"] in least_first:
            one["least"], most_left = least_first[c["id"]], total - least_first[c["id"]]
            one["boxes"] = m.new_int_var(one["least"], total, f"first_{c['id']}")
            rest = []
            if len(made) == 2:
                two = made[1]
                two["least"] = 1
                two["boxes"] = m.new_int_var(0, most_left, f"second_{c['id']}")
                rest.append((two["on"], two["boxes"]))
            if settings["allow_partial"]:       # the part nobody in the fleet can take
                partial[c["id"]] = m.new_bool_var(f"partial_{c['id']}")
                left[c["id"]] = m.new_int_var(0, most_left, f"left_{c['id']}")
                rest.append((partial[c["id"]], left[c["id"]]))
                cost.append(PARTIAL * partial[c["id"]] + PARTIAL_BOX * left[c["id"]])
            m.add(one["boxes"] + sum(n for _, n in rest) == total)
            m.add(sum(on for on, _ in rest) <= one["on"])       # one follow-up at most, and never alone
            for on, n in rest:
                m.add(n >= on)
                m.add(n == 0).only_enforce_if(~on)
        for v in made:
            if v["hi"] < v["lo"] or v["least"] > cap:
                m.add(v["on"] == 0)
                continue
            v["t"] = m.new_int_var(v["lo"], v["hi"], f"t_{v['id']}")
            v["q"] = m.new_int_var(v["least"], cap, f"q_{v['id']}")
            v["trip"] = m.new_int_var(0, trips - 1, f"trip_{v['id']}")
            m.add(v["q"] >= v["boxes"]).only_enforce_if(v["on"])
        if len(made) == 2 and all("t" in v for v in made):
            m.add(two["trip"] >= one["trip"] + 1).only_enforce_if(two["on"])

    live = [v for v in visits if "t" in v]
    if not live:
<<<<<<< Updated upstream
        return {"trips": [], "unserved": [c["id"] for c in customers], "split": {}, "gap": 0}
=======
        return {"trips": [], "unserved": [c["id"] for c in customers], "split": {}, "partial": {}, "gap": 0, "values": None}
>>>>>>> Stashed changes
    for v in live:
        out_drive, home_drive = travel[0][v["i"]], travel[v["i"]][0]
        for r in range(trips):
            go = m.new_bool_var("")
            arcs.append((r, v["node"], go))
            m.add(v["t"] >= dep[r] + out_drive).only_enforce_if(go)
            m.add(v["trip"] == r).only_enforce_if(go)
            cost.append(DRIVE_COST * out_drive * go)
            come = m.new_bool_var("")
            arcs.append((v["node"], r, come))
            home = v["t"] + v["service"] + home_drive
            if r:
                m.add(dep[r] >= home + load).only_enforce_if(come)
                m.add(v["trip"] <= r - 1).only_enforce_if(come)
            m.add(end >= home).only_enforce_if(come)
            cost.append(DRIVE_COST * home_drive * come)
        for w in live:
            drive = travel[v["i"]][w["i"]]
            hop = v["service"] + drive
            if v["i"] == w["i"] or v["lo"] + hop > w["hi"] or v["least"] + w["least"] > cap:
                continue
            x = m.new_bool_var("")
            arcs.append((v["node"], w["node"], x))
            m.add(w["t"] >= v["t"] + hop).only_enforce_if(x)
            m.add(w["q"] >= v["q"] + w["boxes"]).only_enforce_if(x)
            m.add(w["trip"] == v["trip"]).only_enforce_if(x)
            cost.append(DRIVE_COST * drive * x)
    # Unused trips are skipped straight through, and always come last.
    skip = [m.new_bool_var(f"skip{r}") for r in range(trips)]
    if trips > 1:
        for r in range(trips):
            arcs.append((r, (r + 1) % trips, skip[r]))
        for a, b in zip(skip, skip[1:]):
            m.add_implication(a, b)
    else:
        m.add(skip[0] == 0)
    cost += [TRIP_COST * (1 - s) for s in skip]
    m.add_circuit(arcs)
<<<<<<< Updated upstream
    m.add(sum(demand[v["id"]]["total_boxes"] * v["on"] for v in live if not v["id"].endswith(SECOND))
          <= cap * sum(1 - s for s in skip))
    m.minimize(sum(cost) + end - dep[0] - late * sum(dep))
=======
    m.add(sum(demand[v["id"]]["total_boxes"] * v["on"] for v in live if not v["id"].endswith(SECOND)) - sum(left.values())
          <= sum(c * (1 - s) for c, s in zip(caps, skip)))
    m.minimize(sum(cost) + sum(back) - sum(dep) - late * sum(dep))

    names = [m.proto.variables[i].name for i in range(len(m.proto.variables))]
    where = [f"{v['id']}/{n}" for v, n in slots]
    if start:
        for i, name in enumerate(names):
            value = start.get(name)
            if name.startswith("trip_"):
                value = where.index(start[name]) if start.get(name) in where else 0
            elif value is None:
                value = 1 if name.startswith("skip ") else first if name.startswith(("dep ", "back ")) else 0
            m.add_hint(m.get_int_var_from_proto_index(i), int(value))
>>>>>>> Stashed changes

    solver = cp_model.CpSolver()
    if work:
        solver.parameters.interleave_search = True
        solver.parameters.num_workers = 8           # fixed: it is part of what makes runs repeatable
        solver.parameters.max_deterministic_time = work
    else:
        solver.parameters.max_time_in_seconds = float(settings["route_seconds"])
        solver.parameters.num_workers = int(os.getenv("SOLVER_WORKERS", "8"))
    solver.parameters.random_seed = 1
    if solver.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise PlanError("No route was found in time. Check the van hours, or raise the route solving time.")

    follow = {a: b for a, b, x in arcs if a != b and solver.value(x)}
    out = []
    for r in range(trips):
        stops, at = [], follow.get(r)
        while at is not None and at >= trips:
            stops.append(visits[at - trips])
            at = follow[at]
        if stops:
            path = [0, *(v["i"] for v in stops), 0]
            out.append({"stops": [v["id"] for v in stops],
                        "drive_min": sum(travel[a][b] for a, b in zip(path, path[1:]))})
    on = {v["id"]: v for v in visits if solver.value(v["on"])}
    return {"trips": out, "unserved": [c["id"] for c in customers if c["id"] not in on],
            "split": {k: solver.value(on[k]["boxes"]) for k in on if k + SECOND in on},
            "partial": {k: solver.value(on[k]["boxes"]) for k, p in partial.items() if solver.value(p)},
            "gap": solver.objective_value - solver.best_objective_bound}
