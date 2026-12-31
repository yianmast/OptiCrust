"""Ready-made examples for the demo menu.

Each one has its own orders and vehicles, and a finished plan stored in data/seed/demos,
so it opens at once. After changing the models, the settings or the sample data, make
the plans again with:  python -m bakery.demos
"""
from __future__ import annotations

import gzip
import json
from datetime import date, timedelta
from pathlib import Path

from .planner import input_hash, make_plan
from .store import SEED, Store
from .travel import travel_matrix

FOLDER = SEED / "demos"

DEMOS = {
    "regular": dict(
        name="Regular Saturday", growth=1.0, vehicles=["V1"],
        about="294 boxes for 25 shops. The big van delivers everything in two trips."),
    "expedite": dict(
        name="Big Saturday: needs an expedite", growth=1.25, vehicles=["V1"],
        about="Orders are 25% larger and only the big van is available. Every shop still opens with bread, but some "
              "La Boulangerie orders arrive in part. See what to expedite, and by when."),
    "minivan": dict(
        name="Big Saturday: with the mini van", growth=1.25, vehicles=["V1", "V2"],
        about="The same large orders, but the mini van helps. Everything is delivered on time and no expedite is needed."),
}


def demo_day() -> date:
    """The next Saturday, counting from tomorrow."""
    day = date.today() + timedelta(days=1)
    return day + timedelta(days=(5 - day.weekday()) % 7)


def _sandbox(key: str, day: date) -> Store:
    """A private sample bakery with the orders and vehicles of a demo."""
    demo, store = DEMOS[key], Store()
    if demo["growth"] != 1:
        store.save_orders(day, [{**o, "quantity": int(o["quantity"] * demo["growth"]) // 2 * 2} for o in store.orders(day)])
    store.save_day_vehicles(day, demo["vehicles"])
    return store


def open_demo(key: str, day: date) -> Store:
    store = _sandbox(key, day)
    file = FOLDER / f"{key}.json.gz"
    if file.exists():
        store.save_plan(day, json.loads(gzip.decompress(file.read_bytes())))
    return store


def is_current(key: str) -> bool:
    """Does the stored plan still match today's settings and sample data?"""
    day = demo_day()
    store = open_demo(key, day)
    return bool(store.plan_versions(day)) and store.load_plan(day, 1)["input_hash"] == input_hash(store.inputs(day))


def make_all() -> None:
    FOLDER.mkdir(exist_ok=True)
    day = demo_day()
    for key, demo in DEMOS.items():
        store = _sandbox(key, day)
        inputs = store.inputs(day)
        matrix, _ = travel_matrix(store, inputs["settings"], inputs["customers"])
        plan = make_plan(inputs, matrix)
        if plan["checks"]:
            raise SystemExit(f"{key}: {plan['checks']}")
        (FOLDER / f"{key}.json.gz").write_bytes(gzip.compress(json.dumps(plan, separators=(",", ":")).encode(), mtime=0))
        k = plan["kpis"]
        print(f"{demo['name']}: {k['boxes']} boxes, {k['trips']} trips, {k['vehicles']} vehicles, "
              f"{k['partial']} partial, {k['splits']} split, {len(plan['flags'])} flagged")


if __name__ == "__main__":
    make_all()
