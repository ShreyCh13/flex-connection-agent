"""
tools.py - what the agent (and the app, and MCP clients) can call. Each tool returns a small dict;
every number the product shows comes from one of these, and the verdict comes from a rule here, not the model.

The question that decides a flexible connection is rarely cost (covering cuts costs millions; waiting costs
billions of margin). It is whether the site can LIVE with the cuts: can backup legally run the hours a bad year
needs, can the site ride through the longest event, and what should it ask the utility for.

Deal card:  find_zone, list_sites, get_site, create_site, set_input, undo_last_change, propose_input, save_case
Decide:     analyze (verdict + the numbers that matter), compare (was -> now), what_would_flip, solve_for
Drive app:  switch_site, preview_scenario (the page shows the scenario; the user keeps or discards it)
Look:       worst_week, homes_curve, day_detail, cut_days, breakdown, yearly_outlook, compare_sites, data_check
`what_if` = inputs changed for one question only (not saved), e.g. {"limit_mw": 5663}.
"""
import functools

import numpy as np
import pandas as pd

from . import data, engine, inputs, sites

VERDICTS = ("take it", "take it if", "not as offered")


def tool(fn):
    """Turn bad input into {"error": ...} for the agent, instead of a crash."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, KeyError) as e:
            return {"error": str(e).strip("'\"")}
    return wrapper


def _params(site_id, what_if=None):
    site = sites.load(site_id)
    p, prov = inputs.resolve(site["zone"], site["inputs"], what_if)
    p["home_flex_file"] = sites.home_flex_path(site)
    return site, p, prov


def _r(x, nd=0):
    return round(float(x), nd) if nd else int(round(float(x)))


# ---- the core: numbers that decide the deal, and the rule-based verdict -------------------------------------
def _metrics(p):
    """Typical and worst year across every weather year x wait year. 'Backup hours' = hours the site must cover after homes."""
    runs = engine.simulate(p)[0]
    worst = runs.loc[runs.left_hours.idxmax()]
    return {
        "cut_hours_typical": _r(runs.cut_hours.mean()), "cut_mwh_typical": _r(runs.cut_mwh.mean()),
        "cut_days_typical": _r(runs.cut_days.mean()),
        "backup_hours_typical": _r(runs.left_hours.mean()), "backup_hours_worst": _r(runs.left_hours.max()),
        "worst_weather_year": int(worst.weather_year),
        "energy_kept_pct_typical": _r(runs.grid_energy_kept_pct.mean(), 2), "energy_kept_pct_worst": _r(runs.grid_energy_kept_pct.min(), 2),
        "longest_event_h": _r(runs.longest_event_h.max()), "longest_day_run": _r(runs.longest_day_run.max()),
        "paused_mwh_typical": _r(runs.pause_mwh.mean()), "paused_mwh_worst": _r(runs.pause_mwh.max()),
        "homes_mwh_typical": _r(runs.homes_useful_mwh.mean()),
        "flex_cost_per_yr": _r(runs.cost_total.mean()), "flex_cost_worst_yr": _r(runs.cost_total.max()),
        "wait_cost_per_yr": _r(p["dc_mw"] * 8760 * p["pause_cost"]),
    }


def _verdict(m, p):
    """The rule (code, not the model):
    worst year keeps less grid energy than the floor (or costs more than waiting) -> not as offered;
    worst-year backup hours within the permit line -> take it; otherwise -> take it if the gap is closed."""
    if m["energy_kept_pct_worst"] < p["energy_floor_pct"]:
        return "not as offered", (f"In the worst year the grid supplies only {m['energy_kept_pct_worst']}% of the site's energy, "
                                  f"below the {p['energy_floor_pct']}% floor.")
    if m["flex_cost_per_yr"] >= m["wait_cost_per_yr"]:
        return "not as offered", "Covering the cuts costs more than waiting for the upgrade."
    permit = p["permit_hours"]
    if permit is None or m["backup_hours_worst"] <= permit:
        return "take it", f"Even the worst year needs {m['backup_hours_worst']} backup hours, within the {permit} h permit line."
    return "take it if", (f"The worst year needs {m['backup_hours_worst']} backup hours, past the {permit} h permit line; "
                          f"the {m['backup_hours_worst'] - permit} h over it must be covered another way.")


def _homes_needed(p, goal_hours):
    """Smallest home-flex MW (at the best hour) that keeps the worst year within goal_hours, or None if 20x is not enough."""
    base = p["home_flex_peak_mw"]
    if base <= 0:
        return None
    worst = lambda mw: _metrics({**p, "home_flex_peak_mw": mw})["backup_hours_worst"]
    if worst(base) <= goal_hours:
        return base
    lo, hi = base, base * 20
    if worst(hi) > goal_hours:
        return None
    for _ in range(10):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if worst(mid) <= goal_hours else (mid, hi)
    return round(hi, -1) if hi >= 50 else round(hi, 1)


@tool
def analyze(site_id, what_if=None):
    """The decision for a site: verdict (take it / take it if / not as offered) with its reason, and the numbers that
    decide it: energy the grid still supplies, backup hours against the permit line, the longest event, what homes buy,
    and cost (stated once). Plus asks for the utility and the inputs still on defaults."""
    site, p, prov = _params(site_id, what_if)
    m = _metrics(p)
    call, reason = _verdict(m, p)
    no_homes = _metrics({**p, "home_hours_per_day": 0})
    permit = p["permit_hours"]
    homes_needed = _homes_needed(p, permit) if permit is not None and m["backup_hours_worst"] > permit else None
    asks = [f"Cap curtailment at about {m['cut_hours_typical']} hours in a typical year (the worst year here has "
            f"{m['backup_hours_worst']} hours the site must cover).",
            f"Day-ahead notice of cut days: the longest event is {m['longest_event_h']} hours, with up to {m['longest_day_run']} cut days in a row.",
            f"Count enrolled home turn-down against the site's cut: here it saves {no_homes['backup_hours_worst'] - m['backup_hours_worst']} "
            f"backup hours in the worst year."]
    return {
        "site": site_id, "site_name": site["name"], "zone": p["zone"], "zone_name": data.ZONE_NAMES.get(p["zone"], p["zone"]),
        "dc_mw": p["dc_mw"], "limit_mw": p["limit_mw"], "cut_line_mw": p["limit_mw"] - p["dc_mw"],
        "verdict": {"call": call, "reason": reason,
                    "rule": "worst-year grid energy below the floor -> not as offered; worst-year backup hours within the permit line -> take it; else take it if"},
        "energy_kept_pct": {"typical": m["energy_kept_pct_typical"], "worst": m["energy_kept_pct_worst"]},
        "backup_hours": {"typical": m["backup_hours_typical"], "worst": m["backup_hours_worst"], "permit_line": permit,
                         "worst_weather_year": m["worst_weather_year"], "paused_mwh_worst_year": m["paused_mwh_worst"]},
        "worst_event": {"longest_hours": m["longest_event_h"], "cut_days_in_a_row": m["longest_day_run"]},
        "homes": {"flex_mw_at_best_hour": p["home_flex_peak_mw"], "mwh_per_yr": m["homes_mwh_typical"],
                  "backup_hours_saved_worst_year": no_homes["backup_hours_worst"] - m["backup_hours_worst"],
                  "flex_mw_needed_for_permit": homes_needed,
                  "source": "uploaded by developer" if p.get("home_flex_file") else "sample program (simulated)"},
        "cuts": {"hours_typical": m["cut_hours_typical"], "mwh_typical": m["cut_mwh_typical"], "days_typical": m["cut_days_typical"],
                 "months_mwh": engine.by_period(engine.simulate(p)[1]["cut"], "month")},
        "cost": {"flex_per_yr": m["flex_cost_per_yr"], "flex_worst_yr": m["flex_cost_worst_yr"], "wait_per_yr": m["wait_cost_per_yr"],
                 "note": "Waiting costs the full site's margin every year; covering cuts is small next to it."},
        "asks_for_utility": asks,
        "defaults_in_use": [r["label"] for r in prov if r["source"] in ("default", "zone data") and r["level"] == "basic"],
        "data_issues": data.zone_quality(p["zone"])["data_issue"], "what_if": what_if or {},
    }


@tool
def compare(site_id, what_if):
    """Was -> now for one change (e.g. {"limit_mw": 5663}): every decision number before and after, and whether the verdict flipped."""
    a, b = analyze(site_id), analyze(site_id, what_if)
    if "error" in b:
        return b
    rows = [("Verdict", a["verdict"]["call"], b["verdict"]["call"]),
            ("Energy kept, worst year (%)", a["energy_kept_pct"]["worst"], b["energy_kept_pct"]["worst"]),
            ("Backup hours, typical year", a["backup_hours"]["typical"], b["backup_hours"]["typical"]),
            ("Backup hours, worst year", a["backup_hours"]["worst"], b["backup_hours"]["worst"]),
            ("Permit line (h)", a["backup_hours"]["permit_line"], b["backup_hours"]["permit_line"]),
            ("Longest event (h)", a["worst_event"]["longest_hours"], b["worst_event"]["longest_hours"]),
            ("Home flex needed for permit (MW)", a["homes"]["flex_mw_needed_for_permit"], b["homes"]["flex_mw_needed_for_permit"]),
            ("Cut hours, typical year", a["cuts"]["hours_typical"], b["cuts"]["hours_typical"]),
            ("Flex cost per year ($)", a["cost"]["flex_per_yr"], b["cost"]["flex_per_yr"]),
            ("Waiting cost per year ($)", a["cost"]["wait_per_yr"], b["cost"]["wait_per_yr"])]
    return {"what_if": what_if, "verdict_changed": a["verdict"]["call"] != b["verdict"]["call"],
            "new_reason": b["verdict"]["reason"],
            "rows": [{"metric": k, "was": w, "now": n} for k, w, n in rows]}


FLIP_TESTS = {   # uncertain facts to confirm (not preferences like the energy floor). Costs are in on purpose: they rarely flip it.
    "limit_mw": "both", "permit_hours": "both", "home_flex_peak_mw": "up", "growth_pct": "both", "pause_cost": "down", "backup_cost": "up"}


@tool
def what_would_flip(site_id):
    """For each key input, the value at which the verdict changes (bisection over the engine), ranked by how small a
    change it takes. The top one is the input to confirm first."""
    site, p, prov = _params(site_id)
    base = analyze(site_id)["verdict"]["call"]
    source = {r["input"]: r["source"] for r in prov}
    call = lambda name, v: _verdict(_metrics({**p, name: v}), {**p, name: v})[0]
    out = []
    for name, direction in FLIP_TESTS.items():
        cur = p[name] if p[name] is not None else 0
        span = {"limit_mw": max(1500, 0.1 * cur), "permit_hours": 500, "home_flex_peak_mw": max(cur, 1) * 20, "growth_pct": 15,
                "energy_floor_pct": 5, "pause_cost": cur, "backup_cost": cur * 50}[name]
        found = None
        for sign in ([1, -1] if direction == "both" else [1 if direction == "up" else -1]):
            far = cur + sign * span
            if name in ("permit_hours", "pause_cost", "home_flex_peak_mw", "growth_pct") and far < 0:
                far = 0
            if name == "energy_floor_pct":
                far = min(max(far, 50), 100)
            if call(name, far) == base:
                continue
            lo, hi = cur, far                                       # verdict is base at lo, different at hi
            for _ in range(12):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if call(name, mid) == base else (lo, mid)
            cand = {"input": name, "label": inputs.BY_NAME[name].label, "unit": inputs.BY_NAME[name].unit, "source": source[name],
                    "now": cur, "flips_at": round(hi, 2 if abs(hi) < 10 else 1), "change": round(hi - cur, 2), "new_verdict": call(name, hi)}
            if found is None or abs(cand["change"]) < abs(found["change"]):
                found = cand
        out.append(found or {"input": name, "label": inputs.BY_NAME[name].label, "source": source[name], "now": cur,
                             "flips_at": None, "note": "no flip in a wide range"})
    rel = lambda r: abs(r["change"]) / (abs(r["now"]) or 1) if r.get("flips_at") is not None else float("inf")
    out.sort(key=rel)
    first = next((r for r in out if r.get("flips_at") is not None), None)
    return {"site": site_id, "verdict": base, "ranked": out,
            "confirm_first": first["label"] if first else None,
            "summary": (f"The smallest change that flips '{base}' is {first['label']} moving from {first['now']} to "
                        f"{first['flips_at']} {first['unit']} (-> '{first['new_verdict']}').") if first else "No input flips the verdict in a wide range."}


SOLVE_GOALS = {"worst_backup_hours": ("backup_hours_worst", "max"), "typical_backup_hours": ("backup_hours_typical", "max"),
               "worst_energy_kept_pct": ("energy_kept_pct_worst", "min")}
SOLVE_LEVERS = {"home_flex_peak_mw": (0, 5000), "limit_mw": (100, 100000), "home_hours_per_day": (0, 24), "dc_mw": (1, 5000)}


@tool
def solve_for(site_id, goal, target, lever, what_if=None):
    """Goal-seek: the value of a lever (home_flex_peak_mw, limit_mw, home_hours_per_day, dc_mw) that meets a goal
    (worst_backup_hours <= target, typical_backup_hours <= target, or worst_energy_kept_pct >= target)."""
    if goal not in SOLVE_GOALS or lever not in SOLVE_LEVERS:
        return {"error": f"goal must be one of {list(SOLVE_GOALS)}; lever one of {list(SOLVE_LEVERS)}"}
    _, p, _ = _params(site_id, what_if)
    key, kind = SOLVE_GOALS[goal]
    ok = lambda v: (lambda x: x <= target if kind == "max" else x >= target)(_metrics({**p, lever: v})[key])
    value = lambda v: _metrics({**p, lever: v})[key]
    cur = p[lever]
    if ok(cur):
        return {"goal": goal, "target": target, "lever": lever, "now": cur, "needed": cur, "already_met": True, "result_at_now": value(cur)}
    lo, hi = SOLVE_LEVERS[lever]
    toward = hi if lever != "dc_mw" else lo                              # more homes / higher limit / smaller site all help
    if not ok(toward):
        return {"goal": goal, "target": target, "lever": lever, "now": cur, "reachable": False,
                "note": f"even {lever} = {toward} does not reach the goal"}
    a, b = cur, toward
    for _ in range(14):
        mid = (a + b) / 2
        a, b = (a, mid) if ok(mid) else (mid, b)
    needed = int(np.ceil(b)) if lever in ("home_hours_per_day",) else round(b, 1)
    return {"goal": goal, "target": target, "lever": lever, "now": cur, "needed": needed, "change": round(needed - cur, 1),
            "result_at_needed": value(needed), "result_at_now": value(cur), "reachable": True}


# ---- looking closer --------------------------------------------------------------------------------------------------
@tool
def worst_week(site_id, what_if=None):
    """The hardest week in the worst real weather year (first wait year): hourly zone load, the cut line, and how the cut
    is covered (homes, backup, pause)."""
    _, p, _ = _params(site_id, what_if)
    flex = engine.flex_for(p)
    best = None
    for wy in p["weather_years"]:
        zone = engine.zone_year(p, wy)
        r = engine.run_year(zone, zone, p, flex)
        if best is None or (r["left"] > 0).sum() > (best[2]["left"] > 0).sum():
            best = (wy, zone, r)
    wy, zone, r = best
    day = int(np.argmax(r["cut"].sum(1)))
    start = min(max(day - 3, 0), 365 - 7)
    dates = pd.date_range(f"{wy}-01-01", f"{wy}-12-31")
    dates = dates[dates.strftime("%m-%d") != "02-29"]
    rows = [{"time": f"{dates[d].strftime('%a %b %d')} {h + 1:02d}h", "zone_mw": _r(zone[d, h]), "homes_mw": _r(r["homes_useful"][d, h], 1),
             "backup_mw": _r(r["backup"][d, h], 1), "pause_mw": _r(r["pause"][d, h], 1)}
            for d in range(start, start + 7) for h in range(24)]
    return {"weather_year": wy, "week_of": dates[start].strftime("%Y-%m-%d"), "cut_line_mw": p["limit_mw"] - p["dc_mw"], "hours": rows}


@tool
def homes_curve(site_id):
    """Backup hours (typical and worst year) as enrolled home flex grows from 0 to 6x today: what homes buy."""
    _, p, _ = _params(site_id)
    base = p["home_flex_peak_mw"]
    rows = []
    for x in (0, 0.5, 1, 2, 3, 4, 6):
        m = _metrics({**p, "home_flex_peak_mw": round(base * x, 1)})
        rows.append({"home_flex_mw": round(base * x, 1), "times_today": x, "backup_hours_typical": m["backup_hours_typical"],
                     "backup_hours_worst": m["backup_hours_worst"]})
    return {"permit_line": p["permit_hours"], "today_mw": base, "rows": rows}


@tool
def day_detail(site_id, date, what_if=None):
    """One day hour by hour: zone load, forecast, homes called, site cut, backup, pause, and the day's cost."""
    ts = pd.Timestamp(date)
    if ts.year not in data.YEARS or ts.strftime("%m-%d") == "02-29":
        return {"error": f"date must be in {data.YEARS[0]}-{data.YEARS[-1]}, not Feb 29"}
    _, p, _ = _params(site_id, what_if)
    zone, fcst = engine.zone_year(p, ts.year), engine.forecast_for_day(p, ts.year)
    r = engine.run_year(zone, fcst, p, engine.flex_for(p))
    d = pd.Timestamp(2025, ts.month, ts.day).dayofyear - 1
    hours = [{"hour_ending_est": h + 1, "zone_mw": _r(zone[d, h]), "forecast_mw": _r(fcst[d, h]),
              "over_limit_mw": _r(r["over"][d, h]), "homes_mw": _r(r["homes"][d, h], 1),
              "site_cut_mw": _r(r["left"][d, h], 1), "backup_mw": _r(r["backup"][d, h], 1),
              "pause_mw": _r(r["pause"][d, h], 1)} for h in range(24)]
    cost = sum(x["homes_mw"] * p["home_cost"] + x["backup_mw"] * p["backup_cost"] + x["pause_mw"] * p["pause_cost"] for x in hours)
    return {"date": ts.strftime("%Y-%m-%d"), "cut_line_mw": p["limit_mw"] - p["dc_mw"], "hours": hours,
            "cut_hours": sum(x["over_limit_mw"] > 0 for x in hours), "day_cost": _r(cost)}


@tool
def cut_days(site_id, weather_year=2025, top=10, what_if=None):
    """Days with cuts in one real weather year (first wait year), worst first: date, hours, MWh."""
    if weather_year not in data.YEARS:
        return {"error": f"weather_year must be one of {list(data.YEARS)}"}
    _, p, _ = _params(site_id, what_if)
    cut = np.minimum(np.clip(engine.zone_year(p, weather_year) + p["dc_mw"] - p["limit_mw"], 0, None), p["dc_mw"])
    days = pd.date_range(f"{weather_year}-01-01", f"{weather_year}-12-31")
    days = days[days.strftime("%m-%d") != "02-29"]            # the load arrays drop Feb 29; keep dates aligned
    rows = [{"date": days[d].strftime("%Y-%m-%d"), "hours": int((cut[d] > 0).sum()), "mwh": _r(cut[d].sum())}
            for d in np.argsort(-cut.sum(1)) if cut[d].sum() > 0]
    return {"weather_year": weather_year, "days": rows[: int(top)], "total_days": len(rows)}


@tool
def breakdown(site_id, by="month", what_if=None):
    """MWh of cuts split into homes / backup / pause, by 'month' or 'hour' of day (EST), typical year."""
    if by not in ("month", "hour"):
        return {"error": "by must be 'month' or 'hour'"}
    _, p, _ = _params(site_id, what_if)
    h = engine.simulate(p)[1]
    keys = list(engine.by_period(np.ones((365, 24)), by))
    part = {n: engine.by_period(h[n], by, 1) for n in ("homes_useful", "backup", "pause")}
    return {"by": by, "rows": [{"period": k, "homes_mwh": part["homes_useful"].get(k, 0), "backup_mwh": part["backup"].get(k, 0),
                                "pause_mwh": part["pause"].get(k, 0)} for k in keys]}


@tool
def yearly_outlook(site_id, what_if=None):
    """Each year of the wait, with zone load growth: worst-year backup hours and energy kept."""
    _, p, _ = _params(site_id, what_if)
    runs = engine.simulate(p)[0]
    return {"growth_pct": p["growth_pct"], "permit_line": p["permit_hours"], "years": [
        {"wait_year": int(k), "backup_hours_worst": _r(g.left_hours.max()), "backup_hours_typical": _r(g.left_hours.mean()),
         "energy_kept_pct_worst": _r(g.grid_energy_kept_pct.min(), 2)} for k, g in runs.groupby("wait_year")]}


# ---- the deal card (site profile) --------------------------------------------------------------------------------------
@tool
def find_zone(query):
    """Grid zones matching a place, utility or code (e.g. 'Dallas', 'Dominion', 'PJM-PEP'), with 2025 peak MW."""
    hits = data.find_zones(query)
    return {"zones": hits} if hits else {"zones": [], "note": "no match; try a utility, city or ISO name"}


@tool
def list_sites():
    """All site profiles (deal cards): id, name, developer, zone, size."""
    return {"sites": sites.list_sites()}


@tool
def get_site(site_id):
    """A site's deal card: every input with its group, value and source; saved cases; the last 8 changes."""
    site, p, prov = _params(site_id)
    return {"site": {k: site[k] for k in ("site_id", "name", "developer", "zone")},
            "zone_name": data.ZONE_NAMES.get(site["zone"], site["zone"]), "inputs": prov,
            "basic_inputs_still_default": [r["label"] for r in prov if r["level"] == "basic" and r["source"] in ("default", "zone data")],
            "cases": site["cases"], "recent_changes": site["history"][-8:],
            "home_flex_source": "uploaded by developer" if site.get("home_flex_file") else "sample program (simulated)"}


@tool
def create_site(site_id, name, developer, zone, dc_mw=None):
    """Create a deal card for a new site. Look the zone up with find_zone first."""
    sites.create(site_id, name, developer, zone, dc_mw)
    return {**get_site(site_id), "ui": {"switch_site": site_id}}         # the app moves to the new site


@tool
def set_input(site_id, name, value, note="", by="chat"):
    """Change a setting on the deal card when the user explicitly asks ("set the limit to 5,600"). The page updates and
    the user can undo it. value None = back to the default."""
    old = sites.load(site_id)["inputs"].get(name)
    sites.set_input(site_id, name, value, note, by=by)
    return {"saved": {name: value}, "was": old["value"] if old else "default", "site": site_id, "can_undo": True,
            "ui": {"refresh": True}}


@tool
def undo_last_change(site_id):
    """Undo the last setting change on the deal card."""
    last = sites.undo(site_id)
    if last is None:
        return {"undone": None, "note": "nothing to undo"}
    return {"undone": last["input"], "restored": last["old"]["value"] if last["old"] else "default", "ui": {"refresh": True}}


@tool
def save_case(site_id, name, what_if, note=""):
    """Save a scenario under a name (e.g. "tighter limit": {"limit_mw": 5663}) so it can be reloaded and compared later."""
    case = sites.save_case(site_id, name, what_if, note)
    return {"saved_case": case, "ui": {"refresh": True}}


@tool
def switch_site(site_id):
    """Open another site in the app (the page moves to it)."""
    site = sites.load(site_id)
    return {"switched_to": site_id, "name": site["name"], "ui": {"switch_site": site_id}}


@tool
def preview_scenario(site_id, what_if, label=""):
    """Show a scenario on the whole page without saving it; the user then keeps, saves as a case, or discards it.
    Returns was -> now for the decision numbers."""
    out = compare(site_id, what_if)
    if "error" in out:
        return out
    return {**out, "ui": {"preview": {"site_id": site_id, "what_if": what_if, "label": label or str(what_if)}}}


@tool
def propose_input(site_id, name, value, note="", source_url=""):
    """Propose a value the analyst inferred or found (e.g. on the web) for the deal card. Nothing is saved until the user
    clicks Approve; then it is tagged "found by analyst" with the note and link."""
    err = inputs.validate(name, value)
    if err:
        return {"error": err}
    sites.load(site_id)
    by = "analyst" if source_url else "chat"
    return {"proposed": {"site_id": site_id, "name": name, "value": value, "note": (note + (f" ({source_url})" if source_url else "")).strip(),
                         "by": by}, "status": "waiting for the user to approve"}


@tool
def compare_sites(site_ids=None):
    """Verdict and decision numbers for several sites side by side (all sites if none given)."""
    ids = site_ids or [s["site_id"] for s in sites.list_sites()]
    out = []
    for sid in ids:
        a = analyze(sid)
        if "error" in a:
            return a
        out.append({"site": sid, "zone": a["zone"], "verdict": a["verdict"]["call"], "backup_hours_worst": a["backup_hours"]["worst"],
                    "permit_line": a["backup_hours"]["permit_line"], "energy_kept_pct_worst": a["energy_kept_pct"]["worst"],
                    "longest_event_h": a["worst_event"]["longest_hours"], "flex_cost_per_yr": a["cost"]["flex_per_yr"]})
    return {"sites": out}


@tool
def data_check(zone):
    """Data quality of a zone's real hourly load: hours, nulls, duplicates, peaks per year."""
    if not data.zone_exists(zone):
        return {"error": f"unknown zone '{zone}'"}
    return data.zone_quality(zone)
