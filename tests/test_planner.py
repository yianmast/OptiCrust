import copy
from datetime import date, timedelta

import pandas as pd
import pytest

from bakery import reports
from bakery.baking import _simple_loads, solve_baking
from bakery.core import WEEKDAYS, PlanError, build_demand, clock, least_first_boxes, parse_shift, split_demand
from bakery.planner import make_plan
from bakery.starter import starting_plan
from bakery.store import Store
from bakery.travel import same_street, travel_matrix
from bakery.verify import verify_plan

MONDAY = date(2027, 1, 4)


@pytest.fixture(scope="module")
def store():
    return Store()


def plan_for(store, day, orders=None, can_split=None, **settings):
    inp = store.inputs(day)
    if can_split is not None:
        inp["customers"] = [{**c, "can_split": can_split} for c in inp["customers"]]
    inp["settings"].update({"route_seconds": 4, "bake_seconds": 8, **settings})
    if orders is not None:
        inp["orders"] = orders
    matrix, estimated = travel_matrix(store, inp["settings"], inp["customers"])
    assert not estimated, "the sample data must work offline"
    return make_plan(inp, matrix)


@pytest.mark.parametrize("wd", WEEKDAYS)
def test_every_sample_day_serves_everyone(store, wd):
    plan = plan_for(store, MONDAY + timedelta(days=WEEKDAYS.index(wd)))
    assert plan["checks"] == []
    assert plan["flags"] == []
    for l in plan["bake"]["loads"]:
        assert l["units"] <= (180 if l["family"] == "croissant" else 100 if l["family"] == "baguette" else 80)
        assert l["oven"] == "croissant" or len(l["products"]) == 1
    k = plan["kpis"]
    assert k["stale"] == []
    assert k["packers"] == 1
    assert k["trips"] == (2 if wd in ("Sat", "Sun") else 1)      # large weekend orders
    boxes = pd.concat([reports.packer_sheet(plan, n) for n in range(1, k["packers"] + 1)])["Boxes"].sum()
    listed = sum(reports.packing_list(plan, r)["Boxes"].sum() for r in range(len(plan["jobs"])))
    assert boxes == listed == reports.packer_shifts(plan)["Boxes"].sum() == k["boxes"]


def test_late_oven_start_triggers_feedback(store):
    plan = plan_for(store, MONDAY, bread_start="01:00", croissant_start="01:00")
    assert len(plan["rounds"]) > 1
    assert plan["checks"] == []


def test_late_stops_near_base_are_flagged_for_the_car(store):
    # RPM Seafood accepts until 10:00, but the van has to be back by 7:00.
    orders = [dict(customer_id=c, product_id="BUTTER", quantity=20) for c in ("C01", "C28")]
    plan = plan_for(store, MONDAY, orders, last_return="07:00")
    assert [(f["customer"], f["car"]) for f in plan["flags"]] == [("C28", True)]
    assert plan["jobs"][-1]["kind"] == "car"
    assert plan["bake"]["trips"][-1]["depart"] == 8 * 60
    assert plan["checks"] == []


def test_unreachable_stop_is_flagged_and_not_baked(store):
    orders = [dict(customer_id=c, product_id="BUTTER", quantity=20) for c in ("C01", "C28")]
    plan = plan_for(store, MONDAY, orders, last_return="07:00", car_max_drive=1)
    assert plan["flags"][0]["car"] is False
    assert sum(x["units"] for x in plan["bake"]["loads"]) == 20


def test_too_big_order_is_explained(store):
    with pytest.raises(PlanError, match="van holds"):
        plan_for(store, MONDAY, [dict(customer_id="C01", product_id="BUTTER", quantity=8000)])     # over two full vans


def test_checker_catches_broken_plans(store):
    orders = [dict(customer_id="C01", product_id=p, quantity=80) for p in ("BUTTER", "SOUR", "BAG")]
    plan = plan_for(store, MONDAY, orders)
    assert plan["checks"] == []

    def broken(change):
        p = copy.deepcopy(plan)
        change(p)
        return verify_plan(p)

    assert broken(lambda p: p["bake"]["loads"][0].update(end=p["bake"]["loads"][0]["end"] - 1))
    assert broken(lambda p: p["bake"]["packs"][0].update(start=p["bake"]["packs"][0]["start"] - 60))
    assert broken(lambda p: p["bake"]["trips"][0].update(depart=p["bake"]["trips"][0]["depart"] - 30))
    assert broken(lambda p: p["jobs"][0].update(stops=[]))
    assert broken(lambda p: p["bake"]["loads"][0].update(fill=p["bake"]["loads"][0]["fill"] + 2))
    bread = next(i for i, l in enumerate(plan["bake"]["loads"]) if l["family"] == "loaf")
    assert broken(lambda p: p["bake"]["loads"][bread].update(products={"SOUR": 40, "CIAB": 40}))
    assert broken(lambda p: p["inputs"]["settings"].update(van_capacity=1))


def test_opening_the_door_adds_a_minute(store):
    """A loaf load takes its bake time plus one for each opening while it bakes."""
    inp = store.inputs(MONDAY)
    s = {**inp["settings"], "bake_seconds": 10}
    c = {**inp["customers"][0], "id": "X", "window_open": "02:00", "window_close": "06:00"}
    travel = {("base", "X"): 5, ("X", "base"): 5}
    job = dict(kind="van", stops=["X"], units={"loaf": 80, "baguette": 100}, boxes={"loaf": 10, "baguette": 10},
               products={"SOUR": 80, "BAG": 100})
    out = solve_baking([job], {"X": c}, travel, inp["products"], inp["families"], s)
    loads = {x["family"]: x for x in out["loads"]}
    bake = {f["id"]: f["bake_min"] for f in inp["families"]}
    inside = [t for t in out["openings"] if loads["loaf"]["fill"] < t < loads["loaf"]["end"]]
    assert loads["loaf"]["end"] - loads["loaf"]["start"] == bake["loaf"] + len(inside)
    assert loads["baguette"]["end"] - loads["baguette"]["start"] >= bake["baguette"]


def test_boxes_mix_within_a_type_only():
    fams = [dict(id="croissant", units_per_box=20), dict(id="loaf", units_per_box=8), dict(id="baguette", units_per_box=10)]
    prods = [dict(id="A", family="croissant"), dict(id="B", family="croissant"), dict(id="S", family="loaf"), dict(id="G", family="baguette")]
    orders = [dict(customer_id="X", product_id=p, quantity=q) for p, q in (("A", 10), ("B", 10), ("S", 9), ("G", 1))]
    d = build_demand([dict(id="X", active=1)], orders, prods, fams)["X"]
    assert d["boxes"] == {"croissant": 1, "loaf": 2, "baguette": 1}


def test_day_orders_override_standing_orders():
    st = Store()
    st.save_orders(MONDAY, [dict(customer_id="C01", product_id="BAG", quantity=5)])
    assert len(st.orders(MONDAY)) == 1
    assert len(st.orders(MONDAY + timedelta(days=7))) > 1
    st.save_orders(MONDAY, [])
    assert st.orders(MONDAY) == []
    st.save_orders(MONDAY, None)
    assert len(st.orders(MONDAY)) > 1


def test_times_and_addresses():
    assert parse_shift("19:00") == -300 and clock(-300) == "7:00 PM" and clock(0) == "12:00 AM"
    assert not same_street("401 N Wells St, Chicago", "401 S WELLS ST, CHICAGO, IL")
    assert same_street("401 North Wells St", "401 N WELLS ST, CHICAGO")


def split_parts(plan, cid):
    first, second = (plan["demand"][c]["products"] for c in (cid, cid + "#2"))
    return first, second


def test_splitting_saves_a_customer(store):
    """Three orders of 10 boxes and a van for 16: no two fit together, and there are two trips."""
    orders = [dict(customer_id=c, product_id="BUTTER", quantity=200) for c in ("C01", "C03", "C04")]
    whole = plan_for(store, MONDAY, orders, can_split=0, van_capacity=16)
    assert len(whole["flags"]) == 1 and whole["checks"] == []
    split = plan_for(store, MONDAY, orders, van_capacity=16)
    assert split["flags"] == [] and split["checks"] == []
    assert split["kpis"]["splits"] >= 1
    assert len(reports.splits_table(split)) == 2 * split["kpis"]["splits"]


def test_order_bigger_than_the_van_is_split(store):
    orders = [dict(customer_id="C01", product_id=p, quantity=q) for p, q in (("BUTTER", 601), ("SOUR", 100), ("BAG", 150))]
    plan = plan_for(store, MONDAY, orders, van_capacity=40)
    assert plan["checks"] == [] and plan["flags"] == []
    first, second = split_parts(plan, "C01")
    for o in orders:
        p, q = o["product_id"], o["quantity"]
        assert first[p] + second.get(p, 0) == q and 2 * first[p] >= q

    moved = copy.deepcopy(plan)                   # the checker must notice a first delivery under half
    n = first["SOUR"] - 20
    moved["demand"]["C01"]["products"]["SOUR"] -= n
    moved["demand"]["C01#2"]["products"]["SOUR"] = second.get("SOUR", 0) + n
    assert any("less than half" in x for x in verify_plan(moved))


def test_only_customers_who_allow_it_are_split(store):
    with pytest.raises(PlanError, match="Allow split deliveries"):
        plan_for(store, MONDAY, [dict(customer_id="C05", product_id="BUTTER", quantity=4000)])


def test_every_split_size_keeps_half_and_box_count(store):
    inp = store.inputs(MONDAY)
    orders = [dict(customer_id="C01", product_id=p, quantity=q) for p, q in (("BUTTER", 33), ("CHOC", 7), ("SOUR", 9), ("CIAB", 1), ("BAG", 15))]
    d = build_demand(inp["customers"], orders, inp["products"], inp["families"])["C01"]
    for n in range(least_first_boxes(d, inp["products"], inp["families"]), d["total_boxes"]):
        a, b = split_demand(d, n, inp["products"], inp["families"])
        assert a["total_boxes"] == n and a["total_boxes"] + b["total_boxes"] == d["total_boxes"]
        for p, q in d["products"].items():
            assert a["products"][p] + b["products"].get(p, 0) == q and 2 * a["products"][p] >= q


@pytest.mark.parametrize("door", [0, 1, 10])
@pytest.mark.parametrize("bakers", [1, 2])
def test_starting_plan_follows_the_oven_rules(store, door, bakers):
    inp = store.inputs(MONDAY)
    s = {**inp["settings"], "door_min": door, "bakers": bakers}
    d = build_demand(inp["customers"], inp["orders"], inp["products"], inp["families"])
    job = dict(kind="van", stops=[], units={}, boxes={}, products={})
    for one in d.values():
        for field in ("units", "boxes", "products"):
            for k, v in one[field].items():
                job[field][k] = job[field].get(k, 0) + v
    loads = starting_plan(_simple_loads([job], inp["products"], inp["families"]), [(300, [], 400)], s, 1)
    events = {x[k] for x in loads if x["oven"] == "bread" for k in ("a", "e")}
    for x in loads:
        extra = sum(x["a"] < t < x["e"] for t in events) if x["oven"] == "bread" else 0
        assert x["e"] - x["a"] == x["fill"] + x["bake"] + door * extra
        assert x["pe"] <= 300 - s["load_min"]
    hands = [span for x in loads for span in ((x["a"], x["a"] + x["fill"]), (x["e"], x["e"] + x["empty"]))]
    assert max(sum(a <= t < b for a, b in hands) for t in range(-300, 400)) <= bakers
    for oven, n in (("croissant", 2), ("bread", 4)):
        assert max(sum(x["a"] <= t < x["e"] + x["empty"] for x in loads if x["oven"] == oven) for t in range(-300, 400)) <= n


def test_plans_saved_before_loading_times_still_open(store):
    plan = plan_for(store, MONDAY, [dict(customer_id="C01", product_id=p, quantity=80) for p in ("BUTTER", "SOUR")])
    for l in plan["bake"]["loads"]:
        del l["fill"], l["out"]
    del plan["bake"]["hands"]
    assert len(reports.loads_table(plan)) == 2 and len(reports.baker_sheet(plan)) and reports.timeline(plan, MONDAY).data
