"""
brief.py - the standard output for a site, built by code with no AI: the same sections, in the same order, for any
site. It is what a reader opens before asking anything.

It is written for a developer, not an analyst: their words, the two options side by side, and no working on show.
  1. connect now or wait: the two options side by side     4. when it happens
  2. a year on the flexible connection, in four real        5. how long it lasts
     years of weather                                       6. what could change this
  3. who covers the cut
The checks still run on every build and travel with the brief ("checks"); the app shows them only when asked.

No verdicts: numbers per year of weather and as ranges.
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
        ("Every day is 3°F hotter", {"temp_shift_f": a["temp_shift_f"] + 3}, "heat"),
        ("The zone's limit is 100 MW lower", {"limit_mw": a["limit_mw"] - 100}, None),
        ("January is 10°F colder", {"temp_shift_f": -10, "temp_shift_months": [1]}, "heat"),
        (f"Demand in the zone grows {a['growth_pct'] + 2:g}% a year", {"growth_pct": a["growth_pct"] + 2}, "growth"),
        ("The home program is twice the size", {"home_cap_mw": 2 * a["home_cap_mw"]}, None),
        ("Gas prices double", {"gas_usd_mmbtu": 2 * (a["gas_usd_mmbtu"] or table.gas_2025_avg())}, None),
    ]


@lru_cache(maxsize=32)
def _build(key):
    changes = json.loads(key)
    a = table.assumptions(**changes)
    one, val, ev = answer.one_minute_answer(changes or None), answer.value(changes or None), answer.events(changes or None)
    per = one["per_weather_year"]
    years = list(per)
    wait = f"{a['wait_years']:g}"
    col = lambda path: [answer._get(per[y], path) for y in years]
    share = [100 * per[y]["homes"]["mwh_covered"] / max(per[y]["cuts"]["mwh"], 1e-9) for y in years]
    cost = col("cheapest_total_usd.with_backup_capacity_limit")
    cost_range = f"{money(min(cost))} to {money(max(cost))}" if min(cost) != max(cost) else money(cost[0])
    uses_backup = any(per[y]["left_for_data_center"]["mwh"] > 0 for y in years) and a["backup_cost"] <= a["pause_cost"]
    cover_with = "backup generators" if uses_backup else "pausing compute"
    against = one["against_waiting"]
    over_wait = against["flexible_cost_over_wait_usd"]
    waiting_how = f"{a['dc_mw']:g} MW × 8,760 hours × ${a['margin_usd_mwh']:g} per MWh"
    be = [v["margin_at_which_both_paths_are_equal_usd_mwh"] for v in val["per_weather_year"].values()]

    # 1. the two options, side by side: (what, how much)
    choice = {
        "now": {"title": "Connect now, on the flexible offer",
                "lines": [("The site runs", f"From day one, cut {span(col('cuts.hours'))} hours a year"),
                          ("Covering the cut hours costs", f"{cost_range} a year"),
                          (f"Over the {wait}-year wait", f"{money(min(over_wait))} to {money(max(over_wait))}")]},
        "wait": {"title": f"Wait {wait} years for the upgrade",
                 "lines": [("The site runs", "Not until the upgrade is built"),
                           ("Margin not earned meanwhile", f"{money(against['waiting_margin_lost_per_year_usd'])} a year"),
                           (f"Over the {wait}-year wait", money(against["waiting_margin_lost_over_wait_usd"]))]},
        "level": f"The two options would cost the same only if the site earned ${min(be):,.2f} to ${max(be):,.2f} per MWh. "
                 f"This brief uses ${a['margin_usd_mwh']:g}.",
        "worth": f"Connecting now minus waiting: {money(val['npv_range_usd'][0])} to {money(val['npv_range_usd'][1])} in today's money "
                 f"over the {wait} years (discounted at {a['discount_rate_pct']:g}%).",
    }

    # the same answer as five lines, for the chat's /brief and the download: (what, how much, the detail)
    one_minute = [
        ("The site is cut", f"{span(col('cuts.hours'))} hours a year", f"{span(col('cuts.mwh'))} MWh of energy"),
        ("Homes cover", f"{span(share, '{:.0f}')}% of that", f"{span(col('homes.mwh_covered'))} MWh"),
        ("Left for the site to cover", f"{span(col('left_for_data_center.mwh'))} MWh", ""),
        ("Cheapest way to cover it", f"Homes first, then {cover_with}", f"{cost_range} a year"),
        (f"Waiting {wait} years instead", f"{money(against['waiting_margin_lost_per_year_usd'])} of margin not earned each year", waiting_how),
    ]

    # 3. who covers the cut, per year of weather (MWh)
    h = table.hours(a)
    first = h[h.wait_year == 1]
    by_year = first.groupby("weather_year")[["homes_cover_mw", "backup_mw", "pause_mw"]].sum()
    cover = {str(y): {"Homes turn down": round(float(by_year.homes_cover_mw.get(int(y), 0))),
                      "Backup generators": round(float(by_year.backup_mw.get(int(y), 0))),
                      "Paused computing": round(float(by_year.pause_mw.get(int(y), 0)))} for y in years}

    # 4. when: hours cut by month and hour of day, summed over the years of weather, and per year
    y1 = first[first.cut_mw > 0]
    def grid(f):
        g = f.groupby(["month", "hour"]).size()
        return [[int(g.get((m, hr), 0)) for hr in range(1, 25)] for m in range(1, 13)]
    when = {"all": grid(y1), **{str(y): grid(y1[y1.weather_year == y]) for y in years}}

    # 6. what could change this
    base = _headline(changes)
    band = checks.heat_response()["band_pct"]
    stress = [{"case": "As things stand", "cut_hours": span(base["cut_hours"]), "cost": f"{money(min(base['cost']))} to {money(max(base['cost']))} a year", "band": ""}]
    for label, ch, kind in _stress_cases(a):
        r = _headline({**changes, **ch})
        row = {"case": label, "band": ""}
        if kind == "growth":
            row["cut_hours"] = f"{span(r['cut_hours_last_year'])} by year {int(a['wait_years'])}"
            row["cost"] = f"{money(min(r['cost_wait']))} to {money(max(r['cost_wait']))} over {int(a['wait_years'])} years"
        else:
            row["cut_hours"] = span(r["cut_hours"])
            row["cost"] = f"{money(min(r['cost']))} to {money(max(r['cost']))} a year"
        if kind == "heat":                                   # how strongly demand follows temperature is an estimate: keep its range
            lo = _headline({**changes, **ch, "weather_response_pct": band[0]})["cut_hours"]
            hi = _headline({**changes, **ch, "weather_response_pct": band[1]})["cut_hours"]
            row["band"] = f"{min(lo + hi):,.0f} to {max(lo + hi):,.0f}"
        stress.append(row)
    bands = [r["band"] for r in stress if r["band"]]

    homes_line = ("What homes can turn down comes from the home program file loaded for this site." if a.get("home_profile") else
                  f"What homes can turn down is an example program sized to the case (about {a['home_cap_mw']:g} MW at its best hour). "
                  "A real program's data replaces it in Set up.")
    return {
        "site": {"zone": data.ZONE_NAMES.get(table.ZONE, table.ZONE), "dc_mw": a["dc_mw"], "limit_mw": a["limit_mw"], "wait_years": a["wait_years"]},
        "years": years,
        "choice": choice,
        "one_minute": one_minute,
        "per_year": {y: {"Hours cut": per[y]["cuts"]["hours"], "Days with a cut": per[y]["cuts"]["days"],
                         "Energy cut (MWh)": per[y]["cuts"]["mwh"], "Covered by homes (MWh)": per[y]["homes"]["mwh_covered"],
                         "Left for the site (MWh)": per[y]["left_for_data_center"]["mwh"],
                         "Cost to cover": money(per[y]["cheapest_total_usd"]["with_backup_capacity_limit"])} for y in years},
        "cover": cover,
        "when": when,
        "events": ev,
        "events_range": {"Longest single cut": span([e["longest_event_hours"] for e in ev.values()]) + " hours",
                         "Most days in a row with a cut": span([e["most_cut_days_in_a_row"] for e in ev.values()]) + " days",
                         "Hours with the whole site off the grid": span([e["hours_whole_site_off_grid"] for e in ev.values()]) + " a year"},
        "homes_hours": a["home_hours_per_day"],
        "stress": stress,
        "stress_note": ("The two temperature cases depend on how strongly demand follows the weather, which is an estimate. "
                        f"Across its likely range they give {' and '.join(bands)} hours cut." if bands else ""),
        "money": {"waiting_per_year": money(against["waiting_margin_lost_per_year_usd"]), "waiting_how": waiting_how,
                  "npv": f"{money(val['npv_range_usd'][0])} to {money(val['npv_range_usd'][1])}", "discount_rate": a["discount_rate_pct"],
                  "break_even": f"${min(be):,.2f} to ${max(be):,.2f}/MWh"},
        "checks": checks.run(changes or None),
        "headline": {"cut_hours": span(base["cut_hours"]), "cost": f"{money(min(base['cost']))} to {money(max(base['cost']))}"},
        "basis": ["Demand in the zone and the temperature are measured hour by hour, for 2022 to 2025 (EIA and NOAA).",
                  "Each of those four years is replayed as one year on the flexible connection. None is a forecast; together they show the range.",
                  homes_line],
    }


def build(changes=None):
    """The brief for a set of inputs (cached: the same inputs give the same brief)."""
    return _build(json.dumps(changes or {}, sort_keys=True, default=str))


def to_markdown(b, name, version, inputs):
    """The brief as a document to hand on."""
    s, c = b["site"], b["choice"]
    out = [f"# {name}: flexible connection brief", "",
           f"{s['zone']} · {s['dc_mw']:g} MW site · zone limit {s['limit_mw']:,.0f} MW · {s['wait_years']:g}-year wait · brief {version}", "",
           f"## Connect now, or wait {s['wait_years']:g} years", ""]
    for side in ("now", "wait"):
        out += [f"**{c[side]['title']}**", ""] + [f"- {what}: {much}" for what, much in c[side]["lines"]] + [""]
    out += [c["level"], "", c["worth"], "", "## A year on the flexible connection", "",
            "The same year replayed in the weather of four real years.", "",
            "| | " + " | ".join(str(y) for y in b["years"]) + " |", "|---|" + "---|" * len(b["years"])]
    rows = list(next(iter(b["per_year"].values())))
    out += [f"| {r} | " + " | ".join(f"{b['per_year'][y][r]:,}" if isinstance(b['per_year'][y][r], (int, float)) else str(b['per_year'][y][r]) for y in b["years"]) + " |" for r in rows]
    kinds = list(next(iter(b["cover"].values())))
    out += ["", "## Who covers the cut (MWh)", "", "| | " + " | ".join(str(y) for y in b["years"]) + " |", "|---|" + "---|" * len(b["years"])]
    out += [f"| {k} | " + " | ".join(f"{b['cover'][str(y)][k]:,}" for y in b["years"]) + " |" for k in kinds]
    months = [(MONTHS[m], sum(b["when"]["all"][m])) for m in range(12) if sum(b["when"]["all"][m])]
    out += ["", "## When it happens", "", "Hours cut by month, the four years together: " + ", ".join(f"{m} {n}" for m, n in months) + "."]
    out += ["", "## How long it lasts", ""] + [f"- {k}: {v}" for k, v in b["events_range"].items()]
    out += ["", "## What could change this", "", "| If | Hours cut a year | Cost to cover |", "|---|---|---|"]
    out += [f"| {r['case']} | {r['cut_hours']} | {r['cost']} |" for r in b["stress"]]
    out += ["", b["stress_note"]] if b["stress_note"] else []
    out += ["", "## Behind these numbers", ""] + [f"- {line}" for line in b["basis"]]
    out += ["- Every figure is recomputed and cross-checked on each build; the detail is in the app under Behind the numbers."]
    out += ["", "| Input | Value | Where it came from | Note |", "|---|---|---|---|"]
    out += [f"| {r['input']} | {r['value']} | {r['source']} | {r['note']} |" for r in inputs]
    return "\n".join(out) + "\n"
