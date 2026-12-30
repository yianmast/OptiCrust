"""Database access. SQLite by default, Postgres through DATABASE_URL.

Every table carries a bakery_id so more bakeries can be added later.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import sqlalchemy as sa

from .core import DEFAULT_FAMILIES, DEFAULT_PRODUCTS, DEFAULT_SETTINGS, DEFAULT_VEHICLES, WEEKDAYS

SEED = Path(__file__).resolve().parent.parent / "data" / "seed"
meta = sa.MetaData()


def _table(name, *cols):
    return sa.Table(name, meta, sa.Column("bakery_id", sa.String, primary_key=True), *cols)


S, I, F, PK = sa.String, sa.Integer, sa.Float, dict(primary_key=True)
settings_t = _table("settings", sa.Column("body", sa.Text))
families_t = _table("families", sa.Column("id", S, **PK), sa.Column("name", S), sa.Column("oven", S),
                    sa.Column("units_per_load", I), sa.Column("bake_min", I), sa.Column("units_per_box", I),
                    sa.Column("pack_sec", I), sa.Column("max_age_min", I),
                    sa.Column("fill_min", I, server_default="0"), sa.Column("empty_min", I, server_default="0"),
                    sa.Column("position", I))
products_t = _table("products", sa.Column("id", S, **PK), sa.Column("name", S), sa.Column("family", S),
                    sa.Column("cool_min", I), sa.Column("position", I))
customers_t = _table("customers", sa.Column("id", S, **PK), sa.Column("name", S), sa.Column("address", S),
                     sa.Column("lat", F), sa.Column("lon", F), sa.Column("access", S),
                     sa.Column("window_open", S), sa.Column("window_close", S), sa.Column("service_min", I),
                     sa.Column("active", I), sa.Column("can_split", I, server_default="0"), sa.Column("note", S))
vehicles_t = _table("vehicles", sa.Column("id", S, **PK), sa.Column("name", S), sa.Column("capacity", I),
                    sa.Column("load_min", I), sa.Column("max_trips", I), sa.Column("usual", I), sa.Column("position", I))
day_vehicles_t = _table("day_vehicles", sa.Column("day", S, **PK), sa.Column("vehicle_id", S, **PK))
standing_t = _table("standing_orders", sa.Column("weekday", S, **PK), sa.Column("customer_id", S, **PK),
                    sa.Column("product_id", S, **PK), sa.Column("quantity", I))
orders_t = _table("orders", sa.Column("day", S, **PK), sa.Column("customer_id", S, **PK),
                  sa.Column("product_id", S, **PK), sa.Column("quantity", I))
edited_t = _table("edited_days", sa.Column("day", S, **PK))
travel_t = _table("travel_cache", sa.Column("from_key", S, **PK), sa.Column("to_key", S, **PK),
                  sa.Column("seconds", I), sa.Column("source", S))
plans_t = _table("plans", sa.Column("day", S, **PK), sa.Column("version", I, **PK),
                 sa.Column("created", S), sa.Column("body", sa.Text))


class Store:
    def __init__(self, url: str = "sqlite://", bakery_id: str = "demo"):
        url = url.replace("postgres://", "postgresql://", 1)
        kw = {}
        if url == "sqlite://":      # private in-memory database, one per Store
            kw = dict(poolclass=sa.pool.StaticPool, connect_args={"check_same_thread": False})
        self.engine = sa.create_engine(url, **kw)
        self.bakery = bakery_id
        meta.create_all(self.engine)
        self._add_missing_columns()
        with self.engine.connect() as c:
            new = c.execute(sa.select(settings_t).where(settings_t.c.bakery_id == bakery_id)).first() is None
        if new:
            self.reset()
        elif not self._read(vehicles_t):
            self._start_fleet()

    def _add_missing_columns(self) -> None:
        """Bring a database made by an earlier version up to date."""
        for table, column in (("customers", "can_split"), ("families", "fill_min"), ("families", "empty_min")):
            if column not in {c["name"] for c in sa.inspect(self.engine).get_columns(table)}:
                with self.engine.begin() as con:
                    con.execute(sa.text(f"ALTER TABLE {table} ADD COLUMN {column} INTEGER DEFAULT 0"))

    def _start_fleet(self) -> None:
        """Turn the single van of an earlier version into the first vehicle of the fleet."""
        old = json.loads(self._read(settings_t)[0]["body"])
        first = {**DEFAULT_VEHICLES[0], "capacity": old.get("van_capacity", DEFAULT_VEHICLES[0]["capacity"]),
                 "load_min": old.get("load_min", DEFAULT_VEHICLES[0]["load_min"]),
                 "max_trips": old.get("max_trips", DEFAULT_VEHICLES[0]["max_trips"])}
        self.save_vehicles([first, *DEFAULT_VEHICLES[1:]])

    # ---- generic ---------------------------------------------------------------
    def _read(self, table, *where) -> list[dict]:
        q = sa.select(table).where(table.c.bakery_id == self.bakery, *where)
        with self.engine.connect() as c:
            return [{k: v for k, v in r.items() if k != "bakery_id"} for r in c.execute(q).mappings()]

    def _replace(self, con, table, rows: list[dict], *where) -> None:
        con.execute(sa.delete(table).where(table.c.bakery_id == self.bakery, *where))
        if rows:
            con.execute(sa.insert(table), [{**r, "bakery_id": self.bakery} for r in rows])

    def reset(self) -> None:
        """Load the sample bakery, replacing everything."""
        def csv(name):
            df = pd.read_csv(SEED / name, keep_default_na=False)
            return [{k: getattr(v, "item", lambda v=v: v)() for k, v in r.items()} for r in df.to_dict("records")]
        with self.engine.begin() as con:
            self._replace(con, settings_t, [{"body": json.dumps(DEFAULT_SETTINGS)}])
            self._replace(con, families_t, _numbered(DEFAULT_FAMILIES))
            self._replace(con, products_t, _numbered(DEFAULT_PRODUCTS))
            self._replace(con, vehicles_t, _numbered(DEFAULT_VEHICLES))
            self._replace(con, customers_t, csv("customers.csv"))
            self._replace(con, standing_t, csv("standing_orders.csv"))
            self._replace(con, travel_t, csv("travel.csv"))
            for t in (orders_t, edited_t, plans_t, day_vehicles_t):
                self._replace(con, t, [])

    # ---- settings and master data -------------------------------------------------
    def settings(self) -> dict:
        saved = json.loads(self._read(settings_t)[0]["body"])
        return {**DEFAULT_SETTINGS, **{k: v for k, v in saved.items() if k in DEFAULT_SETTINGS}}

    def save_settings(self, s: dict) -> None:
        with self.engine.begin() as con:
            self._replace(con, settings_t, [{"body": json.dumps(s)}])

    def families(self): return _in_order(self._read(families_t))
    def products(self): return _in_order(self._read(products_t))
    def customers(self): return sorted(self._read(customers_t), key=lambda c: c["id"])

    def save_catalog(self, families: list[dict], products: list[dict]) -> None:
        with self.engine.begin() as con:
            self._replace(con, families_t, _numbered(families))
            self._replace(con, products_t, _numbered(products))

    def save_customers(self, rows: list[dict]) -> None:
        keep = [r["id"] for r in rows]
        with self.engine.begin() as con:
            self._replace(con, customers_t, rows)
            for t in (standing_t, orders_t):
                con.execute(sa.delete(t).where(t.c.bakery_id == self.bakery, t.c.customer_id.not_in(keep)))

    # ---- fleet ------------------------------------------------------------------
    def vehicles(self) -> list[dict]:
        return _in_order(self._read(vehicles_t))

    def save_vehicles(self, rows: list[dict]) -> None:
        with self.engine.begin() as con:
            self._replace(con, vehicles_t, _numbered(rows))
            con.execute(sa.delete(day_vehicles_t).where(day_vehicles_t.c.bakery_id == self.bakery,
                                                        day_vehicles_t.c.vehicle_id.not_in([r["id"] for r in rows])))

    def day_vehicles(self, day: date) -> list[dict]:
        """Vehicles available that day: the day's own choice, or the usual ones."""
        chosen = {r["vehicle_id"] for r in self._read(day_vehicles_t, day_vehicles_t.c.day == day.isoformat())}
        fleet = self.vehicles()
        return [v for v in fleet if v["id"] in chosen] or [v for v in fleet if v["usual"]] or fleet[:1]

    def save_day_vehicles(self, day: date, ids: list[str]) -> None:
        d = day.isoformat()
        usual = {v["id"] for v in self.vehicles() if v["usual"]}
        with self.engine.begin() as con:        # the usual choice is not stored, so later fleet changes apply
            self._replace(con, day_vehicles_t, [] if set(ids) == usual else [dict(day=d, vehicle_id=i) for i in ids],
                          day_vehicles_t.c.day == d)

    # ---- orders ----------------------------------------------------------------
    def standing(self, weekday: str) -> list[dict]:
        return _lines(self._read(standing_t, standing_t.c.weekday == weekday))

    def save_standing(self, weekday: str, lines: list[dict]) -> None:
        with self.engine.begin() as con:
            self._replace(con, standing_t, [{**x, "weekday": weekday} for x in lines if x["quantity"] > 0],
                          standing_t.c.weekday == weekday)

    def is_edited(self, day: date) -> bool:
        return bool(self._read(edited_t, edited_t.c.day == day.isoformat()))

    def orders(self, day: date) -> list[dict]:
        """The day's own orders if it was edited, otherwise that weekday's standing orders."""
        if self.is_edited(day):
            return _lines(self._read(orders_t, orders_t.c.day == day.isoformat()))
        return self.standing(WEEKDAYS[day.weekday()])

    def save_orders(self, day: date, lines: list[dict] | None) -> None:
        """None removes the day's changes, so standing orders apply again."""
        d = day.isoformat()
        with self.engine.begin() as con:
            self._replace(con, orders_t, [{**x, "day": d} for x in lines or [] if x["quantity"] > 0],
                          orders_t.c.day == d)
            self._replace(con, edited_t, [] if lines is None else [{"day": d}], edited_t.c.day == d)

    # ---- travel cache --------------------------------------------------------------
    def travel(self) -> dict:
        return {(r["from_key"], r["to_key"]): r["seconds"] for r in self._read(travel_t)}

    def add_travel(self, new: dict) -> None:
        if new:
            with self.engine.begin() as con:
                con.execute(sa.insert(travel_t), [
                    dict(bakery_id=self.bakery, from_key=a, to_key=b, seconds=s, source="osrm")
                    for (a, b), s in new.items()])

    # ---- plans ---------------------------------------------------------------------
    def inputs(self, day: date) -> dict:
        return dict(settings={**self.settings(), "vehicles": self.day_vehicles(day)}, families=self.families(), products=self.products(),
                    customers=self.customers(), orders=self.orders(day))

    def save_plan(self, day: date, plan: dict) -> int:
        version = max((v["version"] for v in self.plan_versions(day)), default=0) + 1
        with self.engine.begin() as con:
            con.execute(sa.insert(plans_t), dict(
                bakery_id=self.bakery, day=day.isoformat(), version=version,
                created=datetime.now(timezone.utc).isoformat(timespec="seconds"), body=json.dumps(plan)))
        return version

    def plan_versions(self, day: date) -> list[dict]:
        q = (sa.select(plans_t.c.version, plans_t.c.created)
             .where(plans_t.c.bakery_id == self.bakery, plans_t.c.day == day.isoformat())
             .order_by(plans_t.c.version.desc()))
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def load_plan(self, day: date, version: int) -> dict:
        return json.loads(self._read(plans_t, plans_t.c.day == day.isoformat(), plans_t.c.version == version)[0]["body"])


def _numbered(rows: list[dict]) -> list[dict]:
    return [{**r, "position": i} for i, r in enumerate(rows)]


def _in_order(rows: list[dict]) -> list[dict]:
    rows = sorted(rows, key=lambda r: r["position"])
    return [{k: v for k, v in r.items() if k != "position"} for r in rows]


def _lines(rows: list[dict]) -> list[dict]:
    rows = [{k: r[k] for k in ("customer_id", "product_id", "quantity")} for r in rows]
    return sorted(rows, key=lambda r: (r["customer_id"], r["product_id"]))
