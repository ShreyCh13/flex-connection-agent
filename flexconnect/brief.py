"""
brief.py - the standard output for a site, built by code with no AI: the same sections, in the same order, for any
site. It is what a reader opens before asking anything.

  1. the answer in one minute        4. what changes it (the same stress cases for every site)
  2. when the cuts happen            5. how far to trust it (every check, run on this build)
  3. how long events last            6. against waiting

No verdicts: numbers per weather year and as ranges.
"""
import json
from functools import lru_cache

from . import answer, checks, data, table

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def money(x):
    x = float(x)
    return f"${x / 1e9:,.2f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.1f}M" if abs(x) >= 1e5 else f"${x:,.0f}"


def span(values, fmt="{:,.0f}"):
    lo, hi = min(values), max(values)
    return fmt.format(lo) if lo == hi else f"{fmt.format(lo)} to {fmt.format(hi)}"


def _headline(changes):
    """Per weather year: cut hours and cost in year 1, cut hours in the last wait year, cost over the whole wait."""
    a = table.assumptions(**(changes or {}))
    h = table.hours(a)
    h = h.assign(cost=h.cost_homes + h.cost_backup + h.cost_pause, is_cut=(h.cut_mw > 0).astype(int))
    y1, last = h[h.wait_year == 1], h[h.wait_year == int(a["wait_years"])]
    g = lambda f, col: f.groupby("weather_year")[col].sum().reindex(list(data.YEARS), fill_value=0).tolist()
    return {"cut_hours": g(y1, "is_cut"), "cost": g(y1, "cost"), "cut_hours_last_year": g(last, "is_cut"), "cost_wait": g(h, "cost")}


def _stress_cases(a):
    """The same cases for every site, each as changes on top of the site's own inputs."""
    return [
        ("3°F hotter all year", {"temp_shift_f": a["temp_shift_f"] + 3}, "heat"),
        ("Limit 100 MW lower", {"limit_mw": a["limit_mw"] - 100}, None),
        ("January 10°F colder", {"temp_shift_f": -10, "temp_shift_months": [1]}, "heat"),
        (f"Load grows {a['growth_pct'] + 2:g}% a year", {"growth_pct": a["growth_pct"] + 2}, "growth"),
        ("Home program twice the size", {"home_cap_mw": 2 * a["home_cap_mw"]}, None),
        ("Gas price doubles", {"gas_usd_mmbtu": 2 * (a["gas_usd_mmbtu"] or table.gas_2025_avg())}, None),
    ]


@lru_cache(maxsize=32)
def _build(key):
    changes = json.loads(key)
    a = table.assumptions(**changes)
    one, val, ev = answer.one_minute_answer(changes or None), answer.value(changes or None), answer.events(changes or None)
    per = one["per_weather_year"]
    years = list(per)
    col = lambda path: [answer._get(per[y], path) for y in years]
    share = [100 * per[y]["homes"]["mwh_covered"] / max(per[y]["cuts"]["mwh"], 1e-9) for y in years]
    cost = col("cheapest_total_usd.with_backup_capacity_limit")
    uses_backup = any(per[y]["left_for_data_center"]["mwh"] > 0 for y in years) and a["backup_cost"] <= a["pause_cost"]
    homes_tag = "Your file" if a.get("home_profile") else "Simulated"

    # 1. the answer in one minute: (label, text, tag)
    one_minute = [
        ("Cut", f"{span(col('cuts.hours'))} hours a year · {span(col('cuts.mwh'))} MWh", "Real load"),
        ("Homes cover", f"{span(col('homes.mwh_covered'))} MWh · {span(share, '{:.0f}')}% of the cut", homes_tag),
        ("Left for the site", f"{span(col('left_for_data_center.mwh'))} MWh", "Calculated"),
        ("Cheapest cover", f"Homes, then {'backup' if uses_backup else 'pausing'} · {money(min(cost))} to {money(max(cost))} a year", "Calculated"),
        ("Waiting instead", f"{money(one['against_waiting']['waiting_margin_lost_per_year_usd'])} of margin a year", "Case input"),
    ]

    # 2. when: hours cut by month and hour of day, summed over the weather years, and per year
    h = table.hours(a)
    y1 = h[(h.wait_year == 1) & (h.cut_mw > 0)]
    def grid(f):
        g = f.groupby(["month", "hour"]).size()
        return [[int(g.get((m, hr), 0)) for hr in range(1, 25)] for m in range(1, 13)]
    when = {"all": grid(y1), **{str(y): grid(y1[y1.weather_year == y]) for y in years}}

    # 4. what changes it
    base = _headline(changes)
    band = checks.heat_response()["band_pct"]
    stress = [{"case": "As it stands", "cut_hours": span(base["cut_hours"]), "cost": f"{money(min(base['cost']))} to {money(max(base['cost']))} a year", "band": ""}]
    for label, ch, kind in _stress_cases(a):
        r = _headline({**changes, **ch})
        row = {"case": label, "band": ""}
        if kind == "growth":
            row["cut_hours"] = f"{span(r['cut_hours_last_year'])} by year {int(a['wait_years'])}"
            row["cost"] = f"{money(min(r['cost_wait']))} to {money(max(r['cost_wait']))} over {int(a['wait_years'])} years"
        else:
            row["cut_hours"] = span(r["cut_hours"])
            row["cost"] = f"{money(min(r['cost']))} to {money(max(r['cost']))} a year"
        if kind == "heat":                                   # the response to heat is uncertain: show the spread
            lo = _headline({**changes, **ch, "weather_response_pct": band[0]})["cut_hours"]
            hi = _headline({**changes, **ch, "weather_response_pct": band[1]})["cut_hours"]
            row["band"] = f"{min(lo + hi):,.0f} to {max(lo + hi):,.0f} hours (heat response measured three ways)"
        stress.append(row)

    be = [v["margin_at_which_both_paths_are_equal_usd_mwh"] for v in val["per_weather_year"].values()]
    return {
        "site": {"zone": data.ZONE_NAMES.get(table.ZONE, table.ZONE), "dc_mw": a["dc_mw"], "limit_mw": a["limit_mw"], "wait_years": a["wait_years"]},
        "years": years,
        "one_minute": one_minute,
        "per_year": {y: {"Cut hours": per[y]["cuts"]["hours"], "Cut MWh": per[y]["cuts"]["mwh"], "Cut days": per[y]["cuts"]["days"],
                         "Homes cover, MWh": per[y]["homes"]["mwh_covered"], "Left for the site, MWh": per[y]["left_for_data_center"]["mwh"],
                         "Cost per year": money(per[y]["cheapest_total_usd"]["with_backup_capacity_limit"])} for y in years},
        "when": when,
        "events": ev,
        "events_range": {"Longest event": span([e["longest_event_hours"] for e in ev.values()]) + " h",
                         "Cut days in a row": span([e["most_cut_days_in_a_row"] for e in ev.values()]),
                         "Hours fully off the grid": span([e["hours_whole_site_off_grid"] for e in ev.values()]),
                         "Homes can be called": f"{a['home_hours_per_day']:g} h a day"},
        "stress": stress,
        "money": {"waiting_per_year": money(one["against_waiting"]["waiting_margin_lost_per_year_usd"]),
                  "waiting_how": f"{a['dc_mw']:g} MW × 8,760 h × ${a['margin_usd_mwh']:g}/MWh",
                  "npv": f"{money(val['npv_range_usd'][0])} to {money(val['npv_range_usd'][1])}", "discount_rate": a["discount_rate_pct"],
                  "break_even": f"${min(be):,.2f} to ${max(be):,.2f}/MWh"},
        "checks": checks.run(changes or None),
        "headline": {"cut_hours": span(base["cut_hours"]), "cost": f"{money(min(base['cost']))} to {money(max(base['cost']))}"},
        "data_line": "Real: zone load, temperature, prices, homes' share. Modeled: home load by device. "
                     + ("Home flexibility: from your file." if a.get("home_profile") else "Simulated: what homes can turn down.")
                     + " Each of four weather years (2022 to 2025) is one case, not a forecast.",
    }


def build(changes=None):
    """The brief for a set of inputs (cached: the same inputs give the same brief)."""
    return _build(json.dumps(changes or {}, sort_keys=True, default=str))


def to_markdown(b, name, version, inputs):
    """The brief as a document to hand on."""
    s = b["site"]
    out = [f"# {name}: flexible connection brief", "",
           f"{s['zone']} · {s['dc_mw']:g} MW site · zone limit {s['limit_mw']:,.0f} MW · {s['wait_years']:g}-year wait · brief {version}", "",
           "## The answer in one minute", ""]
    out += [f"- **{label}:** {text} ({tag.lower()})" for label, text, tag in b["one_minute"]]
    rows = list(next(iter(b["per_year"].values())))
    out += ["", "## By weather year (one year of the wait)", "", "| | " + " | ".join(str(y) for y in b["years"]) + " |", "|---|" + "---|" * len(b["years"])]
    out += [f"| {r} | " + " | ".join(f"{b['per_year'][y][r]:,}" if isinstance(b['per_year'][y][r], (int, float)) else str(b['per_year'][y][r]) for y in b["years"]) + " |" for r in rows]
    months = [(MONTHS[m], sum(b["when"]["all"][m])) for m in range(12) if sum(b["when"]["all"][m])]
    out += ["", "## When the cuts happen", "", "Hours cut by month, all weather years together: " + ", ".join(f"{m} {n}" for m, n in months) + "."]
    out += ["", "## How long events last", ""] + [f"- {k}: {v}" for k, v in b["events_range"].items()]
    out += ["", "## What changes it", "", "| Case | Cut hours a year | Cost of covering | Spread |", "|---|---|---|---|"]
    out += [f"| {r['case']} | {r['cut_hours']} | {r['cost']} | {r['band']} |" for r in b["stress"]]
    m = b["money"]
    out += ["", "## Against waiting", "", f"Waiting gives up {m['waiting_per_year']} of margin a year ({m['waiting_how']}). Connecting now minus waiting has an NPV of "
            f"{m['npv']} over the wait at {m['discount_rate']:g}%. The two come out equal at a margin of {m['break_even']}."]
    out += ["", "## How far to trust it", ""] + [f"- [{c['status']}] **{c['name']}:** {c['detail']}" for c in b["checks"]]
    out += ["", b["data_line"], "", "## Inputs and where each came from", "", "| Input | Value | Source | Note |", "|---|---|---|---|"]
    out += [f"| {r['input']} | {r['value']} | {r['source']} | {r['note']} |" for r in inputs]
    return "\n".join(out) + "\n"
