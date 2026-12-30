"""Shared defaults, time helpers and demand aggregation.

All plan times are whole minutes relative to midnight at the start of the
delivery day, so 7:00 PM the evening before is -300.
"""
from __future__ import annotations

import math

DAY = 1440
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

DEFAULT_SETTINGS = {
    "depot_name": "Cook Au Vin (base)",
    "depot_address": "2256 N Elston Ave, Chicago, IL",
    "depot_lat": 41.922651,
    "depot_lon": -87.67411,
    "first_departure": "00:00",
    "last_return": "12:00",
    "traffic": 1.3,
    "buffer_min": 10,
    "second_by": "10:00",
    "allow_partial": True,
    "bread_start": "19:00",
    "croissant_start": "19:00",
    "croissant_ovens": 2,
    "bread_levels": 4,
    "door_min": 1,
    "bakers": 1,
    "max_packers": 4,
    "car_after": "08:00",
    "car_max_drive": 15,
    "route_seconds": 10,
    "bake_seconds": 12,
}

# Vehicles the bakery owns. "usual" ones are available every day unless the day says otherwise.
# At plan time the chosen vehicles travel with the settings, as settings["vehicles"].
DEFAULT_VEHICLES = [
    dict(id="V1", name="Big van", capacity=160, load_min=10, max_trips=2, usual=1),
    dict(id="V2", name="Mini van", capacity=60, load_min=5, max_trips=2, usual=0),
]
CAR_LOAD_MIN = 10       # loading time for orders taken by car

# A "family" is what may share a box. Croissant flavors may also share an oven;
# a bread deck takes one product. fill_min and empty_min are loading and unloading.
DEFAULT_FAMILIES = [
    dict(id="croissant", name="Croissants", oven="croissant", units_per_load=180,
         fill_min=2, bake_min=30, empty_min=2, units_per_box=20, pack_sec=20, max_age_min=300),
    dict(id="loaf", name="Loaves", oven="bread", units_per_load=80,
         fill_min=5, bake_min=45, empty_min=2, units_per_box=8, pack_sec=10, max_age_min=300),
    dict(id="baguette", name="Baguettes", oven="bread", units_per_load=100,
         fill_min=5, bake_min=30, empty_min=2, units_per_box=10, pack_sec=10, max_age_min=300),
]

DEFAULT_PRODUCTS = [
    dict(id="BUTTER", name="Butter croissant", family="croissant", cool_min=10),
    dict(id="CHOC", name="Chocolate croissant", family="croissant", cool_min=10),
    dict(id="ALMOND", name="Almond croissant", family="croissant", cool_min=10),
    dict(id="SOUR", name="Sourdough", family="loaf", cool_min=10),
    dict(id="CIAB", name="Ciabatta", family="loaf", cool_min=10),
    dict(id="MULTI", name="Multigrain", family="loaf", cool_min=10),
    dict(id="BAG", name="Baguette", family="baguette", cool_min=10),
]


class PlanError(ValueError):
    """A problem with the inputs that the user can fix."""


def parse_time(text: str) -> int:
    """'07:30' -> 450."""
    try:
        h, m = str(text).strip().split(":")[:2]
        h, m = int(h), int(m)
    except ValueError:
        raise PlanError(f"'{text}' is not a time. Use 24-hour HH:MM, for example 07:30.") from None
    if not (0 <= h <= 24 and 0 <= m < 60):
        raise PlanError(f"'{text}' is not a valid 24-hour time.")
    return h * 60 + m


def parse_shift(text: str) -> int:
    """Like parse_time, but afternoon and evening mean the day before."""
    t = parse_time(text)
    return t - DAY if t >= DAY // 2 else t


def clock(minute: float) -> str:
    m = int(round(minute)) % DAY
    h, mm = divmod(m, 60)
    return f"{(h - 1) % 12 + 1}:{mm:02d} {'AM' if h < 12 else 'PM'}"


def build_demand(customers: list[dict], orders: list[dict], products: list[dict],
                 families: list[dict]) -> dict[str, dict]:
    """Combine order lines into units and boxes per customer.

    Products of one family share boxes; each customer has their own boxes, so a
    partly filled box still takes one van space.
    """
    prod = {p["id"]: p for p in products}
    fam = {f["id"]: f for f in families}
    active = {c["id"] for c in customers if c["active"]}
    out: dict[str, dict] = {}
    for line in orders:
        qty = int(line["quantity"])
        if qty <= 0 or line["customer_id"] not in active:
            continue
        if line["product_id"] not in prod:
            raise PlanError(f"Order for unknown product '{line['product_id']}'.")
        d = out.setdefault(line["customer_id"], {"products": {}, "units": {}, "boxes": {}})
        d["products"][line["product_id"]] = d["products"].get(line["product_id"], 0) + qty
    for d in out.values():
        for pid, qty in d["products"].items():
            f = prod[pid]["family"]
            d["units"][f] = d["units"].get(f, 0) + qty
        d["boxes"] = {f: math.ceil(u / fam[f]["units_per_box"]) for f, u in d["units"].items()}
        d["total_boxes"] = sum(d["boxes"].values())
    return out


# ---- split orders ------------------------------------------------------------------
# A customer who allows it can get an order in two deliveries, on different trips.
# The first must hold at least half of every product, so the shop can open with it.

SECOND = "#2"        # added to the customer id for the second delivery
EXPEDITE = "#x"      # added for the rest of an order that the fleet could not take


def real_id(cid: str) -> str:
    """The customer behind a delivery."""
    return cid.removesuffix(SECOND).removesuffix(EXPEDITE)


def _least(d: dict, products: list[dict], families: list[dict]) -> tuple[dict, dict]:
    """Smallest first delivery: units per product, boxes per family."""
    half = {p: math.ceil(q / 2) for p, q in d["products"].items()}
    boxes = {}
    for f in families:
        units = sum(q for p, q in half.items() if next(x for x in products if x["id"] == p)["family"] == f["id"])
        if units:
            boxes[f["id"]] = math.ceil(units / f["units_per_box"])
    return half, boxes


def least_first_boxes(d: dict, products: list[dict], families: list[dict]) -> int:
    return sum(_least(d, products, families)[1].values())


def split_demand(d: dict, first_boxes: int, products: list[dict], families: list[dict]) -> tuple[dict, dict]:
    """Divide one customer's demand so that the first delivery has first_boxes boxes."""
    first, boxes = _least(d, products, families)
    extra = first_boxes - sum(boxes.values())
    for f in families:
        fid = f["id"]
        if fid not in boxes:
            continue
        more = min(extra, d["boxes"][fid] - boxes[fid])
        boxes[fid] += more
        extra -= more
        mine = [p["id"] for p in products if p["family"] == fid and p["id"] in first]
        room = min(d["units"][fid], boxes[fid] * f["units_per_box"]) - sum(first[p] for p in mine)
        for p in mine:                      # fill the first delivery's boxes completely
            add = min(room, d["products"][p] - first[p])
            first[p] += add
            room -= add
    second = {p: q - first[p] for p, q in d["products"].items() if q > first[p]}
    return _demand(first, products, families), _demand(second, products, families)


def _demand(items: dict, products: list[dict], families: list[dict]) -> dict:
    units: dict[str, int] = {}
    for p in products:
        if items.get(p["id"]):
            units[p["family"]] = units.get(p["family"], 0) + items[p["id"]]
    boxes = {f["id"]: math.ceil(units[f["id"]] / f["units_per_box"]) for f in families if f["id"] in units}
    return {"products": items, "units": units, "boxes": boxes, "total_boxes": sum(boxes.values())}
