"""
answer.py - the agent's tools over the hourly table. Each returns a small dict; every number is computed here.

  describe()             what is in the table: cases, columns, sources (real / modeled / simulated), gaps, assumptions
  query(sql)             any read-only SELECT over the table `hours`: what happened, why, compare, how sure
  one_minute_answer()    the case's question, answered the same way every time, for every case and as a range

No verdicts: the answer lays out the numbers for each case; the developer judges.
"""
import pandas as pd

from . import data, table

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _r(x, d=0):
    return round(float(x), d) if d else int(round(float(x)))


def describe():
    a = table.assumptions()
    return {
        "zone": f"{table.ZONE}: {data.ZONE_NAMES.get(table.ZONE, table.ZONE)}",
        "cases": {"weather_years": list(data.YEARS), "wait_years": a["wait_years"],
                  "how": "each real weather year is replayed as a year of the wait; zone load keeps that year's hourly "
                         "shape, rescaled to 2025 total energy (plus growth_pct per wait year)"},
        "table": "hours: one row per weather_year x wait_year x hour (365 x 24 per year; Feb 29 dropped; hour-ending EST)",
        "columns": {c: f"[{tag}] {meaning}" if tag else meaning for c, (tag, meaning) in table.COLUMNS.items()},
        "sources": table.SOURCES,
        "gaps_by_weather_year": table.data_gaps(),
        "assumptions": a,
        "zone_peak_2025_mw": _r(data.zone_peak(table.ZONE)),
    }


def query(sql):
    df, cut = table.sql(sql)
    num = df.select_dtypes("number").columns
    df[num] = df[num].round(2)
    out = {"rows": df.head(200).astype({c: str for c in df.columns if c not in num}).to_dict("records"), "row_count": len(df)}
    if cut:
        out["note"] = f"showing 200 of {len(df)} rows; aggregate or add LIMIT"
    return out


def _months(s):
    """MWh by month, largest first, as 'Jul 4,210'."""
    g = s[s > 0.5].round().astype(int)
    return [f"{MONTHS[m - 1]} {v:,}" for m, v in g.sort_values(ascending=False).items()]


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


def one_minute_answer():
    """The case's question for every weather year (one year of the wait each), the range across them, and waiting."""
    a = table.assumptions()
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
        "range_across_weather_years": {"cut_hours": rng("cuts.hours"), "cut_mwh": rng("cuts.mwh"),
                                       "homes_mwh_covered": rng("homes.mwh_covered"), "left_mwh": rng("left_for_data_center.mwh"),
                                       "flexible_cost_per_year_usd": [min(per_year.values()), max(per_year.values())]},
        "against_waiting": {
            "waiting_margin_lost_per_year_usd": _r(wait_cost),
            "waiting_margin_lost_over_wait_usd": _r(wait_cost * a["wait_years"]),
            "flexible_cost_over_wait_usd": [min(per_year.values()) * a["wait_years"], max(per_year.values()) * a["wait_years"]],
            "how": f"waiting = {a['dc_mw']} MW x 8,760 h x ${a['pause_cost']}/MWh margin per year; flexible = homes + "
                   f"backup + pausing, each weather year repeated for {a['wait_years']} years",
        },
        "data": "Zone load, temperature and prices are REAL (EIA-930, NOAA, EIA daily prices); home flexibility is "
                "SIMULATED; cuts and costs are CALCULATED. Each case is one real weather year, not a forecast of which "
                f"year comes next. Gaps filled: {table.data_gaps()}",
    }


def _get(d, path):
    for k in path.split("."):
        d = d[k]
    return d
