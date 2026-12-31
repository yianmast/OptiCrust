import io
from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    at = AppTest.from_file(APP, default_timeout=100)
    at.session_state["demo"] = "own"
    at.session_state["day"] = date.today() + timedelta(days=1)
    at.run()
    assert not at.exception
    return at


def test_make_a_plan_and_see_it(app):
    next(b for b in app.button if b.label == "Make plan").click().run()
    assert not app.exception
    assert [m.label for m in app.metric][:2] == ["Baking starts", "First departure"]
    assert not app.error
    for name in ("routes_page", "bake_page", "packers_page"):    # the same visitor opens the plan's pages
        source = Path(APP).read_text(encoding="utf-8")
        at = AppTest.from_string(source[:source.index("st.navigation([")].replace("Path(__file__)", f"Path({APP!r})")
                                 + f"\n{name}()\n", default_timeout=60)
        at.session_state["store"], at.session_state["demo"] = app.session_state["store"], "own"
        at.session_state["day"] = app.session_state["day"]
        at.run()
        assert not at.exception and not at.info


@pytest.mark.parametrize("name", ["orders_page", "customers_page", "fleet_page", "routes_page", "bake_page", "packers_page", "capacity_page", "settings_page"])
def test_pages_open(monkeypatch, name):
    monkeypatch.setenv("DEMO_MODE", "1")
    source = Path(APP).read_text(encoding="utf-8")
    source = source[:source.index("st.navigation([")].replace("Path(__file__)", f"Path({APP!r})") + f"\n{name}()\n"
    at = AppTest.from_string(source, default_timeout=60).run()
    assert not at.exception


def test_csv_orders(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    source = Path(APP).read_text(encoding="utf-8")
    ns = {"__file__": APP, "__name__": "app_under_test"}
    exec(compile(source[:source.index("st.navigation([")], APP, "exec"), ns)
    c, p = [dict(id="C01", name="Cafe One")], [dict(id="BAG", name="Baguette")]
    ok = ns["read_orders"](io.StringIO("Customer,Product,Quantity\ncafe one,BAG,10\nC01,baguette,5\n"), c, p)
    assert ok == [dict(customer_id="C01", product_id="BAG", quantity=15)]
    with pytest.raises(ns["PlanError"], match="Row 2: unknown customer"):
        ns["read_orders"](io.StringIO("customer,product,quantity\nNobody,BAG,1\n"), c, p)
    with pytest.raises(ns["PlanError"], match="whole number"):
        ns["read_orders"](io.StringIO("customer,product,quantity\nC01,BAG,1.5\n"), c, p)


def test_customer_edits_are_saved(monkeypatch):
    import pandas as pd
    monkeypatch.setenv("DEMO_MODE", "1")
    source = Path(APP).read_text(encoding="utf-8")
    ns = {"__file__": APP, "__name__": "app_under_test"}
    exec(compile(source[:source.index("st.navigation([")], APP, "exec"), ns)
    store = ns["Store"]()
    old = store.customers()
    assert ns["clean_customers"](pd.DataFrame(old), {c["id"]: c for c in old}) == old
    new = dict(name="New Cafe", address="1 Main St", lat=41.9, lon=-87.65, access="key", window_open="02:00",
               window_close="06:30", service_min=5, active=True, can_split=None, note=None, id=None)
    rows = ns["clean_customers"](pd.DataFrame(old[1:] + [new]), {c["id"]: c for c in old})
    store.save_customers(rows)
    assert store.customers()[-1]["id"] == "C31"
    assert not any(o["customer_id"] == "C01" for o in store.standing("Mon"))   # deleted with its orders
    rows[0].update(window_open="02:00", window_close="01:00")
    with pytest.raises(ns["PlanError"], match="earlier"):
        ns["clean_customers"](pd.DataFrame(rows), {})

def test_capacity_page_runs(monkeypatch):
    from bakery.store import Store
    monkeypatch.setenv("DEMO_MODE", "1")
    store, day = Store(), date.today() + timedelta(days=1)
    store.save_orders(day, [dict(customer_id=c, product_id=p, quantity=80) for c in ("C01", "C03") for p in ("BUTTER", "SOUR", "BAG")])
    source = Path(APP).read_text(encoding="utf-8")
    source = source[:source.index("st.navigation([")].replace("Path(__file__)", f"Path({APP!r})") + "\ncapacity_page()\n"
    at = AppTest.from_string(source, default_timeout=150)
    at.session_state["store"], at.session_state["demo"], at.session_state["day"] = store, "own", day
    at.run()
    next(n for n in at.number_input if n.label == "Croissant ovens").set_value(3)
    next(b for b in at.button if b.label == "Run the test").click().run()
    assert not at.exception and not at.error
    assert "Most with your changes" in [m.label for m in at.metric]
    assert len(at.dataframe) == 4      # the what-if fleet and three results


def test_fleet_edits_and_daily_choice(app, monkeypatch):
    import pandas as pd
    source = Path(APP).read_text(encoding="utf-8")
    ns = {"__file__": APP, "__name__": "app_under_test"}
    exec(compile(source[:source.index("st.navigation([")], APP, "exec"), ns)
    store = app.session_state["store"]
    old = store.vehicles()
    assert ns["clean_fleet"](pd.DataFrame(old)) == old
    new = dict(id=None, name="Cargo bike", capacity=8, load_min=3, max_trips=4, usual=None)
    store.save_vehicles(ns["clean_fleet"](pd.DataFrame([*old, new])))
    assert store.vehicles()[-1]["id"] == "V3"
    for bad in ([{**old[0], "usual": 0}], [old[0], {**old[1], "name": "big van"}], [{**old[0], "capacity": None}]):
        with pytest.raises(ns["PlanError"]):
            ns["clean_fleet"](pd.DataFrame(bad))

    app.run()
    pick = app.multiselect[0]
    assert pick.value == ["V1"]
    pick.set_value(["V1", "V3"]).run()
    assert not app.exception
    assert [v["id"] for v in store.day_vehicles(app.session_state["day"])] == ["V1", "V3"]
    app.multiselect[0].set_value([]).run()
    assert not app.exception and "Choose at least one vehicle." in [w.value for w in app.warning]


@pytest.mark.parametrize("key", ["regular", "expedite", "minivan"])
def test_demos_open_with_a_current_plan(monkeypatch, key):
    from bakery.demos import is_current
    assert is_current(key), "run: python -m bakery.demos"
    monkeypatch.setenv("DEMO_MODE", "1")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert at.session_state["demo"] == "regular" and not at.exception         # what a new visitor sees
    menu = next(b for b in at.selectbox if b.label == "Demo")
    menu.set_value(key).run()
    assert not at.exception and at.metric[0].label == "Baking starts"
    assert not any("changed after this plan" in w.value for w in at.warning)
    expedites = [e.value for e in at.error if "expedite" in e.value]
    assert bool(expedites) == (key == "expedite")
    assert at.multiselect[0].value == (["V1", "V2"] if key == "minivan" else ["V1"])


def test_demo_does_not_touch_own_data(app):
    own = app.session_state["store"]
    menu = next(b for b in app.selectbox if b.label == "Demo")
    menu.set_value("expedite").run()
    app.multiselect[0].set_value(["V2"]).run()
    assert not app.exception
    saturday = app.session_state["day"]
    assert own.plan_versions(saturday) == [] and not own.is_edited(saturday)
    assert [v["id"] for v in own.day_vehicles(saturday)] == ["V1"]
    next(b for b in app.selectbox if b.label == "Demo").set_value("own").run()
    assert not app.exception and app.multiselect[0].value == ["V1"]
    assert app.session_state["day"] == date.today() + timedelta(days=1)
