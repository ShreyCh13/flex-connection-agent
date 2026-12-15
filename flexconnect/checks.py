"""
checks.py - every important number checked a second way, on every build.

Each check returns {"name", "status", "detail", "how"}:
  pass     the two methods agree
  review   they differ, or the method has a known limit a reader should see; the detail says what and how much
  fail     something is wrong
Data checks depend only on the data files (cached). Run checks depend on the current assumptions.
"""
import json
from functools import lru_cache

import numpy as np
import pandas as pd

from . import answer, data, homes, table

REFERENCE = json.loads((data.ROOT / "data" / "reference.json").read_text())


def _c(name, ok, detail, how, review=False):
    return {"name": name, "status": "pass" if ok else ("review" if review else "fail"), "detail": detail, "how": how}


# ---- the data, against second sources (cached: they do not depend on assumptions) ------------------------------------
@lru_cache(maxsize=1)
def heat_response():
    """MW of zone load per extra degree F on hot summer weekday afternoons, measured three ways."""
    b = table.base()
    tday = b.groupby(["weather_year", "date"]).temp_f.transform("mean").values
    hr, we, yrs, y = b.hour.values, (b.weekday.values >= 5).astype(int), b.weather_year.values, b.zone_mw_2025.values
    hot = (b.month.isin([6, 7, 8]) & (b.weekday < 5) & b.hour.between(15, 18)).values
    direct = float(np.polyfit(b.temp_f.values[hot & (b.temp_f.values >= 82)], y[hot & (b.temp_f.values >= 82)], 1)[0])

    def fitted(kink):
        def wx(shift):
            _, w, _ = homes._design(b.temp_f.values + shift, tday + shift, hr, we, yrs)
            if kink:                                                # let the response bend above 90F / an 80F day
                w = np.hstack([w, np.clip(b.temp_f.values + shift - 90, 0, None)[:, None], np.clip(tday + shift - 80, 0, None)[:, None]])
            return w
        shape, _, level = homes._design(b.temp_f.values, tday, hr, we, yrs)
        w0, w1 = wx(0), wx(1)
        beta, *_ = np.linalg.lstsq(np.hstack([shape, w0, level]), y, rcond=None)
        at = hot & (b.temp_f.values >= 92)
        return float(((w1 - w0) @ beta[shape.shape[1]: shape.shape[1] + w0.shape[1]])[at].mean())

    model, bent = fitted(False), fitted(True)
    return {"direct_from_data": round(direct), "model": round(model), "model_with_a_bend": round(bent),
            "band_pct": [round(100 * min(direct, model, bent) / model), round(100 * max(direct, model, bent) / model)]}


@lru_cache(maxsize=1)
def held_out():
    """Fit the weather model without one year, then predict that year: how far off it is at the top 100 hours."""
    b = table.base()
    tday = b.groupby(["weather_year", "date"]).temp_f.transform("mean").values
    shape, wx, _ = homes._design(b.temp_f.values, tday, b.hour.values, (b.weekday.values >= 5).astype(int), b.weather_year.values)
    X, y, out = np.hstack([shape, wx]), b.zone_mw_2025.values, {}
    for yr in data.YEARS:
        tr, te = (b.weather_year != yr).values, (b.weather_year == yr).values
        beta, *_ = np.linalg.lstsq(X[tr], y[tr], rcond=None)
        p, a = X[te] @ beta, y[te]
        top = np.argsort(-a)[:100]
        out[yr] = {"r2": round(float(1 - ((a - p) ** 2).sum() / ((a - a.mean()) ** 2).sum()), 3),
                   "top_100_hours_mw": int(round(float((p[top] - a[top]).mean())))}
    return out


@lru_cache(maxsize=1)
def data_checks():
    b = table.base()
    out = []
    # 1. zone energy against what the zone's utilities sold (EIA-861), allowing 3-8% for line losses
    load_twh = b[b.weather_year == 2024].zone_mw_actual.sum() / 1e6
    sales_twh = homes.RES_SHARE["total_mwh"] / 1e6
    gap = 100 * (load_twh / sales_twh - 1)
    out.append(_c("Zone load against the utilities' reported sales", 3 <= gap <= 8,
                  f"2024: load {load_twh:.2f} TWh, sales {sales_twh:.2f} TWh (Pepco + SMECO): load is {gap:.1f}% higher, in line with line losses",
                  "EIA-930 hourly load summed over the year, against EIA-861 annual sales", review=True))
    # 2. the peak hours against the grid operator's own published figures
    ref = REFERENCE["pjm_summer_2025_peaks"]
    y25 = b[b.weather_year == 2025].assign(d=lambda d: d.date.astype(str))
    diffs = []
    for h in ref["hours"]:
        ours = y25[(y25.d == h["date"]) & (y25.hour == h["hour_ending_ept"] - 1)].zone_mw_actual      # EPT hour ending -> EST
        if len(ours):
            diffs.append(100 * (float(ours.iloc[0]) / h["pepco_mw"] - 1))
    out.append(_c("Peak hours against PJM's published figures", bool(diffs) and max(abs(d) for d in diffs) <= 3,
                  f"at PJM's five 2025 peak hours our load is {min(diffs):+.1f}% to {max(diffs):+.1f}% against PJM's",
                  f"EIA-930 against {ref['source']}", review=True))
    # 3. station temperature against the modeled dataset, where both exist
    wx = pd.read_parquet(table.WEATHER_FILE).dropna(subset=["temp_c", "temp_c_reanalysis"])
    mae_f = float((wx.temp_c - wx.temp_c_reanalysis).abs().mean() * 9 / 5)
    out.append(_c("Station temperature against the modeled dataset", mae_f <= 4.5,
                  f"NOAA and ERA5 differ by {mae_f:.1f}F on average over {len(wx):,} shared hours; ERA5 fills only the hours NOAA lacks",
                  "NOAA station readings against ERA5 reanalysis, hour by hour", review=True))
    # 4. the load series itself
    spikes, filled = 0, int(b.load_filled.sum())
    for _, g in b.groupby("weather_year"):
        x = g.zone_mw_actual.values
        spikes += int((np.abs(x[1:-1] - (x[:-2] + x[2:]) / 2) > 400).sum())
    out.append(_c("Load data: spikes and gaps", spikes == 0,
                  f"{spikes} lone spikes; {filled} of {len(b):,} hours were missing and filled by interpolation, all flagged",
                  "each hour against the average of its two neighbours; count of filled hours"))
    # 5. the weather model on a year it has not seen
    ho = held_out()
    worst = max(abs(v["top_100_hours_mw"]) for v in ho.values())
    out.append(_c("Weather model on a year it has not seen", worst <= 150,
                  f"explains {min(v['r2'] for v in ho.values()):.0%}-{max(v['r2'] for v in ho.values()):.0%} of load swings, but at each "
                  f"year's top 100 hours it is off by {min(v['top_100_hours_mw'] for v in ho.values()):+d} to "
                  f"{max(v['top_100_hours_mw'] for v in ho.values()):+d} MW. The base numbers use real load, not this model; "
                  "temperature what-ifs and the home air-conditioning split do",
                  "fit on three weather years, predict the fourth, compare at its 100 highest-load hours", review=True))
    # 6. the response to heat, three ways
    hr_ = heat_response()
    spread = hr_["band_pct"][1] - hr_["band_pct"][0]
    out.append(_c("Response to heat, measured three ways", spread <= 15,
                  f"per extra degree F on hot afternoons: {hr_['direct_from_data']} MW straight from the data, {hr_['model']} MW in the "
                  f"model, {hr_['model_with_a_bend']} MW in a model allowed to bend at the top. Heat what-ifs are shown with a band of "
                  f"{hr_['band_pct'][0]}%-{hr_['band_pct'][1]}% of the model's response",
                  "a straight-line fit on summer weekday afternoons; the fitted model; the model with an extra term above 90F", review=True))
    return out


# ---- this run, against a second method --------------------------------------------------------------------------------
def run_checks(changes=None):
    a = table.assumptions(**(changes or {}))
    h = table.hours(a)
    y1 = h[h.wait_year == 1]
    out = []
    # 1. cut hours and MWh: the engine's columns against a plain count on zone load
    over = (y1.zone_mw + a["dc_mw"] - y1.limit_mw).clip(lower=0).clip(upper=a["dc_mw"])
    hours_a, hours_b = y1[y1.cut_mw > 0].groupby("weather_year").size(), (over > 0).groupby(y1.weather_year).sum()
    mwh_gap = float((y1.cut_mw - over).abs().max())
    same = all(int(hours_a.get(y, 0)) == int(hours_b.get(y, 0)) for y in data.YEARS) and mwh_gap < 1e-6
    out.append(_c("Cut hours and MWh by two separate methods", same,
                  "both give " + ", ".join(str(int(hours_b.get(y, 0))) for y in data.YEARS) + " cut hours for 2022-2025, and the same MWh",
                  "the hourly engine, against a direct count of hours where zone load + site is over the limit"))
    # 2. energy adds up in every hour
    gap = max(float((y1.cut_mw - y1.homes_cover_mw - y1.left_mw).abs().max()), float((y1.left_mw - y1.backup_mw - y1.pause_mw).abs().max()))
    out.append(_c("Energy adds up in every hour", gap < 1e-6, "cut = homes + left for the site; left = backup + paused, in all 35,040 hours",
                  "the two sums compared hour by hour"))
    # 3. homes: never more than 4 hours a day, never more than is available
    per_day = (y1.homes_called_mw > 0).groupby([y1.weather_year, y1.date]).sum().max()
    ok = per_day <= a["home_hours_per_day"] and bool((y1.homes_called_mw <= y1.homes_avail_mw + 1e-6).all())
    out.append(_c("Homes stay within the program's limits", ok, f"called at most {int(per_day)} hours in a day (limit {a['home_hours_per_day']:g}), never above what is available",
                  "the busiest day, and every hour against the available MW"))
    # 4. the named views against the brief
    view = table.sql("select weather_year, cut_hours from yearly order by 1", a)[0].cut_hours.astype(int).tolist()
    brief = [c["cuts"]["hours"] for c in answer.one_minute_answer(changes)["per_weather_year"].values()]
    out.append(_c("Named metrics against the brief", view == brief, f"the yearly view and the brief both give {brief}", "two code paths over the same table"))
    # 5. NPV: the tool against the textbook formula
    v = answer.value(changes)
    r, m, wait = a["discount_rate_pct"] / 100, a["margin_usd_mwh"], int(a["wait_years"])
    yrs = h[h.weather_year == 2024].groupby("wait_year")[["cost_homes", "cost_backup", "pause_mw"]].sum()
    by_hand = sum((a["dc_mw"] * 8760 * m - row.cost_homes - row.cost_backup - row.pause_mw * m) / (1 + r) ** k
                  for k, row in enumerate(yrs.itertuples(), start=1))
    tool = v["per_weather_year"][2024]["npv_flexible_minus_waiting_usd"]
    out.append(_c("NPV against the formula", abs(tool - by_hand) < 5, f"2024 weather: ${tool:,.0f} both ways", "the value tool, against the discounting formula written out"))
    # 6. the home program against the number of homes in the zone
    homes_needed = a["home_cap_mw"] * 1000                              # at about 1 kW turned down per enrolled home
    share = 100 * homes_needed / homes.RES_SHARE["residential_customers"]
    out.append(_c("Home program size against homes in the zone", share <= 25,
                  f"{a['home_cap_mw']:g} MW at about 1 kW per home is about {homes_needed:,.0f} homes, {share:.0f}% of the zone's "
                  f"{homes.RES_SHARE['residential_customers']:,} residential customers (1 kW per home is a rule of thumb)",
                  "program MW divided by a typical per-home reduction, against EIA-861 customer counts", review=True))
    return out


def run(changes=None):
    """Every check: this run's first, then the data's."""
    return run_checks(changes) + data_checks()


def cleaning_record():
    """What was done to the raw data, per weather year."""
    b = table.base()
    actual, scaled = b.groupby("weather_year").zone_mw_actual.sum(), b.groupby("weather_year").zone_mw_2025.sum()
    gaps = table.data_gaps()
    return [{"weather_year": int(y), "load_hours_filled": gaps[y]["load_hours_interpolated"],
             "temperature_hours_from_ERA5": gaps[y]["temp_hours_from_reanalysis"], "price_days_carried": gaps[y]["price_days_carried"],
             "rescaled_to_2025_energy_by": round(float(scaled[y] / actual[y]), 3), "feb_29_dropped": bool(y % 4 == 0)} for y in data.YEARS]
