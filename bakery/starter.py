"""A quick, valid schedule to start the Stage 2 solver from.

The ovens are simulated minute by minute, because loading one bread deck opens the
door and lengthens the bakes in the others. A load is only started when everyone's
later unloading still fits the people at the ovens. Each trip's baking is then
moved as late as it can go.
"""
from __future__ import annotations

from .core import DAY, parse_shift, parse_time


def latest_times(jobs: list[dict], customers: dict, travel: dict, settings: dict) -> list[tuple[int, list[int], int | None]]:
    """(departure, arrivals, return) per trip, as late as the windows allow."""
    buffer, load = int(settings["buffer_min"]), int(settings["load_min"])
    limit, out = parse_time(settings["last_return"]), []
    for job in reversed(jobs):
        if job["kind"] == "car":
            out.append((job["depart"], [], None))
            continue
        t, nxt = limit, "base"
        for cid in reversed(job["stops"]):
            service = int(customers[cid]["service_min"])
            t = min(t - travel[cid, nxt] - service, parse_time(customers[cid]["window_close"]) - buffer - service)
            nxt = cid
        depart = t - travel["base", nxt]
        out.append((depart, *_drive(job, depart, customers, travel, windows=True)))
        limit = depart - load
    return out[::-1]


def _drive(job, depart, customers, travel, windows: bool) -> tuple[list[int], int]:
    now, here, arrivals = depart, "base", []
    for cid in job["stops"]:
        now += travel[here, cid]
        if windows:
            now = max(now, parse_time(customers[cid]["window_open"]))
        arrivals.append(now)
        now, here = now + int(customers[cid]["service_min"]), cid
    return arrivals, now + travel[here, "base"]


def _run_ovens(items: list[dict], release: dict, settings: dict, croissants_first: bool,
               stop: int | None = None) -> list[dict] | None:
    """Start every load as early as possible after the release time of its (trip, oven type)."""
    slots = {"croissant": int(settings["croissant_ovens"]), "bread": int(settings["bread_levels"])}
    opens = {"croissant": parse_shift(settings["croissant_start"]), "bread": parse_shift(settings["bread_start"])}
    people, pen = int(settings["bakers"]), int(settings["door_min"])
    queues = {o: [x for x in items if x["oven"] == o] for o in slots}
    order = ["croissant", "bread"] if croissants_first else ["bread", "croissant"]
    done: list[dict] = []
    active: list[dict] = []
    t = min(opens.values())
    if stop is None:
        stop = parse_time(settings["last_return"]) + DAY

    def settle(now: list[dict], t: int) -> list[dict]:
        """Play the unloadings after minute t forward; each one at the bread oven opens its door."""
        now = [dict(x) for x in now]
        rest, last = sorted(now, key=lambda x: x["e"]), None
        while rest:
            x = min(rest, key=lambda x: x["e"])
            rest.remove(x)
            if x["oven"] == "bread" and x["e"] > t and x["e"] != last:
                last = x["e"]
                for y in rest:
                    if y["oven"] == "bread" and y["a"] < last < y["e"]:
                        y["e"] += pen
        return now

    def fits(now: list[dict]) -> bool:
        spans = [(x["a"], x["a"] + x["fill"]) for x in now] + [(x["e"], x["e"] + x["empty"]) for x in now]
        points = sorted([(a, 1) for a, b in spans if b > a] + [(b, -1) for a, b in spans if b > a])
        busy = 0
        for _, d in points:
            busy += d
            if busy > people:
                return False
        return True

    final: list[dict] = []          # `active` with its true end times, if nothing else starts
    while any(queues.values()):
        if t > stop:
            return None
        gone = [i for i, y in enumerate(final) if y["e"] + y["empty"] <= t]
        if gone:
            done += [final[i] for i in gone]
            active = [x for i, x in enumerate(active) if i not in gone]
            final = [x for i, x in enumerate(final) if i not in gone]
        started = False
        for oven in order:
            q = queues[oven]
            if not q or t < max(opens[oven], release.get((q[0]["trip"], oven), -DAY)):
                continue
            if sum(x["oven"] == oven for x in final) >= slots[oven]:
                continue
            trial = active
            if oven == "bread" and not any(x["oven"] == "bread" and x["a"] == t for x in active):
                trial = _open_door(active, t, pen)
            trial = trial + [{**q[0], "a": t, "e": t + q[0]["fill"] + q[0]["bake"]}]
            after = settle(trial, t)
            if fits(after):
                active, final = trial, after
                q.pop(0)
                started = True
                break
        if not started:
            t += 1
            if any(x["oven"] == "bread" and x["e"] == t for x in active):
                active = _open_door(active, t, pen)
    return done + final


def _open_door(active: list[dict], t: int, pen: int) -> list[dict]:
    return [{**x, "e": x["e"] + pen} if x["oven"] == "bread" and x["a"] < t < x["e"] else dict(x) for x in active]


def _pack(loads: list[dict], packers: int) -> list[int]:
    """Pack in trip order as loads cool. Sets ps and pe; returns when each trip is packed."""
    free, ready = [-DAY] * packers, {}
    for x in sorted(loads, key=lambda x: (x["trip"], x["e"] + x["empty"] + x["cool"])):
        n = min(range(packers), key=lambda i: free[i])
        x["ps"] = max(free[n], x["e"] + x["empty"] + x["cool"])
        x["pe"] = free[n] = x["ps"] + x["pack"]
        ready[x["trip"]] = max(ready.get(x["trip"], -DAY), x["pe"])
    return ready


def starting_plan(items, trips, settings, packers: int, limit: dict | None = None,
                  first_fit: bool = False) -> list[dict] | None:
    """Latest simple schedule that meets these departures, or None.

    With a freshness limit per family, a schedule within the limits is preferred.
    first_fit returns the first schedule within the limits instead of the latest one.
    """
    load = int(settings["load_min"])
    open_at = min(parse_shift(settings["croissant_start"]), parse_shift(settings["bread_start"]))
    best = None
    last = max(t[0] for t in trips)

    def fresh(loads):
        return all(trips[x["trip"]][0] - x["e"] <= limit[x["family"]] for x in loads)

    for croissants_first in (True, False):
        def attempt(release):
            loads = _run_ovens(items, release, settings, croissants_first, last)
            if loads is None:
                return None
            ready = _pack(loads, packers)
            return loads if all(at <= trips[r][0] - load for r, at in ready.items()) else None

        release = {}
        loads = attempt(release)
        if loads is None:
            continue
        if first_fit and fresh(loads):
            return loads
        # Push each trip's bread, then its croissants, as late as they still work.
        for key in sorted({(x["trip"], x["oven"]) for x in items}, key=lambda k: (-k[0], k[1])):
            good, bad = open_at, trips[key[0]][0]
            while bad - good > 5:           # latest release that still works
                at = (good + bad) // 2
                later = attempt({**release, key: at})
                if later:
                    good, loads = at, later
                    if first_fit and fresh(loads):
                        return loads
                else:
                    bad = at
            release[key] = good
        ages = [(trips[x["trip"]][0] - x["e"], x["family"]) for x in loads]
        cost = sum(a for a, _ in ages) + 200 * sum(max(0, a - limit[f]) for a, f in ages if limit)
        if best is None or cost < best[0]:
            best = (cost, loads)
    return best and best[1]


def earliest_plan(items, jobs, customers, travel, settings, packers: int) -> tuple[list, list[dict]] | None:
    """Bake from opening time and leave as soon as each trip is packed."""
    load, now = int(settings["load_min"]), parse_shift(settings["first_departure"])
    loads = _run_ovens(items, {}, settings, True)
    if loads is None:
        return None
    ready, trips = _pack(loads, packers), []
    for r, job in enumerate(jobs):
        if job["kind"] == "car":
            trips.append((job["depart"], [], None))
            continue
        depart = max(now, ready[r] + load)
        arrivals, home = _drive(job, depart, customers, travel, windows=False)
        trips.append((depart, arrivals, home))
        now = home + load
    return trips, loads
