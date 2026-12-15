"""
homes.py - from temperature to zone load to home load by device to what homes can turn down.

1. Weather model (MODELED, fitted on the real data): zone load = a shape by hour and weekday/weekend + cooling terms
   (degrees above 68F, a sensitivity for each hour of the day, plus the day's mean) + heating terms (degrees below
   55F, likewise) + a level per year. Fit by least squares on all four weather years (R^2 ~0.91 for Pepco). The cooling
   and heating terms are the zone's weather-driven load; shifting temperature moves them, nothing else.
2. Home load by device (MODELED, assumptions written below):
     share of zone load that is homes = residential share of the utility's sales (REAL, EIA-861)
     home HVAC          = that share of the weather-driven load
     home water heaters = WH_SHARE of annual home energy, on a morning/evening shape, a little higher in winter
     home EV charging   = EV_SHARE of annual home energy, on an evening/overnight shape
     everything else    = the rest of the home share (lighting, appliances, electronics): not flexible here
3. What homes can turn down (SIMULATED, this is where a real home-flexibility program's data plugs in):
     each device's load x its turn-down depth x enrollment, with enrollment set so the program's best hour in the
     four real weather years is home_cap_mw (~70 MW in the case). So it varies by device, season, hour and weather.
"""
import json
from functools import lru_cache

import numpy as np

from . import data

RES_SHARE = json.loads((data.ROOT / "data" / "residential_share.json").read_text())
COOL_BASE_F, HEAT_BASE_F = 68, 55

# Assumptions (editable through the table's assumptions): shares of annual home electricity, turn-down depth per device.
WH_SHARE, EV_SHARE = 0.13, 0.02           # electric water heating ~1/8 of home use; EV charging still small
TURN_DOWN = {"hvac": 0.30, "wh": 1.00, "ev": 1.00}   # thermostat setback/cycling ~30%; heaters and chargers can wait
# Hour-of-day shapes (hour ending 1..24), relative: water heaters peak morning and evening, EVs charge evening/overnight
WH_SHAPE = np.array([3, 2, 2, 2, 3, 6, 10, 11, 9, 7, 6, 5, 5, 5, 5, 5, 6, 8, 9, 9, 8, 7, 5, 4], float)
EV_SHAPE = np.array([8, 7, 6, 5, 4, 3, 2, 2, 2, 2, 2, 2, 2, 2, 3, 3, 4, 6, 8, 10, 11, 11, 10, 9], float)


def _design(temp, tday, hour, weekend, years):
    n = len(temp)
    rows = np.arange(n)
    shape = np.zeros((n, 48))
    shape[rows, hour - 1 + 24 * weekend] = 1
    cool = np.zeros((n, 24))
    cool[rows, hour - 1] = np.clip(temp - COOL_BASE_F, 0, None)
    heat = np.zeros((n, 24))
    heat[rows, hour - 1] = np.clip(HEAT_BASE_F - temp, 0, None)
    daily = np.column_stack([np.clip(tday - COOL_BASE_F, 0, None), np.clip(HEAT_BASE_F - tday, 0, None)])
    level = (years[:, None] == np.unique(years)[None, 1:]).astype(float)
    return shape, np.hstack([cool, heat, daily]), level


def fit(b):
    """Least-squares fit of zone load on temperature. Returns the weather coefficients and fit quality."""
    tday = b.groupby(["weather_year", "date"]).temp_f.transform("mean").values
    shape, wx, level = _design(b.temp_f.values, tday, b.hour.values, (b.weekday.values >= 5).astype(int), b.weather_year.values)
    X = np.hstack([shape, wx, level])
    y = b.zone_mw_2025.values
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ beta
    r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return {"beta_weather": beta[48:48 + wx.shape[1]], "r2": float(r2), "mae_mw": float(np.abs(y - pred).mean())}


def weather_mw(b, model, shift_f=0.0):
    """Weather-driven zone load (MW) each hour, at the real temperature + shift_f."""
    t = b.temp_f.values + shift_f
    tday = b.groupby(["weather_year", "date"]).temp_f.transform("mean").values + shift_f
    _, wx, _ = _design(t, tday, b.hour.values, (b.weekday.values >= 5).astype(int), b.weather_year.values)
    return np.clip(wx @ model["beta_weather"], 0, None)


def home_load(b, wx_mw, zone_mw, res_share):
    """Home load by device (MW) per hour. b: base rows for one or more weather years, in order."""
    hvac = res_share * wx_mw
    home_total = res_share * zone_mw
    yr_energy = b.assign(e=home_total).groupby("weather_year").e.transform("sum").values
    winter = 1 + 0.15 * np.cos(2 * np.pi * (b.month.values - 1) / 12)            # colder inlet water in winter
    out = {"hvac": hvac}
    for name, share, shape, season in (("wh", WH_SHARE, WH_SHAPE, winter), ("ev", EV_SHARE, EV_SHAPE, 1.0)):
        raw = shape[b.hour.values - 1] * season
        raw_yr = b.assign(r=raw).groupby("weather_year").r.transform("sum").values
        out[name] = share * yr_energy * raw / raw_yr
    out["other"] = np.clip(home_total - out["hvac"] - out["wh"] - out["ev"], 0, None)
    return out


def flexible(device_mw, enrollment, depth=TURN_DOWN):
    """MW each device can turn down: load x turn-down depth x enrollment."""
    return {d: device_mw[d] * depth[d] * enrollment for d in depth}


def enrollment_for(device_mw, cap_mw, depth=TURN_DOWN):
    """Enrollment (share of home load signed up) that makes the program's best hour equal cap_mw."""
    full = sum(device_mw[d] * depth[d] for d in depth)
    return cap_mw / float(full.max())
