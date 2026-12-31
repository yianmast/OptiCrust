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
    fleet = settings.pop("fleet", None) or [{**inp["settings"]["vehicles"][0], **{
        k: settings.pop(old) for k, old in (("capacity", "van_capacity"), ("max_trips", "max_trips")) if old in settings}}]
    inp["settings"].update({"route_seconds": 4, "bake_seconds": 8, "vehicles": fleet, **settings})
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
    with pytest.raises(PlanError, match="largest vehicle holds"):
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
    assert broken(lambda p: p["inputs"]["settings"]["vehicles"][0].update(capacity=1))


def test_opening_the_door_adds_a_minute(store):
    """A loaf load takes its bake time plus one for each opening while it bakes."""
    inp = store.inputs(MONDAY)
    s = {**inp["settings"], "bake_seconds": 10}
    c = {**inp["customers"][0], "id": "X", "window_open": "02:00", "window_close": "06:00"}
    travel = {("base", "X"): 5, ("X", "base"): 5}
    job = dict(kind="van", vehicle="V1", load_min=10, stops=["X"], units={"loaf": 80, "baguette": 100}, boxes={"loaf": 10, "baguette": 10},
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
    job = dict(kind="van", vehicle="V1", load_min=10, stops=[], units={}, boxes={}, products={})
    for one in d.values():
        for field in ("units", "boxes", "products"):
            for k, v in one[field].items():
                job[field][k] = job[field].get(k, 0) + v
    loads = starting_plan(_simple_loads([job], inp["products"], inp["families"]), [(300, [], 400)], s, 1)
    events = {x[k] for x in loads if x["oven"] == "bread" for k in ("a", "e")}
    for x in loads:
        extra = sum(x["a"] < t < x["e"] for t in events) if x["oven"] == "bread" else 0
        assert x["e"] - x["a"] == x["fill"] + x["bake"] + door * extra
        assert x["pe"] <= 300 - 10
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


BIG = dict(id="V1", name="Big van", capacity=160, load_min=10, max_trips=2, usual=1)
MINI = dict(id="V2", name="Mini van", capacity=60, load_min=5, max_trips=2, usual=0)


def van_jobs(plan):
    return [j for j in plan["jobs"] if j["kind"] == "van"]


def test_only_the_big_van_by_default(store):
    assert [v["name"] for v in store.inputs(MONDAY)["settings"]["vehicles"]] == ["Big van"]


def test_second_vehicle_serves_what_one_cannot(store):
    """Two 10-box shops, one trip, and vehicles for 10 boxes: one shop is left out until a second vehicle helps."""
    orders = [dict(customer_id=c, product_id="BUTTER", quantity=200) for c in ("C05", "C12")]
    small = {**BIG, "capacity": 10, "max_trips": 1}
    assert len(plan_for(store, MONDAY, orders, fleet=[small])["flags"]) == 1
    plan = plan_for(store, MONDAY, orders, fleet=[small, {**MINI, "capacity": 10, "max_trips": 1}])
    assert plan["flags"] == [] and plan["checks"] == []
    assert {j["vehicle"] for j in van_jobs(plan)} == {"V1", "V2"}
    assert {reports.trip_label(plan, r) for r in range(2)} == {"Big van, trip 1", "Mini van, trip 1"}
    assert len(reports.trips_table(plan)) == 2 and reports.timeline(plan, MONDAY).data


def test_spare_vehicle_stays_home_and_does_not_make_the_plan_worse(store):
    one, two = (plan_for(store, MONDAY + timedelta(days=5), fleet=f, route_seconds=10) for f in ([BIG], [BIG, MINI]))
    assert two["checks"] == [] and two["flags"] == []
    assert two["kpis"]["drive_min"] <= one["kpis"]["drive_min"] + 10
    assert reports.unused_vehicles(two) == ["Mini van"]


def test_big_day_uses_both_vehicles_within_their_size(store):
    saturday = MONDAY + timedelta(days=5)
    orders = [{**o, "quantity": o["quantity"] * 5 // 4 // 2 * 2} for o in store.orders(saturday)]
    plan = plan_for(store, saturday, orders, fleet=[BIG, MINI], route_seconds=10)
    assert plan["checks"] == [] and plan["flags"] == []
    assert plan["kpis"]["boxes"] > 320 and plan["kpis"]["vehicles"] == 2
    assert all(j["total_boxes"] <= {"V1": 160, "V2": 60}[j["vehicle"]] for j in van_jobs(plan))

    wrong = copy.deepcopy(plan)
    for j in van_jobs(wrong):
        j["vehicle"] = "V2"
    assert any("boxes" in x for x in verify_plan(wrong))


def test_split_order_can_use_two_vehicles(store):
    orders = [dict(customer_id="C01", product_id=p, quantity=q) for p, q in (("BUTTER", 300), ("SOUR", 40))]     # 20 boxes
    fleet = [{**BIG, "capacity": 12, "max_trips": 1}, {**MINI, "capacity": 12, "max_trips": 1}]
    plan = plan_for(store, MONDAY, orders, fleet=fleet)
    assert plan["flags"] == [] and plan["checks"] == [] and plan["kpis"]["splits"] == 1
    at = {c: a for j, t in zip(plan["jobs"], plan["bake"]["trips"]) for c, a in zip(j["stops"], t["arrive"])}
    assert at["C01#2"] >= at["C01"] + 5


def test_vehicle_choice_is_saved_per_day():
    st = Store()
    st.save_day_vehicles(MONDAY, ["V1", "V2"])
    assert [v["id"] for v in st.day_vehicles(MONDAY)] == ["V1", "V2"]
    assert [v["id"] for v in st.day_vehicles(MONDAY + timedelta(days=1))] == ["V1"]
    st.save_vehicles([v for v in st.vehicles() if v["id"] == "V1"])         # the mini van is sold
    assert [v["id"] for v in st.day_vehicles(MONDAY)] == ["V1"]


def test_older_database_keeps_its_van(tmp_path):
    import json

    import sqlalchemy as sa

    from bakery.store import settings_t, vehicles_t
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    st = Store(url)
    with st.engine.begin() as con:
        con.execute(sa.delete(vehicles_t))
        con.execute(sa.update(settings_t).values(body=json.dumps({"van_capacity": 99, "load_min": 7, "max_trips": 3})))
    first = Store(url).vehicles()[0]
    assert (first["capacity"], first["load_min"], first["max_trips"]) == (99, 7, 3)


def test_partial_delivery_instead_of_a_missed_customer(store):
    """Two 10-box orders, one trip and room for 16: both shops open with bread, and the rest is expedited."""
    orders = [dict(customer_id=c, product_id=p, quantity=q) for c in ("C01", "C03") for p, q in (("BUTTER", 160), ("SOUR", 16))]
    small = {**BIG, "capacity": 16, "max_trips": 1}
    plan = plan_for(store, MONDAY, orders, fleet=[small])
    assert plan["checks"] == [] and plan["kpis"]["partial"] == 1 and plan["kpis"]["stops"] == 2
    (flag,) = plan["flags"]
    cid, rest = flag["customer"].removesuffix("#x"), flag["customer"]
    assert flag["expedite"] and plan["demand"][rest]["total_boxes"] == 4        # 20 ordered, 16 fit
    for p, q in (("BUTTER", 160), ("SOUR", 16)):
        first = plan["demand"][cid]["products"][p]
        assert 2 * first >= q and first + plan["demand"][rest]["products"].get(p, 0) == q
    # the rest is baked too, and ready before the expedite has to leave
    assert sum(x["units"] for x in plan["bake"]["loads"]) == 2 * 176
    assert plan["jobs"][-1]["stops"] == [rest] and plan["bake"]["trips"][-1]["depart"] <= flag["latest_leave"]
    assert "Expedite the rest" in reports.flags_table(plan)["What to do"][0]
    assert len(reports.splits_table(plan)) == 2 and reports.trip_label(plan, 1) == "Expedite"
    assert len(reports.baker_sheet(plan)) and reports.timeline(plan, MONDAY).data

    broken = copy.deepcopy(plan)
    broken["flags"] = []
    assert any("not flagged" in x for x in verify_plan(broken))


@pytest.mark.parametrize("change", [dict(can_split=0), dict(allow_partial=False)])
def test_no_partial_delivery_without_permission(store, change):
    orders = [dict(customer_id=c, product_id="BUTTER", quantity=200) for c in ("C01", "C03")]
    plan = plan_for(store, MONDAY, orders, fleet=[{**BIG, "capacity": 16, "max_trips": 1}], **change)
    assert plan["checks"] == [] and plan["kpis"]["partial"] == 0
    assert plan["kpis"]["stops"] == 1 and len(plan["flags"]) == 1


def test_no_split_that_saves_almost_nothing(store):
    """On normal days whole orders fit, so nobody gets a pointless second visit."""
    plan = plan_for(store, MONDAY + timedelta(days=5), fleet=[BIG, MINI], route_seconds=10)
    assert plan["checks"] == [] and plan["kpis"]["splits"] == 0


def test_another_trip_is_better_than_an_expedite(store):
    orders = [dict(customer_id=c, product_id="BUTTER", quantity=200) for c in ("C01", "C03")]
    plan = plan_for(store, MONDAY, orders, fleet=[{**BIG, "capacity": 16}])
    assert plan["flags"] == [] and plan["kpis"]["partial"] == 0 and plan["kpis"]["trips"] == 2
