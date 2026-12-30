"""Stage 2: oven, cooling and packing schedule (CP-SAT, one-minute grid).

Which customers are on each trip, and in what order, is fixed by Stage 1. The
exact departure may still move inside the customers' windows, so it is decided
here together with the baking.

A load goes through four steps: loading (from "fill"), baking ("start" to "end")
and unloading (until "out"), all of which occupy its oven or deck, then cooling.
Loading and unloading also need a person at the ovens.
"""
from __future__ import annotations

import math
import os

from ortools.sat.python import cp_model

from .core import SECOND, parse_shift, parse_time
from .starter import earliest_plan, latest_times, starting_plan

# Objective weights, per minute or per item.
W_PACKER, W_STALE, W_AGE, W_LOAD, W_OPEN, W_ROUTE = 5000, 200, 1, 30, 5, 2


def solve_baking(jobs: list[dict], customers: dict[str, dict], travel: dict, products: list[dict],
                 families: list[dict], settings: dict, earliest_only: bool = False) -> dict | None:
    """Schedule with the fewest packers that keep every load inside its freshness limit.

    Tries 1, 2, ... packers, each from a quick starting plan. If no number of packers
    is enough, the schedule closest to the limits is used and the excess is reported.
    See _solve for the arguments and the meaning of None.
    """
    args = (jobs, customers, travel, products, families, settings)
    items = _simple_loads(jobs, products, families)
    if earliest_only:
        guess = earliest_plan(items, jobs, customers, travel, settings, int(settings["max_packers"]))
        return _solve(*args, earliest_only=True, guess=guess)
    trips = latest_times(jobs, customers, travel, settings)
    limit = {f["id"]: int(f["max_age_min"]) for f in families}
    best = None
    for n in range(1, int(settings["max_packers"]) + 1):
        loads = starting_plan(items, trips, settings, n, limit)
        if loads is None:
            continue
        found = _solve(*args, crew=n, guess=(trips, loads))
        if found and (best is None or found["late"] < best["late"]):
            best = found
        if best and not best["late"]:
            break
    return best or _solve(*args)


def _kinds(jobs: list[dict], products: list[dict], families: list[dict]) -> list[dict]:
    """What may share an oven load: all croissant flavors, but a single bread product."""
    out = []
    for f in families:
        mine = [p for p in products if p["family"] == f["id"] and any(j["products"].get(p["id"]) for j in jobs)]
        for group in ([mine] if f["oven"] == "croissant" else [[p] for p in mine]):
            if not group:
                continue
            need = {r: n for r, j in enumerate(jobs) if (n := sum(j["products"].get(p["id"], 0) for p in group))}
            step = math.gcd(int(f["units_per_box"]), *need.values())
            cap = int(f["units_per_load"])
            out.append(dict(id=group[0]["id"] if f["oven"] == "bread" else f["id"], f=f, products=group, need=need,
                            step=step, cap=cap - cap % step, cool=max(int(p["cool_min"]) for p in group)))
    return out


def _pack_minutes(units: int, f: dict, job: dict) -> int:
    """This share of the trip's box work, rounded up to a minute."""
    return -(-units * int(f["pack_sec"]) * job["boxes"][f["id"]] // (60 * job["units"][f["id"]]))


def _simple_loads(jobs, products, families) -> list[dict]:
    """Full loads per trip, for the starting plan."""
    out = []
    for r, job in enumerate(jobs):
        for k in _kinds(jobs, products, families):
            f, left = k["f"], k["need"].get(r, 0)
            while left:
                units = min(k["cap"], left)
                left -= units
                out.append(dict(kind=k["id"], family=f["id"], oven=f["oven"], trip=r, units=units, fill=int(f["fill_min"]),
                                bake=int(f["bake_min"]), empty=int(f["empty_min"]), cool=k["cool"],
                                pack=_pack_minutes(units, f, job), van_load=job["load_min"]))
    return out


def _solve(jobs, customers, travel, products, families, settings, earliest_only: bool = False,
           crew: int | None = None, guess: tuple | None = None) -> dict | None:
    """jobs: trips, in order for each vehicle, then optionally one car pickup with a fixed 'depart'.

    Returns None when no schedule meets every window (or none was found in time).
    With earliest_only, windows are ignored and departures are made as early as
    the bakery can manage: that is the feedback for Stage 1.

    crew fixes the number of packers. guess is a starting plan: (trip times, loads).
    """
    m = cp_model.CpModel()
    buffer = int(settings["buffer_min"])
    starts = {"bread": parse_shift(settings["bread_start"]),
              "croissant": parse_shift(settings["croissant_start"])}
    lo = min(starts.values())
    hi = parse_time(settings["last_return"]) + (1440 if earliest_only else 0)
    first = parse_shift(settings["first_departure"])
    obj = []

    # ---- trips -------------------------------------------------------------
    depart, back, arrive = [], [], []
    prev_back: dict[str, object] = {}
    arrives: dict[str, object] = {}
    for r, job in enumerate(jobs):
        if job["kind"] == "car":
            depart.append(m.new_constant(job["depart"]))
            back.append(None); arrive.append([])
            continue
        d = m.new_int_var(max(first, lo), hi, f"depart{r}")
        if job["vehicle"] in prev_back:
            m.add(d >= prev_back[job["vehicle"]] + job["load_min"])
        t, here, times = d, "base", []
        for cid in job["stops"]:
            c, a = customers[cid], m.new_int_var(lo, hi, f"arrive_{cid}")
            m.add(a >= t + travel[here, cid])
            if not earliest_only:
                m.add(a >= parse_time(c["window_open"]))
                m.add(a + int(c["service_min"]) <= parse_time(c["window_close"]) - buffer)
            times.append(a)
            arrives[cid] = a
            t, here = a + int(c["service_min"]), cid
        e = m.new_int_var(lo, hi, f"back{r}")
        m.add(e == t + travel[here, "base"])
        depart.append(d); back.append(e); arrive.append(times)
        prev_back[job["vehicle"]] = e
        obj += [W_ROUTE * (e - d), -d]      # little waiting on the road; leave late

    for cid, a in arrives.items():          # the second part of a split order never comes first
        if cid + SECOND in arrives and not earliest_only:
            m.add(arrives[cid + SECOND] >= a + int(customers[cid]["service_min"]))

    # ---- oven loads ----------------------------------------------------------
    packers = m.new_int_var(1, int(settings["max_packers"]), "packers")
    obj.append(W_PACKER * packers)
    if crew:
        m.add(packers == crew)
    loads, pack_iv, over = [], [], []
    for kind in _kinds(jobs, products, families):
        f, need, step, cap = kind["f"], kind["need"], kind["step"], kind["cap"]
        n = sum(math.ceil(u / cap) for u in need.values())
        oven_open, fill, empty = starts[f["oven"]], int(f["fill_min"]), int(f["empty_min"])
        fam_loads = []
        for k in range(n):
            tag = f"{kind['id']}{k}"
            on = m.new_bool_var(f"on_{tag}")
            s = m.new_int_var(oven_open, hi, f"s_{tag}")      # loading starts
            e = m.new_int_var(oven_open, hi, f"e_{tag}")      # baking ends
            alloc = {}
            for r, units in need.items():
                q = m.new_int_var(0, min(cap, units) // step, f"q_{tag}_{r}")
                z = m.new_bool_var(f"z_{tag}_{r}")
                m.add(q >= 1).only_enforce_if(z)
                m.add(q == 0).only_enforce_if(~z)
                m.add_implication(z, on)
                # packing: duration is the exact share of box work, rounded up to a minute
                work, den = step * int(f["pack_sec"]) * jobs[r]["boxes"][f["id"]], 60 * jobs[r]["units"][f["id"]]
                dur = m.new_int_var(0, math.ceil(min(cap, units) // step * work / den), f"d_{tag}_{r}")
                m.add(den * dur >= work * q)
                m.add(den * dur <= work * q + den - 1)
                ps, pe = m.new_int_var(lo, hi, f"ps_{tag}_{r}"), m.new_int_var(lo, hi, f"pe_{tag}_{r}")
                pack_iv.append(m.new_optional_interval_var(ps, dur, pe, z, f"pack_{tag}_{r}"))
                m.add(ps >= e + empty + kind["cool"]).only_enforce_if(z)
                m.add(pe <= depart[r] - jobs[r]["load_min"]).only_enforce_if(z)
                age = m.new_int_var(0, hi - lo, f"age_{tag}_{r}")
                m.add(age >= depart[r] - e).only_enforce_if(z)
                stale = m.new_int_var(0, hi - lo, f"stale_{tag}_{r}")
                m.add(stale >= age - int(f["max_age_min"]))
                over.append(stale)
                obj += [W_AGE * age, W_STALE * stale]
                alloc[r] = (q, z, ps, pe, dur)
            m.add_bool_or([a[1] for a in alloc.values()]).only_enforce_if(on)
            m.add(step * sum(a[0] for a in alloc.values()) <= cap)
            obj.append(W_LOAD * on)
            fam_loads.append(dict(kind=kind, f=f, fill=fill, empty=empty, on=on, s=s, e=e, alloc=alloc, step=step, tag=tag))
        for r, units in need.items():
            m.add(step * sum(x["alloc"][r][0] for x in fam_loads) == units)
        for a, b in zip(fam_loads, fam_loads[1:]):
            m.add(a["on"] >= b["on"])
            m.add(a["s"] <= b["s"])
        loads += fam_loads
    m.add_cumulative(pack_iv, [1] * len(pack_iv), packers)

    # The people at the ovens load or unload one deck or oven at a time.
    hands = []
    for x in loads:
        hands.append(m.new_optional_fixed_size_interval_var(x["s"], x["fill"], x["on"], "fill" + x["tag"]))
        hands.append(m.new_optional_fixed_size_interval_var(x["e"], x["empty"], x["on"], "empty" + x["tag"]))
    m.add_cumulative(hands, [1] * len(hands), int(settings["bakers"]))

    # Croissant ovens: whole batches, never opened part-way.
    ivs = []
    for x in loads:
        if x["f"]["oven"] == "croissant":
            bake = x["fill"] + int(x["f"]["bake_min"])
            m.add(x["e"] == x["s"] + bake).only_enforce_if(x["on"])
            ivs.append(m.new_optional_fixed_size_interval_var(x["s"], bake + x["empty"], x["on"], "c" + x["tag"]))
    m.add_cumulative(ivs, [1] * len(ivs), int(settings["croissant_ovens"]))

    # Bread oven: an ordered list of door openings. Loading starts at opening A
    # and unloading at opening B; every opening in between adds door_min minutes.
    bread = [x for x in loads if x["f"]["oven"] == "bread"]
    n_ev, levels, pen = 2 * len(bread), int(settings["bread_levels"]), int(settings["door_min"])
    if bread:
        T = [m.new_int_var(starts["bread"], hi + n_ev, f"T{i}") for i in range(n_ev)]
        used = [m.new_bool_var(f"used{i}") for i in range(n_ev)]
        for a, b in zip(T, T[1:]):
            m.add(b >= a + 1)
        for a, b in zip(used, used[1:]):
            m.add(a >= b)
        ivs = []
        for x in bread:
            x["st"] = [m.new_bool_var("") for _ in T]
            x["en"] = [m.new_bool_var("") for _ in T]
            m.add(sum(x["st"]) == x["on"]); m.add(sum(x["en"]) == x["on"])
            for i, t in enumerate(T):
                m.add(x["s"] == t).only_enforce_if(x["st"][i])
                m.add(x["e"] == t).only_enforce_if(x["en"][i])
                m.add_implication(x["st"][i], used[i]); m.add_implication(x["en"][i], used[i])
            between = sum(i * (b - a) for i, (a, b) in enumerate(zip(x["st"], x["en"])))
            bake = x["fill"] + int(x["f"]["bake_min"])
            m.add(x["e"] == x["s"] + bake + pen * (between - 1)).only_enforce_if(x["on"])
            size = m.new_int_var(bake + x["empty"], bake + x["empty"] + pen * n_ev, "")
            ivs.append(m.new_optional_interval_var(x["s"], size, x["e"] + x["empty"], x["on"], "b" + x["tag"]))
        for i in range(n_ev):
            m.add_bool_or([x[k][i] for x in bread for k in ("st", "en")]).only_enforce_if(used[i])
            m.add(sum(x["st"][j] - x["en"][j] for x in bread for j in range(i + 1)) <= levels)
        m.add_cumulative(ivs, [1] * len(ivs), levels)
        obj.append(W_OPEN * sum(used))

    if earliest_only:
        m.minimize(sum(depart[r] for r, j in enumerate(jobs) if j["kind"] == "van"))
    else:
        m.minimize(sum(obj))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(settings["bake_seconds"])
    solver.parameters.num_workers = int(os.getenv("SOLVER_WORKERS", "8"))
    solver.parameters.relative_gap_limit = 0.002
    solver.parameters.random_seed = 1
    if guess:
        _hint_guess(m, guess, depart, back, arrive, loads, bread, T if bread else [], used if bread else [])
    status = solver.solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    val = solver.value

    # ---- read the solution ----------------------------------------------------
    out_loads, packs = [], []
    left = [dict(j["products"]) for j in jobs]
    chosen = sorted((x for x in loads if val(x["on"])), key=lambda x: (val(x["s"]), x["tag"]))
    for i, x in enumerate(chosen, 1):
        f, contents = x["f"], {}
        rec = dict(id=i, family=f["id"], oven=f["oven"], fill=val(x["s"]), start=val(x["s"]) + x["fill"],
                   end=val(x["e"]), out=val(x["e"]) + x["empty"], units=0, trips={})
        for r, (q, z, ps, pe, _) in x["alloc"].items():
            if not val(z):
                continue
            units = val(q) * x["step"]
            rec["units"] += units
            rec["trips"][str(r)] = units
            packs.append(dict(load=i, trip=r, family=f["id"], units=units, start=val(ps), end=val(pe)))
            todo, mine = units, {}
            for p in x["kind"]["products"]:         # which products fill this share
                if todo:
                    take = min(todo, left[r].get(p["id"], 0))
                    if take:
                        left[r][p["id"]] -= take
                        contents[p["id"]] = contents.get(p["id"], 0) + take
                        mine[p["id"]] = take
                        todo -= take
            packs[-1]["products"] = mine
        rec["products"] = contents
        out_loads.append(rec)
    for oven in ("croissant", "bread"):
        _assign([x for x in out_loads if x["oven"] == oven], "slot", "fill", "out")
    hands = [dict(load=x["id"], what=what, start=x[a], end=x[b]) for x in out_loads
             for what, a, b in (("load", "fill", "start"), ("unload", "end", "out")) if x[b] > x[a]]
    _assign(hands, "baker")
    packs.sort(key=lambda p: (p["start"], p["load"]))
    _assign(packs, "packer")
    return {
        "loads": out_loads, "packs": packs, "hands": sorted(hands, key=lambda h: h["start"]), "packers": max(p["packer"] for p in packs),
        "late": sum(val(x) for x in over),
        "trips": [dict(depart=val(depart[r]), back=None if back[r] is None else val(back[r]),
                       arrive=[val(a) for a in arrive[r]]) for r in range(len(jobs))],
        "openings": sorted({t for x in out_loads if x["oven"] == "bread" for t in (x["fill"], x["end"])}),
        "optimal": status == cp_model.OPTIMAL,
        "gap": abs(solver.objective_value - solver.best_objective_bound),
    }


def _hint_guess(m, guess, depart, back, arrive, loads, bread, T, used) -> None:
    """Pass a starting plan to the solver."""
    trips, planned = guess
    for r, (d, arrivals, home) in enumerate(trips):
        if home is None:            # the car: its time is already fixed
            continue
        m.add_hint(depart[r], d)
        m.add_hint(back[r], home)
        for var, a in zip(arrive[r], arrivals):
            m.add_hint(var, a)
    times = sorted({t for p in planned if p["oven"] == "bread" for t in (p["a"], p["e"])})
    for i, t in enumerate(T):
        m.add_hint(t, times[i] if i < len(times) else times[-1] + 1 + i - len(times))
        m.add_hint(used[i], i < len(times))
    for kind in dict.fromkeys(x["kind"]["id"] for x in loads):
        slots = [x for x in loads if x["kind"]["id"] == kind]
        mine = sorted((p for p in planned if p["kind"] == kind), key=lambda p: p["a"])
        for x, p in zip(slots, mine, strict=True):
            m.add_hint(x["on"], 1); m.add_hint(x["s"], p["a"]); m.add_hint(x["e"], p["e"])
            for r, (q, z, ps, pe, dur) in x["alloc"].items():
                here = r == p["trip"]
                m.add_hint(q, p["units"] // x["step"] if here else 0)
                m.add_hint(z, here)
                if here:
                    m.add_hint(ps, p["ps"]); m.add_hint(pe, p["pe"]); m.add_hint(dur, p["pack"])
            if "st" in x:
                for i in range(len(T)):
                    m.add_hint(x["st"][i], i < len(times) and times[i] == p["a"])
                    m.add_hint(x["en"][i], i < len(times) and times[i] == p["e"])


def _assign(items: list[dict], key: str, start: str = "start", end: str = "end") -> None:
    """Give each interval the first free oven, deck, packer or baker."""
    free_at: list[int] = []
    for it in sorted(items, key=lambda x: (x[start], x[end])):
        for i, t in enumerate(free_at):
            if t <= it[start]:
                free_at[i] = it[end]; it[key] = i + 1
                break
        else:
            free_at.append(it[end]); it[key] = len(free_at)
