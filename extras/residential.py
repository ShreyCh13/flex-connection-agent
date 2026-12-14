"""Residential load for the Pepco zone, split by end use into FLEXIBLE (enrolled + sheddable) and FIRM MW, hour by hour,
driven by REAL weather. Then: MW the data center can run = limit - zone load (+ homes called), capped at DC size.

REAL:      zone load (EIA-930, PJM PEP), hourly temperature (Open-Meteo ERA5 reanalysis, central DC).
FITTED:    weather-sensitive zone MW, from a regression of real load on hour-of-week + lagged degree-hours.
ASSUMED:   residential shares, device counts, enrolment and shed fractions (RES below). All changeable.
Time convention matches tools.py: hour-ending EST (UTC-5), 365x24 per year, Feb 29 dropped.
"""
from pathlib import Path
import numpy as np, pandas as pd, duckdb
import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tools  # read-only reuse of the parent's loader / calendar so arrays line up exactly

DATA = Path(__file__).parent / "data"   # extras/data
WX_FILE = DATA / "raw_weather" / "dc_temp_2022_2025.csv"

RES = dict(
    # share of each fitted zone component that is residential (ASSUMED; DC/MD utility, commercial load is flatter)
    res_share_cool=0.60, res_share_heat=0.65, res_share_base=0.30,
    cool_base_f=65.0, heat_base_f=55.0, thermal_lag_h=3,
    # devices (ASSUMED, Pepco ~850k residential customers)
    households=850_000,
    wh_electric_share=0.45, wh_kwh_yr=3200,      # electric water heaters
    ev_count=45_000, ev_kwh_yr=3000, ev_home_share=0.8,
    # enrolment x shed (ASSUMED; hvac enrolment calibrated so best 2025 hour ~ target_peak_mw)
    hvac_shed=0.50,            # thermostat setback/cycling sheds ~half of an enrolled unit's draw
    ev_enrolled=0.30, ev_shed=1.0,   # managed charging can defer the whole session for <=4h
    wh_enrolled=0.06, wh_shed=1.0,   # grid-interactive tanks coast for <=4h
    target_peak_mw=70.0,
)

def _wx():
    w = pd.read_csv(WX_FILE, skiprows=3)
    w.columns = ["utc", "temp_f"]
    w["utc"] = pd.to_datetime(w.utc)
    w["est"] = w.utc - pd.Timedelta(hours=5)
    return w

def profile_weather():
    w = _wx(); w["yr"] = (w.est - pd.Timedelta(hours=1)).dt.year
    g = w.groupby("yr").temp_f.agg(["count", "min", "max", "mean"]).round(1)
    g["nulls"] = w.groupby("yr").temp_f.apply(lambda s: int(s.isna().sum()))
    g = g[g.index >= 2022]
    issues = [f"{y}: {n} null temps" for y, n in g.nulls.items() if n]
    issues += [f"{y}: {(8784 if y % 4 == 0 else 8760) - c} hours missing at year end (UTC cut-off; filled from last value)"
               for y, c in g["count"].items() if c < (8784 if y % 4 == 0 else 8760)]
    return {"years": g.reset_index().to_dict("records"), "data_issue": issues or None}

def _hourly_frame():
    """Real load + real temp, aligned on hour-ending EST, with lagged degree-hours and calendar fields."""
    w = _wx(); l = tools._raw()[["est", "mw"]]
    d = w.merge(l, on="est", how="left").sort_values("est").reset_index(drop=True)
    d["temp_f"] = d.temp_f.interpolate(limit_direction="both")
    d["t_eff"] = d.temp_f.ewm(span=RES["thermal_lag_h"] * 2, adjust=False).mean()   # building thermal mass
    d["cdh"] = np.clip(d.t_eff - RES["cool_base_f"], 0, None)
    d["hdh"] = np.clip(RES["heat_base_f"] - d.t_eff, 0, None)
    d["t30"] = d.temp_f.rolling(24 * 30, min_periods=24).mean().bfill()               # for water-inlet temp
    loc = d.est - pd.Timedelta(hours=1)
    d["hour"], d["dow"], d["month"] = loc.dt.hour, loc.dt.day_of_week, loc.dt.month
    return d

def fit_zone_weather():
    """Regress REAL zone load on hour-of-week dummies + CDH, CDH^2, HDH (each x 3 day-part blocks).
    Returns fitted components so residential HVAC is anchored to the zone's real weather response."""
    d = _hourly_frame()
    how = (d.dow * 24 + d.hour).values
    part = np.select([d.hour.between(6, 11), d.hour.between(12, 19)], [0, 1], 2)    # morning / afternoon-eve / night
    X_base = np.eye(168)[how]
    X_cool = np.column_stack([(part == k) * d.cdh for k in range(3)] + [(part == k) * d.cdh**2 for k in range(3)])
    X_heat = np.column_stack([(part == k) * d.hdh for k in range(3)])
    X = np.column_stack([X_base, X_cool, X_heat])
    ok = d.mw.notna().values
    beta, *_ = np.linalg.lstsq(X[ok], d.mw.values[ok], rcond=None)
    d["fit_base"] = X_base @ beta[:168]
    d["fit_cool"] = np.clip(X_cool @ beta[168:174], 0, None)
    d["fit_heat"] = np.clip(X_heat @ beta[174:], 0, None)
    pred = d.fit_base + d.fit_cool + d.fit_heat
    resid = (d.mw - pred)[ok]
    stats = dict(r2=round(1 - resid.var() / d.mw[ok].var(), 3), mape_pct=round(float((resid.abs() / d.mw[ok]).mean() * 100), 2),
                 n_hours=int(ok.sum()), null_load_hours=int((~ok).sum()))
    return d, stats

def _shape(hours, peaks):
    """Sum of gaussian bumps by hour of day; peaks = [(center, width, weight)]. Normalised to mean 1."""
    h = np.arange(24)
    s = sum(wt * np.exp(-0.5 * ((h - c) / wd) ** 2) for c, wd, wt in peaks) + 0.15
    s = s / s.mean()
    return s[hours]

def build_residential(overrides=None):
    """Hourly residential load by end use, flexible vs firm. Returns (DataFrame, summary)."""
    r = dict(RES); r.update(overrides or {})
    d, stats = fit_zone_weather()
    hr = d.hour.values
    # HVAC (anchored to fitted real weather response)
    d["res_cool_mw"] = r["res_share_cool"] * d.fit_cool
    d["res_heat_mw"] = r["res_share_heat"] * d.fit_heat
    d["hvac_mw"] = d.res_cool_mw + d.res_heat_mw
    # water heaters: morning + evening draw; colder inlet water (30-day mean temp) -> more energy
    wh_avg = r["households"] * r["wh_electric_share"] * r["wh_kwh_yr"] / 8760 / 1000
    inlet = 1 + 0.012 * (60 - d.t30)                       # ~ +/-25% across seasons
    d["wh_mw"] = wh_avg * _shape(hr, [(7, 1.3, 1.0), (19.5, 1.6, 0.9)]) * inlet / inlet.mean()
    # EVs at home: plug in after work, overnight tail; ~15% more energy below 32F
    ev_avg = r["ev_count"] * r["ev_kwh_yr"] * r["ev_home_share"] / 8760 / 1000
    cold = 1 + 0.15 * (d.temp_f < 32)
    d["ev_mw"] = ev_avg * _shape(hr, [(20, 2.0, 1.0), (23.5, 1.8, 0.6)]) * cold / cold.mean()
    # firm appliances/lighting = residential share of base minus the device loads already counted
    d["res_base_mw"] = np.clip(r["res_share_base"] * d.fit_base - d.wh_mw - d.ev_mw, 0, None)
    d["res_total_mw"] = d.hvac_mw + d.wh_mw + d.ev_mw + d.res_base_mw
    # flexible MW = enrolled x sheddable; hvac enrolment calibrated to the brief's ~70 MW best hour in 2025
    d["flex_ev_mw"] = d.ev_mw * r["ev_enrolled"] * r["ev_shed"]
    d["flex_wh_mw"] = d.wh_mw * r["wh_enrolled"] * r["wh_shed"]
    y25 = ((d.est - pd.Timedelta(hours=1)).dt.year == 2025).values
    other = (d.flex_ev_mw + d.flex_wh_mw).values
    hv = d.hvac_mw.values * r["hvac_shed"]
    if "hvac_enrolled" in r:
        enr = r["hvac_enrolled"]
    else:   # smallest enrolment whose best 2025 hour reaches the target
        lo, hi = 0.0, 1.0   # bisection: best 2025 hour of TOTAL flex = target
        for _ in range(50):
            enr = (lo + hi) / 2
            lo, hi = (enr, hi) if (other[y25] + enr * hv[y25]).max() < r["target_peak_mw"] else (lo, enr)
    d["flex_hvac_mw"] = d.hvac_mw * enr * r["hvac_shed"]
    d["flex_total_mw"] = d.flex_hvac_mw + d.flex_ev_mw + d.flex_wh_mw
    d["firm_res_mw"] = d.res_total_mw - d.flex_total_mw
    cols = ["est", "temp_f", "mw", "res_total_mw", "firm_res_mw", "hvac_mw", "wh_mw", "ev_mw", "res_base_mw",
            "flex_hvac_mw", "flex_ev_mw", "flex_wh_mw", "flex_total_mw"]
    out = d[cols].rename(columns={"mw": "zone_load_mw"})
    duckdb.sql(f"copy (select * from out) to '{DATA / 'residential_hourly_2022_2025.parquet'}'")
    yy = (out.est - pd.Timedelta(hours=1)).dt.year
    o25 = out[yy == 2025]
    summary = dict(
        fit=stats, hvac_enrolled_share=round(float(enr), 3),
        res_share_of_zone_energy_2025=round(float(o25.res_total_mw.sum() / o25.zone_load_mw.sum()), 3),
        flex_peak_2025_mw=round(float(o25.flex_total_mw.max()), 1),
        flex_peak_time=str(o25.loc[o25.flex_total_mw.idxmax(), "est"]),
        flex_at_zone_peak_2025_mw=round(float(o25.loc[o25.zone_load_mw.idxmax(), "flex_total_mw"]), 1),
        flex_at_winter_peak_2025_mw=round(float(o25[o25.est.dt.month.isin([1, 2, 12])].sort_values("zone_load_mw").iloc[-1].flex_total_mw), 1),
        corr_flex_vs_zone_load=round(float(o25.flex_total_mw.corr(o25.zone_load_mw)), 2),
    )
    return out, summary

def write_month_hour_csv(out):
    """Drop-in replacement for data/home_flex.csv (same schema), from the 2025 weather year: mean MW by month x hour."""
    o = out[(out.est - pd.Timedelta(hours=1)).dt.year == 2025].copy()
    loc = o.est - pd.Timedelta(hours=1)
    o["month"], o["hour"] = loc.dt.month, loc.dt.hour + 1
    g = o.groupby(["month", "hour"])[["flex_hvac_mw", "flex_ev_mw", "flex_wh_mw"]].mean().round(1).reset_index()
    g.columns = ["month", "hour", "hvac_mw", "ev_mw", "wh_mw"]
    g["total_mw"] = g[["hvac_mw", "ev_mw", "wh_mw"]].sum(axis=1).round(1)
    g.to_csv(DATA / "home_flex_weather.csv", index=False)
    return g

def flex_matrix(out, year):
    """365x24 hourly flexible MW for one weather year, aligned with tools._year_matrix."""
    df = out[["est", "flex_total_mw"]].rename(columns={"flex_total_mw": "mw"})
    return tools._year_matrix(df, year)

def dc_available_mw(zone_load, flex, limit, dc_mw=200.0, home_hours=4, settle_load=None):
    """MW the data center can draw each hour (365x24 in, 365x24 out).
    zone_load: load the call is PLANNED on (forecast, or actual for perfect foresight).
    settle_load: load the hour actually settles on (defaults to zone_load).
    Homes are called in the (up to) `home_hours` hours/day where they unlock the most DC MW
    (not where excess is biggest: if the zone alone is over the limit, homes cannot help the DC)."""
    settle_load = zone_load if settle_load is None else settle_load
    excess = np.clip(zone_load + dc_mw - limit, 0, None)
    call_mw = np.minimum(flex, excess)
    unlock = np.clip(limit - zone_load + call_mw, 0, dc_mw) - np.clip(limit - zone_load, 0, dc_mw)
    top = np.argsort(-unlock, axis=1)[:, :home_hours]
    mask = np.zeros_like(excess, bool); np.put_along_axis(mask, top, True, axis=1)
    call = np.where(mask & (unlock > 0), call_mw, 0.0)
    avail_no_homes = np.clip(limit - settle_load, 0, dc_mw)
    avail = np.clip(limit - settle_load + call, 0, dc_mw)
    zone_alone_over = np.clip(settle_load - limit, 0, None)
    return dict(avail_mw=avail, avail_no_homes_mw=avail_no_homes, homes_called_mw=call,
                excess_mw=np.clip(settle_load + dc_mw - limit, 0, None), zone_alone_over_mw=zone_alone_over)

def dc_available_summary(zone_load, flex, limit, dc_mw=200.0, home_hours=4, settle_load=None):
    r = dc_available_mw(zone_load, flex, limit, dc_mw, home_hours, settle_load)
    short0 = dc_mw - r["avail_no_homes_mw"]; short1 = dc_mw - r["avail_mw"]
    days = pd.date_range("2025-01-01", periods=365)
    hit = short1.sum(axis=1) > 0
    return dict(
        limit_mw=float(limit),
        hours_dc_below_full_no_homes=int((short0 > 1e-9).sum()), mwh_short_no_homes=round(float(short0.sum()), 0),
        hours_dc_below_full_with_homes=int((short1 > 1e-9).sum()), mwh_short_with_homes=round(float(short1.sum()), 0),
        homes_mwh=round(float(r["homes_called_mw"].sum()), 0),
        homes_useful_mwh=round(float((r["avail_mw"] - r["avail_no_homes_mw"]).sum()), 0),
        hours_zone_alone_over_limit=int((r["zone_alone_over_mw"] > 0).sum()),
        min_dc_mw=round(float(r["avail_mw"].min()), 1),
        dc_mwh_run=round(float(r["avail_mw"].sum()), 0), dc_capacity_factor=round(float(r["avail_mw"].sum() / (dc_mw * 8760)), 4),
        cut_days=[str(d.date()) for d in days[hit]][:20],
    )

if __name__ == "__main__":
    import json
    print("weather profile:", json.dumps(profile_weather()))
    out, s = build_residential()
    print("residential:", json.dumps(s, indent=1))
