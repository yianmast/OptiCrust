"""OptiCrust: Streamlit screens. All planning logic lives in bakery/."""
from __future__ import annotations

import os
import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from bakery import reports
from bakery.capacity import KNOBS, STAGES, TOP, CapacityTest, more_or_equal, set_up_key
from bakery.core import WEEKDAYS, PlanError, clock, parse_time
from bakery.demos import DEMOS, demo_day, open_demo
from bakery.planner import input_hash, make_plan
from bakery.store import Store
from bakery.travel import geocode, route_shape, travel_matrix

ASSETS = Path(__file__).parent / "assets"
st.set_page_config(page_title="OptiCrust", page_icon=str(ASSETS / "icon.svg"), layout="wide")
st.logo(str(ASSETS / "logo.svg"), size="large", icon_image=str(ASSETS / "icon.svg"))
st.html("""<style>
/* Times such as 11:33 PM must fit in six columns */
[data-testid="stMetricValue"] { font-size: 1.5rem; }
/* The page you are on, in the side menu */
[data-testid="stSidebarNavLink"][aria-current="page"] { background-color: #14532d; }
[data-testid="stSidebarNavLink"][aria-current="page"] * { color: #ffffff !important; }
</style>""")


@st.cache_resource
def shared_store(url: str) -> Store:
    return Store(url)


def is_private() -> bool:
    """Should every visitor get a private copy? Always on Streamlit Community Cloud, unless a database is set."""
    if os.getenv("DEMO_MODE"):
        return os.getenv("DEMO_MODE") == "1"
    return not os.getenv("DATABASE_URL") and Path(__file__).as_posix().startswith("/mount/src/")


def own_store() -> Store:
    if is_private():
        if "store" not in st.session_state:
            st.session_state.store = Store()
        return st.session_state.store
    db = Path(__file__).parent / "data" / "bakery.db"
    return shared_store(os.getenv("DATABASE_URL") or f"sqlite:///{db.as_posix()}")


def open_choice() -> None:
    """Start a chosen demo from scratch, on its own day. Nothing in it touches the user's own data."""
    choice = st.session_state.demo
    st.session_state.day = date.today() + timedelta(days=1) if choice == OWN else demo_day()
    if choice != OWN:
        st.session_state.demo_store = open_demo(choice, demo_day())
    st.session_state.run = st.session_state.get("run", 0) + 1       # fresh widgets for the new data


OWN = "own"
if "demo" not in st.session_state:
    # visitors of the public app start with a finished plan
    st.session_state.demo = "regular" if is_private() else OWN
    open_choice()
with st.sidebar:
    demo = st.selectbox("Demo", [OWN, *DEMOS], key="demo", on_change=open_choice,
                        format_func=lambda k: DEMOS[k]["name"] if k in DEMOS else "Your own bakery")
    if demo != OWN:
        st.caption(DEMOS[demo]["about"])
    st.caption("Sample data. The shops and their orders are assumed and do not represent real customers.")
store = own_store() if demo == OWN else st.session_state.demo_store
run = st.session_state.get("run", 0)
with st.sidebar:
    day: date = st.date_input("Delivery day", key="day")
    versions = store.plan_versions(day)
    version = st.selectbox("Saved plan", [v["version"] for v in versions], format_func=lambda v: f"Version {v}",
                           key=f"version_{run}_{day}_{len(versions)}") if versions else None
plan = store.load_plan(day, version) if version else None


def flash() -> None:
    if msg := st.session_state.pop("flash", None):
        st.success(msg)


def done(msg: str) -> None:
    st.session_state.flash = msg
    st.rerun()


def need_plan(here: bool = False) -> bool:
    if plan is None:
        st.info(f"There is no plan for {day:%A, %B %d} yet." + ("" if here else " Make one on the Plan page."))
        return False
    if plan["input_hash"] != input_hash(store.inputs(day)):
        st.warning("Orders, customers, vehicles or settings changed after this plan was made. Make a new plan to include them.")
    return True


# ---- Plan -------------------------------------------------------------------------
def plan_page() -> None:
    st.title(f"Plan for {day:%A, %B %d}")
    flash()
    fleet = {v["id"]: v for v in store.vehicles()}
    picked = f"vehicles_{run}_{day}"
    st.multiselect("Vehicles available", list(fleet), [v["id"] for v in store.day_vehicles(day)], key=picked,
                   format_func=lambda i: f"{fleet[i]['name']} ({fleet[i]['capacity']} boxes)", placeholder="Choose at least one",
                   help="For this day only. Add vehicles on the Fleet page.",
                   on_change=lambda: st.session_state[picked] and store.save_day_vehicles(day, st.session_state[picked]))
    if not st.session_state[picked]:
        st.warning("Choose at least one vehicle.")
        return
    inputs = store.inputs(day)
    if st.button("Make plan", type="primary", disabled=not inputs["orders"]):
        try:
            with st.status("Planning", expanded=True) as status:
                active = {o["customer_id"] for o in inputs["orders"]}
                matrix, estimated = travel_matrix(store, inputs["settings"],
                                                  [c for c in inputs["customers"] if c["id"] in active])
                new = make_plan(inputs, matrix, progress=st.write)
                new["estimated_travel"] = estimated
                store.save_plan(day, new)
                status.update(label="Plan ready", state="complete")
        except PlanError as e:
            st.error(str(e))
            return
        done("Plan saved.")
    if not inputs["orders"]:
        st.info("There are no orders for this day. Add some on the Orders page.")
    if not need_plan(here=True):
        return

    k = plan["kpis"]
    if plan["checks"]:
        st.error("This plan breaks a rule and should not be used:\n\n" + "\n".join(f"- {x}" for x in plan["checks"]))
    if plan.get("estimated_travel"):
        st.warning("The road service was unavailable, so some drive times are rough estimates.")
    cols = st.columns(6)
    cols[0].metric("Baking starts", clock(k["bake_start"]))
    cols[1].metric("First departure", "–" if k["first_depart"] is None else clock(k["first_depart"]))
    cols[2].metric("Last return", "–" if k["last_back"] is None else clock(k["last_back"]))
    cols[3].metric("Packers", k["packers"])
    cols[4].metric("Stops", k["stops"])
    cols[5].metric("Boxes", k["boxes"])

    if n := k.get("partial"):
        st.error(f"{n} order{'s' * (n > 1)} can only be delivered in part. An expedite must bring the rest. It is baked and "
                 "packed, ready for pick-up.")
    if plan["flags"]:
        st.subheader("Not delivered by the fleet")
        st.dataframe(reports.flags_table(plan), hide_index=True, width="stretch")
    else:
        st.success("Every customer is served inside their window.")
    if spare := reports.unused_vehicles(plan):
        st.info("Not needed for this plan: " + ", ".join(spare) + ".")
    for x in k["stale"]:
        st.warning(f"Load {x['load']} ({x['family']}) waits {x['age']} min before leaving, over its freshness limit.")

    if k.get("splits") or k.get("partial"):
        st.subheader("Orders in two deliveries")
        st.dataframe(reports.splits_table(plan), hide_index=True, width="stretch")
    st.subheader("Trips")
    st.dataframe(reports.trips_table(plan), hide_index=True, width="stretch")
    st.subheader("Night at a glance")
    st.plotly_chart(reports.timeline(plan, day), width="stretch", config={"displayModeBar": False})
    fams = {f["id"]: f["name"].lower() for f in plan["inputs"]["families"]}
    st.caption("Average time from oven to departure: "
               + ", ".join(f"{fams[f]} {m} min" for f, m in k["avg_age"].items()))

    with st.expander("How the two stages agreed"):
        for r in plan["rounds"]:
            st.write(f"Round {r['round']}: {r['result']}")
        st.caption("Stage 1 chooses trips and stop order. Stage 2 schedules baking to match. If baking cannot keep "
                   "up, it returns the earliest possible departures and Stage 1 runs again.")
    if len(versions) > 1:
        with st.expander("Compare versions"):
            rows = []
            for v in versions:
                p = store.load_plan(day, v["version"])["kpis"]
                rows.append({"Version": v["version"], "Baking starts": clock(p["bake_start"]), "Packers": p["packers"],
                             "Trips": p["trips"], "Van stops": p["stops"], "Driving (min)": p["drive_min"],
                             "Boxes": p["boxes"]})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


# ---- Orders -----------------------------------------------------------------------
def orders_page() -> None:
    st.title("Orders")
    flash()
    wd = WEEKDAYS[day.weekday()]
    scope = st.radio("Edit", ["day", "week"], horizontal=True, format_func=lambda x: (
        f"Only {day:%A, %B %d}" if x == "day" else f"Standing order for every {day:%A}"))
    if scope == "day":
        lines = store.orders(day)
        st.caption("This day has its own changes." if store.is_edited(day) else "Using the standing order.")
    else:
        lines = store.standing(wd)
    customers = [c for c in store.customers() if c["active"]]
    products = store.products()

    def save(new: list[dict]) -> None:
        store.save_orders(day, new) if scope == "day" else store.save_standing(wd, new)
        done("Orders saved.")

    grid = pd.DataFrame(0, index=[c["id"] for c in customers], columns=[p["id"] for p in products])
    for o in lines:
        if o["customer_id"] in grid.index and o["product_id"] in grid.columns:
            grid.loc[o["customer_id"], o["product_id"]] = o["quantity"]
    grid.insert(0, "Customer", [c["name"] for c in customers])
    edited = st.data_editor(
        grid, hide_index=True, width="stretch", height=min(700, 38 + 35 * len(grid)), disabled=["Customer"],
        key=f"orders_{run}_{scope}_{day}",
        column_config={p["id"]: st.column_config.NumberColumn(p["name"], min_value=0, step=1, required=True)
                       for p in products})
    a, b, _ = st.columns([1, 2, 4])
    if a.button("Save orders", type="primary"):
        save([dict(customer_id=c, product_id=p["id"], quantity=int(edited.loc[c, p["id"]]))
              for c in edited.index for p in products if edited.loc[c, p["id"]] > 0])
    if scope == "day" and store.is_edited(day) and b.button("Go back to the standing order"):
        store.save_orders(day, None)
        done("Standing order restored.")

    st.subheader("Upload a CSV")
    st.caption("Columns: customer, product, quantity. It replaces all orders for the choice above.")
    template = pd.DataFrame([{"customer": customers[0]["name"], "product": products[0]["name"], "quantity": 20}]
                            if customers and products else [], columns=["customer", "product", "quantity"])
    st.download_button("Download a template", template.to_csv(index=False), "orders_template.csv", "text/csv")
    file = st.file_uploader("Orders file", type="csv")
    if file:
        try:
            new = read_orders(file, customers, products)
        except PlanError as e:
            st.error(str(e))
        else:
            st.write(f"{len(new)} order lines for {len({x['customer_id'] for x in new})} customers.")
            if st.button("Replace orders with this file"):
                save(new)


def read_orders(file, customers: list[dict], products: list[dict]) -> list[dict]:
    try:
        df = pd.read_csv(file)
    except (ValueError, UnicodeDecodeError):
        raise PlanError("This file could not be read as a CSV.") from None
    df.columns = [str(c).strip().lower() for c in df.columns]
    if missing := {"customer", "product", "quantity"} - set(df.columns):
        raise PlanError("Missing columns: " + ", ".join(sorted(missing)))
    find_c = {k.lower(): c["id"] for c in customers for k in (c["id"], c["name"])}
    find_p = {k.lower(): p["id"] for p in products for k in (p["id"], p["name"])}
    total, errors = {}, []
    for n, r in enumerate(df.to_dict("records"), 2):
        c, p = find_c.get(str(r["customer"]).strip().lower()), find_p.get(str(r["product"]).strip().lower())
        q = pd.to_numeric(r["quantity"], errors="coerce")
        if not c:
            errors.append(f"Row {n}: unknown customer '{r['customer']}'")
        if not p:
            errors.append(f"Row {n}: unknown product '{r['product']}'")
        if pd.isna(q) or q < 0 or q != int(q):
            errors.append(f"Row {n}: quantity '{r['quantity']}' is not a whole number")
        elif c and p:
            total[c, p] = total.get((c, p), 0) + int(q)
    if errors:
        raise PlanError("\n\n".join(errors[:10]))
    return [dict(customer_id=c, product_id=p, quantity=q) for (c, p), q in total.items() if q]


# ---- Customers --------------------------------------------------------------------
def customers_page() -> None:
    st.title("Customers")
    flash()
    st.caption("Add a customer in the empty last row. Leave latitude and longitude blank to look up the address. "
               "Times use the 24-hour clock.")
    df = pd.DataFrame(store.customers()).astype({"active": bool, "can_split": bool})
    if (df["note"].str.contains("PLACEHOLDER")).any():
        st.warning("Some customers have a placeholder address. Their notes say which.")
    out = st.data_editor(
        df, hide_index=True, num_rows="dynamic", width="stretch", height=640, key=f"customers_{run}",
        column_order=["active", "name", "address", "access", "window_open", "window_close", "service_min", "can_split", "note",
                      "lat", "lon"],
        column_config={
            "active": st.column_config.CheckboxColumn("Active", default=True),
            "name": st.column_config.TextColumn("Name", required=True),
            "address": st.column_config.TextColumn("Address", required=True),
            "access": st.column_config.SelectboxColumn("Access", options=["key", "staffed"], default="key",
                                                       help="key: we let ourselves in. staffed: someone must be there."),
            "window_open": st.column_config.TextColumn("From", default="02:00", required=True),
            "window_close": st.column_config.TextColumn("Until", default="06:30", required=True),
            "service_min": st.column_config.NumberColumn("Minutes at stop", min_value=0, default=5, required=True),
            "can_split": st.column_config.CheckboxColumn("Can split", default=False, help="The order may come in two deliveries. "
                                                         "The first brings at least half of every product."),
            "note": "Note", "lat": "Latitude", "lon": "Longitude"})
    if st.button("Save customers", type="primary"):
        try:
            rows = clean_customers(out, {c["id"]: c for c in store.customers()})
        except PlanError as e:
            st.error(str(e))
        else:
            store.save_customers(rows)
            done("Customers saved.")


def clean_customers(df: pd.DataFrame, old: dict[str, dict]) -> list[dict]:
    ids = [int(i[1:]) for i in df["id"].dropna() if str(i).startswith("C") and str(i)[1:].isdigit()]
    next_id, rows = max(ids, default=0) + 1, []
    for r in df.to_dict("records"):
        r = {k: (None if pd.isna(v) else v) for k, v in r.items()}
        if not r["name"] or not r["address"]:
            raise PlanError("Every customer needs a name and an address.")
        if not r["id"]:
            r["id"], next_id = f"C{next_id:02d}", next_id + 1
        if parse_time(r["window_open"]) >= parse_time(r["window_close"]):
            raise PlanError(f"{r['name']}: 'From' must be earlier than 'Until'.")
        before = old.get(r["id"])
        moved = before and before["address"] != r["address"] and (before["lat"], before["lon"]) == (r["lat"], r["lon"])
        if r["lat"] is None or r["lon"] is None or moved:
            r["lat"], r["lon"] = geocode(r["address"])
            if moved and "PLACEHOLDER" in (r["note"] or ""):
                r["note"] = ""
        r.update(active=int(bool(r["active"])), can_split=int(bool(r["can_split"])), service_min=int(r["service_min"]), note=r["note"] or "",
                 access=r["access"] or "key")
        rows.append(r)
    return rows


# ---- Fleet ------------------------------------------------------------------------
def fleet_page() -> None:
    st.title("Fleet")
    flash()
    st.caption("Add a vehicle in the empty last row. Every vehicle needs its own driver. Vehicles marked as usual are "
               "available every day; you can change that for a single day on the Plan page.")
    out = st.data_editor(
        pd.DataFrame(store.vehicles()).astype({"usual": bool}), hide_index=True, num_rows="dynamic", width="stretch",
        key=f"fleet_{run}", column_order=["name", "capacity", "load_min", "max_trips", "usual"], column_config={
            "name": st.column_config.TextColumn("Name", required=True),
            "capacity": num("Boxes it holds"),
            "load_min": st.column_config.NumberColumn("Minutes to load", min_value=0, step=1, default=10, required=True),
            "max_trips": st.column_config.NumberColumn("Most trips per day", min_value=1, max_value=6, step=1, default=2,
                                                       required=True),
            "usual": st.column_config.CheckboxColumn("Usual", default=False)})
    if st.button("Save fleet", type="primary"):
        try:
            rows = clean_fleet(out)
        except PlanError as e:
            st.error(str(e))
        else:
            store.save_vehicles(rows)
            for key in [k for k in st.session_state if str(k).startswith("vehicles_")]:
                del st.session_state[key]
            done("Fleet saved.")


def clean_fleet(df: pd.DataFrame) -> list[dict]:
    ids = [int(str(i)[1:]) for i in df["id"].dropna() if re.fullmatch(r"V\d+", str(i))]
    next_id, rows = max(ids, default=0) + 1, []
    for r in df.to_dict("records"):
        r = {k: (None if pd.isna(v) else v) for k, v in r.items()}
        name = str(r["name"] or "").strip()
        if not name or r["capacity"] is None or r["load_min"] is None or r["max_trips"] is None:
            raise PlanError("Every vehicle needs a name, a size, a loading time and a number of trips.")
        if not r["id"]:
            r["id"], next_id = f"V{next_id}", next_id + 1
        rows.append(dict(id=r["id"], name=name, capacity=int(r["capacity"]), load_min=int(r["load_min"]),
                         max_trips=int(r["max_trips"]), usual=int(bool(r["usual"]))))
    if len({x["name"].lower() for x in rows}) < len(rows):
        raise PlanError("Two vehicles have the same name.")
    if not any(x["usual"] for x in rows):
        raise PlanError("Mark at least one vehicle as usual.")
    return rows


# ---- Routes -----------------------------------------------------------------------
@st.cache_data(ttl=86400, show_spinner="Loading roads")
def road(points: tuple) -> list:
    return route_shape(list(points)) or list(points)


def routes_page() -> None:
    st.title("Routes")
    if not need_plan():
        return
    pick = st.segmented_control("Show", range(len(plan["jobs"])), selection_mode="multi",
                                default=list(range(len(plan["jobs"]))),
                                format_func=lambda r: reports.trip_label(plan, r), key=f"trips_{run}_{day}_{version}")
    s = plan["inputs"]["settings"]
    cust = {c["id"]: c for c in plan.get("deliveries") or plan["inputs"]["customers"]}
    base = (s["depot_lat"], s["depot_lon"])
    shapes = {r: road((base, *[(cust[c]["lat"], cust[c]["lon"]) for c in plan["jobs"][r]["stops"]], base))
              for r in pick}
    st.plotly_chart(reports.route_map(plan, sorted(pick), shapes), width="stretch",
                    config={"displayModeBar": False, "scrollZoom": True})
    for r in sorted(pick):
        t = plan["bake"]["trips"][r]
        back = "" if t["back"] is None else f", back {clock(t['back'])}"
        st.subheader(f"{reports.trip_label(plan, r)}: leaves {clock(t['depart'])}{back}")
        sheet = reports.driver_sheet(plan, r)
        st.dataframe(sheet, hide_index=True, width="stretch")
        st.download_button("Download driver sheet", sheet.to_csv(index=False), f"driver_{day}_{r + 1}.csv",
                           "text/csv", key=f"dl{r}")


# ---- Bake schedule ----------------------------------------------------------------
def bake_page() -> None:
    st.title("Bake schedule")
    if not need_plan():
        return
    st.plotly_chart(reports.timeline(plan, day), width="stretch", config={"displayModeBar": False})
    a, b = st.tabs(["Step by step", "Oven loads"])
    sheet = reports.baker_sheet(plan)
    a.dataframe(sheet, hide_index=True, width="stretch", height=min(700, 38 + 35 * len(sheet)))
    a.download_button("Download baker sheet", sheet.to_csv(index=False), f"baker_{day}.csv", "text/csv")
    b.dataframe(reports.loads_table(plan), hide_index=True, width="stretch")
    extra = plan["inputs"]["settings"]["door_min"]
    b.caption(f"Bread loads get {extra} extra minute(s) each time the oven is opened while they bake.")


# ---- Packers ----------------------------------------------------------------------
def packers_page() -> None:
    st.title("Packers")
    if not need_plan():
        return
    shifts = reports.packer_shifts(plan)
    st.subheader("Shifts")
    st.dataframe(shifts, hide_index=True, width="stretch")
    st.plotly_chart(reports.timeline(plan, day, packers_only=True), width="stretch", config={"displayModeBar": False})
    st.subheader("Schedule")
    for tab, n in zip(st.tabs([f"Packer {n}" for n in shifts["Packer"]]), shifts["Packer"]):
        sheet = reports.packer_sheet(plan, n)
        tab.dataframe(sheet, hide_index=True, width="stretch")
        tab.download_button("Download schedule", sheet.to_csv(index=False), f"packer_{n}_{day}.csv", "text/csv",
                            key=f"packer{n}")
    st.subheader("Boxes for each customer")
    st.caption("The last stop is first, so its boxes go in the vehicle first.")
    for r, tab in enumerate(st.tabs([reports.trip_label(plan, r) for r in range(len(plan["jobs"]))])):
        sheet = reports.packing_list(plan, r)
        tab.dataframe(sheet, hide_index=True, width="stretch")
        tab.download_button("Download list", sheet.to_csv(index=False), f"boxes_{day}_{r + 1}.csv", "text/csv",
                            key=f"boxes{r}")


# ---- Capacity ---------------------------------------------------------------------
def capacity_page() -> None:
    st.title("Capacity test")
    st.caption(f"Grows the orders of {day:%A, %B %d} for your current customers until something no longer fits.")
    inputs = store.inputs(day)
    if not inputs["orders"]:
        st.info("There are no orders for this day.")
        return
    s = inputs["settings"]
    st.subheader("What if you had")
    labels = {"max_packers": "Packers", "bakers": "People loading ovens", "croissant_ovens": "Croissant ovens",
              "bread_levels": "Bread decks"}
    whatif = dict(s)
    for col, key in zip(st.columns(len(KNOBS)), KNOBS):
        whatif[key] = col.number_input(labels[key], 1, 30, int(s[key]), key=f"cap_{run}_{key}_{s[key]}",
                                       help=f"You have {s[key]} now.")
    fleet = store.vehicles()
    now_ids = [v["id"] for v in s["vehicles"]]
    table = st.data_editor(
        pd.DataFrame([{"Use": v["id"] in now_ids, "Vehicle": v["name"], "Boxes": v["capacity"], "Trips": v["max_trips"]}
                      for v in fleet]), hide_index=True, disabled=["Vehicle"], key=f"cap_fleet_{run}_{day}_{input_hash({'v': fleet, 'n': now_ids})}",
        column_config={"Boxes": num("Boxes"), "Trips": num("Most trips")})
    st.caption("Try other vehicles, sizes or trips. This does not change your fleet.")
    whatif["vehicles"] = [{**v, "capacity": int(row["Boxes"]), "max_trips": int(row["Trips"])}
                          for v, row in zip(fleet, table.to_dict("records")) if row["Use"]]
    if not whatif["vehicles"]:
        st.warning("Choose at least one vehicle.")
        return
    changed = set_up_key(whatif) != set_up_key(s)
    base_key = input_hash(inputs)
    saved = st.session_state.setdefault("capacity", {})
    if st.button("Run the test", type="primary"):
        try:
            with st.status("Starting the test", expanded=True) as status:
                st.caption("This usually takes a minute or two. Trying other set-ups for the same day is faster.")
                say = lambda text: status.update(label=text)
                active = {o["customer_id"] for o in inputs["orders"]}
                matrix, _ = travel_matrix(store, s, [c for c in inputs["customers"] if c["id"] in active])
                if saved.get("key") != base_key:
                    test = CapacityTest(inputs, matrix, say)
                    now = test.run(s, "Now")
                    saved.clear()
                    saved.update(key=base_key, test=test, now=now, more=test.one_more(s, now, [v for v in fleet if v["id"] not in now_ids]) if now["all"] else [])
                test = saved["test"]
                test.progress = say
                saved["knobs"] = set_up_key(whatif)
                saved["new"] = test.run(whatif, "With your changes",
                                        saved["now"] if more_or_equal(whatif, s) else None) if changed else None
                status.update(label="Test done", state="complete", expanded=False)
        except PlanError as e:
            st.error(str(e))
            return
    if saved.get("key") != base_key:
        st.info("Run the test to see the most you can bake, pack and deliver.")
        return
    if saved["knobs"] != set_up_key(whatif):
        st.warning("You changed the set-up. Run the test again to update the results.")
    show_capacity(saved, inputs)


def show_capacity(saved: dict, inputs: dict) -> None:
    test, now, new = saved["test"], saved["now"], saved["new"]
    today = test.boxes({})
    size = lambda pct: f"{test.all_boxes(pct):,}" + ("+" if pct >= TOP else "") if pct else "Does not fit"
    grown = lambda pct: None if not pct else f"{pct - 100:+d}%"
    limit = lambda r: STAGES[min(r["stages"], key=r["stages"].get)]
    cols = st.columns(4)
    cols[0].metric("Today's orders", f"{today:,} boxes")
    cols[1].metric("Most you can deliver now", size(now["all"]), grown(now["all"]))
    if new:
        cols[2].metric("Most with your changes", size(new["all"]), grown(new["all"]))
    cols[3].metric("First limit", limit(new or now))
    if not now["all"]:
        st.warning("The quick test cannot fit even today's orders, so growth was not tested. The Plan page may still find a plan.")
    if now["packers"]:
        st.caption(f"Packers needed at that size: {now['packers']} now"
                   + (f", {new['packers']} with your changes." if new and new["packers"] else "."))

    st.subheader("How much of each product")
    names = {p["id"]: p["name"] for p in inputs["products"]}
    fams = {f["id"]: f["name"] for f in inputs["families"]}
    every = lambda pct: test.pieces({f: pct for f in fams}) if pct else {}
    a, b, c = test.pieces({}), every(now["all"]), every(new["all"]) if new else {}
    st.dataframe(pd.DataFrame([{"Product": n, "Today": a[p], "Most now": b.get(p),
                                **({"Most with your changes": c.get(p)} if new else {})}
                               for p, n in names.items() if p in a]), hide_index=True, width="stretch")
    st.caption("Pieces per night when every product grows together.")

    st.subheader("If only one type grows")
    kind = {p["id"]: p["family"] for p in inputs["products"]}

    def total(f, pct):
        return sum(q for p, q in test.pieces({f: pct}).items() if kind[p] == f) if pct else None
    st.dataframe(pd.DataFrame([{"Type": fams[f], "Today": total(f, 100), "Most now": total(f, pct),
                                **({"Most with your changes": total(f, new["only"][f])} if new else {})}
                               for f, pct in now["only"].items()]), hide_index=True, width="stretch")
    st.caption(f"Pieces per night while the other types stay as they are. The test stops at {TOP // 100} times today's orders.")

    st.subheader("Where the limit is")
    in_boxes = lambda r: {k: test.all_boxes(v) if v else 0 for k, v in r["stages"].items()}
    st.plotly_chart(reports.capacity_chart(in_boxes(now), in_boxes(new) if new else None, STAGES, today,
                                           test.all_boxes(TOP)), width="stretch", config={"displayModeBar": False})
    st.caption("What each stage could handle if all the others had plenty. The shortest bar limits you. "
               "Stages also wait for each other, so the real total can be a little lower.")

    if saved["more"]:
        st.subheader("What one more of each adds")
        extra = lambda new_pct, old_pct: test.all_boxes(new_pct) - test.all_boxes(old_pct)
        st.dataframe(pd.DataFrame([{"Change": m["name"], "Extra boxes delivered": extra(m["all"], now["all"]),
                                    "Extra boxes baked and packed": extra(m["make"], now["make"])}
                                   for m in saved["more"]]), hide_index=True, width="stretch")
        st.caption(f"Compared with your set-up now. Without the vehicle limit you could bake and pack "
                   f"{size(now['make'])} boxes in time for today's departures.")
    st.caption("Results are the least you can expect, in steps of 5%. The full planner may fit slightly more.")


# ---- Settings ---------------------------------------------------------------------
def settings_page() -> None:
    st.title("Settings")
    flash()
    s = store.settings()
    with st.form("settings"):
        a, b, c = st.columns(3)
        a.subheader("Delivery hours")
        s["first_departure"] = a.text_input("Earliest departure", s["first_departure"])
        s["last_return"] = a.text_input("Latest return", s["last_return"])
        b.subheader("Bakery")
        s["bread_start"] = b.text_input("Bread baking can start", s["bread_start"], help="12:00 or later means the evening before.")
        s["croissant_start"] = b.text_input("Croissant baking can start", s["croissant_start"])
        s["croissant_ovens"] = b.number_input("Croissant ovens", 1, 10, s["croissant_ovens"])
        s["bread_levels"] = b.number_input("Bread oven decks", 1, 20, s["bread_levels"])
        s["door_min"] = b.number_input("Extra minutes per door opening", 0, 10, s["door_min"])
        s["bakers"] = b.number_input("People loading the ovens", 1, 10, s["bakers"], help="Each loads or unloads one deck or oven at a time.")
        s["max_packers"] = b.number_input("Most packers", 1, 20, s["max_packers"])
        c.subheader("Delivery")
        s["traffic"] = c.number_input("Traffic multiplier", 0.5, 4.0, float(s["traffic"]), 0.05, help="1.0 is an empty road.")
        s["buffer_min"] = c.number_input("Safety margin before each deadline (min)", 0, 120, s["buffer_min"])
        s["second_by"] = c.text_input("Second delivery by", s["second_by"], help="Deadline for the rest of a split order.")
        s["allow_partial"] = c.checkbox("Allow partial deliveries", s["allow_partial"], help="Only for customers who accept split orders. "
                                        "They get at least half of every product, and the rest is flagged for an expedite.")
        s["car_after"] = c.text_input("Car and expedite possible from", s["car_after"])
        s["car_max_drive"] = c.number_input("Longest car drive (min)", 0, 120, s["car_max_drive"])
        s["route_seconds"] = c.number_input("Route solving time (s)", 1, 60, s["route_seconds"])
        s["bake_seconds"] = c.number_input("Bake solving time (s)", 2, 120, s["bake_seconds"])
        s["depot_address"] = c.text_input("Base address", s["depot_address"])
        if st.form_submit_button("Save settings", type="primary"):
            try:
                for key in ("first_departure", "last_return", "bread_start", "croissant_start", "second_by", "car_after"):
                    parse_time(s[key])
                if s["depot_address"] != store.settings()["depot_address"]:
                    s["depot_lat"], s["depot_lon"] = geocode(s["depot_address"])
            except PlanError as e:
                st.error(str(e))
            else:
                store.save_settings(s)
                done("Settings saved.")

    st.subheader("Baking and packing")
    fam = st.data_editor(pd.DataFrame(store.families()), hide_index=True, width="stretch", key=f"families_{run}",
                         disabled=["name"], column_order=["name", "units_per_load", "fill_min", "bake_min", "empty_min", "units_per_box",
                                                          "pack_sec", "max_age_min"], column_config={
        "name": "Type", "units_per_load": num("Units per oven or deck"), "fill_min": num("Load (min)"), "empty_min": num("Unload (min)"), "bake_min": num("Bake (min)"),
        "units_per_box": num("Units per box"), "pack_sec": num("Seconds to pack a box"),
        "max_age_min": num("Freshness limit (min)", "Longest wait from oven to departure. The app adds packers to stay within it. If that is not enough, it flags the load.")})
    st.subheader("Products")
    st.caption("Products of the same type can share a box. Croissant flavors can also share an oven, and then cool "
               "for the longest time any of them needs. A bread deck takes one product.")
    prod = st.data_editor(pd.DataFrame(store.products()), hide_index=True, width="stretch", num_rows="dynamic",
                          key=f"products_{run}", column_config={
        "id": st.column_config.TextColumn("Code", required=True), "name": st.column_config.TextColumn("Name", required=True),
        "family": st.column_config.SelectboxColumn("Type", options=[f["id"] for f in store.families()], required=True),
        "cool_min": st.column_config.NumberColumn("Cooling (min)", min_value=0, step=1, default=10, required=True)})
    if st.button("Save products", type="primary"):
        if prod["id"].duplicated().any() or prod.isna().any().any():
            st.error("Every product needs its own code, a name, a type and a cooling time.")
        else:
            store.save_catalog([{k: int(v) if k not in ("id", "name", "oven") else v for k, v in r.items()}
                                for r in fam.to_dict("records")],
                               [{**r, "cool_min": int(r["cool_min"])} for r in prod.to_dict("records")])
            done("Products saved.")

    st.subheader("Sample data")
    if st.checkbox("I want to erase all changes and saved plans") and st.button("Reload sample data"):
        store.reset()
        done("Sample data reloaded.")


def num(label: str, help: str | None = None):
    return st.column_config.NumberColumn(label, min_value=1, step=1, required=True, help=help)


st.navigation([
    st.Page(plan_page, title="Plan", icon=":material/event_available:", default=True),
    st.Page(orders_page, title="Orders", icon=":material/receipt_long:", url_path="orders"),
    st.Page(customers_page, title="Customers", icon=":material/storefront:", url_path="customers"),
    st.Page(fleet_page, title="Fleet", icon=":material/local_shipping:", url_path="fleet"),
    st.Page(routes_page, title="Routes", icon=":material/map:", url_path="routes"),
    st.Page(bake_page, title="Bake schedule", icon=":material/bakery_dining:", url_path="bake"),
    st.Page(packers_page, title="Packers", icon=":material/package_2:", url_path="packers"),
    st.Page(capacity_page, title="Capacity test", icon=":material/speed:", url_path="capacity"),
    st.Page(settings_page, title="Settings", icon=":material/tune:", url_path="settings"),
]).run()
