from datetime import date

from bakery.baseline import nearest_routes, simple_plan
from bakery.core import build_demand, parse_time
from bakery.store import Store
from bakery.travel import travel_matrix


def setup_day(day):
    store = Store()
    inp = store.inputs(day)
    matrix, _ = travel_matrix(store, inp["settings"], inp["customers"])
    demand = build_demand(inp["customers"], inp["orders"], inp["products"], inp["families"])
    return inp, matrix, demand, [c for c in inp["customers"] if c["id"] in demand]


def test_simple_routes_obey_the_same_delivery_rules():
    inp, matrix, demand, customers = setup_day(date(2027, 1, 9))
    van = inp["settings"]["vehicles"][0]
    routes = nearest_routes(customers, demand, matrix, van)
    by_id = {c["id"]: c for c in customers}
    served = [c for t in routes["trips"] for c in t["stops"]]
    assert sorted(served + routes["missed"]) == sorted(by_id) and len(routes["trips"]) <= van["max_trips"]
    for t in routes["trips"]:
        assert sum(demand[c]["total_boxes"] for c in t["stops"]) <= van["capacity"]
        now, here = t["depart"], "base"
        for c, a in zip(t["stops"], t["arrive"]):
            assert a >= now + matrix[here, c] and a >= parse_time(by_id[c]["window_open"])
            now, here = a + by_id[c]["service_min"], c
        assert t["back"] == now + matrix[here, "base"]


def test_simple_plan_bakes_everything_and_the_best_start_is_fresher():
    inp, matrix, demand, _ = setup_day(date(2027, 1, 7))
    early, best = simple_plan(inp, matrix), simple_plan(inp, matrix, best_start=True)
    assert early["units"] == best["units"] == sum(sum(d["products"].values()) for d in demand.values())
    assert early["start"] == -300 and best["start"] > early["start"]
    assert best["age"] < early["age"] and best["drive"] == early["drive"]
