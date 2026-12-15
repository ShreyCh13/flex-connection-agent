"""
data.py - the real inputs, lined up hour by hour. Fetched once by scripts/ into data/; nothing here goes online.

  zone load    REAL  EIA-930 hourly demand, Pepco zone (DC / Maryland), 2022-2025
  temperature  REAL  NOAA hourly, Reagan National airport; ERA5 reanalysis (modeled) where NOAA has no reading
  prices       REAL  EIA daily: PJM West on-peak power, Henry Hub gas. Context only
  homes' share REAL  EIA-861 2024: Pepco residential sales / total sales

Time: hour-ending EST; hour 1 = 00:00-01:00. Feb 29 is dropped, so every year has 365 x 24 hours.
"""
import json
from functools import cache
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ZONE, ZONE_NAME = "PJM-PEP", "Pepco (DC / Maryland)"
YEARS = (2022, 2023, 2024, 2025)
RES_SHARE = json.loads((DATA / "residential_share.json").read_text())


def hour_index(year):
    """The 8,760 hour-ending timestamps of a year, Feb 29 dropped."""
    idx = pd.date_range(f"{year}-01-01 01:00", f"{year + 1}-01-01 00:00", freq="h")
    return idx[(idx - pd.Timedelta(hours=1)).strftime("%m-%d") != "02-29"]


@cache
def base():
    """One row per hour of every weather year: real load (as reported, and rescaled to 2025's total energy so the years
    differ by weather, not by zone size), temperature, daily prices, and flags for every filled gap."""
    load = duckdb.sql(f"select utc, mw from '{DATA / 'zones_load_2022_2025.parquet'}' where zone = '{ZONE}'").df()
    load = load.assign(est=load.utc - pd.Timedelta(hours=5)).drop_duplicates("est").set_index("est").mw
    wx = pd.read_parquet(DATA / "weather_hourly.parquet").query("zone == @ZONE")
    wx = wx.set_index(wx.utc - pd.Timedelta(hours=5))
    px = pd.read_parquet(DATA / "prices_daily.parquet").assign(date=lambda d: pd.to_datetime(d.date)).set_index("date")
    frames = []
    for y in YEARS:
        idx = hour_index(y)
        start = idx - pd.Timedelta(hours=1)
        actual, noaa = load.reindex(idx), wx.temp_c.reindex(idx)
        days = start.normalize()
        day_px = px.reindex(pd.date_range(f"{y - 1}-12-20", f"{y}-12-31")).ffill().bfill().reindex(days)
        frames.append(pd.DataFrame({
            "weather_year": y, "date": start.date, "month": start.month, "hour": start.hour + 1, "weekday": start.weekday,
            "zone_mw_actual": actual.interpolate(limit_direction="both").values, "load_filled": actual.isna().values,
            "temp_f": (noaa.fillna(wx.temp_c_reanalysis.reindex(idx)) * 9 / 5 + 32).round(1).values,
            "temp_source": np.where(noaa.notna(), "NOAA", "ERA5"),
            "power_usd_mwh": day_px.power_usd_mwh.values, "gas_usd_mmbtu": day_px.gas_usd_mmbtu.values,
            "price_filled": ~px.power_usd_mwh.dropna().reindex(days).notna().values}))
    b = pd.concat(frames, ignore_index=True)
    energy = b.groupby("weather_year").zone_mw_actual.transform("sum")
    b["zone_mw_2025"] = b.zone_mw_actual * energy[b.weather_year == 2025].iloc[0] / energy
    return b


@cache
def zone_peak():
    b = base()
    return float(b[b.weather_year == 2025].zone_mw_2025.max())


@cache
def gas_2025_avg():
    px = pd.read_parquet(DATA / "prices_daily.parquet")
    return round(float(px[pd.to_datetime(px.date).dt.year == 2025].gas_usd_mmbtu.mean()), 2)


def gaps():
    """Per weather year: hours of load interpolated, hours of temperature from reanalysis, price days carried."""
    g = base().groupby("weather_year").agg(load_hours_interpolated=("load_filled", "sum"),
                                           temp_hours_from_reanalysis=("temp_source", lambda s: (s == "ERA5").sum()),
                                           price_days_carried=("price_filled", lambda s: s.sum() // 24))
    return {int(y): {k: int(v) for k, v in r.items()} for y, r in g.iterrows()}
