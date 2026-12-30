from datetime import date

import pytest

from bakery.capacity import KNOBS, TOP, CapacityTest, more_or_equal
from bakery.planner import make_plan
from bakery.store import Store
from bakery.travel import travel_matrix

DAY = date(2027, 1, 7)      # a Thursday


def set_up(customers=None, **settings):
    store = Store()
    inp = store.inputs(DAY)
    if "van_capacity" in settings:
        inp["settings"]["vehicles"][0]["capacity"] = settings.pop("van_capacity")
    inp["settings"].update({"bake_seconds": 8, "route_seconds": 5, **settings})
    if customers:
        inp["orders"] = [o for o in inp["orders"] if o["customer_id"] in customers]
    matrix, _ = travel_matrix(store, inp["settings"], inp["customers"])
    return CapacityTest(inp, matrix), inp, matrix


def test_largest_order_really_works():
    """The full planner must be able to deliver what the capacity test promises."""
    test, inp, matrix = set_up()
    most = test.most(inp["settings"])
    assert most > 150 and test.all_boxes(most) <= 320
    plan = make_plan({**inp, "orders": test._orders({f: most for f in test.box})}, matrix)
    assert plan["flags"] == [] and plan["checks"] == [] and plan["kpis"]["stale"] == []
    assert plan["kpis"]["boxes"] == test.all_boxes(most)


def test_the_van_limits_and_more_equipment_never_hurts():
    test, inp, _ = set_up(("C01", "C03", "C05", "C09"), van_capacity=40)
    s = inp["settings"]
    now = test.run(s, "Now")
    assert 100 <= now["all"] < TOP and min(now["stages"], key=now["stages"].get) == "van"
    assert test.all_boxes(now["all"]) <= 80
    mini = dict(id="V2", name="Mini van", capacity=60, load_min=5, max_trips=2, usual=0)
    more = test.one_more(s, now, [mini])
    assert next(m for m in more if m["name"] == "Add vehicle: Mini van")["all"] > now["all"]
    assert all(m["all"] >= now["all"] and m["make"] >= now["make"] for m in more)
    bigger = {**s, "vehicles": [{**s["vehicles"][0], "capacity": 80}]}
    assert more_or_equal(bigger, s) and not more_or_equal(s, bigger)
    assert test.run(bigger, "New", now)["all"] > now["all"]


def test_ovens_limit_when_the_van_is_huge():
    test, inp, _ = set_up(("C01", "C03"), van_capacity=2000, croissant_ovens=1, croissant_start="01:00")
    s = inp["settings"]
    one, two = test.most(s), test.most({**s, "croissant_ovens": 2, "bakers": 2})
    assert 100 <= one < two


def test_growing_one_type_leaves_the_others():
    test, _, _ = set_up(("C01",))
    before, after = test.pieces({}), test.pieces({"baguette": 200})
    assert after["BAG"] == 2 * before["BAG"]
    assert {k: v for k, v in after.items() if k != "BAG"} == {k: v for k, v in before.items() if k != "BAG"}


@pytest.mark.parametrize("knob", KNOBS)
def test_knobs_are_settings(knob):
    assert knob in set_up(("C01",))[1]["settings"]


def test_runs_are_repeatable():
    results = []
    for _ in range(2):
        test, inp, _ = set_up(("C01", "C02", "C03", "C05", "C09", "C13"), van_capacity=50)
        results.append(test.run(inp["settings"], "Now"))
    assert results[0] == results[1]
