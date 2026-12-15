"""
tools.py - everything the agent can do, each tool defined once: its group, what it's for, its inputs, its code.
The list Claude sees (SPECS) is built from these definitions, so the two can't drift apart.

  data    list_tables · profile_table · run_sql · save_table               look at, query and build on any table
  model   case_info · case_answer · what_if · money · simulate_load        the case, what-ifs, money, rules on any load
  app     set_assumptions · chart                                          change the app's inputs, draw in the chat
Every tool gets the session: its workspace, its current assumptions, and the page actions to hand back to the app.
"""
from dataclasses import dataclass, field

from . import analysis, data, model
from .workspace import Workspace

CHANGES = {"type": "object", "description": "assumption -> value on top of the current ones, e.g. {\"temp_shift_f\": 3}. "
           "Names: " + ", ".join(model.DEFAULTS)}
TOOLS, SPECS = {}, []


@dataclass
class Session:
    ws: Workspace = field(default_factory=Workspace)
    current: dict = field(default_factory=dict)          # assumptions changed from the case
    ui: list = field(default_factory=list)               # page actions for the app: {"set": ...} / {"chart": ...}

    def a(self, changes=None):
        return model.assumptions(**{**self.current, **(changes or {})})


def tool(group, description, required=(), **inputs):
    def add(fn):
        TOOLS[fn.__name__] = fn
        SPECS.append({"name": fn.__name__, "description": f"[{group}] {description}",
                      "input_schema": {"type": "object", "properties": inputs, "required": list(required)}})
        return fn
    return add


S, I, N, B = ({"type": t} for t in ("string", "integer", "number", "boolean"))

# ---- data ---------------------------------------------------------------------------------------------------------------
@tool("data", "Every table: the case (`hours`), uploads, saved tables and simulation results, with rows and source.")
def list_tables(s):
    return {"tables": s.ws.tables(s.a())}


@tool("data", "What a table holds: column types, missing values, ranges; for time columns the span, step, gaps and "
      "time zone; the first rows. Always profile an upload before using it.", ["table"], table=S)
def profile_table(s, table):
    return s.ws.profile(table, s.a())


@tool("data", "One read-only SELECT (DuckDB SQL) across all tables; joins allowed. Aggregate in SQL: at most 200 rows "
      "come back. `hours` reflects the current assumptions plus any changes given.", ["sql"], sql=S, changes=CHANGES)
def run_sql(s, sql, changes=None):
    df = s.ws.sql(sql, s.a(changes))
    num = df.select_dtypes("number").columns
    return {"rows": df.head(200).round({c: 3 for c in num}).astype({c: str for c in df.columns if c not in num})
            .to_dict("records"), "row_count": len(df)}


@tool("data", "Keep a SELECT's result as a new table to build on (cleaned upload, a subset, a join). Uploads and `hours` "
      "are never overwritten.", ["name", "sql"], name=S, sql=S, note=S, replace=B)
def save_table(s, name, sql, note="", replace=False):
    return s.ws.save(name, sql, s.a(), note, replace)


# ---- model --------------------------------------------------------------------------------------------------------------
@tool("model", "The case's data: sources and what's real / modeled / simulated, the columns of `hours`, gaps filled, "
      "the weather model's fit, the home program's implied enrollment, and the current assumptions.")
def case_info(s):
    a, fit = s.a(), model.weather_fit()
    return {"zone": data.ZONE_NAME, "data": analysis.data_note(), "assumptions": a,
            "hours_columns": {"keys": "weather_year (the case), wait_year, date, month, hour (1-24, hour-ending EST), weekday",
                              "real": "zone_mw_actual, temp_f, power_usd_mwh and gas_usd_mmbtu (daily, context only)",
                              "modeled": "zone_mw (rescaled to 2025 energy + temp shift + growth), weather_mw, "
                                         "home_mw, home_hvac_mw, home_wh_mw, home_ev_mw, home_other_mw",
                              "simulated": "hvac_avail_mw, wh_avail_mw, ev_avail_mw, homes_avail_mw",
                              "calculated": ", ".join(model.RESULT) + ", dc_grid_mw",
                              "flags": "load_filled, temp_source (NOAA/ERA5), price_filled"},
            "weather_fit": {"r2": round(fit["r2"], 3), "mean_abs_error_mw": round(fit["mae_mw"])},
            "home_enrollment_pct": model.case(a).attrs["enrollment_pct"]}


@tool("model", "The developer's main question for every weather year: cuts (hours, MWh, when), what homes cover, "
      "what's left, cost each way, the range across years, and the cost of waiting.", changes=CHANGES)
def case_answer(s, changes=None):
    a = s.a(changes)
    return {**analysis.summarize(model.case(a), a), "data": analysis.data_note()}


@tool("model", "What if: before and after changing assumptions on the case, per weather year, including NPV. "
      "Doesn't change the app.", ["changes"], changes=CHANGES)
def what_if(s, changes):
    return analysis.compare(s.a(), s.a(changes))


@tool("model", "Money: NPV of connecting now minus waiting, cost per MWh run, NPV by discount rate and by margin, and "
      "the whole project when capex_usd_per_mw is given. For the case, or for a sim_* table.", table=S, changes=CHANGES)
def money(s, table="hours", changes=None):
    a = s.a(changes)
    return analysis.value(s.ws.frame(table, a), a)


@tool("model", "Run the flexible-connection rules on ANY hourly load series (an upload or saved table) and answer the "
      "case's question for it. Profile it first to pick columns, units and time convention. Saves a sim_* table.",
      ["table", "time_column", "load_column"], table=S, time_column=S, load_column=S, year=I,
      scale={"type": "number", "description": "multiply the load into MW, e.g. 0.001 for kW"},
      time_is={"type": "string", "enum": ["start", "end"], "description": "timestamp marks the start or end of its hour"},
      limit_mw={"type": "number", "description": "default: the series' peak - headroom_mw"},
      flex_column={"type": "string", "description": "MW homes could turn down each hour; default: the case's program"},
      changes=CHANGES)
def simulate_load(s, table, time_column, load_column, changes=None, **options):
    return s.ws.simulate(table, time_column, load_column, s.a(changes), **options)


# ---- app ----------------------------------------------------------------------------------------------------------------
@tool("app", "The developer says a number IS different: change the app's assumptions (null = back to the case's "
      "value). The side panel updates and later answers use it. For a hypothetical, use what_if.", ["changes"],
      changes=CHANGES)
def set_assumptions(s, changes):
    new = {k: v for k, v in {**s.current, **changes}.items() if v is not None}
    model.assumptions(**new)                                              # refuses unknown names
    out = analysis.compare(s.a(), model.assumptions(**new))
    s.current = new
    s.ui.append({"set": new})
    return out


@tool("app", "Draw a chart in the chat from one SELECT: kind line or bar, an x column and one or more y columns.",
      ["title", "sql", "kind", "x", "y"], title=S, sql=S, kind={"type": "string", "enum": ["line", "bar"]}, x=S,
      y={"type": "array", "items": S}, changes=CHANGES)
def chart(s, title, sql, kind, x, y, changes=None):
    df = s.ws.sql(sql, s.a(changes))
    missing = [c for c in [x, *y] if c not in df.columns]
    if missing:
        raise KeyError(f"the query has no column {missing}; it returns {list(df.columns)}")
    s.ui.append({"chart": {"title": title, "kind": kind, "x": x, "y": y, "data": df.head(5000).to_dict("list")}})
    return {"drawn": title, "rows": len(df)}
