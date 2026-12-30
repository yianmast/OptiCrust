"""Turns a saved plan into tables and figures. No Streamlit in here."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.graph_objects as go

from .core import EXPEDITE, SECOND, clock

# Colorblind-checked categorical colors; each product family keeps its own.
FAMILY_COLOR = {"croissant": "#257de0", "loaf": "#f47230", "baguette": "#00b894"}
TRIP_COLOR = ["#257de0", "#f47230", "#00b894"]
VAN_COLOR = "#8a8a8a"
HANDS_COLOR = "#c2c2c2"
NEUTRAL = "#a3a9a5"
BRAND = "#14532d"
INK, MUTED, GRID = "#000000", "#666666", "#e7e7e7"


def _names(plan):
    i = plan["inputs"]
    return ({c["id"]: c for c in plan.get("deliveries") or i["customers"]}, {p["id"]: p["name"] for p in i["products"]},
            {f["id"]: f["name"] for f in i["families"]})


def trip_label(plan: dict, r: int) -> str:
<<<<<<< Updated upstream
    return "Car" if plan["jobs"][r]["kind"] == "car" else f"Trip {r + 1}"
=======
    job = plan["jobs"][r]
    if job["kind"] == "car":
        return _vehicle(job)
    if len({j.get("vehicle") for j in plan["jobs"] if j["kind"] == "van"}) > 1:
        return f"{job['vehicle_name']}, trip {job['number'] + 1}"
    return f"Trip {r + 1}"


def _vehicle(job: dict) -> str:
    if job["kind"] != "car":
        return job.get("vehicle_name", "Van")
    rest = [c.endswith(EXPEDITE) for c in job["stops"]]
    return "Expedite" if all(rest) else "Car and expedite" if any(rest) else "Car"


def _loading(plan: dict, r: int) -> int:
    return plan["jobs"][r].get("load_min", plan["inputs"]["settings"].get("load_min", 10))


def unused_vehicles(plan: dict) -> list[str]:
    used = {j.get("vehicle") for j in plan["jobs"]}
    return [v["name"] for v in plan["inputs"]["settings"].get("vehicles", []) if v["id"] not in used]
>>>>>>> Stashed changes


def _span(load: dict) -> tuple[int, int]:
    """When the oven or deck is occupied, loading and unloading included."""
    return load.get("fill", load["start"]), load.get("out", load["end"])


def slot_label(load: dict) -> str:
    return f"Croissant oven {load['slot']}" if load["oven"] == "croissant" else f"Bread deck {load['slot']}"


def _mix(products: dict, names: dict) -> str:
    return ", ".join(f"{q} {names[p]}" for p, q in products.items())


def trips_table(plan: dict) -> pd.DataFrame:
    rows = []
    for r, (j, t) in enumerate(zip(plan["jobs"], plan["bake"]["trips"])):
        rows.append({"Trip": trip_label(plan, r), "Leaves": clock(t["depart"]),
                     "Back": "" if t["back"] is None else clock(t["back"]),
                     "Stops": len(j["stops"]), "Boxes": j["total_boxes"],
                     "Driving (min)": j.get("drive_min")})
    return pd.DataFrame(rows).astype({"Driving (min)": "Int64"})


def driver_sheet(plan: dict, r: int) -> pd.DataFrame:
    cust, _, fams = _names(plan)
    job, t = plan["jobs"][r], plan["bake"]["trips"][r]
    rows = []
    for i, cid in enumerate(job["stops"]):
        c, d = cust[cid], plan["demand"][cid]
        row = {"Stop": i + 1, "Arrive": clock(t["arrive"][i]) if t["arrive"] else "",
               "Customer": c["name"], "Address": c["address"],
               "Window": f"{clock_text(c['window_open'])} to {clock_text(c['window_close'])}",
               "Access": "Key or code" if c["access"] == "key" else "Staff receives", "Boxes": d["total_boxes"]}
        for f, n in fams.items():
            row[f"Boxes of {n.lower()}"] = d["boxes"].get(f, 0)
        row["Note"] = c["note"] or ""
        rows.append(row)
    return pd.DataFrame(rows)


def clock_text(hhmm: str) -> str:
    h, m = hhmm.split(":")[:2]
    return clock(int(h) * 60 + int(m))


def flags_table(plan: dict) -> pd.DataFrame:
    cust, prods, _ = _names(plan)
    return pd.DataFrame([{
        "Customer": cust[f["customer"]]["name"],
        "What to do": (f"🚨 Expedite the rest, leave {clock(f['latest_leave'])} at the latest" if f.get("expedite")
                       else f"🚗 Take by car, leave {clock(f['latest_leave'])} at the latest" if f["car"]
                       else "⚠️ Not baked. Change the window, order or van hours"),
        "Drive from base (min)": f["drive_min"],
        "Boxes": plan["demand"][f["customer"]]["total_boxes"],
        "Contents": _mix(plan["demand"][f["customer"]]["products"], prods),
    } for f in plan["flags"]])


def splits_table(plan: dict) -> pd.DataFrame:
    """Orders that arrive in two deliveries."""
    cust, prods, _ = _names(plan)
    trip = {c: r for r, j in enumerate(plan["jobs"]) for c in j["stops"]}
    when = {c: a for j, t in zip(plan["jobs"], plan["bake"]["trips"]) for c, a in zip(j["stops"], t["arrive"])}
    rows = []
    for cid, c in cust.items():
        if cid.endswith((SECOND, EXPEDITE)) or cid + SECOND in cust or cid + EXPEDITE in cust:
            d = plan["demand"][cid]
            rows.append({"Delivery": c["name"], "On": trip_label(plan, trip[cid]), "Arrives": clock(when[cid]) if cid in when else f"By {clock_text(c['window_close'])}",
                         "Boxes": d["total_boxes"], "Contents": _mix(d["products"], prods)})
    return pd.DataFrame(sorted(rows, key=lambda r: r["Delivery"]))


def baker_sheet(plan: dict) -> pd.DataFrame:
    """Every oven, packing and van action in time order."""
    _, prods, fams = _names(plan)
    rows = []
    for l in plan["bake"]["loads"]:
        what = _mix(l["products"], prods)
        fill, out = _span(l)
        rows.append((fill, 1, "Load", slot_label(l), f"{what} (baking from {clock(l['start'])})"))
        rows.append((l["end"], 0, "Unload", slot_label(l), f"{what} (done {clock(out)})"))
    for p in plan["bake"]["packs"]:
        rows.append((p["start"], 2, "Pack", f"Packer {p['packer']}",
                     f"{p['units']} {fams[p['family']].lower()} from load {p['load']} for "
                     f"{trip_label(plan, p['trip']).lower()} (done {clock(p['end'])})"))
    load = plan["inputs"]["settings"]["load_min"]
    for r, (j, t) in enumerate(zip(plan["jobs"], plan["bake"]["trips"])):
        rows.append((t["depart"] - load, 3, "Load vehicle", trip_label(plan, r), f"{j['total_boxes']} boxes"))
        rows.append((t["depart"], 4, "Leaves", trip_label(plan, r), f"{len(j['stops'])} stops"))
    rows.sort(key=lambda x: (x[0], x[1], x[3]))
    return pd.DataFrame([(clock(a), b, c, d) for a, _, b, c, d in rows], columns=["Time", "Action", "Where", "What"])


def _packing_tasks(plan: dict) -> list[dict]:
    """Packing jobs in time order, with the boxes finished by the end of each."""
    done: dict[tuple, int] = {}
    out = []
    for p in sorted(plan["bake"]["packs"], key=lambda p: (p["end"], p["start"], p["load"])):
        job, key = plan["jobs"][p["trip"]], (p["trip"], p["family"])
        total, units = job["boxes"][p["family"]], job["units"][p["family"]]
        before = done.get(key, 0)
        done[key] = before + p["units"]
        boxes = total * done[key] // units - total * before // units
        out.append({**p, "boxes": boxes})
    return sorted(out, key=lambda p: (p["start"], p["packer"]))


def packer_shifts(plan: dict) -> pd.DataFrame:
    rows, tasks = [], _packing_tasks(plan)
    for n in sorted({p["packer"] for p in tasks}):
        mine = [p for p in tasks if p["packer"] == n]
        busy = sum(p["end"] - p["start"] for p in mine)
        rows.append({"Packer": n, "Starts": clock(min(p["start"] for p in mine)),
                     "Finishes": clock(max(p["end"] for p in mine)), "Boxes": sum(p["boxes"] for p in mine),
                     "Packing (min)": busy})
    return pd.DataFrame(rows)


def packer_sheet(plan: dict, packer: int) -> pd.DataFrame:
    """One packer's jobs in order."""
    _, prods, fams = _names(plan)
    load = {l["id"]: l for l in plan["bake"]["loads"]}
    return pd.DataFrame([{
        "Start": clock(p["start"]), "Finish": clock(p["end"]), "Minutes": p["end"] - p["start"],
        "Pack": fams[p["family"]], "Pieces": p["units"], "Boxes": p["boxes"],
        "Contents": _mix(p.get("products") or load[p["load"]]["products"], prods),
        "Taken from": f"{slot_label(load[p['load']])}, out at {clock(_span(load[p['load']])[1])}",
        "For": trip_label(plan, p["trip"]),
        "Vehicle loads at": clock(plan["bake"]["trips"][p["trip"]]["depart"] - plan["inputs"]["settings"]["load_min"]),
    } for p in _packing_tasks(plan) if p["packer"] == packer])


def packing_list(plan: dict, r: int) -> pd.DataFrame:
    """What goes in each customer's boxes, last stop first so it is loaded first."""
    cust, prods, fams = _names(plan)
    family = {p["id"]: p["family"] for p in plan["inputs"]["products"]}
    stops, rows = plan["jobs"][r]["stops"], []
    for i in range(len(stops) - 1, -1, -1):
        d = plan["demand"][stops[i]]
        for f, n in fams.items():
            if d["boxes"].get(f):
                rows.append({"Stop": i + 1, "Customer": cust[stops[i]]["name"], "Type": n, "Boxes": d["boxes"][f],
                             "Contents": _mix({p: q for p, q in d["products"].items() if family[p] == f}, prods)})
    return pd.DataFrame(rows)


def loads_table(plan: dict) -> pd.DataFrame:
    _, prods, fams = _names(plan)
    cap = {f["id"]: f["units_per_load"] for f in plan["inputs"]["families"]}
    return pd.DataFrame([{
        "Load": l["id"], "Oven": slot_label(l), "Loading from": clock(_span(l)[0]), "Bakes from": clock(l["start"]),
        "Bakes until": clock(l["end"]), "Unloaded": clock(_span(l)[1]), "Bake (min)": l["end"] - l["start"], "Type": fams[l["family"]], "Units": l["units"],
        "Full (%)": round(100 * l["units"] / cap[l["family"]]), "Contents": _mix(l["products"], prods),
        "For": ", ".join(trip_label(plan, int(r)) for r in l["trips"]),
    } for l in plan["bake"]["loads"]])


def timeline(plan: dict, day: date, packers_only: bool = False) -> go.Figure:
    _, prods, fams = _names(plan)
    s, bake = plan["inputs"]["settings"], plan["bake"]
    t0 = datetime.combine(day, datetime.min.time())
    rows = ([f"Croissant oven {i + 1}" for i in range(s["croissant_ovens"])]
            + [f"Bread deck {i + 1}" for i in range(s["bread_levels"])]
            + [f"Oven person {i + 1}" for i in range(max((h["baker"] for h in bake.get("hands", [])), default=0))]
            + [f"Packer {i + 1}" for i in range(bake["packers"])] + ["Van"])
    if any(j["kind"] == "car" for j in plan["jobs"]):
        rows.append("Car")
    if packers_only:
        rows = [x for x in rows if x.startswith("Packer")]
    bars: dict[str, list] = {}
    for l in bake["loads"]:
        row = f"Croissant oven {l['slot']}" if l["oven"] == "croissant" else f"Bread deck {l['slot']}"
        bars.setdefault(l["family"], []).append(
            (row, l["start"], l["end"], f"<b>Bake load {l['id']}</b>: {l['units']} {fams[l['family']].lower()}<br>"
                                        + _mix(l["products"], prods)))
        fill, out = _span(l)
        for a, b, what in ((fill, l["start"], "Loading"), (l["end"], out, "Unloading")):
            if b > a:
                bars.setdefault("hands", []).append((row, a, b, f"<b>{what}</b> load {l['id']}"))
    oven_of = {l["id"]: l for l in bake["loads"]}
    for h in bake.get("hands", []):
        l = oven_of[h["load"]]
        bars.setdefault("hands", []).append((f"Oven person {h['baker']}", h["start"], h["end"],
                                             f"<b>{h['what'].capitalize()}</b> {slot_label(l).lower()}<br>" + _mix(l["products"], prods)))
    for p in bake["packs"]:
        bars.setdefault(p["family"], []).append(
            (f"Packer {p['packer']}", p["start"], p["end"],
             f"<b>Pack</b> {p['units']} {fams[p['family']].lower()}<br>{trip_label(plan, p['trip'])}, load {p['load']}"))
    for r, (j, t) in enumerate(zip(plan["jobs"], bake["trips"])):
        name = "Car" if j["kind"] == "car" else "Van"
        a = t["depart"] - s["load_min"]
        z = t["depart"] if t["back"] is None else t["back"]
        bars.setdefault("van", []).append(
            (name, a, z, f"<b>{trip_label(plan, r)}</b>: {len(j['stops'])} stops, {j['total_boxes']} boxes<br>"
                         f"Loading {clock(a)}, leaves {clock(t['depart'])}"))
    fig = go.Figure()
    for key in [*fams, "hands", "van"]:
        items = [b for b in bars.get(key, []) if b[0] in rows]
        if not items:
            continue
        fig.add_bar(
            orientation="h", name=fams.get(key) or {"hands": "Loading or unloading", "van": "Delivery"}[key], y=[b[0] for b in items],
            base=[t0 + timedelta(minutes=b[1]) for b in items],
            x=[(b[2] - b[1]) * 60_000 for b in items], width=0.55,
            marker=dict(color=HANDS_COLOR if key == "hands" else FAMILY_COLOR.get(key, VAN_COLOR), cornerradius=4, line=dict(color="#ffffff", width=1)),
            customdata=[(f"{clock(b[1])} to {clock(b[2])}", b[3]) for b in items],
            hovertemplate="%{customdata[1]}<br>%{customdata[0]}<extra></extra>")
    fig.update_layout(
        barmode="overlay", height=90 + 34 * len(rows), margin=dict(l=8, r=8, t=36, b=8),
        plot_bgcolor="#ffffff", paper_bgcolor="#ffffff",
        font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", color=INK, size=13),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title=None), hoverlabel=dict(align="left"))
    fig.update_xaxes(type="date", tickformat="%-I %p", gridcolor=GRID, tickfont=dict(color=MUTED), dtick=3_600_000)
    fig.update_yaxes(categoryorder="array", categoryarray=rows[::-1], range=[-0.6, len(rows) - 0.4],
                     tickfont=dict(color=INK), showgrid=False)
    return fig


def capacity_chart(now: dict[str, int], changed: dict[str, int] | None, names: dict[str, str], today: int,
                   top: int) -> go.Figure:
    """Boxes a night that each stage could handle by itself, at today's product mix."""
    fig = go.Figure()
    for label, values, color in (("Now", now, NEUTRAL if changed else BRAND), ("With your changes", changed, BRAND)):
        if values is None:
            continue
        fig.add_bar(orientation="h", name=label, y=[names[k] for k in values], x=list(values.values()),
                    marker=dict(color=color, cornerradius=4), width=0.32 if changed else 0.5,
                    text=[f"{v:,}" + ("+" if v >= top else "") for v in values.values()], textposition="outside",
                    cliponaxis=False, hovertemplate="%{y}: %{text} boxes<extra>" + label + "</extra>")
    fig.add_vline(x=today, line=dict(color=INK, width=1), annotation_text=f"Today's orders: {today:,}",
                  annotation_position="top")
    fig.update_layout(barmode="group", bargroupgap=0.1, height=(330 if changed else 270), plot_bgcolor="#ffffff",
                      paper_bgcolor="#ffffff", margin=dict(l=8, r=60, t=60, b=48), showlegend=bool(changed),
                      font=dict(color=INK, size=13), legend=dict(orientation="h", y=1.18, yanchor="bottom", x=0))
    fig.update_xaxes(gridcolor=GRID, tickfont=dict(color=MUTED), title=dict(text="Boxes per night", font=dict(color=MUTED)),
                     rangemode="tozero")
    fig.update_yaxes(autorange="reversed", showgrid=False, automargin=True, ticksuffix="  ")
    return fig


def route_map(plan: dict, trips: list[int], shapes: dict[int, list]) -> go.Figure:
    cust = _names(plan)[0]
    s = plan["inputs"]["settings"]
    base = (s["depot_lat"], s["depot_lon"])
    fig, seen = go.Figure(), [base]
    for r in trips:
        color = TRIP_COLOR[r] if r < len(TRIP_COLOR) else VAN_COLOR
        name, t = trip_label(plan, r), plan["bake"]["trips"][r]
        fig.add_scattermap(lat=[p[0] for p in shapes[r]], lon=[p[1] for p in shapes[r]], mode="lines",
                           line=dict(color=color, width=3), name=name, legendgroup=name, hoverinfo="skip")
        stops = [cust[c] for c in plan["jobs"][r]["stops"]]
        seen += [(c["lat"], c["lon"]) for c in stops]
        where = dict(lat=[c["lat"] for c in stops], lon=[c["lon"] for c in stops], legendgroup=name, showlegend=False)
        fig.add_scattermap(**where, mode="markers", marker=dict(size=24, color="#ffffff"), hoverinfo="skip")
        fig.add_scattermap(
            **where, mode="markers+text", marker=dict(size=20, color=color), text=[str(i + 1) for i in range(len(stops))],
            textfont=dict(color="#ffffff", size=11), textposition="middle center",
            customdata=[(name, i + 1, _esc(c["name"]), clock(t["arrive"][i]) if t["arrive"] else "by car",
                         plan["demand"][c["id"]]["total_boxes"]) for i, c in enumerate(stops)],
            hovertemplate="<b>%{customdata[2]}</b><br>%{customdata[0]}, stop %{customdata[1]}<br>"
                          "%{customdata[3]}, %{customdata[4]} boxes<extra></extra>")
    fig.add_scattermap(lat=[base[0]], lon=[base[1]], mode="markers", marker=dict(size=18, color=BRAND), name="Base",
                       hovertemplate=_esc(s["depot_name"]) + "<extra></extra>")
    lats, lons = [p[0] for p in seen], [p[1] for p in seen]
    span = max(max(lats) - min(lats), (max(lons) - min(lons)) * 0.45, 0.01)
    fig.update_layout(
        map=dict(style="open-street-map", center=dict(lat=(min(lats) + max(lats)) / 2, lon=(min(lons) + max(lons)) / 2),
                 zoom=min(14, math.log2(360 * 520 / 512 / span * 0.75) - 0.35)),
        height=560, margin=dict(l=0, r=0, t=36, b=0), paper_bgcolor="#ffffff",
        font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", color=INK, size=13),
        legend=dict(orientation="h", y=1.01, yanchor="bottom", x=0))
    return fig


def _esc(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
