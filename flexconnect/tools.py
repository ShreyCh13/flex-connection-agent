"""
tools.py - what the agent (and the app, and MCP clients) can call. Each tool returns a small dict;
every number the product shows comes from one of these. Bad input comes back as {"error": ...}.

Sites:      find_zone, list_sites, get_site, create_site, set_input
Analysis:   analyze, breakdown, cut_days, day_detail, cover_options, yearly_outlook
Judgment:   sensitivity (which input matters most), compare_sites
Data:       data_check
`what_if` = inputs changed for one question only (not saved), e.g. {"home_cost": 300}.
"""
import functools

import numpy as np
import pandas as pd

from . import data, engine, inputs, sites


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


def _money(x):
    return round(float(x))


# ---- sites ---------------------------------------------------------------------------------------------
@tool
def find_zone(query):
    """Grid zones matching a place, utility or code (e.g. 'Dallas', 'Dominion', 'PJM-PEP'), with 2025 peak MW."""
    hits = data.find_zones(query)
    return {"zones": hits} if hits else {"zones": [], "note": "no match; try a utility, city or ISO name"}


@tool
def list_sites():
    """All site profiles: id, name, developer, zone, size."""
    return {"sites": sites.list_sites()}


@tool
def get_site(site_id):
    """A site's profile and every input with its value and source (you / default / zone data)."""
    site, p, prov = _params(site_id)
    unconfirmed = [r["label"] for r in prov if r["level"] == "simple" and r["source"] != "you"]
    return {"site": {k: site[k] for k in ("site_id", "name", "developer", "zone")},
            "zone_name": data.ZONE_NAMES.get(site["zone"], site["zone"]), "inputs": prov,
            "simple_inputs_still_default": unconfirmed,
            "home_flex_source": "uploaded by developer" if site.get("home_flex_file") else "sample program (simulated)"}


@tool
def create_site(site_id, name, developer, zone, dc_mw=None):
    """Create a site profile. Look the zone up with find_zone first."""
    sites.create(site_id, name, developer, zone, dc_mw)
    return get_site(site_id)


@tool
def set_input(site_id, name, value, note=""):
    """Save a confirmed input on the site (value None = back to default). Use for lasting facts, not what-ifs."""
    sites.set_input(site_id, name, value, note)
    return {"saved": {name: value}, "site": site_id, "note": note}


# ---- analysis -------------------------------------------------------------------------------------------
@tool
def analyze(site_id, what_if=None):
    """The full answer for an expected year: cuts (hours, MWh, when), homes covered, what is left, cheapest cover,
    flex cost vs the cost of waiting, flags, and the inputs that are still defaults."""
    site, p, prov = _params(site_id, what_if)
    runs, hourly = engine.simulate(p)
    m = runs.mean(numeric_only=True)
    full_mwh = p["dc_mw"] * 8760
    flex_total = float(m.cost_total) * p["wait_years"]
    wait_total = full_mwh * p["pause_cost"] * p["wait_years"]
    cover = cover_options(site_id, what_if)
    flags = []
    if m.zone_over_hours > 0:
        flags.append(f"In about {m.zone_over_hours:.0f} h a year the zone alone is over the limit, so the site is fully off then.")
    if p["backup_hour_cap"] is None and runs.backup_hours.quantile(0.9) > 100:
        flags.append(f"Backup runs {runs.backup_hours.quantile(0.9):.0f} h in a bad (P90) year, above a typical 100 h diesel permit.")
    if m.homes_called_mwh > 1.2 * max(m.homes_useful_mwh, 1):
        flags.append("Over 20% of home MWh called land in hours that did not need them (forecast misses).")
    if m.cut_hours == 0:
        flags.append("No cuts with these inputs: the limit is above zone load plus the site in every hour.")
    quality = data.zone_quality(p["zone"])["data_issue"]
    return {
        "site": site_id, "zone": p["zone"], "zone_name": data.ZONE_NAMES.get(p["zone"], p["zone"]),
        "limit_mw": p["limit_mw"], "site_cuts_when_zone_above_mw": p["limit_mw"] - p["dc_mw"],
        "cuts": {"hours_per_yr": round(m.cut_hours), "mwh_per_yr": round(m.cut_mwh), "days_per_yr": round(m.cut_days),
                 "max_mw": round(m.max_cut_mw), "p90_mwh": round(runs.cut_mwh.quantile(0.9)),
                 "months_mwh": engine.by_period(hourly["cut"], "month"),
                 "peak_hours_est": [h for h, v in sorted(engine.by_period(hourly["cut_flag"], "hour", 1).items(), key=lambda kv: -kv[1])[:4]]},
        "homes": {"mwh_per_yr": round(m.homes_useful_mwh), "share_of_cuts_pct": round(float(100 * m.homes_useful_mwh / max(m.cut_mwh, 1)), 1),
                  "hours_per_yr": round(m.homes_hours), "cost_per_yr": _money(m.cost_homes),
                  "by_device_mwh": {d.replace("_mw", ""): round(float(hourly[d].sum())) for d in data.DEVICES}},
        "left_for_site": {"mwh_per_yr": round(m.left_mwh), "hours_per_yr": round(m.left_hours), "max_mw": round(float(runs.max_cut_mw.max()))},
        "cheapest_cover": {"option": cover["cheapest"], **cover["options"][cover["cheapest"]]},
        "flex_vs_wait": {"flex_cost_per_yr": _money(m.cost_total), "flex_cost_p90_per_yr": _money(runs.cost_total.quantile(0.9)),
                         "flex_cost_total": _money(flex_total), "wait_cost_total": _money(wait_total),
                         "saving": _money(wait_total - flex_total), "wait_years": p["wait_years"],
                         "verdict": "take the flexible connection" if flex_total < wait_total else "wait for the upgrade"},
        "flags": flags, "data_issues": quality,
        "defaults_in_use": [r["label"] for r in prov if r["source"] in ("default", "zone data") and r["level"] == "simple"],
        "what_if": what_if or {},
    }


@tool
def breakdown(site_id, by="month", what_if=None):
    """MWh of cuts split into homes / backup / pause, by 'month' or 'hour' of day (EST), average year."""
    if by not in ("month", "hour"):
        return {"error": "by must be 'month' or 'hour'"}
    _, p, _ = _params(site_id, what_if)
    h = engine.simulate(p)[1]
    keys = list(engine.by_period(np.ones((365, 24)), by))
    part = {n: engine.by_period(h[n], by, 1) for n in ("homes_useful", "backup", "pause")}
    hours = engine.by_period(h["cut_flag"], by, 1)
    return {"by": by, "rows": [{"period": k, "homes_mwh": part["homes_useful"].get(k, 0), "backup_mwh": part["backup"].get(k, 0),
                                "pause_mwh": part["pause"].get(k, 0), "cut_hours": hours.get(k, 0)} for k in keys]}


@tool
def cut_days(site_id, weather_year=2025, top=10, what_if=None):
    """Days with cuts in one real weather year (first wait year), worst first: date, hours, MWh."""
    if weather_year not in data.YEARS:
        return {"error": f"weather_year must be one of {list(data.YEARS)}"}
    _, p, _ = _params(site_id, what_if)
    cut = np.minimum(np.clip(engine.zone_year(p, weather_year) + p["dc_mw"] - p["limit_mw"], 0, None), p["dc_mw"])
    days = pd.date_range(f"{weather_year}-01-01", f"{weather_year}-12-31")
    days = days[days.strftime("%m-%d") != "02-29"]            # the load arrays drop Feb 29; keep dates aligned
    rows = [{"date": days[d].strftime("%Y-%m-%d"), "hours": int((cut[d] > 0).sum()), "mwh": round(float(cut[d].sum()))}
            for d in np.argsort(-cut.sum(1)) if cut[d].sum() > 0]
    return {"weather_year": weather_year, "days": rows[: int(top)], "total_days": len(rows)}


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
    hours = [{"hour_ending_est": h + 1, "zone_mw": round(zone[d, h]), "forecast_mw": round(fcst[d, h]),
              "over_limit_mw": round(r["over"][d, h]), "homes_mw": round(float(r["homes"][d, h]), 1),
              "site_cut_mw": round(float(r["left"][d, h]), 1), "backup_mw": round(float(r["backup"][d, h]), 1),
              "pause_mw": round(float(r["pause"][d, h]), 1)} for h in range(24)]
    cost = sum(x["homes_mw"] * p["home_cost"] + x["backup_mw"] * p["backup_cost"] + x["pause_mw"] * p["pause_cost"] for x in hours)
    return {"date": ts.strftime("%Y-%m-%d"), "cut_line_mw": p["limit_mw"] - p["dc_mw"], "hours": hours,
            "cut_hours": sum(x["over_limit_mw"] > 0 for x in hours), "day_cost": _money(cost)}


@tool
def cover_options(site_id, what_if=None):
    """Annual cost of three ways to cover what is left, and which is cheapest."""
    _, p, _ = _params(site_id, what_if)
    own = p["backup_hour_cap"]
    variants = {"homes, then backup" if own is None else f"homes, backup up to {own:g} h (site cap), then pause": {}}
    if own is None or own > 100:                       # a tighter, permit-style cap; never loosen the site's own
        variants["homes, backup up to 100 h, then pause"] = {"backup_hour_cap": 100}
    variants["homes, then pause (no backup)"] = {"backup_mw": 0}
    opts = {}
    for name, extra in variants.items():
        m = engine.simulate({**p, **extra})[0].mean(numeric_only=True)
        opts[name] = {"cost_per_yr": _money(m.cost_total), "backup_mwh": round(m.backup_mwh), "backup_hours": round(m.backup_hours),
                      "pause_mwh": round(m.pause_mwh)}
    return {"options": opts, "cheapest": min(opts, key=lambda k: opts[k]["cost_per_yr"])}


@tool
def yearly_outlook(site_id, what_if=None):
    """Each year of the wait, with zone load growth: cut hours P50/P90, backup hours P90, cost P50/P90."""
    _, p, _ = _params(site_id, what_if)
    runs = engine.simulate(p)[0]
    return {"growth_pct": p["growth_pct"], "years": [
        {"wait_year": int(k), "cut_hours_p50": float(g.cut_hours.median()), "cut_hours_p90": float(g.cut_hours.quantile(0.9)),
         "backup_hours_p90": float(g.backup_hours.quantile(0.9)), "cost_p50": _money(g.cost_total.median()),
         "cost_p90": _money(g.cost_total.quantile(0.9))} for k, g in runs.groupby("wait_year")]}


# ---- judgment ------------------------------------------------------------------------------------------
@tool
def sensitivity(site_id):
    """Which input moves the answer most: each key input pushed low and high, ranked by the swing in total flex cost.
    Use it to tell the developer which assumption is worth confirming first."""
    site, p, prov = _params(site_id)
    source = {r["input"]: r["source"] for r in prov}
    tests = [("limit_mw", p["limit_mw"] - 100, p["limit_mw"] + 100),
             ("home_flex_peak_mw", round(p["home_flex_peak_mw"] * 0.5, 1), round(p["home_flex_peak_mw"] * 1.5, 1)),
             ("growth_pct", p["growth_pct"], p["growth_pct"] + 2),
             ("fcst_mape_pct", p["fcst_mape_pct"], max(3.0, p["fcst_mape_pct"] + 2)),
             ("backup_cost", round(p["backup_cost"] * 0.6), round(p["backup_cost"] * 1.6)),
             ("homes_rule", "brief", "physical")]
    base = analyze(site_id)["flex_vs_wait"]
    rows = []
    for name, lo, hi in tests:
        a, b = analyze(site_id, {name: lo})["flex_vs_wait"], analyze(site_id, {name: hi})["flex_vs_wait"]
        rows.append({"input": name, "label": inputs.BY_NAME[name].label, "source": source[name], "low": lo, "high": hi,
                     "flex_cost_total_low": a["flex_cost_total"], "flex_cost_total_high": b["flex_cost_total"],
                     "swing": abs(b["flex_cost_total"] - a["flex_cost_total"]),
                     "verdict_changes": len({a["verdict"], b["verdict"], base["verdict"]}) > 1})
    rows.sort(key=lambda r: -r["swing"])
    return {"site": site_id, "base_flex_cost_total": base["flex_cost_total"], "metric": f"flex cost over {p['wait_years']} years",
            "ranked": rows, "most_important": rows[0]["label"],
            "verdict_robust": not any(r["verdict_changes"] for r in rows)}


@tool
def compare_sites(site_ids=None):
    """Headline numbers for several sites side by side (all sites if none given)."""
    ids = site_ids or [s["site_id"] for s in sites.list_sites()]
    out = []
    for sid in ids:
        a = analyze(sid)
        if "error" in a:
            return a
        out.append({"site": sid, "zone": a["zone"], "cut_hours_per_yr": a["cuts"]["hours_per_yr"], "cut_mwh_per_yr": a["cuts"]["mwh_per_yr"],
                    "homes_share_pct": a["homes"]["share_of_cuts_pct"], "left_mwh_per_yr": a["left_for_site"]["mwh_per_yr"],
                    "flex_cost_per_yr": a["flex_vs_wait"]["flex_cost_per_yr"], "wait_cost_total": a["flex_vs_wait"]["wait_cost_total"],
                    "verdict": a["flex_vs_wait"]["verdict"]})
    return {"sites": out}


@tool
def data_check(zone):
    """Data quality of a zone's real hourly load: hours, nulls, duplicates, peaks per year."""
    if not data.zone_exists(zone):
        return {"error": f"unknown zone '{zone}'"}
    return data.zone_quality(zone)
