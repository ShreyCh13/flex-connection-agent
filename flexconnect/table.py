"""
table.py - the connected hourly table that every answer comes from.

One row = one case x one hour. A case is a real weather year (2022-2025) replayed as one year of the 4-year wait.
Everything in a row lines up on the same date and hour of that year: the zone's load, the temperature, the day's
power and gas prices, what homes could turn down, and what the site would have to do.

Two layers:
  base   slow, built once per zone and cached: load, temperature, prices; each column tagged real / modeled /
         simulated, and every filled gap flagged.
  run    fast, per set of assumptions: the limit, MW over it, homes, what's left, backup, pausing, $ (engine.run_year).

Time: hour-ending EST, hour 1 = 00:00-01:00. Feb 29 is dropped, so every case has 365 x 24 hours.
"""
import json
from functools import lru_cache

import duckdb
import numpy as np
import pandas as pd

from . import data, engine

WEATHER_FILE = data.ROOT / "data" / "weather_hourly.parquet"
PRICE_FILE = data.ROOT / "data" / "prices_daily.parquet"
ZONE = "PJM-PEP"                       # the zone this build covers (Pepco: DC / Maryland)

# The case's inputs, as editable assumptions. Nothing here is a judgment: just the numbers the brief gives.
DEFAULTS = {
    "dc_mw": 200,              # flat load around the clock
    "headroom_mw": 350,        # zone limit = 2025 peak - this
    "limit_mw": None,          # set to override the rule above
    "wait_years": 4,
    "home_cap_mw": 70,         # most homes can turn down at their best hour
    "home_hours_per_day": 4,
    "home_cost": 150,          # $/MWh turned down
    "backup_cost": 250,        # $/MWh onsite backup
    "backup_mw": None,         # default: the whole site
    "pause_cost": 600,         # $/MWh of lost margin; also the margin lost by waiting
    "growth_pct": 0.0,         # zone load growth per year of the wait
}

# What each column is and where it comes from. The agent reads this through describe().
COLUMNS = {
    "weather_year": ("", "the case: the real year whose weather, load and prices are replayed"),
    "wait_year": ("", "year of the wait (1..wait_years); only differs from year 1 when growth_pct is not 0"),
    "date": ("", "calendar date in the weather year"),
    "month": ("", "1-12"), "hour": ("", "hour ending, EST, 1-24"), "weekday": ("", "0 = Monday"),
    "zone_mw_actual": ("real", "EIA-930 hourly zone demand as reported that year (MW)"),
    "zone_mw": ("real shape, rescaled", "that year's hourly shape rescaled to 2025 total energy, plus growth (MW)"),
    "load_filled": ("flag", "true where EIA had no value and the hour was interpolated"),
    "temp_f": ("real", "air temperature at the zone's airport station (F); NOAA where it has a reading"),
    "temp_source": ("flag", "NOAA (observed) or ERA5 (modeled reanalysis, used where NOAA has no reading)"),
    "power_usd_mwh": ("real, daily", "PJM West hub real-time on-peak price for the day ($/MWh, EIA/ICE)"),
    "gas_usd_mmbtu": ("real, daily", "Henry Hub spot gas price for the day ($/MMBtu, EIA)"),
    "price_filled": ("flag", "true on days with no trading (weekends, holidays): nearest trading day's price used"),
    "limit_mw": ("assumption", "zone limit (MW)"),
    "over_mw": ("calc", "zone + data center - limit, when positive (MW)"),
    "cut_mw": ("calc", "MW the site must cut: over_mw, at most the site's own load"),
    "homes_avail_mw": ("simulated", "MW enrolled homes could turn down this hour (HVAC + EV + water heaters)"),
    "hvac_avail_mw": ("simulated", "of which HVAC"), "ev_avail_mw": ("simulated", "of which EV chargers"),
    "wh_avail_mw": ("simulated", "of which water heaters"),
    "homes_called_mw": ("calc", "MW of homes called (up to home_hours_per_day hours a day, the hours that save most)"),
    "homes_cover_mw": ("calc", "MW of the cut the homes take off the data center"),
    "left_mw": ("calc", "MW the data center still has to cover after homes"),
    "backup_mw": ("calc", "MW covered by onsite backup"),
    "pause_mw": ("calc", "MW of compute paused"),
    "dc_grid_mw": ("calc", "MW the data center can draw from the grid this hour"),
    "cost_homes": ("calc", "$ this hour paid to homes"), "cost_backup": ("calc", "$ this hour for backup"),
    "cost_pause": ("calc", "$ this hour of margin lost to pausing"),
}

SOURCES = {
    "zone load": "REAL - EIA-930 hourly demand by sub-region, 2022-2025",
    "temperature": "REAL - NOAA Integrated Surface Database, Washington Reagan National (DCA); ERA5 reanalysis "
                   "(MODELED, via Open-Meteo) fills hours NOAA has not published (Sep-Dec 2025)",
    "power price": "REAL, DAILY - PJM West hub real-time on-peak, EIA wholesale market data (ICE). Not hourly, not the "
                   "Pepco zone itself: context on which days cuts land on",
    "gas price": "REAL, DAILY - Henry Hub spot, EIA",
    "home flexibility": "SIMULATED - HVAC, EV chargers and water heaters by month x hour, peak ~70 MW "
                        "(scripts/make_sample_home_flex.py states the assumptions). Real enrollment data replaces this.",
    "limit, cuts, homes, backup, pause, $": "CALCULATED from the above and the assumptions",
}


# ---- base layer: real data, aligned on date and hour -----------------------------------------------------------------
def _hour_index(year):
    """The 8,760 hour-ending EST timestamps of a year, Feb 29 dropped (same order as data._year_matrix)."""
    idx = pd.date_range(f"{year}-01-01 01:00", f"{year + 1}-01-01 00:00", freq="h")
    return idx[(idx - pd.Timedelta(hours=1)).strftime("%m-%d") != "02-29"]


@lru_cache(maxsize=4)
def base(zone=ZONE):
    """Real data for every weather year, one row per hour. Built once per zone."""
    raw = data._zone_hours(zone).drop_duplicates("est").set_index("est").mw
    wx = pd.read_parquet(WEATHER_FILE)
    wx = wx[wx.zone == zone].assign(est=lambda d: d.utc - pd.Timedelta(hours=5)).set_index("est")
    px = pd.read_parquet(PRICE_FILE).assign(date=lambda d: pd.to_datetime(d.date)).set_index("date").sort_index()
    out = []
    for y in data.YEARS:
        idx = _hour_index(y)
        start = idx - pd.Timedelta(hours=1)
        actual = raw.reindex(idx)
        noaa, era5 = wx.temp_c.reindex(idx), wx.temp_c_reanalysis.reindex(idx)
        days = pd.DatetimeIndex(start.normalize())
        day_px = px.reindex(pd.date_range(f"{y - 1}-12-20", f"{y}-12-31")).ffill().bfill().reindex(days)
        traded = px.power_usd_mwh.dropna().reindex(days).notna()
        out.append(pd.DataFrame({
            "weather_year": y, "date": start.date, "month": start.month, "hour": start.hour + 1,
            "weekday": start.weekday, "zone_mw_actual": actual.interpolate(limit_direction="both").values,
            "zone_mw_2025": data.weather_case(zone, y).ravel(), "load_filled": actual.isna().values,
            "temp_f": (noaa.fillna(era5) * 9 / 5 + 32).round(1).values,
            "temp_source": np.where(noaa.notna(), "NOAA", "ERA5"),
            "power_usd_mwh": day_px.power_usd_mwh.values, "gas_usd_mmbtu": day_px.gas_usd_mmbtu.values,
            "price_filled": ~traded.values,
        }))
    return pd.concat(out, ignore_index=True)


def data_gaps(zone=ZONE):
    """Per weather year: how many hours of each source were filled, and how."""
    b = base(zone)
    g = b.groupby("weather_year").agg(load_hours_interpolated=("load_filled", "sum"),
                                      temp_hours_from_reanalysis=("temp_source", lambda s: int((s == "ERA5").sum())),
                                      price_days_carried=("price_filled", lambda s: int(s.sum() // 24)))
    return {int(y): {k: int(v) for k, v in r.items()} for y, r in g.iterrows()}


# ---- run layer: the case's mechanics on top of the base ---------------------------------------------------------------
def assumptions(**changes):
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown assumption(s) {sorted(unknown)}; known: {sorted(DEFAULTS)}")
    a = {**DEFAULTS, **{k: v for k, v in changes.items() if v is not None}}
    if a["limit_mw"] is None:
        a["limit_mw"] = round(data.zone_peak(ZONE) - a["headroom_mw"])
    if a["backup_mw"] is None:
        a["backup_mw"] = a["dc_mw"]
    return a


def _engine_params(a):
    return {"dc_mw": a["dc_mw"], "limit_mw": a["limit_mw"], "homes_rule": "brief", "home_hours_per_day": a["home_hours_per_day"],
            "home_cost": a["home_cost"], "backup_cost": a["backup_cost"], "backup_mw": a["backup_mw"],
            "pause_cost": a["pause_cost"], "fcst_mape_pct": 0.0, "permit_hours": None}


@lru_cache(maxsize=32)
def _run(key):
    a = json.loads(key)
    b = base(ZONE)
    p = _engine_params(a)
    flex = data.home_flex(a["home_cap_mw"])
    frames = []
    for wy in data.YEARS:
        rows = b[b.weather_year == wy]
        for k in range(1, int(a["wait_years"]) + 1):
            zone = rows.zone_mw_2025.values.reshape(365, 24) * (1 + a["growth_pct"] / 100) ** (k - 1)
            r = engine.run_year(zone, zone, p, flex)        # homes chosen on the day's load (perfect forecast)
            f = rows.drop(columns="zone_mw_2025").assign(wait_year=k, zone_mw=zone.ravel())
            f["limit_mw"] = a["limit_mw"]
            f["over_mw"], f["cut_mw"] = r["over"].ravel(), r["cut"].ravel()
            f["hvac_avail_mw"], f["ev_avail_mw"], f["wh_avail_mw"] = (flex[d].ravel() for d in data.DEVICES)
            f["homes_avail_mw"] = f.hvac_avail_mw + f.ev_avail_mw + f.wh_avail_mw
            f["homes_called_mw"], f["homes_cover_mw"] = r["homes"].ravel(), r["homes_useful"].ravel()
            f["left_mw"], f["backup_mw"], f["pause_mw"] = r["left"].ravel(), r["backup"].ravel(), r["pause"].ravel()
            f["dc_grid_mw"] = a["dc_mw"] - f.left_mw
            f["cost_homes"] = f.homes_called_mw * a["home_cost"]
            f["cost_backup"] = f.backup_mw * a["backup_cost"]
            f["cost_pause"] = f.pause_mw * a["pause_cost"]
            frames.append(f)
            if a["growth_pct"] == 0:                        # every year of the wait is the same; compute once
                frames += [f.assign(wait_year=j) for j in range(2, int(a["wait_years"]) + 1)]
                break
    return pd.concat(frames, ignore_index=True)[list(COLUMNS)]


def hours(a=None):
    """The full table for a set of assumptions (cached; changing an input reruns only the fast layer)."""
    return _run(json.dumps(a or assumptions(), sort_keys=True))


# ---- reading the table --------------------------------------------------------------------------------------------------
def sql(query, a=None, max_rows=200):
    """Run one read-only SELECT over the table `hours`. No file or network access."""
    q = query.strip().rstrip(";")
    if not q.lower().startswith(("select", "with")) or ";" in q:
        raise ValueError("one SELECT (or WITH ... SELECT) statement over the table `hours`")
    con = duckdb.connect(config={"enable_external_access": False})
    try:
        con.register("hours", hours(a))
        con.execute("SET lock_configuration=true")
        df = con.sql(q).df()
    finally:
        con.close()
    return df, len(df) > max_rows
