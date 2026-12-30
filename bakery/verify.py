"""Independent check of a finished plan.

Shares no code with the solvers: it replays the plan against the bakery rules
and returns a list of problems. An empty list means the plan holds.
"""
from __future__ import annotations

import math
from collections import Counter

from .core import CAR_LOAD_MIN, parse_shift, parse_time


def _peak(spans: list[tuple[int, int]]) -> int:
    points = sorted([(a, 1) for a, b in spans if b > a] + [(b, -1) for a, b in spans if b > a])
    now = top = 0
    for _, d in points:
        now += d
        top = max(top, now)
    return top


def _loading(job: dict, fleet: dict) -> int:
    return CAR_LOAD_MIN if job["kind"] == "car" else fleet[job["vehicle"]]["load_min"]


def verify_plan(plan: dict) -> list[str]:
    bad: list[str] = []
    inp, bake, jobs = plan["inputs"], plan["bake"], plan["jobs"]
    s = inp["settings"]
    cust = {c["id"]: c for c in inp["customers"]}
    stop = {c["id"]: c for c in plan["deliveries"]}
    carried = {c: plan["demand"][c]["products"] for j in jobs for c in j["stops"]}
    fam = {f["id"]: f for f in inp["families"]}
    prod = {p["id"]: p for p in inp["products"]}
    travel = {(a, b): t for a, b, t in plan["matrix"]}
    ordered = {o["customer_id"] for o in inp["orders"] if o["quantity"] > 0 and cust.get(o["customer_id"], {}).get("active")}

    # every ordering customer appears exactly once: on a trip, in the car, or flagged
    seen = Counter(c for j in jobs for c in j["stops"])
    dropped = {f["customer"] for f in plan["flags"] if not f["car"]}
    trip_of = {c: r for r, j in enumerate(jobs) for c in j["stops"]}
    for c in ordered:
        if seen[c] + (c in dropped) != 1:
            bad.append(f"{cust[c]['name']} is planned {seen[c]} times")
        if c not in seen:
            continue
        want = Counter()
        for o in inp["orders"]:
            if o["customer_id"] == c and o["quantity"] > 0:
                want[o["product_id"]] += o["quantity"]
        two, rest = c + "#2", c + "#x"
        if Counter(carried[c]) + Counter(carried.get(two, {})) + Counter(carried.get(rest, {})) != want:
            bad.append(f"{cust[c]['name']} does not get what was ordered")
        if rest in seen:
            job, flag = jobs[trip_of[rest]], [f for f in plan["flags"] if f["customer"] == rest]
            if not cust[c]["can_split"] or not s["allow_partial"] or two in seen or seen[rest] != 1:
                bad.append(f"{cust[c]['name']} does not accept this partial delivery")
            if job["kind"] != "car" or len(flag) != 1 or bake["trips"][trip_of[rest]]["depart"] > flag[0]["latest_leave"]:
                bad.append(f"{cust[c]['name']} has a rest that is not flagged or not ready in time")
        if two in seen:
            if not cust[c]["can_split"] or seen[two] != 1:
                bad.append(f"{cust[c]['name']} does not accept this split")
            if trip_of[two] == trip_of[c]:
                bad.append(f"{cust[c]['name']} gets both deliveries on one trip")
        if any(2 * carried[c].get(p, 0) < q for p, q in want.items()):
            bad.append(f"{cust[c]['name']} gets less than half of a product first")
        allowed = max(parse_time(cust[c]["window_close"]), parse_time(s["second_by"]))
        if parse_time(stop[c]["window_close"]) > parse_time(cust[c]["window_close"]) or (
                two in seen and parse_time(stop[two]["window_close"]) > allowed):
            bad.append(f"{cust[c]['name']} has a wrong delivery window")

    # vehicles
    fleet = {v["id"]: v for v in s["vehicles"]}
    free: dict[str, int] = {}
    made: Counter = Counter()
    arrived: dict[str, int] = {}
    for r, (j, t) in enumerate(zip(jobs, bake["trips"])):
        if j["kind"] == "car":
            continue
        van = fleet.get(j["vehicle"])
        if van is None:
            bad.append(f"Trip {r + 1} uses a vehicle that is not available")
            continue
        made[van["id"]] += 1
        arrived.update(zip(j["stops"], t["arrive"]))
        n = 0
        for c in j["stops"]:
            units = Counter()
            for p, q in carried[c].items():
                units[prod[p]["family"]] += q
            n += sum(math.ceil(u / fam[f]["units_per_box"]) for f, u in units.items())
        if n > van["capacity"]:
            bad.append(f"Trip {r + 1} carries {n} boxes")
        if t["depart"] < parse_shift(s["first_departure"]):
            bad.append(f"Trip {r + 1} leaves before vehicles may start")
        if van["id"] in free and t["depart"] < free[van["id"]] + van["load_min"]:
            bad.append(f"Trip {r + 1} leaves before the vehicle is reloaded")
        now, here = t["depart"], "base"
        if len(j["stops"]) != len(t["arrive"]):
            bad.append(f"Trip {r + 1} has {len(j['stops'])} stops but {len(t['arrive'])} arrival times")
        for c, a in zip(j["stops"], t["arrive"]):
            if a < now + travel[here, c]:
                bad.append(f"{stop[c]['name']} is reached faster than the drive allows")
            if a < parse_time(stop[c]["window_open"]) or a + stop[c]["service_min"] > parse_time(stop[c]["window_close"]):
                bad.append(f"{stop[c]['name']} is outside its delivery window")
            now, here = a + stop[c]["service_min"], c
        if t["back"] < now + travel.get((here, "base"), 0) or t["back"] > parse_time(s["last_return"]):
            bad.append(f"Trip {r + 1} has a wrong return time")
        free[van["id"]] = t["back"]

    for v, n in made.items():
        if n > fleet[v]["max_trips"]:
            bad.append(f"{fleet[v]['name']} makes {n} trips")
    for c, a in arrived.items():
        if c + "#2" in arrived and arrived[c + "#2"] < a + cust[c]["service_min"]:
            bad.append(f"{cust[c]['name']} gets the second delivery before the first")

    # ovens
    opens = {"bread": parse_shift(s["bread_start"]), "croissant": parse_shift(s["croissant_start"])}
    doors = {x for l in bake["loads"] if l["oven"] == "bread" for x in (l["fill"], l["end"])}
    for l in bake["loads"]:
        f = fam[l["family"]]
        need = f["bake_min"]
        if l["oven"] == "bread":
            need += s["door_min"] * sum(l["fill"] < d < l["end"] for d in doors)
        if l["end"] - l["start"] != need:
            bad.append(f"Load {l['id']} bakes {l['end'] - l['start']} min, should be {need}")
        if l["start"] - l["fill"] != f["fill_min"] or l["out"] - l["end"] != f["empty_min"]:
            bad.append(f"Load {l['id']} has a wrong loading or unloading time")
        if l["oven"] == "bread" and len(l["products"]) != 1:
            bad.append(f"Load {l['id']} mixes breads on one deck")
        if l["units"] > f["units_per_load"] or sum(l["products"].values()) != l["units"]:
            bad.append(f"Load {l['id']} has a wrong quantity")
        if l["fill"] < opens[l["oven"]]:
            bad.append(f"Load {l['id']} starts before its oven is available")
        if any(prod[p]["family"] != l["family"] for p in l["products"]):
            bad.append(f"Load {l['id']} mixes products that cannot bake together")
    for oven, limit in (("bread", s["bread_levels"]), ("croissant", s["croissant_ovens"])):
        if _peak([(l["fill"], l["out"]) for l in bake["loads"] if l["oven"] == oven]) > limit:
            bad.append(f"Too many {oven} loads at once")
    if _peak([x for l in bake["loads"] for x in ((l["fill"], l["start"]), (l["end"], l["out"]))]) > s["bakers"]:
        bad.append("Too many ovens are loaded or unloaded at once")

    # baked = ordered, per product
    baked, wanted = Counter(), Counter()
    for l in bake["loads"]:
        baked.update(l["products"])
    for o in inp["orders"]:
        if o["quantity"] > 0 and seen[o["customer_id"]]:
            wanted[o["product_id"]] += o["quantity"]
    if baked != wanted:
        bad.append(f"Baked quantities differ from orders: {dict(baked)} vs {dict(wanted)}")

    # cooling, packing
    load = {l["id"]: l for l in bake["loads"]}
    packed = Counter()
    for p in bake["packs"]:
        l = load[p["load"]]
        cool = max(prod[x]["cool_min"] for x in l["products"])
        if p["start"] < l["out"] + cool:
            bad.append(f"Load {l['id']} is packed before it has cooled")
        if p["end"] > bake["trips"][p["trip"]]["depart"] - _loading(jobs[p["trip"]], fleet):
            bad.append(f"Load {l['id']} is packed too late for trip {p['trip'] + 1}")
        boxes, units = jobs[p["trip"]]["boxes"][p["family"]], jobs[p["trip"]]["units"][p["family"]]
        if (p["end"] - p["start"]) * 60 < p["units"] / units * boxes * fam[p["family"]]["pack_sec"] - 1e-6:
            bad.append(f"Load {l['id']} is packed too quickly")
        packed[p["trip"], p["family"]] += p["units"]
    for r, j in enumerate(jobs):
        for f, u in j["units"].items():
            if packed[r, f] != u:
                bad.append(f"Trip {r + 1} has {packed[r, f]} of {u} {f} units packed")
    peak = _peak([(p["start"], p["end"]) for p in bake["packs"]])
    if peak > bake["packers"] or bake["packers"] > s["max_packers"]:
        bad.append(f"{peak} packers needed at once")
    return bad
