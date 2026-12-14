"""
tools.py - the calculation engine. Every number the agent or the app shows comes from here.

The flow for one weather year (365 days x 24 hours):
  1. Zone load            REAL hourly load, PJM Pepco zone (EIA-930)
  2. Over the limit       zone + data center - limit  -> MW the site must cut (at most its own 200 MW)
  3. Homes                up to 4 hours a day, enrolled HVAC / EV / water heaters turn down (GENERATED profile)
  4. Left for the DC      cut - homes  -> backup power first ($250), then pausing compute ($600)
  5. Repeat               4 real weather years x 4 wait years (x forecast-error draws) -> expected year and P90

Time convention: hour-ending EST (UTC-5), so every day has 24 hours. Feb 29 is dropped.
"""
import json
from functools import lru_cache
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

DATA = Path(__file__).parent / "data"
LOAD_FILE = DATA / "pep_load_2022_2025.parquet"   # REAL: EIA-930, PJM sub-region PEP (Pepco)
FLEX_FILE = DATA / "home_flex.csv"                # GENERATED: see data/make_home_flex.py
DEVICES = ["hvac_mw", "ev_mw", "wh_mw"]
MONTH_OF_DAY = pd.date_range("2025-01-01", periods=365).month.values - 1   # month index (0-11) of each day

# ---------------------------------------------------------------------------
# 1. Inputs: defaults from the brief, and the allowed range for each (guardrail)
# ---------------------------------------------------------------------------
DEFAULTS = {
    "dc_mw": 200.0,               # data center, flat around the clock
    "peak_offset_mw": 350.0,      # zone limit = base-year peak - this
    "limit_mw": None,             # or set the limit directly
    "base_year": 2025,
    "weather_years": [2022, 2023, 2024, 2025],   # each real year = one weather case
    "growth_pct": 0.0,            # zone load growth per year during the wait
    "wait_years": 4,
    "home_cost": 150.0,           # $/MWh turned down
    "backup_cost": 250.0,         # $/MWh onsite backup
    "pause_cost": 600.0,          # $/MWh of lost margin
    "home_hours_per_day": 4,
    "home_scale": 1.0,            # x enrolled home MW (enrolment grows or shrinks)
    "homes_rule": "brief",        # "brief": every home MW = one DC MW not cut. "physical": see README
    "backup_mw": 200.0,           # onsite backup capacity
    "backup_hour_cap": None,      # e.g. 100 for a diesel permit; hours over the cap are paused instead
    "fcst_mape_pct": 0.0,         # 0 = homes scheduled with perfect foresight; 3 = typical day-ahead miss
    "n_sims": 20,                 # forecast-error draws (only used when fcst_mape_pct > 0)
    "seed": 7,
}
RANGES = {
    "dc_mw": (1, 2000), "peak_offset_mw": (-2000, 3000), "limit_mw": (1000, 20000), "base_year": (2022, 2025),
    "growth_pct": (-5, 10), "wait_years": (1, 10), "home_cost": (0, 10000), "backup_cost": (0, 10000),
    "pause_cost": (0, 10000), "home_hours_per_day": (0, 24), "home_scale": (0, 10), "backup_mw": (0, 5000),
    "backup_hour_cap": (0, 8760), "fcst_mape_pct": (0, 15), "n_sims": (1, 200), "seed": (0, 10**6),
}


def validate(overrides=None):
    """Merge overrides onto DEFAULTS. Returns (params, None) or (None, error message). Never guesses."""
    p = dict(DEFAULTS)
    for k, v in (overrides or {}).items():
        if k not in DEFAULTS:
            return None, f"unknown input '{k}'. Allowed: {sorted(DEFAULTS)}"
        if v is None:
            if k in ("limit_mw", "backup_hour_cap"):
                p[k] = None
                continue
            return None, f"{k} cannot be empty"
        if k == "weather_years":
            if not v or any(y not in (2022, 2023, 2024, 2025) for y in v):
                return None, "weather_years must be a non-empty subset of [2022, 2023, 2024, 2025]"
            p[k] = sorted(int(y) for y in v)
        elif k == "homes_rule":
            if v not in ("brief", "physical"):
                return None, "homes_rule must be 'brief' or 'physical'"
            p[k] = v
        else:
            lo, hi = RANGES[k]
            if not isinstance(v, (int, float)) or not lo <= v <= hi:
                return None, f"{k}={v} is outside the allowed range {lo}..{hi}"
            p[k] = v
    return p, None


# ---------------------------------------------------------------------------
# 2. Data: real zone load, weather cases, generated home flexibility
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _raw():
    """Real hourly zone load with an hour-ending EST timestamp."""
    df = duckdb.sql(f"select utc, mw from '{LOAD_FILE}' order by utc").df()
    df["est"] = df.utc - pd.Timedelta(hours=5)
    return df


def _year_matrix(df, year):
    """One year as a 365 x 24 array. Missing hours are interpolated (and reported by data_check)."""
    idx = pd.date_range(f"{year}-01-01 01:00", f"{year + 1}-01-01 00:00", freq="h")
    s = df.drop_duplicates("est").set_index("est").mw.reindex(idx).interpolate(limit_direction="both")
    s = s[(s.index - pd.Timedelta(hours=1)).strftime("%m-%d") != "02-29"]
    return s.values.reshape(365, 24)


@lru_cache(maxsize=8)
def _weather_case(year, base_year):
    """A real year's hourly shape, scaled to the base year's total energy, so cases differ by weather only."""
    m, base = _year_matrix(_raw(), year), _year_matrix(_raw(), base_year)
    return m * base.sum() / m.sum()


def _limit(p):
    peak = float(_year_matrix(_raw(), p["base_year"]).max())
    limit = p["limit_mw"] if p["limit_mw"] is not None else peak - p["peak_offset_mw"]
    return peak, float(limit)


@lru_cache(maxsize=4)
def _flex_profile(scale):
    """MW each device can turn down, as 365 x 24 arrays (month x hour profile mapped onto days)."""
    f = pd.read_csv(FLEX_FILE)
    out = {}
    for c in DEVICES:
        mh = np.zeros((12, 24))
        mh[f.month - 1, f.hour - 1] = f[c].values * scale
        out[c] = mh[MONTH_OF_DAY]
    return out


# ---------------------------------------------------------------------------
# 3. Day-ahead forecast (only matters when fcst_mape_pct > 0)
# ---------------------------------------------------------------------------
def _forecast(actual, mape_pct, rng):
    """Forecast = actual x (1 + error). Error = a daily bias + an hourly wiggle, sized so the mean miss ~ mape_pct."""
    if mape_pct <= 0:
        return actual.copy()
    sig = mape_pct / 100 / 0.798
    bias = rng.normal(0, 0.7 * sig, (365, 1))
    wiggle = np.zeros((365, 24))
    wiggle[:, 0] = rng.normal(0, 0.7 * sig, 365)
    for h in range(1, 24):
        wiggle[:, h] = 0.8 * wiggle[:, h - 1] + rng.normal(0, 0.7 * sig * 0.6, 365)
    return actual * (1 + bias + wiggle)


# ---------------------------------------------------------------------------
# 4. The hourly engine for one year
# ---------------------------------------------------------------------------
def _dc_cut_after_homes(over, homes, dc, rule):
    """MW the data center still has to cut once homes turn down `homes` MW."""
    if rule == "brief":        # the brief: every home MW is one DC MW not cut
        return np.clip(np.minimum(over, dc) - homes, 0, None)
    # "physical": homes lower the zone; if the zone alone is over the limit the DC is off anyway
    return np.minimum(np.clip(over - homes, 0, None), dc)


def _run_year(zone, fcst, limit, p, flex):
    """All the hourly MW for one year. Returns a dict of 365 x 24 arrays."""
    dc, rule = p["dc_mw"], p["homes_rule"]
    over = np.clip(zone + dc - limit, 0, None)          # MW over the limit (actual)
    cut = np.minimum(over, dc)                          # the DC can cut at most its own load
    flex_tot = sum(flex.values())

    # Homes: choose up to N hours a day on the FORECAST, where calling them saves the most money.
    alt_cost = min(p["backup_cost"], p["pause_cost"]) if p["backup_mw"] > 0 else p["pause_cost"]
    homes = np.zeros_like(zone)
    if p["home_hours_per_day"] > 0:
        f_over = np.clip(fcst + dc - limit, 0, None)
        sig = p["fcst_mape_pct"] / 100 / 0.798
        need_from_homes = np.minimum(f_over, dc) if rule == "brief" else f_over
        call = np.minimum(flex_tot, need_from_homes) if sig == 0 else flex_tot   # unsure? call all enrolled
        # expected MW saved for the DC, averaged over the forecast error (9-point quadrature)
        z, w = np.polynomial.hermite_e.hermegauss(9 if sig else 1)
        saved = sum(wi / w.sum() * (np.minimum(np.clip(fcst * (1 - sig * zi) + dc - limit, 0, None), dc)
                                    - _dc_cut_after_homes(np.clip(fcst * (1 - sig * zi) + dc - limit, 0, None), call, dc, rule))
                    for zi, wi in zip(z, w))
        value = saved * alt_cost - call * p["home_cost"]               # $ saved by calling homes this hour
        top = np.argsort(-value, axis=1)[:, : int(p["home_hours_per_day"])]
        chosen = np.zeros_like(zone, bool)
        np.put_along_axis(chosen, top, True, axis=1)
        homes = np.where(chosen & (value > 0), call, 0.0)

    # Settle on ACTUAL load: what is left for the DC, covered by the cheaper of backup / pause first.
    left = _dc_cut_after_homes(over, homes, dc, rule)
    backup = np.minimum(left, p["backup_mw"]) if p["backup_cost"] <= p["pause_cost"] else np.zeros_like(left)
    if p["backup_hour_cap"] is not None and (backup > 0).sum() > p["backup_hour_cap"]:
        flat = backup.ravel().copy()                 # keep backup for the biggest hours, pause the rest
        used = np.flatnonzero(flat > 0)
        drop = used[np.argsort(flat[used])][: len(used) - int(p["backup_hour_cap"])]
        flat[drop] = 0
        backup = flat.reshape(backup.shape)
    pause = left - backup
    return {"over": over, "cut": cut, "zone_over": np.clip(zone - limit, 0, None),
            "homes": homes, "homes_useful": cut - left, "left": left, "backup": backup, "pause": pause}


def _totals(r, p):
    """Annual totals for one run."""
    mwh, hrs = lambda a: float(a.sum()), lambda a: int((a > 1e-6).sum())
    t = {"cut_hours": hrs(r["cut"]), "cut_mwh": mwh(r["cut"]), "cut_days": int((r["cut"].sum(1) > 0).sum()),
         "max_cut_mw": float(r["cut"].max()), "zone_over_hours": hrs(r["zone_over"]),
         "homes_called_mwh": mwh(r["homes"]), "homes_useful_mwh": mwh(r["homes_useful"]), "homes_hours": hrs(r["homes"]),
         "left_mwh": mwh(r["left"]), "left_hours": hrs(r["left"]),
         "backup_mwh": mwh(r["backup"]), "backup_hours": hrs(r["backup"]), "pause_mwh": mwh(r["pause"]),
         "cost_homes": mwh(r["homes"]) * p["home_cost"], "cost_backup": mwh(r["backup"]) * p["backup_cost"],
         "cost_pause": mwh(r["pause"]) * p["pause_cost"]}
    t["cost_total"] = t["cost_homes"] + t["cost_backup"] + t["cost_pause"]
    return t


@lru_cache(maxsize=64)
def _simulate_cached(key):
    p = json.loads(key)
    _, limit = _limit(p)
    flex = _flex_profile(p["home_scale"])
    rng = np.random.default_rng(p["seed"])
    draws = int(p["n_sims"]) if p["fcst_mape_pct"] > 0 else 1
    rows, hourly, n = [], {}, 0
    for wy in p["weather_years"]:
        for k in range(int(p["wait_years"])):
            zone = _weather_case(wy, p["base_year"]) * (1 + p["growth_pct"] / 100) ** k
            for s in range(draws):
                r = _run_year(zone, _forecast(zone, p["fcst_mape_pct"], rng), limit, p, flex)
                rows.append({"weather_year": wy, "wait_year": k + 1, "sim": s, **_totals(r, p)})
                for name in ("cut", "homes_useful", "backup", "pause"):       # running sum for the average year
                    hourly[name] = hourly.get(name, 0) + r[name]
                hourly["cut_flag"] = hourly.get("cut_flag", 0) + (r["cut"] > 0)   # share of runs with a cut that hour
                share = r["homes_useful"] / np.where(sum(flex.values()) > 0, sum(flex.values()), 1)
                for d in DEVICES:
                    hourly[d] = hourly.get(d, 0) + share * flex[d]
                n += 1
    return pd.DataFrame(rows), {k: v / n for k, v in hourly.items()}, limit


def _simulate(p):
    return _simulate_cached(json.dumps(p, sort_keys=True))


# ---------------------------------------------------------------------------
# 5. TOOLS - what the agent and the app call. Each returns a small dict.
# ---------------------------------------------------------------------------
def data_check():
    """Data quality per weather year: hours, nulls, duplicates, peak and when. Flags problems; never hides them."""
    df = _raw().copy()
    df["yr"] = (df.est - pd.Timedelta(hours=1)).dt.year
    years, issues = {}, []
    for y in DEFAULTS["weather_years"]:
        d = df[df.yr == y]
        expected = 8784 if y % 4 == 0 else 8760
        nulls, dups = int(d.mw.isna().sum()), int(d.est.duplicated().sum())
        years[y] = {"hours": len(d), "expected": expected, "nulls": nulls, "duplicates": dups,
                    "peak_mw": float(d.mw.max()), "peak_at_est": str(d.loc[d.mw.idxmax(), "est"])}
        if len(d) < expected:
            issues.append(f"{y}: {expected - len(d)} hours missing (interpolated)")
        if nulls:
            issues.append(f"{y}: {nulls} null hours (interpolated)")
        if dups:
            issues.append(f"{y}: {dups} duplicate hours (first kept)")
    return {"source": "EIA-930 hourly demand, PJM sub-region PEP (Pepco), REAL", "years": years, "data_issue": issues or None}


def scenario_summary(overrides=None):
    """The one-minute answer: cuts, homes, what is left, cheapest cover, flex vs wait, flags. Expected year + P90."""
    p, err = validate(overrides)
    if err:
        return {"error": err}
    runs, hourly, limit = _simulate(p)
    m = runs.mean(numeric_only=True)
    peak, _ = _limit(p)
    full_mwh = p["dc_mw"] * 8760
    by_wy = runs.groupby("weather_year")[["cut_hours", "cut_mwh", "cost_total"]].mean().round(0)
    cover = cover_options(overrides)
    flex_total = float(m.cost_total) * p["wait_years"]
    wait_total = full_mwh * p["pause_cost"] * p["wait_years"]

    flags = []
    if m.zone_over_hours > 0:
        flags.append(f"In ~{m.zone_over_hours:.0f} h/yr the zone alone is over the limit, so the DC is fully off then.")
    if p["backup_hour_cap"] is None and runs.backup_hours.quantile(0.9) > 100:
        flags.append(f"Backup runs {runs.backup_hours.quantile(0.9):.0f} h in a bad (P90) year: above a typical 100 h/yr diesel permit.")
    if m.homes_called_mwh > 1.2 * max(m.homes_useful_mwh, 1):
        flags.append("Over 20% of home MWh called land in hours that did not need them (forecast misses).")

    return {
        "zone": {"name": "PJM Pepco (DC/Maryland)", "base_year_peak_mw": peak, "limit_mw": limit,
                 "dc_cuts_when_zone_above_mw": limit - p["dc_mw"]},
        "cuts": {"hours_per_yr": round(m.cut_hours), "mwh_per_yr": round(m.cut_mwh), "days_per_yr": round(m.cut_days),
                 "max_mw": round(m.max_cut_mw), "p90_mwh": round(runs.cut_mwh.quantile(0.9)),
                 "by_weather_year": by_wy[["cut_hours", "cut_mwh"]].to_dict("index"),
                 "mwh_by_month": _by_period(hourly["cut"], "month"),
                 "hours_of_day_est": _by_period(hourly["cut_flag"], "hour", digits=1),
                 "worst_days": cut_days(p["weather_years"][-1], overrides, top=5)},
        "homes": {"mwh_per_yr": round(m.homes_useful_mwh), "share_of_cuts_pct": round(float(100 * m.homes_useful_mwh / max(m.cut_mwh, 1)), 1),
                  "hours_per_yr": round(m.homes_hours), "called_mwh_per_yr": round(m.homes_called_mwh),
                  "cost_per_yr": round(m.cost_homes),
                  "by_device_mwh": {d.replace("_mw", ""): round(float(hourly[d].sum())) for d in DEVICES},
                  "mwh_by_month": _by_period(hourly["homes_useful"], "month")},
        "left_for_dc": {"mwh_per_yr": round(m.left_mwh), "hours_per_yr": round(m.left_hours), "max_mw": round(float(runs.max_cut_mw.max()))},
        "cheapest_cover": {"method": cover["cheapest"], **cover["options"][cover["cheapest"]],
                           "alternatives": {k: v["cost_per_yr"] for k, v in cover["options"].items()}},
        "flex_vs_wait": {"flex_cost_per_yr": round(m.cost_total), "flex_cost_p90_per_yr": round(runs.cost_total.quantile(0.9)),
                         "flex_cost_total": round(flex_total), "wait_cost_total": round(wait_total),
                         "saving": round(wait_total - flex_total), "wait_years": p["wait_years"],
                         "flex_cost_per_mwh_of_dc_load": round(flex_total / (full_mwh * p["wait_years"]), 2),
                         "verdict": "take the flexible connection" if flex_total < wait_total else "wait for the upgrade"},
        "flags": flags,
        "inputs_used": {k: p[k] for k in DEFAULTS if k not in ("seed", "n_sims")},
    }


def _by_period(arr, by, digits=0):
    """Sum a 365 x 24 array by calendar month or by hour of day (EST hour-ending)."""
    if by == "month":
        names = pd.date_range("2025-01-01", periods=12, freq="MS").strftime("%b")
        vals = {names[i]: round(float(arr[MONTH_OF_DAY == i].sum()), digits) for i in range(12)}
    else:
        vals = {h + 1: round(float(arr[:, h].sum()), digits) for h in range(24)}
    return {k: v for k, v in vals.items() if v}


def breakdown(overrides=None, by="month"):
    """MWh of cuts split into homes / backup / pause, by 'month' or 'hour' (EST hour-ending). For 'when' questions and charts."""
    p, err = validate(overrides)
    if err:
        return {"error": err}
    if by not in ("month", "hour"):
        return {"error": "by must be 'month' or 'hour'"}
    _, h, _ = _simulate(p)
    keys = list(_by_period(np.ones((365, 24)), by))
    parts = {name: _by_period(h[name], by, 1) for name in ("homes_useful", "backup", "pause")}
    hours = _by_period(h["cut_flag"], by, 1)
    rows = [{"period": k, "homes_mwh": parts["homes_useful"].get(k, 0), "backup_mwh": parts["backup"].get(k, 0),
             "pause_mwh": parts["pause"].get(k, 0), "cut_hours": hours.get(k, 0)} for k in keys]
    return {"by": by, "note": "average year across the weather cases", "rows": rows}


def cut_days(weather_year=2025, overrides=None, top=None):
    """Days with cuts in one weather year (first wait year, actual load): date, hours, MWh. Sorted worst first."""
    p, err = validate(overrides)
    if err:
        return {"error": err}
    if weather_year not in (2022, 2023, 2024, 2025):
        return {"error": "weather_year must be 2022-2025"}
    _, limit = _limit(p)
    zone = _weather_case(weather_year, p["base_year"])
    cut = np.minimum(np.clip(zone + p["dc_mw"] - limit, 0, None), p["dc_mw"])
    days = pd.date_range(f"{weather_year}-01-01", periods=365)
    out = [{"date": days[d].strftime("%Y-%m-%d"), "hours": int((cut[d] > 0).sum()), "mwh": round(float(cut[d].sum()))}
           for d in np.argsort(-cut.sum(1)) if cut[d].sum() > 0]
    return out[:top] if top else out


def day_detail(date="2025-06-24", overrides=None):
    """One day hour by hour (daily operations view): zone load, forecast, limit, homes called, DC cut, backup, pause, $."""
    p, err = validate(overrides)
    if err:
        return {"error": err}
    try:
        ts = pd.Timestamp(date)
    except ValueError:
        return {"error": f"bad date '{date}', use YYYY-MM-DD"}
    if ts.year not in (2022, 2023, 2024, 2025) or ts.strftime("%m-%d") == "02-29":
        return {"error": "date must be in 2022-2025 (not Feb 29)"}
    _, limit = _limit(p)
    zone = _weather_case(ts.year, p["base_year"])
    fcst = _forecast(zone, p["fcst_mape_pct"], np.random.default_rng(p["seed"]))
    r = _run_year(zone, fcst, limit, p, _flex_profile(p["home_scale"]))
    d = pd.Timestamp(2025, ts.month, ts.day).dayofyear - 1
    hours = [{"hour_ending_est": h + 1, "zone_mw": round(zone[d, h]), "forecast_mw": round(fcst[d, h]),
              "limit_minus_dc_mw": round(limit - p["dc_mw"]), "over_limit_mw": round(r["over"][d, h]),
              "homes_mw": round(r["homes"][d, h], 1), "dc_cut_mw": round(r["left"][d, h], 1),
              "backup_mw": round(r["backup"][d, h], 1), "pause_mw": round(r["pause"][d, h], 1)} for h in range(24)]
    cost = sum(x["homes_mw"] * p["home_cost"] + x["backup_mw"] * p["backup_cost"] + x["pause_mw"] * p["pause_cost"] for x in hours)
    return {"date": ts.strftime("%Y-%m-%d"), "limit_mw": limit, "hours": hours, "day_cost": round(cost),
            "cut_hours": sum(x["over_limit_mw"] > 0 for x in hours)}


def cover_options(overrides=None):
    """Annual cost of covering what is left three ways, and which is cheapest."""
    p, err = validate(overrides)
    if err:
        return {"error": err}
    cap = 100 if p["backup_hour_cap"] is None else min(100, p["backup_hour_cap"])   # never loosen the client's cap
    variants = {"homes + backup first": {},
                f"homes + backup capped at {cap:g} h, then pause": {"backup_hour_cap": cap},
                "homes + pause only (no backup)": {"backup_mw": 0}}
    opts = {}
    for name, extra in variants.items():
        m = _simulate({**p, **extra})[0].mean(numeric_only=True)
        opts[name] = {"cost_per_yr": round(m.cost_total), "homes_mwh": round(m.homes_called_mwh), "backup_mwh": round(m.backup_mwh),
                      "backup_hours": round(m.backup_hours), "pause_mwh": round(m.pause_mwh)}
    return {"options": opts, "cheapest": min(opts, key=lambda k: opts[k]["cost_per_yr"])}


def yearly_outlook(overrides=None):
    """Planning view: each wait year (with load growth), across weather cases. Cut hours P50/P90, grid share served, cost."""
    p, err = validate(overrides)
    if err:
        return {"error": err}
    runs = _simulate(p)[0]
    out = []
    for k, g in runs.groupby("wait_year"):
        out.append({"wait_year": int(k), "cut_hours_p50": float(g.cut_hours.median()), "cut_hours_p90": float(g.cut_hours.quantile(0.9)),
                    "cut_mwh_p50": round(g.cut_mwh.median()), "backup_hours_p90": float(g.backup_hours.quantile(0.9)),
                    "grid_serves_pct": round(100 * (1 - g.cut_mwh.median() / (p["dc_mw"] * 8760)), 2),
                    "cost_p50": round(g.cost_total.median()), "cost_p90": round(g.cost_total.quantile(0.9))})
    return {"growth_pct": p["growth_pct"], "years": out}
