"""How much more could the bakery make, pack and deliver to its current customers?

A day's orders are scaled up until no complete schedule can be found. Every size
that counts as possible has one: routes from Stage 1, and an oven and packing
schedule from the simulator in starter.py that meets every delivery window and
freshness limit. The full planner may squeeze in a little more, so results are
"at least" this much.

Routes come first: a library of stop orders that meet every window. All set-ups are
then judged against the same library, so a difference between two set-ups comes from
the equipment and not from a luckier route.
"""
from __future__ import annotations

from typing import Callable

from .baking import _simple_loads
from .core import PlanError, build_demand, least_first_boxes
from .planner import _deliveries, _jobs
from .routing import solve_routes
from .starter import latest_times, starting_plan

STEP = 5             # growth is tested in steps of 5%
TOP = 300            # and up to three times today's orders
LOOK_AHEAD = 30      # sizes to try beyond the first failure
PLENTY = 40          # "as many as needed", to look at one stage by itself
ROUTE_WORK = 0.3     # solver effort per route search; fixed effort makes runs repeatable
LATE = (0, 10, 40)       # look for short routes, and for routes that give the bakery more time
KNOBS = ("max_packers", "bakers", "croissant_ovens", "bread_levels")       # and settings["vehicles"]

STAGES = {
    "croissant_ovens": "Croissant ovens",
    "bread_levels": "Bread decks",
    "bakers": "People loading the ovens",
    "max_packers": "Packers",
    "van": "Vehicles",
}


class CapacityTest:
    def __init__(self, inputs: dict, matrix: dict, progress: Callable[[str], None] = lambda _: None):
        self.inputs, self.matrix, self.progress = inputs, matrix, progress
        self.settings = inputs["settings"]
        self.fam = {p["id"]: p["family"] for p in inputs["products"]}
        self.box = {f["id"]: int(f["units_per_box"]) for f in inputs["families"]}
        self.libraries: dict = {}       # van set-up -> (stop orders, largest growth the van can deliver)
        self.tried: dict = {}
        self.memo: dict = {}
        if not self._demand({}):
            raise PlanError("There are no orders for this day.")

    # ---- one trial ---------------------------------------------------------------
    def _orders(self, growth: dict[str, int]) -> list[dict]:
        """Orders scaled per family (in percent), rounded to half boxes."""
        out = []
        for o in self.inputs["orders"]:
            pct = growth.get(self.fam[o["product_id"]], 100)
            q = o["quantity"]
            if pct != 100 and q > 0:
                half = max(1, self.box[self.fam[o["product_id"]]] // 2)
                q = max(1, round(q * pct / 100 / half)) * half
            out.append({**o, "quantity": q})
        return out

    def _demand(self, growth: dict[str, int]) -> dict:
        i = self.inputs
        return build_demand(i["customers"], self._orders(growth), i["products"], i["families"])

    def _bake(self, jobs, people, drive, settings) -> bool:
        """Can these trips be baked and packed in time, within the freshness limits?"""
        i = self.inputs
        limit = {f["id"]: int(f["max_age_min"]) for f in i["families"]}
        trips = latest_times(jobs, people, drive, settings)
        loads = starting_plan(_simple_loads(jobs, i["products"], i["families"]), trips, settings,
                              int(settings["max_packers"]), limit, first_fit=True)
        return bool(loads) and all(trips[x["trip"]][0] - x["e"] <= limit[x["family"]] for x in loads)

    def works(self, growth: dict[str, int], settings: dict, van_limit: bool = True) -> bool:
        """Is there a complete schedule for orders of this size? Without van_limit, any load fits the van."""
        key = (tuple(sorted(growth.items())), set_up_key(settings), van_limit)
        if key not in self.memo:
            self.memo[key] = self._works(growth, settings, van_limit)
        return self.memo[key]

    def _works(self, growth, settings, van_limit) -> bool:
        demand = self._demand(growth)
        people = {c["id"]: c for c in self.inputs["customers"] if c["id"] in demand}
        if van_limit and self._over(demand, settings):
            return False
        fitting = [t for t in self.library(settings)[0] if not van_limit or self._fits(t, demand, settings)]
        for trips in fitting:
            if self._bake(_jobs({"trips": trips}, [], demand, settings), people, self.matrix, settings):
                return True
        for late in LATE if van_limit and not fitting else ():
            found = self._route(growth, demand, settings, late)
            if found:
                everyone, parts, drive = _deliveries(found, list(people.values()), demand, self.matrix,
                                                     {**self.inputs, "settings": settings})
                if self._bake(_jobs(found, [], parts, settings), everyone, drive, settings):
                    return True
        return False

    @staticmethod
    def _over(demand, settings) -> bool:
        return sum(d["total_boxes"] for d in demand.values()) > sum(int(v["capacity"]) * int(v["max_trips"])
                                                                     for v in settings["vehicles"])

    @staticmethod
    def _fits(trips, demand, settings) -> bool:
        cap = {v["id"]: int(v["capacity"]) for v in settings["vehicles"]}
        return all(sum(demand[c]["total_boxes"] for c in t["stops"]) <= cap[t["vehicle"]] for t in trips)

    # ---- routes ------------------------------------------------------------------
    def library(self, settings: dict) -> tuple[list, int]:
        """Stop orders for this fleet, and how far the vehicles alone let all orders grow."""
        key = fleet_key(settings)
        if key in self.libraries:
            return self.libraries[key]
        # stop orders found for a smaller fleet stay valid for a larger one
        smaller = [v for k, v in self.libraries.items() if _fleet_covers(key, k)]
        known = [t for lib, _ in smaller for t in lib]

        def ok(pct):
            growth = {f: pct for f in self.box}
            demand = self._demand(growth)
            if self._over(demand, settings):
                return False
            if any(self._fits(t, demand, settings) for t in known):
                return True
            self.progress(f"Finding routes for {pct}% of the orders with {len(key)} vehicle{'s' * (len(key) > 1)}")
            some = False
            for late in LATE:
                found = self._route(growth, demand, settings, late)
                some = some or found is not None
                if found and not found["split"]:
                    known.append(found["trips"])
            return some

        best = self._largest(ok, max((n for _, n in smaller), default=0), look_ahead=0)
        self.libraries[key] = (known, best)
        return self.libraries[key]

    def _route(self, growth, demand, settings, late: int) -> dict | None:
        """Routes that miss nobody. Remembered, since ovens and staff do not change them."""
        key = (tuple(sorted(growth.items())), fleet_key(settings), late)
        if key not in self.tried:
            customers = [c for c in self.inputs["customers"] if c["id"] in demand]
            keys = ["base"] + [c["id"] for c in customers]
            travel = [[0 if a == b else self.matrix[a, b] for b in keys] for a in keys]
            least = {c["id"]: least_first_boxes(demand[c["id"]], self.inputs["products"], self.inputs["families"])
                     for c in customers if c["can_split"]}
            try:
                r = solve_routes(customers, demand, travel, {**settings, "allow_partial": False}, None, least, late, ROUTE_WORK)
            except PlanError:
                r = None
            self.tried[key] = None if r is None or r["unserved"] else r
        return self.tried[key]

    # ---- searches ------------------------------------------------------------------
    @staticmethod
    def _largest(ok: Callable[[int], bool], known: int = 0, look_ahead: int = LOOK_AHEAD) -> int:
        """Largest percentage that works; 0 if today's orders do not. known already worked."""
        if known < 100 and not ok(100):
            return 0
        good, step = max(known, 100), 4 * STEP
        while good + step <= TOP and ok(good + step):       # stride up
            good += step
            step *= 2
        bad = min(good + step, TOP + STEP)
        while bad - good > STEP:                            # halve the gap
            mid = (good + bad) // 2 // STEP * STEP
            if ok(mid):
                good = mid
            else:
                bad = mid
        # The simulator can miss one size and manage a larger one, so look a bit further.
        ahead = good + STEP
        while ahead <= min(TOP, good + look_ahead):
            if ok(ahead):
                good = ahead
            ahead += STEP
        return good

    def most(self, settings: dict, only: str | None = None, van_limit: bool = True, known: int = 0) -> int:
        """Largest percentage of today's orders that works, for all products or only one family.

        known is a size that already worked with the same or less equipment.
        """
        return self._largest(lambda pct: self.works({only: pct} if only else {f: pct for f in self.box},
                                                    settings, van_limit), known)

    def stage_limits(self, settings: dict, known: dict | None = None) -> dict[str, int]:
        """What each stage could handle if every other stage had plenty."""
        out = {}
        for stage, name in STAGES.items():
            self.progress(f"Checking one stage alone: {name.lower()}")
            at_least = (known or {}).get(stage, 0)
            if stage == "van":
                out[stage] = self.library(settings)[1]
                continue
            free = {**settings, **{k: max(PLENTY, int(settings[k])) for k in STAGES if k not in ("van", stage)}}
            out[stage] = self.most(free, van_limit=False, known=at_least)
        return out

    def pieces(self, growth: dict[str, int]) -> dict[str, int]:
        """Pieces per product at this size."""
        out: dict[str, int] = {}
        for d in self._demand(growth).values():
            for p, q in d["products"].items():
                out[p] = out.get(p, 0) + q
        return out

    def boxes(self, growth: dict[str, int]) -> int:
        return sum(d["total_boxes"] for d in self._demand(growth).values())

    def all_boxes(self, pct: int) -> int:
        return self.boxes({f: pct for f in self.box})

    def packers_needed(self, pct: int, settings: dict) -> int | None:
        if not pct:
            return None
        growth = {f: pct for f in self.box}
        for n in range(1, int(settings["max_packers"])):
            if self.works(growth, {**settings, "max_packers": n}):
                return n
        return int(settings["max_packers"])

    def run(self, settings: dict, label: str, known: dict | None = None) -> dict:
        """Everything the page shows for one set-up. known: results of a set-up with no more equipment."""
        known = known or {"all": 0, "make": 0, "only": {}, "stages": {}}
        self.library(settings)
        self.progress(f"{label}: growing all products together")
        every = self.most(settings, known=known["all"])
        self.progress(f"{label}: baking and packing without the vehicle limit")
        make = self.most(settings, van_limit=False, known=max(known["make"], every))
        only = {}
        present = {self.fam[p] for p in self.pieces({})}
        for f in self.inputs["families"]:
            if f["id"] in present:
                self.progress(f"{label}: growing only {f['name'].lower()}")
                only[f["id"]] = self.most(settings, only=f["id"], known=max(every, known["only"].get(f["id"], 0)))
        stages = self.stage_limits(settings, known["stages"])
        return {"all": every, "make": make, "only": only, "stages": stages,
                "packers": self.packers_needed(every, settings)}

    def one_more(self, settings: dict, now: dict, spare: list[dict]) -> list[dict]:
        """What one more of each resource adds, one at a time. spare: vehicles not used in this set-up."""
        def plus(*keys):
            return {**settings, **{k: int(settings[k]) + 1 for k in keys}}

        fleet = settings["vehicles"]
        options = [("One more packer", plus("max_packers")), ("One more person loading the ovens", plus("bakers")),
                   ("One more croissant oven", plus("croissant_ovens")), ("One more bread deck", plus("bread_levels")),
                   ("One more croissant oven and person loading", plus("croissant_ovens", "bakers"))]
        for v in fleet:
            longer = [{**w, "max_trips": int(w["max_trips"]) + 1} if w["id"] == v["id"] else w for w in fleet]
            options.append((f"One more trip for: {v['name']}", {**settings, "vehicles": longer}))
        for v in spare:
            options.append((f"Add vehicle: {v['name']}", {**settings, "vehicles": [*fleet, v]}))
        out = []
        for name, more in options:
            self.progress(f"Trying: {name[0].lower()}{name[1:]}")
            every = self.most(more, known=now["all"])
            out.append(dict(name=name, all=every,
                            make=self.most(more, van_limit=False, known=max(now["make"], every))))
        return out


def fleet_key(settings: dict) -> tuple:
    return tuple(sorted((v["id"], int(v["capacity"]), int(v["max_trips"]), int(v["load_min"])) for v in settings["vehicles"]))


def set_up_key(settings: dict) -> tuple:
    return (*(int(settings[k]) for k in KNOBS), fleet_key(settings))


def _fleet_covers(big: tuple, small: tuple) -> bool:
    """Every vehicle of the small fleet is in the big one, with at least the same size and trips."""
    have = {v[0]: v for v in big}
    return all(i in have and have[i][1] >= cap and have[i][2] >= trips and have[i][3] <= load
               for i, cap, trips, load in small)


def more_or_equal(new: dict, old: dict) -> bool:
    """Does this set-up have at least as much of everything?"""
    return all(new[k] >= old[k] for k in KNOBS) and _fleet_covers(fleet_key(new), fleet_key(old))
