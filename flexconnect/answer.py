"""
answer.py - the agent's tools over the hourly table. Each returns a small dict; every number is computed here.

  describe()             what is in the table: cases, columns, sources (real / modeled / simulated), gaps, assumptions
  query(sql)             any read-only SELECT over the table `hours`: what happened, why, compare, how sure
  one_minute_answer()    the case's question, answered the same way every time, for every case and as a range
  rerun(changes)         any "what if": the one-minute numbers and NPV before and after a change to the assumptions
  value()                costs by resource, NPV of flexible-now against waiting, its profile by rate and margin

Every tool takes `changes` (assumption -> value), so any question can be asked of a changed world too.

No verdicts: the answer lays out the numbers for each case; the developer judges.
"""
import re

import pandas as pd

from . import data, metrics, table

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _r(x, d=0):
    return round(float(x), d) if d else int(round(float(x)))


def describe(changes=None):
    a = table.assumptions(**(changes or {}))
    model = table.weather_model()
    return {
        "zone": f"{table.ZONE}: {data.ZONE_NAMES.get(table.ZONE, table.ZONE)}",
        "cases": {"weather_years": list(data.YEARS), "wait_years": a["wait_years"],
                  "how": "each real weather year is replayed as a year of the wait; zone load keeps that year's hourly "
                         "shape, rescaled to 2025 total energy (plus growth_pct per wait year)"},
        "table": "hours: one row per weather_year x wait_year x hour (365 x 24 per year; Feb 29 dropped; hour-ending EST)",
        "how_each_hour_is_worked_out": [
            "1. Take the zone's load for the hour and add the site's size. Anything above the zone's limit is the cut: the "
            "site must take that much less from the grid.",
            f"2. Homes are called first, in the {a['home_hours_per_day']:g} hours of the day where they save the most, up to what the "
            f"enrolled devices can turn down in that hour. Each MWh they turn down costs ${a['home_cost']:g}.",
            f"3. What is left the site covers itself: onsite backup at ${a['backup_cost']:g} per MWh up to its size, then pausing "
            f"compute at ${a['pause_cost']:g} per MWh (the margin lost).",
            "4. Cost for the hour = homes + backup + pausing. A year's figures are those hours added up, once for each "
            "year of real weather (2022 to 2025).",
            f"5. Waiting instead earns nothing: site size x 8,760 hours x ${a['margin_usd_mwh']:g} per MWh of margin, each year of the wait."],
        "metric_dictionary": metrics.catalog(),
        "views": {**table.VIEW_NOTES, "note": "For free SQL only. Prefer the metric tool; read hours directly only for "
                                              "the whole wait or a column the views lack."},
        "columns": {c: f"[{tag}] {meaning}" if tag else meaning for c, (tag, meaning) in table.COLUMNS.items()},
        "sources": table.SOURCES,
        "gaps_by_weather_year": table.data_gaps(),
        "assumptions": a,
        "assumption_notes": {
            "growth_pct": "zone load growth per year of the wait; year 1 is unchanged",
            "temp_shift_f": "every hour of every weather year this many F hotter (+) or colder (-); moves zone load "
                            "and home HVAC through the fitted weather model",
            "temp_shift_months": "limit temp_shift_f to these months, e.g. [1] with -10 for a cold January; summers "
                                 "stay as they were. Default: all months",
            "home_cap_mw": "home program size at its best hour in the real years; enrollment is sized to it",
            "forecast_error_pct": "homes are scheduled day-ahead; with an error, some calls land on the wrong hours",
            "gas_usd_mmbtu": f"when set, backup $/MWh = backup_heat_rate x gas + {round(table.backup_non_fuel(a), 2)} "
                             f"non-fuel (that keeps $250 at 2025's average Henry Hub of ${table.gas_2025_avg()})",
        },
        "weather_model_fit": {"r2": round(model["r2"], 3), "mean_abs_error_mw": _r(model["mae_mw"])},
        "home_enrollment_pct": table.hours(a).attrs["enrollment_pct"],
        "zone_peak_2025_mw": _r(data.zone_peak(table.ZONE)),
    }


def query(sql, changes=None):
    a = table.assumptions(**(changes or {}))
    df, cut = table.sql(sql, a)
    num = df.select_dtypes("number").columns
    df[num] = df[num].round(2)
    out = {"label": "exploratory: one-off SQL, not a named metric",
           "rows": df.head(200).astype({c: str for c in df.columns if c not in num}).to_dict("records"), "row_count": len(df)}
    if cut:
        out["note"] = f"showing 200 of {len(df)} rows; aggregate or add LIMIT"
    if re.search(r"\bhours\b", sql, re.I) and "wait_year" not in sql.lower():   # the 4x trap, flagged in code
        n = int(a["wait_years"])
        out["warning"] = (f"This reads all {n} wait years; at zero growth they are identical copies, so totals are "
                          f"{n}x one year. Use the views or filter wait_year = 1.")
    return out


def _months(s):
    """MWh by month, largest first: {"Jul": 4210, ...}."""
    g = s[s > 0.5].round().astype(int)
    return {MONTHS[m - 1]: int(v) for m, v in g.sort_values(ascending=False).items()}


def _case(f, a):
    cut = f[f.cut_mw > 0]
    left = f[f.left_mw > 1e-6]
    called = f[f.homes_called_mw > 0]
    by_hour = cut.groupby("hour").size()
    hours_band = f"{by_hour.index.min()}:00-{by_hour.index.max()}:00 hour-ending" if len(by_hour) else "none"
    worst = cut.groupby("date").cut_mw.sum().sort_values(ascending=False).head(3)
    homes_cost = f.cost_homes.sum()
    left_mwh = f.left_mw.sum()
    return {
        "cuts": {"hours": len(cut), "mwh": _r(f.cut_mw.sum()), "days": cut.date.nunique(), "largest_mw": _r(f.cut_mw.max()),
                 "mwh_by_month": _months(f.groupby("month").cut_mw.sum()), "hours_of_day": hours_band,
                 "most_common_hour_ending": int(by_hour.idxmax()) if len(by_hour) else None,
                 "biggest_days": {str(d): _r(v) for d, v in worst.items()},
                 "hottest_temp_on_cut_hours_f": _r(cut.temp_f.max()) if len(cut) else None},
        "homes": {"mwh_covered": _r(f.homes_cover_mw.sum()), "share_of_cut_pct": _r(100 * f.homes_cover_mw.sum() / max(f.cut_mw.sum(), 1e-9), 1),
                  "hours_called": len(called), "mwh_called": _r(f.homes_called_mw.sum()),
                  "mwh_by_month": _months(f.groupby("month").homes_cover_mw.sum()), "cost_usd": _r(homes_cost)},
        "left_for_data_center": {"mwh": _r(left_mwh), "hours": len(left), "largest_mw": _r(f.left_mw.max())},
        "cover_what_is_left_usd": {"all_backup": _r(left_mwh * a["backup_cost"]), "all_pause": _r(left_mwh * a["pause_cost"])},
        "cheapest_total_usd": {"homes_plus_cheaper_cover": _r(homes_cost + left_mwh * min(a["backup_cost"], a["pause_cost"])),
                               "with_backup_capacity_limit": _r(f.cost_homes.sum() + f.cost_backup.sum() + f.cost_pause.sum())},
        "context": {"avg_power_price_on_cut_days_usd_mwh": _r(f[f.date.isin(cut.date)].power_usd_mwh.mean()) if len(cut) else None,
                    "avg_power_price_all_days_usd_mwh": _r(f.power_usd_mwh.mean())},
    }


def one_minute_answer(changes=None):
    """The case's question for every weather year (one year of the wait each), the range across them, and waiting."""
    a = table.assumptions(**(changes or {}))
    h = table.hours(a)
    y1 = h[h.wait_year == 1]
    cases = {int(y): _case(f, a) for y, f in y1.groupby("weather_year")}
    per_year = {y: c["cheapest_total_usd"]["with_backup_capacity_limit"] for y, c in cases.items()}
    wait_cost = a["dc_mw"] * 8760 * a["pause_cost"]
    rng = lambda path: [min(_get(c, path) for c in cases.values()), max(_get(c, path) for c in cases.values())]
    return {
        "question": "how often we'd be cut, how much homes cover, what's left for us, the cheapest way to cover it, "
                    "and the cost against waiting",
        "assumptions": a,
        "per_weather_year": cases,
        "wait_total_usd": {"flexible_by_weather_year": {y: _r(h[h.weather_year == y][["cost_homes", "cost_backup", "cost_pause"]].sum().sum())
                                                       for y in cases}},
        "range_across_weather_years": {"cut_hours": rng("cuts.hours"), "cut_mwh": rng("cuts.mwh"), "cut_days": rng("cuts.days"),
                                       "homes_mwh_covered": rng("homes.mwh_covered"), "homes_share_of_cut_pct": rng("homes.share_of_cut_pct"),
                                       "left_mwh": rng("left_for_data_center.mwh"), "left_hours": rng("left_for_data_center.hours"),
                                       "flexible_cost_per_year_usd": [min(per_year.values()), max(per_year.values())]},
        "against_waiting": {
            "waiting_margin_lost_per_year_usd": _r(wait_cost),
            "waiting_margin_lost_over_wait_usd": _r(wait_cost * a["wait_years"]),
            "flexible_cost_over_wait_usd": [min(per_year.values()) * a["wait_years"], max(per_year.values()) * a["wait_years"]],
            "how": f"waiting = {a['dc_mw']} MW x 8,760 h x ${a['pause_cost']}/MWh margin per year; flexible = homes + "
                   f"backup + pausing, each weather year repeated for {a['wait_years']} years",
        },
        "data": "Zone load, temperature, prices and the homes' share are REAL (EIA-930, NOAA, EIA); home load by "
                "device is MODELED; home flexibility is SIMULATED; cuts and costs are CALCULATED. Each case is one real "
                f"weather year, not a forecast of which year comes next. Gaps filled: {table.data_gaps()}",
    }


def _get(d, path):
    for k in path.split("."):
        d = d[k]
    return d


SUMMARY = [("cut_hours", "cuts.hours"), ("cut_mwh", "cuts.mwh"), ("cut_days", "cuts.days"),
           ("homes_mwh_covered", "homes.mwh_covered"), ("left_mwh", "left_for_data_center.mwh"),
           ("left_hours", "left_for_data_center.hours"),
           ("cost_per_year_usd", "cheapest_total_usd.with_backup_capacity_limit")]


def rerun(changes, base_changes=None):
    """A what-if: the one-minute numbers per weather year before (base) and after the change, and what moved."""
    was = one_minute_answer(base_changes)
    now = one_minute_answer({**(base_changes or {}), **changes})
    rows = {}
    for y in now["per_weather_year"]:
        rows[y] = {}
        for name, path in SUMMARY:
            w, n = _get(was["per_weather_year"][y], path), _get(now["per_weather_year"][y], path)
            rows[y][name] = {"was": w, "now": n, "change": n - w}
    v_was, v_now = value(base_changes), value({**(base_changes or {}), **changes})
    for y in rows:
        w, n = (v["per_weather_year"][y]["npv_flexible_minus_waiting_usd"] for v in (v_was, v_now))
        rows[y]["npv_flexible_minus_waiting_usd"] = {"was": w, "now": n, "change": n - w}
    a_was, a_now = v_was["assumptions"] | was["assumptions"], v_now["assumptions"] | now["assumptions"]
    return {
        "changed_assumptions": {k: {"was": a_was[k], "now": a_now[k]} for k in a_now if a_now[k] != a_was[k]},
        "per_weather_year": rows,
        "over_the_wait_usd": {"was": was["wait_total_usd"], "now": now["wait_total_usd"]},
        "now_when": {y: {"cut_mwh_by_month": c["cuts"]["mwh_by_month"], "hours_of_day": c["cuts"]["hours_of_day"]}
                     for y, c in now["per_weather_year"].items()},
        "against_waiting_now": now["against_waiting"],
        "note": "Only the changed assumptions differ; everything else, including the zone limit, is held. "
                "Use query with the same changes for anything else about the changed case.",
    }


# ---- money ------------------------------------------------------------------------------------------------------------
def _npv(flows, rate):
    """Present value of year-end flows for years 1..n."""
    return sum(f / (1 + rate) ** k for k, f in enumerate(flows, start=1))


def value(changes=None):
    """Costs by resource, and the NPV of connecting flexibly now against waiting for the upgrade, per weather year.

    Flexible now, years 1..wait: the site earns margin on every MWh it runs, minus what homes and backup cost
    (paused MWh earn nothing). Waiting: nothing during the wait. After the upgrade both paths are the same, so the
    difference is the wait years only. With capex_usd_per_mw set, also the whole project: build now and run life_years,
    against the same project built `wait` years later.
    """
    a = table.assumptions(**(changes or {}))
    h = table.hours(a)
    r, m, wait = a["discount_rate_pct"] / 100, a["margin_usd_mwh"], int(a["wait_years"])
    full_mwh = a["dc_mw"] * 8760
    out = {}
    for y, f in h.groupby("weather_year"):
        yrs = f.groupby("wait_year")[["cost_homes", "cost_backup", "pause_mw", "homes_called_mw", "backup_mw"]].sum()
        flows = [full_mwh * m - row.cost_homes - row.cost_backup - row.pause_mw * m for row in yrs.itertuples()]
        y1 = yrs.iloc[0]
        run_mwh = full_mwh - y1.pause_mw
        cost_y1 = y1.cost_homes + y1.cost_backup + y1.pause_mw * a["pause_cost"]
        out[int(y)] = {
            "cost_year1_usd": {"homes": _r(y1.cost_homes), "backup": _r(y1.cost_backup), "pause": _r(y1.pause_mw * a["pause_cost"]),
                               "total": _r(cost_y1)},
            "mwh_year1": {"homes_called": _r(y1.homes_called_mw), "backup": _r(y1.backup_mw), "paused": _r(y1.pause_mw),
                          "site_ran": _r(run_mwh)},
            "cost_per_mwh_the_site_ran_usd": _r(cost_y1 / run_mwh, 2),
            "npv_flexible_minus_waiting_usd": _r(_npv(flows, r)),
            "margin_at_which_both_paths_are_equal_usd_mwh": _r((y1.cost_homes + y1.cost_backup) / run_mwh, 2),
        }
    rates = sorted({max(a["discount_rate_pct"] + d, 0) for d in (-4, -2, 0, 2, 4)})
    margins = sorted({round(m * k) for k in (0.25, 0.5, 1, 1.5)})
    by_year = {y: f.groupby("wait_year")[["cost_homes", "cost_backup", "pause_mw"]].sum() for y, f in h.groupby("weather_year")}
    npv_at = lambda rate, mg: [_r(_npv([full_mwh * mg - row.cost_homes - row.cost_backup - row.pause_mw * mg
                                        for row in yrs.itertuples()], rate / 100)) for yrs in by_year.values()]
    res = {
        "assumptions": {k: a[k] for k in ("dc_mw", "wait_years", "margin_usd_mwh", "discount_rate_pct", "capex_usd_per_mw",
                                          "life_years", "home_cost", "backup_cost", "pause_cost")},
        "per_weather_year": out,
        "npv_range_usd": [min(o["npv_flexible_minus_waiting_usd"] for o in out.values()),
                          max(o["npv_flexible_minus_waiting_usd"] for o in out.values())],
        "npv_by_discount_rate_usd": {f"{x:g}%": [min(v), max(v)] for x in rates for v in [npv_at(x, m)]},
        "npv_by_margin_usd": {f"${x}/MWh": [min(v), max(v)] for x in margins for v in [npv_at(a["discount_rate_pct"], x)]},
        "how": f"NPV of flexible minus waiting = sum over the {wait} wait years of (site MWh run x ${m}/MWh margin - homes $ "
               f"- backup $), discounted at {a['discount_rate_pct']}%; waiting earns nothing in those years and both paths "
               "match afterwards. Ranges are across the four weather years, each replayed for every wait year.",
    }
    if a["capex_usd_per_mw"]:
        capex, life = a["capex_usd_per_mw"] * a["dc_mw"], int(a["life_years"])
        proj = {}
        for y, yrs in by_year.items():
            ops = [full_mwh * m - row.cost_homes - row.cost_backup - row.pause_mw * m for row in yrs.itertuples()]
            now = -capex + _npv(ops + [full_mwh * m] * (life - wait), r)
            later = (-capex + _npv([full_mwh * m] * life, r)) / (1 + r) ** wait
            proj[int(y)] = {"npv_build_now_flexible_usd": _r(now), "npv_build_after_wait_usd": _r(later), "difference_usd": _r(now - later)}
        res["whole_project"] = {"per_weather_year": proj, "capex_usd": _r(capex),
                                "how": f"capex {a['capex_usd_per_mw']:,} $/MW x {a['dc_mw']} MW at the start; then margin for "
                                       f"{life} years (flexible-connection costs in the first {wait}); the waiting path is the "
                                       f"same project started {wait} years later. Margin only: no tax, debt, or other opex."}
    return res


def _runs(flags):
    """Lengths of each unbroken run of True."""
    import numpy as np
    d = np.diff(np.concatenate([[0], np.asarray(flags, int), [0]]))
    return np.flatnonzero(d == -1) - np.flatnonzero(d == 1)


def events(changes=None):
    """How the cuts come: per weather year, the number of events, the longest one, and how many days run together."""
    a = table.assumptions(**(changes or {}))
    y1 = table.hours(a)
    y1 = y1[y1.wait_year == 1]
    out = {}
    for y, f in y1.groupby("weather_year"):
        hours, days = _runs(f.cut_mw.values > 0), _runs(f.groupby("date").cut_mw.sum().values > 0)
        out[int(y)] = {"events": len(hours), "longest_event_hours": int(hours.max()) if len(hours) else 0,
                       "cut_days": int(days.sum()), "most_cut_days_in_a_row": int(days.max()) if len(days) else 0,
                       "hours_whole_site_off_grid": int((f.cut_mw >= a["dc_mw"] - 0.05).sum())}
    return out
