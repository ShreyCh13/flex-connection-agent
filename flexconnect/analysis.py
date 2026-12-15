"""
analysis.py - turn any result table (the case, or the rules run on uploaded load) into answers. No verdicts: numbers
per weather year and as ranges, with how each was worked out.

  summarize(df, a)   the case's question per year: cuts and when, what homes cover, what's left, cost each way, waiting
  value(df, a)       money: cost by resource, NPV of connecting now minus waiting, its spread by rate and margin, and
                     the whole project when capex is given
  compare(was, now)  what moved between two sets of assumptions
"""

from . import data, model

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
COSTS = ["cost_homes", "cost_backup", "cost_pause"]


def _r(x):
    return int(round(float(x)))


def _year(f, a):
    cut, left = f[f.cut_mw > 0], f.left_mw.sum()
    by_hour = cut.groupby("hour").size()
    months = lambda s: [f"{MONTHS[m - 1]} {int(round(v)):,}" for m, v in s[s > 0.5].sort_values(ascending=False).items()]
    out = {
        "cuts": {"hours": len(cut), "mwh": _r(f.cut_mw.sum()), "days": cut.date.nunique(), "largest_mw": _r(f.cut_mw.max()),
                 "mwh_by_month": months(f.groupby("month").cut_mw.sum()),
                 "hours_of_day": f"{by_hour.index.min() - 1}:00-{by_hour.index.max()}:00" if len(by_hour) else "none",
                 "biggest_days": {str(d): _r(v) for d, v in cut.groupby("date").cut_mw.sum().nlargest(3).items()}},
        "homes": {"mwh_covered": _r(f.homes_cover_mw.sum()), "hours_called": int((f.homes_called_mw > 0).sum()),
                  "share_of_cut_pct": round(100 * f.homes_cover_mw.sum() / max(f.cut_mw.sum(), 1e-9), 1),
                  "mwh_by_month": months(f.groupby("month").homes_cover_mw.sum())},
        "left_for_site": {"mwh": _r(left), "hours": int((f.left_mw > 1e-6).sum()), "largest_mw": _r(f.left_mw.max())},
        "cost_usd": {"homes": _r(f.cost_homes.sum()), "backup": _r(f.cost_backup.sum()), "pause": _r(f.cost_pause.sum()),
                     "total": _r(f[COSTS].sum().sum()),
                     "what_is_left_all_on_backup": _r(left * a["backup_cost"]), "what_is_left_all_paused": _r(left * a["pause_cost"])},
    }
    if "temp_f" in f and len(cut):
        out["cuts"]["hottest_cut_hour_f"] = _r(cut.temp_f.max())
    return out


def summarize(df, a):
    """Per weather year (one year of the wait), the range across years, and the cost of waiting."""
    y1 = df[df.wait_year == 1] if "wait_year" in df else df
    years = {int(y): _year(f, a) for y, f in y1.groupby("weather_year")}
    span = lambda g: [min(g(v) for v in years.values()), max(g(v) for v in years.values())]
    wait = a["dc_mw"] * 8760 * a["margin_usd_mwh"]
    return {
        "per_weather_year": years,
        "range": {"cut_hours": span(lambda v: v["cuts"]["hours"]), "cut_mwh": span(lambda v: v["cuts"]["mwh"]),
                  "homes_mwh": span(lambda v: v["homes"]["mwh_covered"]), "left_mwh": span(lambda v: v["left_for_site"]["mwh"]),
                  "cost_per_year_usd": span(lambda v: v["cost_usd"]["total"])},
        "waiting": {"margin_lost_per_year_usd": _r(wait), "over_the_wait_usd": _r(wait * a["wait_years"]),
                    "how": f"{a['dc_mw']} MW x 8,760 h x ${a['margin_usd_mwh']}/MWh margin, for {a['wait_years']} years"},
    }


def _npv(flows, rate):
    return sum(f / (1 + rate) ** k for k, f in enumerate(flows, start=1))


def value(df, a):
    """Over the wait the flexible path earns margin on every MWh it runs, minus homes and backup; waiting earns nothing;
    afterwards both match. A table without wait years (uploaded load) repeats its year for every year of the wait."""
    full, m, r, wait = a["dc_mw"] * 8760, a["margin_usd_mwh"], a["discount_rate_pct"] / 100, int(a["wait_years"])
    costs = {}                                            # year -> [(homes + backup $, paused MWh) per wait year]
    for y, f in df.groupby("weather_year"):
        per = [g for _, g in f.groupby("wait_year")] if "wait_year" in f else [f] * wait
        costs[int(y)] = [(g.cost_homes.sum() + g.cost_backup.sum(), g.pause_mw.sum()) for g in per]
    flows = lambda v, margin: [full * margin - c - p * margin for c, p in v]
    npv = lambda rate, margin: [_npv(flows(v, margin), rate / 100) for v in costs.values()]
    span = lambda xs: [_r(min(xs)), _r(max(xs))]
    out = {"per_weather_year": {y: {"npv_flexible_minus_waiting_usd": _r(_npv(flows(v, m), r)),
                                    "cost_per_mwh_run_usd": round(float(v[0][0] / (full - v[0][1])), 2)}   # = break-even margin
                                for y, v in costs.items()},
           "npv_by_discount_rate": {f"{x:g}%": span(npv(x, m)) for x in sorted({max(a["discount_rate_pct"] + d, 0) for d in (-4, -2, 0, 2, 4)})},
           "npv_by_margin": {f"${x}/MWh": span(npv(a["discount_rate_pct"], x)) for x in sorted({round(m * k) for k in (0.25, 0.5, 1, 1.5)})},
           "how": f"sum over the {wait} wait years of (MWh run x ${m}/MWh - homes $ - backup $), discounted at "
                  f"{a['discount_rate_pct']}% (a placeholder). Both paths are equal at a margin = cost per MWh run."}
    if a["capex_usd_per_mw"]:
        capex, life = a["capex_usd_per_mw"] * a["dc_mw"], int(a["life_years"])
        later = (-capex + _npv([full * m] * life, r)) / (1 + r) ** wait
        now = {y: -capex + _npv(flows(v, m) + [full * m] * (life - wait), r) for y, v in costs.items()}
        out["whole_project"] = {y: {"build_now_usd": _r(n), "build_after_wait_usd": _r(later), "difference_usd": _r(n - later)}
                                for y, n in now.items()}
    return out


KEYS = [("cut_hours", "cuts", "hours"), ("cut_mwh", "cuts", "mwh"), ("homes_mwh", "homes", "mwh_covered"),
        ("left_mwh", "left_for_site", "mwh"), ("cost_per_year_usd", "cost_usd", "total")]


def compare(was_a, now_a):
    """What moved, per weather year, between two sets of assumptions on the case."""
    was, now = (summarize(model.case(x), x)["per_weather_year"] for x in (was_a, now_a))
    vw, vn = (value(model.case(x), x)["per_weather_year"] for x in (was_a, now_a))
    rows = {y: {k: {"was": was[y][g][f], "now": now[y][g][f], "change": now[y][g][f] - was[y][g][f]} for k, g, f in KEYS}
            | {"npv_usd": {"was": vw[y]["npv_flexible_minus_waiting_usd"], "now": vn[y]["npv_flexible_minus_waiting_usd"],
                           "change": vn[y]["npv_flexible_minus_waiting_usd"] - vw[y]["npv_flexible_minus_waiting_usd"]}}
            for y in now}
    return {"changed": {k: {"was": was_a[k], "now": now_a[k]} for k in now_a if now_a[k] != was_a[k]}, "per_weather_year": rows,
            "now_when": {y: v["cuts"]["mwh_by_month"] for y, v in now.items()},
            "note": "only the changed assumptions differ; the zone limit stays unless it was changed"}


def data_note():
    return ("Zone load, temperature, prices and the homes' share are REAL (EIA-930, NOAA, EIA). Home load by device is "
            "MODELED. What homes can turn down is SIMULATED. Each weather year is one real year, not a forecast of "
            f"which comes next. Gaps filled per year: {data.gaps()}")
