"""
tools.py - everything the analyst can do, each defined once (group, what it's for, inputs, code). The list Claude
sees is built from these definitions.

  projects  list_projects · project_info · create_project · propose_change (a person applies it)
  data      fetch · research · map_columns · query
  files     read_file · stage_series (files dropped in the chat; the skill data_parser says how)
  engine    answer · compare · stress_test
  show      chart
  know-how  read_skill
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

from engine import calculate, database, dictionary, fetchers, parser, projects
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


@tool("projects", "Create a project: finds the place, fetches 51 years of temperature, and takes zone load from EIA-930 "
      "(zone, found with fetch(kind='zones')) OR from an uploaded file (zone_load_staged, from stage_series). Assumes "
      "the case's inputs.", ["name", "place"],
      name=S, place={"type": "string", "description": "a city, e.g. 'Dallas, Texas' (for the weather)"},
      zone={"type": "string", "description": "EIA-930 zone code, e.g. ERCO-NCEN"},
      zone_load_staged={"type": "string", "description": "id of a staged zone_load series (instead of zone)"},
      site_mw=N, notes=S)
def create_project(s, name, place, zone=None, zone_load_staged=None, site_mw=200, notes=""):
    if bool(zone) == bool(zone_load_staged):
        return {"error": "give either zone (EIA-930) or zone_load_staged (an uploaded series), not both or neither"}
    load = parser.staged(zone_load_staged, "zone_load")[0] if zone_load_staged else None
    p = projects.create(name, place, zone, site_mw, load=load, notes=notes)
    s.project_id = p["id"]
    s.ui.append({"changed": p["id"]})
    recheck.recheck(p["id"])
    return {"created": p["id"], "name": p["name"], "headline": calculate.headline(p["id"])}


@tool("projects", "PROPOSE a change to a project. Nothing is saved: the person sees a card under your answer and "
      "applies it (maybe after editing), or discards it. kind='inputs' payload {input: value} (a fact the user states, "
      "or a researched figure, with its source); 'reset' payload [inputs] (back to the case); 'devices' payload "
      "{device: share 0-1}; 'zone' payload {zone: EIA-930 code}; 'place' payload {place: 'City, State'} (US only); "
      "'note' payload {text} (only what the user said or a file says); 'back_to_model' payload ['site_load'|'grid_price'|"
      "'homes']; 'series' payload {staged: id} (an uploaded zone_load, temperature, site_load or grid_price, from "
      "stage_series); 'homes' payload {staged: id, mapping: {column: device or ''}, shares: {new device: 0-1}}. "
      "Values out of range are refused with the reason. For a hypothetical, use compare instead.",
      ["project_id", "kind", "payload", "source"], project_id=PID,
      kind={"type": "string", "enum": list(projects.KINDS)}, payload={"type": ["object", "array"]},
      source={"type": "string", "description": "where it came from: 'told in chat', or a document or link"})
def propose_change(s, project_id, kind, payload, source):
    prop = projects.propose(project_id, kind, payload, source, by="analyst")
    s.ui.append({"proposed": project_id})
    out = {"proposed": projects.KINDS[kind], "payload": prop["payload"], "status": "waiting for the person to apply it"}
    if kind == "inputs":                                   # what it would change, so the answer can say so
        out["if_applied"] = {"before": calculate.headline(project_id), "after": calculate.headline(project_id, payload)}
    return out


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
      "sources and suggested input values. Nothing is saved: show the user, and propose_change a value a source supports.",
      ["question"], question=S, context={"type": "string", "description": "pasted text or the project's situation"})
def research(s, question, context=""):
    return research_agent(question, context, s.project_id)


@tool("data", "The semantic layer for home loads: match column names (from an upload or a partner like Bidgely) to known "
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


# ---- files ----------------------------------------------------------------------------------------------------------
@tool("files", "Read a file the user dropped in the chat. A table: rows, each column's type, range and gaps, the time "
      "column, clock hints (an offset in the text, 'Central', 'hour starting', kW), first rows, device names matched. "
      "A document (PDF, Word, email, text): its text, page by page (use start to read on). No file: what's uploaded "
      "and staged.", [], file=S, sheet={"type": "string", "description": "Excel: which sheet"},
      skip_rows={"type": "integer", "description": "title lines above the header"},
      start={"type": "integer", "description": "documents: character to read from"})
def read_file(s, file=None, sheet=None, skip_rows=0, start=0):
    return parser.read(file, sheet, skip_rows, start) if file else parser.inbox()


@tool("files", "Turn a table into a clean hourly series the app can use: UTC, hour ending, MW (or °F, $/MWh), with "
      "checks (hours, full years, gaps, negatives, spikes). Nothing changes in any project: the staged id is then "
      "used by create_project(zone_load_staged) or propose_change(kind='series' or 'homes'). Say every choice you made "
      "(column, unit, clock) in your answer.", ["file", "kind", "value_columns"], file=S,
      kind={"type": "string", "enum": list(parser.KINDS)},
      value_columns={"type": "array", "items": {"type": "string"}, "description": "one column, or for homes one per device"},
      time_column=S, unit={"type": "string", "enum": list(parser.UNITS)},
      utc_offset_hours={"type": "number", "description": "the file's clock vs UTC, standard time (Eastern -5, Central -6, "
                        "Mountain -7, Pacific -8). Ignored if the times carry an offset"},
      hour_starting={"type": "boolean", "description": "true if each time marks the START of its hour"},
      hour_column={"type": "string", "description": "if the hour is in its own column (1-24 or 0-23)"},
      sheet=S, skip_rows={"type": "integer"})
def stage_series(s, file, kind, value_columns, time_column=None, unit="MW", utc_offset_hours=0, hour_starting=False,
                 hour_column=None, sheet=None, skip_rows=0):
    return parser.stage(file, kind, value_columns, time_column, unit, utc_offset_hours, hour_starting, sheet, skip_rows,
                        hour_column)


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
