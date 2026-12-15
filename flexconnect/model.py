"""
model.py - from assumptions to one standard hourly result table.

  weather   least-squares fit of zone load on temperature (MODELED; R^2 ~0.91): the weather-driven part of load, and
            how it moves when every hour is shifted hotter or colder
  homes     homes' share of zone load (REAL, EIA-861) split into HVAC / water heaters / EV / other (MODELED), and what
            the program can turn down: load x depth x enrollment, sized so its best hour = home_cap_mw (SIMULATED)
  rules     each hour: over the limit -> the site cuts (up to its size) -> homes, chosen day-ahead on a load forecast,
            take the hours that save most (at most N a day) -> backup covers the rest if cheaper -> pausing the rest
  case(a)   every hour of the four weather years x the wait, through all of the above (cached per assumptions)
  run(...)  the rules alone, on ANY 365 x 24 load; the case and uploaded data share it and its RESULT columns
"""
import json
from functools import lru_cache

import numpy as np
import pandas as pd

from . import data

DEFAULTS = {
    "dc_mw": 200, "headroom_mw": 350, "limit_mw": None, "wait_years": 4,     # limit default = 2025 peak - headroom
    "growth_pct": 0.0, "temp_shift_f": 0.0,                                  # zone growth per wait year; every hour hotter
    "home_cap_mw": 70, "home_hours_per_day": 4, "home_cost": 150,            # program size at its best hour; $/MWh
    "forecast_error_pct": 0.0,                                               # day-ahead error when scheduling homes
    "res_share_pct": round(100 * data.RES_SHARE["share"], 1),
    "hvac_turn_down_pct": 30, "wh_turn_down_pct": 100, "ev_turn_down_pct": 100,
    "backup_cost": 250, "backup_mw": None, "gas_usd_mmbtu": None, "backup_heat_rate": 10.0,
    "pause_cost": 600,                                                       # $/MWh of lost margin
    "margin_usd_mwh": None, "discount_rate_pct": 8.0, "capex_usd_per_mw": None, "life_years": 20,   # money only
}
MONEY = ("margin_usd_mwh", "discount_rate_pct", "capex_usd_per_mw", "life_years")
RESULT = ["limit_mw", "over_mw", "cut_mw", "homes_avail_mw", "homes_called_mw", "homes_cover_mw", "left_mw",
          "backup_mw", "pause_mw", "cost_homes", "cost_backup", "cost_pause"]
COOL_F, HEAT_F = 68, 55
WH_SHARE, EV_SHARE = 0.13, 0.02                       # of annual home energy: water heating ~1/8, EV charging small
WH_SHAPE = np.array([3, 2, 2, 2, 3, 6, 10, 11, 9, 7, 6, 5, 5, 5, 5, 5, 6, 8, 9, 9, 8, 7, 5, 4], float)  # by hour
EV_SHAPE = np.array([8, 7, 6, 5, 4, 3, 2, 2, 2, 2, 2, 2, 2, 2, 3, 3, 4, 6, 8, 10, 11, 11, 10, 9], float)


def assumptions(**changes):
    """The case's values with changes on top (None = back to the case). Fills in the derived defaults."""
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown assumption(s) {sorted(unknown)}; known: {sorted(DEFAULTS)}")
    a = {**DEFAULTS, **{k: v for k, v in changes.items() if v is not None}}
    a["limit_mw"] = a["limit_mw"] if a["limit_mw"] is not None else round(data.zone_peak() - a["headroom_mw"])
    a["backup_mw"] = a["backup_mw"] if a["backup_mw"] is not None else a["dc_mw"]
    a["margin_usd_mwh"] = a["margin_usd_mwh"] if a["margin_usd_mwh"] is not None else a["pause_cost"]
    if a["gas_usd_mmbtu"] is not None:            # backup priced off gas; the non-fuel part keeps $250 at 2025 gas
        a["backup_cost"] = round(a["backup_heat_rate"] * (a["gas_usd_mmbtu"] - data.gas_2025_avg()) + DEFAULTS["backup_cost"], 2)
    return a


# ---- weather and homes -------------------------------------------------------------------------------------------------
def _weather_terms(b, shift=0.0):
    """Cooling and heating degrees: by hour of day (24 + 24 columns) and for the day's mean (2 columns)."""
    t = b.temp_f.values + shift
    tday = b.groupby(["weather_year", "date"]).temp_f.transform("mean").values + shift
    rows, h = np.arange(len(b)), b.hour.values - 1
    cool, heat = np.zeros((len(b), 24)), np.zeros((len(b), 24))
    cool[rows, h], heat[rows, h] = np.clip(t - COOL_F, 0, None), np.clip(HEAT_F - t, 0, None)
    return np.hstack([cool, heat, np.clip(tday - COOL_F, 0, None)[:, None], np.clip(HEAT_F - tday, 0, None)[:, None]])


@lru_cache(maxsize=1)
def weather_fit():
    """Zone load = shape by hour x weekday/weekend + weather terms + a level per year, by least squares."""
    b = data.base()
    shape = np.zeros((len(b), 48))
    shape[np.arange(len(b)), b.hour.values - 1 + 24 * (b.weekday.values >= 5)] = 1
    level = (b.weather_year.values[:, None] == np.array(data.YEARS[1:])).astype(float)
    wx = _weather_terms(b)
    X, y = np.hstack([shape, wx, level]), b.zone_mw_2025.values
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    pred = X @ beta
    return {"beta": beta[48:48 + wx.shape[1]], "r2": float(1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()),
            "mae_mw": float(np.abs(y - pred).mean())}


def _homes(b, zone, weather_mw, a):
    """Home load by device (MW per hour) for rows of `b`."""
    share = a["res_share_pct"] / 100
    home = share * zone
    yearly = pd.Series(home).groupby(b.weather_year.values).transform("sum").values
    out = {"hvac": share * weather_mw}
    for name, frac, shape, season in (("wh", WH_SHARE, WH_SHAPE, 1 + 0.15 * np.cos(2 * np.pi * (b.month.values - 1) / 12)),
                                      ("ev", EV_SHARE, EV_SHAPE, 1.0)):
        raw = shape[b.hour.values - 1] * season
        out[name] = frac * yearly * raw / pd.Series(raw).groupby(b.weather_year.values).transform("sum").values
    out["other"] = np.clip(home - out["hvac"] - out["wh"] - out["ev"], 0, None)
    return out


# ---- the rules ---------------------------------------------------------------------------------------------------------
def _forecast(load, error_pct, rng):
    """Day-ahead forecast = load x (1 + a daily bias + an hourly wiggle), sized so the average miss ~ error_pct."""
    if error_pct <= 0:
        return load
    sig = error_pct / 100 / 0.798
    wiggle = np.zeros_like(load)
    wiggle[:, 0] = rng.normal(0, 0.7 * sig, len(load))
    for h in range(1, 24):
        wiggle[:, h] = 0.8 * wiggle[:, h - 1] + rng.normal(0, 0.42 * sig, len(load))
    return load * (1 + rng.normal(0, 0.7 * sig, (len(load), 1)) + wiggle)


def run(load, flex, a, limit=None, seed=0):
    """The rules on one year: load and flex are 365 x 24 MW arrays. Returns the RESULT columns, flattened."""
    dc, limit = a["dc_mw"], a["limit_mw"] if limit is None else limit
    over = np.clip(load + dc - limit, 0, None)
    cut = np.minimum(over, dc)
    homes = np.zeros_like(load)
    cover_cost = min(a["backup_cost"], a["pause_cost"]) if a["backup_mw"] > 0 else a["pause_cost"]
    if a["home_hours_per_day"] > 0 and flex.max() > 0:
        sig = a["forecast_error_pct"] / 100 / 0.798
        fcst = _forecast(load, a["forecast_error_pct"], np.random.default_rng(seed))
        call = np.minimum(flex, np.minimum(np.clip(fcst + dc - limit, 0, None), dc)) if sig == 0 else flex
        z, w = np.polynomial.hermite_e.hermegauss(9 if sig else 1)     # expected MW saved over the forecast error
        saved = sum(wi * np.minimum(np.minimum(np.clip(fcst * (1 - sig * zi) + dc - limit, 0, None), dc), call)
                    for zi, wi in zip(z, w / w.sum()))
        value = saved * cover_cost - call * a["home_cost"]                # $ saved by calling homes that hour
        chosen = np.zeros_like(load, bool)
        np.put_along_axis(chosen, np.argsort(-value, axis=1)[:, : int(a["home_hours_per_day"])], True, axis=1)
        homes = np.where(chosen & (value > 0), call, 0.0)
    left = np.clip(cut - homes, 0, None)
    backup = np.minimum(left, a["backup_mw"]) if a["backup_cost"] <= a["pause_cost"] else np.zeros_like(left)
    pause = left - backup
    cols = {"limit_mw": np.full(load.size, float(limit)), "over_mw": over, "cut_mw": cut, "homes_avail_mw": flex,
            "homes_called_mw": homes, "homes_cover_mw": cut - left, "left_mw": left, "backup_mw": backup,
            "pause_mw": pause, "cost_homes": homes * a["home_cost"], "cost_backup": backup * a["backup_cost"],
            "cost_pause": pause * a["pause_cost"]}
    return {k: np.ravel(v) for k, v in cols.items()}


# ---- the case ----------------------------------------------------------------------------------------------------------
def case(a=None):
    """Every hour of the four weather years x the wait, temperature through to cost. Cached per assumptions; money
    assumptions don't change the hours, so they're left out of the cache key."""
    a = a or assumptions()
    return _case(json.dumps({k: v for k, v in a.items() if k not in MONEY}, sort_keys=True))


@lru_cache(maxsize=32)
def _case(key):
    a = json.loads(key)
    b, fit = data.base(), weather_fit()
    wx0, wx = (np.clip(_weather_terms(b, s) @ fit["beta"], 0, None) for s in (0.0, a["temp_shift_f"]))
    zone = b.zone_mw_2025.values + wx - wx0
    depth = {d: a[f"{d}_turn_down_pct"] / 100 for d in ("hvac", "wh", "ev")}
    dev0, dev = _homes(b, b.zone_mw_2025.values, wx0, a), _homes(b, zone, wx, a)
    enrollment = a["home_cap_mw"] / float(sum(dev0[d] * depth[d] for d in depth).max())   # best real hour = cap
    avail = {d: dev[d] * depth[d] * enrollment for d in depth}
    flex = sum(avail.values())
    frames = []
    for y in data.YEARS:
        m = (b.weather_year == y).values
        for k in range(1, int(a["wait_years"]) + 1):
            load = zone[m] * (1 + a["growth_pct"] / 100) ** (k - 1)
            f = b[m].drop(columns="zone_mw_2025").assign(wait_year=k, zone_mw=load, temp_f=b.temp_f[m] + a["temp_shift_f"],
                                                         weather_mw=wx[m])
            for d in ("hvac", "wh", "ev", "other"):
                f[f"home_{d}_mw"] = dev[d][m]
            f["home_mw"] = sum(dev[d][m] for d in ("hvac", "wh", "ev", "other"))
            for d in depth:
                f[f"{d}_avail_mw"] = avail[d][m]
            f = f.assign(**run(load.reshape(365, 24), flex[m].reshape(365, 24), a, seed=y * 10 + k))
            f["dc_grid_mw"] = a["dc_mw"] - f.left_mw
            frames.append(f)
            if a["growth_pct"] == 0:                 # every year of the wait is the same; compute once
                frames += [f.assign(wait_year=j) for j in range(2, int(a["wait_years"]) + 1)]
                break
    out = pd.concat(frames, ignore_index=True)
    out.attrs["enrollment_pct"] = round(100 * enrollment, 2)
    return out
