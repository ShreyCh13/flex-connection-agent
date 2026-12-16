"""
tools.py - everything the analyst can do, each defined once (group, what it's for, inputs, code). The list Claude
sees is built from these definitions.

  projects  list_projects · project_info · create_project · set_inputs · reset_inputs · set_devices · change_data · add_note
  data      fetch · research · map_columns · query
  engine    answer · compare · stress_test
  show      chart
  know-how  read_skill
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

from engine import calculate, database, dictionary, fetchers, projects
from . import recheck
from .research import research as research_agent

TOOLS, SPECS = {}, []
SKILLS = Path(__file__).parent / "skills"


@dataclass
class Session:
    project_id: str = ""                         # the project on screen, if any
    ui: list = field(default_factory=list)       # things for the page: {"chart": ...}, {"changed": project_id}


def tool(group, description, required=(), **inputs):
    def add(fn):
        TOOLS[fn.__name__] = fn
        SPECS.append({"name": fn.__name__, "description": f"[{group}] {description}",
                      "input_schema": {"type": "object", "properties": inputs, "required": list(required)}})
        return fn
    return add


S, N, O = {"type": "string"}, {"type": "number"}, {"type": "object"}
PID = {"type": "string", "description": "project id (list_projects)"}
CHANGES = {"type": "object", "description": "input -> value. Inputs: " + ", ".join(
    f"{k} ({v[0]}, {v[1]})" for k, v in dictionary.INPUTS.items())}


def _money(x):
    return round(float(x))


# ---- projects -------------------------------------------------------------------------------------------------------
@tool("projects", "Every project with its zone, site and headline numbers (typical weather year, and the range).")
def list_projects(s):
    out = []
    for p in database.projects():
        h = calculate.headline(p["id"])
        out.append({"id": p["id"], "name": p["name"], "zone": p["zone_name"], "place": p["place"],
                    "site_mw": calculate.inputs(p)["dc_mw"], "cut_hours_typical": h["typical"]["cut_hours"],
                    "cost_per_year_typical_usd": _money(h["typical"]["cost_year"]),
                    "npv_vs_waiting_typical_usd": _money(h["npv"]["typical"])})
    return {"projects": out}


@tool("projects", "A project's inputs and where each came from, its home devices and their flexible shares, notes, "
      "data files, the hourly table's columns, and facts about the data (weather years, fit, enrolled homes).", ["project_id"],
      project_id=PID)
def project_info(s, project_id):
    p, r = database.project(project_id), calculate.run(project_id)
    a = r["a"]
    return {"name": p["name"], "zone": p["zone_name"], "place": p["place"],
            "inputs": {k: {"label": v[0], "unit": v[1], "value": a.get(k), **p["sources"].get(k, {})}
                       for k, v in dictionary.INPUTS.items()},
            "zone_limit_used_mw": round(r["limit"]), "devices": {d: {"label": dictionary.device_label(d),
                                                                     "flexible_share": {**{k: v[1] for k, v in dictionary.DEVICES.items()}, **p["devices"]}.get(d, 0)}
                                                                 for d in r["devices"]},
            "notes": p["notes"], "files": database.file_list(project_id),
            "columns": {c: dictionary.column_help(c) for c in calculate.table(r, [r["ref"]]).columns},
            "weather_years": f"{r['years'][0]}-{r['years'][-1]}", "latest_metered_year": r["ref"],
            "load_years": r["load_years"], "fit_r2": round(r["fit_r2"], 3),
            "enrolled_share_of_homes_pct": round(100 * r["enrolled_share"], 1),
            "heat_wave_threshold_f": round(r["hot_f"], 1), "cold_snap_threshold_f": round(r["cold_f"], 1)}


@tool("projects", "Create a project: finds the place, fetches zone load (EIA-930) and 51 years of temperature, assumes "
      "the case's inputs. Use fetch(kind='zones') first to find the zone code.", ["name", "place", "zone"],
      name=S, place={"type": "string", "description": "a city, e.g. 'Dallas, Texas'"},
      zone={"type": "string", "description": "EIA-930 zone code, e.g. ERCO-NCEN"}, site_mw=N, notes=S)
def create_project(s, name, place, zone, site_mw=200, notes=""):
    p = projects.create(name, place, zone, site_mw, notes=notes)
    s.project_id = p["id"]
    s.ui.append({"changed": p["id"]})
    recheck.recheck(p["id"])
    return {"created": p["id"], "name": p["name"], "headline": calculate.headline(p["id"])}


@tool("projects", "SAVE new input values to a project (a fact the user states, or a researched figure they accept). "
      "For a hypothetical, use compare instead.", ["project_id", "changes"], project_id=PID, changes=CHANGES,
      source={"type": "string", "description": "where the value came from, in a few words"})
def set_inputs(s, project_id, changes, source="told in chat"):
    before = calculate.headline(project_id)
    projects.set_inputs(project_id, changes, "research" if "http" in source else "entered", source)
    s.ui.append({"changed": project_id})
    recheck.recheck(project_id)
    return {"saved": changes, "before": before, "after": calculate.headline(project_id)}


@tool("projects", "Put inputs back to their defaults (the case's value where it has one).", ["project_id", "inputs"],
      project_id=PID, inputs={"type": "array", "items": {"type": "string"}})
def reset_inputs(s, project_id, inputs):
    projects.reset_inputs(project_id, inputs)
    s.ui.append({"changed": project_id})
    return {"reset": inputs, "now": calculate.headline(project_id)}


@tool("projects", "SAVE flexible shares (0 to 1) for home devices, e.g. {\"cooling\": 0.4}.", ["project_id", "shares"],
      project_id=PID, shares=O)
def set_devices(s, project_id, shares):
    before = calculate.headline(project_id)
    projects.set_devices(project_id, shares)
    s.ui.append({"changed": project_id})
    return {"saved": shares, "before": before, "after": calculate.headline(project_id)}


@tool("projects", "Swap a project's data: zone='<EIA-930 code>' fetches that zone's load; place='<city>' fetches 51 "
      "years of weather there; back_to_model=['site_load'|'grid_price'|'homes'] drops an upload for the modeled series.",
      ["project_id"], project_id=PID, zone=S, place=S, back_to_model={"type": "array", "items": {"type": "string"}})
def change_data(s, project_id, zone=None, place=None, back_to_model=()):
    before = calculate.headline(project_id)
    if zone:
        projects.fetch_zone(project_id, zone)
    if place:
        projects.fetch_weather(project_id, place)
    for name in back_to_model:
        projects.drop_series(project_id, name)
    s.ui.append({"changed": project_id})
    recheck.recheck(project_id)
    return {"before": before, "after": calculate.headline(project_id)}


@tool("projects", "Add a note to a project (the user's context, a decision, a source).", ["project_id", "text"],
      project_id=PID, text=S)
def add_note(s, project_id, text):
    projects.add_note(project_id, text)
    s.ui.append({"changed": project_id})
    return {"noted": text}


# ---- data -----------------------------------------------------------------------------------------------------------
@tool("data", "The fetchers (fixed public fetchers, no AI): kind='zones' lists EIA-930 zones matching `value`; "
      "'place' finds coordinates and time zone; 'zone_load' summarises a zone's hourly load 2022-2025.", ["kind"],
      kind={"type": "string", "enum": ["zones", "place", "zone_load"]}, value=S)
def fetch(s, kind, value=""):
    if kind == "zones":
        v = value.lower().replace("ercot", "erco").replace("new york", "nyis")
        return {"zones": [{"code": z, "name": fetchers.zone_name(z)} for z in fetchers.zones()
                          if not v or v in z.lower() or v in fetchers.zone_name(z).lower()][:40]}
    if kind == "place":
        return fetchers.geocode(value)
    df = fetchers.zone_load(value, s.project_id)
    y = df.groupby(df.utc.dt.year).zone_mw
    return {"zone": value, "name": fetchers.zone_name(value), "peak_mw_by_year": y.max().round().to_dict(),
            "average_mw_by_year": y.mean().round().to_dict()}


@tool("data", "The research agent: searches the web (and reads text the user pasted) for facts no fixed source has: "
      "a utility's limit or terms, a zone's residential share, a home program's size, prices. Returns findings with "
      "sources and suggested input values. Nothing is saved: show the user, then set_inputs if they agree.",
      ["question"], question=S, context={"type": "string", "description": "pasted text or the project's situation"})
def research(s, question, context=""):
    return research_agent(question, context, s.project_id)


@tool("data", "The semantic layer for home loads: match column names (from an upload or a partner like Bijli) to known "
      "devices. Unmatched names come back empty: propose a device or a new one with a flexible share.", ["names"],
      names={"type": "array", "items": {"type": "string"}})
def map_columns(s, names):
    return {"matches": {n: dictionary.match_device(n) for n in names},
            "devices": {k: {"label": v[0], "flexible_share": v[1], "other_names": v[2]} for k, v in dictionary.DEVICES.items()}}


@tool("data", "Read-only SQL (DuckDB). With a project_id: tables hours (every hour of every weather year; columns "
      "from project_info) and years (one row per weather year: cut_hours, cut_mwh, homes_mwh, left_mwh, backup_mwh, "
      "paused_mwh, cost_homes, cost_backup, cost_paused, cost_year, grid_bill, event_cut_hours, cut_days, peak_cut_mw, "
      "heat_wave_days, cold_snap_days, mwh_run). Without one: years for ALL projects, plus columns project, site_mw and "
      "pick ('typical', '1-in-10 bad', 'worst' or ''), to compare projects. Aggregate; at most 200 rows come back.",
      ["sql"], project_id=PID, sql=S)
def query(s, sql, project_id=None):
    if not sql.lstrip().lower().startswith(("select", "with")):
        return {"error": "only SELECT queries"}
    con = duckdb.connect(config={"enable_external_access": False})
    if project_id:
        r = calculate.run(project_id)
        con.register("hours", calculate.table(r))
        con.register("years", r["summary"])
    else:
        frames = []
        for p in database.projects():
            r = calculate.run(p["id"])
            y = r["summary"].copy()
            mark = {v: k for k, v in calculate.picks(y).items()}
            y.insert(0, "project", p["name"])
            y.insert(1, "site_mw", r["a"]["dc_mw"])
            y["pick"] = y.weather_year.map(mark).fillna("")
            frames.append(y)
        con.register("years", pd.concat(frames, ignore_index=True))
    con.execute("SET lock_configuration = true")
    df = con.execute(sql).df()
    return {"rows": json.loads(df.head(200).to_json(orient="records", date_format="iso")), "row_count": len(df)}


# ---- engine ---------------------------------------------------------------------------------------------------------
@tool("engine", "The case's question for a project: hours and MWh cut and when, what homes cover, what's left, the "
      "cheapest cover, cost per year and NPV vs waiting. Typical weather year with the range over 51 years; also "
      "the 1-in-10 bad and worst years, months with cuts, and the biggest cut days.", ["project_id"], project_id=PID,
      weather_year={"type": "integer", "description": "optional: details for this weather year"})
def answer(s, project_id, weather_year=None):
    h, r = calculate.headline(project_id), calculate.run(project_id)
    sm = r["summary"].set_index("weather_year")
    y = weather_year or h["picks"]["typical"]
    i = r["years"].index(y)
    cut = r["cols"]["cut_mw"][i]
    months = calculate.table(r, [y]).assign(m=lambda d: d.time.dt.strftime("%b")).groupby("m", sort=False).cut_mw
    days = cut.sum(-1).argsort()[::-1][:5]
    return {**h, "years_compared": sm.loc[list(h["picks"].values()), ["cut_hours", "cut_mwh", "homes_mwh", "left_mwh",
                                                                       "cost_year"]].reset_index().to_dict("records"),
            "detail_year": y, "cut_hours_by_month": {m: int((v > 0).sum()) for m, v in months if (v > 0).any()},
            "biggest_cut_days": [{"date": str(r["cal"][d * 24].date()), "cut_mwh": round(float(cut[d].sum())),
                                  "hours": int((cut[d] > 0).sum())} for d in days if cut[d].sum() > 0],
            "cheapest_cover": "backup" if r["a"]["backup_cost"] < r["a"]["pause_cost"] else "pausing"}


@tool("engine", "What-if: before and after a change to the inputs, nothing saved.", ["project_id", "changes"],
      project_id=PID, changes=CHANGES)
def compare(s, project_id, changes):
    return {"changes": changes, "before": calculate.headline(project_id), "after": calculate.headline(project_id, changes)}


@tool("engine", "Stress test beyond the weather on record: every heat wave hotter_f °F hotter and longer_days longer, "
      "growth_years more years of load growth, plus any input changes. Before and after over all 51 weather years.",
      ["project_id"], project_id=PID, hotter_f=N, longer_days={"type": "integer"},
      growth_years={"type": "integer"}, changes=CHANGES)
def stress_test(s, project_id, hotter_f=0, longer_days=0, growth_years=0, changes=None):
    st = dict(hotter_f=float(hotter_f), longer_days=int(longer_days), growth_years=int(growth_years))
    return {"stress": st, "changes": changes or {}, "before": calculate.headline(project_id),
            "after": calculate.headline(project_id, changes, **st)}


# ---- show -----------------------------------------------------------------------------------------------------------
@tool("show", "Draw a chart in the chat from a query (one project, or all projects without a project_id, as in "
      "query). The ONLY way to show a chart.", ["sql", "x", "y", "title"],
      project_id=PID, sql=S, x=S, y={"type": "array", "items": {"type": "string"}}, title=S,
      kind={"type": "string", "enum": ["bar", "line", "area"]})
def chart(s, sql, x, y, title, kind="bar", project_id=None):
    out = query(s, sql, project_id)
    if "error" in out:
        return out
    missing = [c for c in [x, *y] if out["rows"] and c not in out["rows"][0]]
    if missing:
        return {"error": f"columns {missing} not in the query result"}
    s.ui.append({"chart": {"title": title, "kind": kind, "x": x, "y": y, "data": out["rows"]}})
    return {"drawn": title, "points": len(out["rows"])}


# ---- know-how -------------------------------------------------------------------------------------------------------
@tool("know-how", "Read a skill: step-by-step know-how. Skills: " + ", ".join(
    f"{f.stem} ({f.read_text().splitlines()[0].lstrip('# ')})" for f in sorted(SKILLS.glob("*.md"))), ["name"], name=S)
def read_skill(s, name):
    f = SKILLS / f"{name}.md"
    return {"skill": f.read_text()} if f.exists() else {"error": f"no skill '{name}'"}
