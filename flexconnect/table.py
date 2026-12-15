"""
table.py - the connected hourly table that every answer comes from.

One row = one case x one hour. A case is a real weather year (2022-2025) replayed as one year of the 4-year wait.
Everything in a row lines up on the same date and hour of that year:
    temperature -> zone load -> home load by device -> what homes can turn down -> what the site must do -> $

Two layers:
  base   slow, built once per zone and cached: real load, temperature, prices; the fitted weather model (homes.py).
  run    fast, per set of assumptions: temperature shift, growth, home load and flexibility, the limit, cuts, homes,
         backup, pausing, $ (engine.run_year). Changing any assumption reruns only this layer (well under a second).

Time: hour-ending EST, hour 1 = 00:00-01:00. Feb 29 is dropped, so every case has 365 x 24 hours.
"""
import json
from functools import lru_cache

import duckdb
import numpy as np
import pandas as pd

from . import data, engine, homes

WEATHER_FILE = data.ROOT / "data" / "weather_hourly.parquet"
PRICE_FILE = data.ROOT / "data" / "prices_daily.parquet"
ZONE = "PJM-PEP"                       # the zone this build covers (Pepco: DC / Maryland)

# The case's inputs plus the levers a developer pushes on. Nothing here is a judgment, just numbers.
DEFAULTS = {
    "dc_mw": 200,                  # flat load around the clock
    "headroom_mw": 350,            # zone limit = 2025 peak - this
    "limit_mw": None,              # set to override the rule above
    "wait_years": 4,
    "growth_pct": 0.0,             # zone load growth per year of the wait (a forecast path; 0 = flat)
    "temp_shift_f": 0.0,           # every hour hotter (+) or colder (-) than the real year, in F
    "temp_shift_months": None,     # months (1-12) the shift applies to, e.g. [1] for a cold January; None = all months
    "weather_response_pct": 100.0, # how strongly load follows a temperature shift, as % of the fitted model's response
    "home_cap_mw": 70,             # home program size: MW it can turn down at its best hour in the real years
    "home_hours_per_day": 4,
    "home_profile": None,          # path to a home program's own month x hour file; replaces the simulated layer
    "forecast_error_pct": 0.0,     # day-ahead load forecast error when choosing home hours (0 = perfect foresight)
    "res_share_pct": round(100 * homes.RES_SHARE["share"], 1),   # homes' share of zone load (EIA-861)
    "hvac_turn_down_pct": 100 * homes.TURN_DOWN["hvac"],
    "wh_turn_down_pct": 100 * homes.TURN_DOWN["wh"],
    "ev_turn_down_pct": 100 * homes.TURN_DOWN["ev"],
    "home_cost": 150,              # $/MWh turned down
    "backup_cost": 250,            # $/MWh onsite backup (used as given unless gas_usd_mmbtu is set)
    "gas_usd_mmbtu": None,         # set to price backup off gas: heat rate x gas + the non-fuel part
    "backup_heat_rate": 10.0,      # MMBtu of gas per MWh of backup
    "backup_mw": None,             # default: the whole site
    "pause_cost": 600,             # $/MWh of lost margin; also the margin lost by waiting
    # Money (no effect on the hourly table; used by answer.value)
    "margin_usd_mwh": None,        # margin per MWh the site runs; default = pause_cost (the case's lost margin)
    "discount_rate_pct": 8.0,      # placeholder: the developer's own rate replaces it
    "capex_usd_per_mw": None,      # set (with life_years) for a whole-project view; none given in the case
    "life_years": 20,
}
FINANCE = ("margin_usd_mwh", "discount_rate_pct", "capex_usd_per_mw", "life_years")

USER_ONLY = ("home_profile",)      # set through the app's upload only, never by the analyst

# Every input the app shows: group -> (name, label, step, shown without "Show all")
INPUT_GROUPS = {
    "Site and offer": [("dc_mw", "Data center size (MW)", 10, True), ("limit_mw", "Zone limit (MW)", 10, True),
                       ("wait_years", "Upgrade wait (years)", 1, True)],
    "Homes": [("home_cap_mw", "Home program at its best hour (MW)", 5, True), ("home_hours_per_day", "Home hours per day", 1, True),
              ("home_cost", "Home turn-down ($/MWh)", 10, True), ("res_share_pct", "Homes' share of zone load (%)", 1, False),
              ("forecast_error_pct", "Day-ahead forecast error when calling homes (%)", 0.5, False),
              ("hvac_turn_down_pct", "HVAC turn-down depth (%)", 5, False), ("wh_turn_down_pct", "Water heater turn-down (%)", 5, False),
              ("ev_turn_down_pct", "EV charging turn-down (%)", 5, False)],
    "Costs": [("backup_cost", "Onsite backup ($/MWh)", 10, True), ("pause_cost", "Pausing compute ($/MWh)", 10, True),
              ("gas_usd_mmbtu", "Price backup off gas ($/MMBtu, optional)", 0.5, False),
              ("backup_heat_rate", "Backup heat rate (MMBtu/MWh)", 0.5, False), ("backup_mw", "Backup capacity (MW)", 10, False)],
    "Money": [("margin_usd_mwh", "Margin ($/MWh run)", 10, True), ("discount_rate_pct", "Discount rate (%)", 0.5, True),
              ("capex_usd_per_mw", "Capex ($/MW, optional)", 500_000, False), ("life_years", "Project life (years)", 1, False)],
    "Weather and growth": [("temp_shift_f", "Every hour hotter by (F)", 0.5, False), ("growth_pct", "Zone load growth (%/yr)", 0.5, False),
                           ("weather_response_pct", "Load response to a temperature shift (% of the model's)", 5, False)],
}
LABELS = {name: label for items in INPUT_GROUPS.values() for name, label, *_ in items} | {
    "temp_shift_months": "Months the temperature shift applies to", "headroom_mw": "Headroom below the 2025 peak (MW)",
    "home_profile": "Home program's own profile (file)"}

# Where each default comes from: "case" = given by the case; "data" = read from real data; "chosen" = this project's choice.
ORIGIN = {"dc_mw": "case", "headroom_mw": "case", "limit_mw": "case", "wait_years": "case", "home_cap_mw": "case",
          "home_hours_per_day": "case", "home_cost": "case", "backup_cost": "case", "pause_cost": "case",
          "margin_usd_mwh": "case", "res_share_pct": "data"}          # every other input: "chosen"
ORIGIN_NOTE = {"limit_mw": "the case's rule: the zone's 2025 peak minus 350 MW, on real load", "margin_usd_mwh": "the case's $600/MWh of lost margin",
               "res_share_pct": "EIA-861 2024: Pepco + SMECO residential sales over total sales", "discount_rate_pct": "a placeholder; use your own",
               "backup_mw": "the whole site", "home_cap_mw": "the case's 'up to about 70 MW at the best hours'"}

# What each column is and where it comes from. The agent reads this through describe().
COLUMNS = {
    "weather_year": ("", "the case: the real year whose weather, load and prices are replayed"),
    "wait_year": ("", "year of the wait (1..wait_years); only differs from year 1 when growth_pct is not 0"),
    "date": ("", "calendar date in the weather year"),
    "month": ("", "1-12"), "hour": ("", "hour ending, EST, 1-24"), "weekday": ("", "0 = Monday"),
    "temp_f": ("real", "air temperature at the zone's airport station (F), plus temp_shift_f in temp_shift_months; NOAA "
               "where it has a reading"),
    "temp_source": ("flag", "NOAA (observed) or ERA5 (modeled reanalysis, used where NOAA has no reading)"),
    "zone_mw_actual": ("real", "EIA-930 hourly zone demand as reported that year (MW)"),
    "zone_mw": ("real shape, rescaled", "that year's hourly load rescaled to 2025 total energy, plus the modeled effect "
                "of temp_shift_f, plus growth (MW)"),
    "load_filled": ("flag", "true where EIA had no value and the hour was interpolated"),
    "weather_mw": ("modeled", "part of zone load driven by temperature (cooling + heating), from the fitted weather model"),
    "home_mw": ("modeled", "all home load: residential share of zone load"),
    "home_hvac_mw": ("modeled", "home heating and cooling"), "home_wh_mw": ("modeled", "home water heaters"),
    "home_ev_mw": ("modeled", "home EV charging"), "home_other_mw": ("modeled", "other home load (not flexible here)"),
    "hvac_avail_mw": ("simulated", "MW of home HVAC the program could turn down"),
    "wh_avail_mw": ("simulated", "MW of water heaters the program could turn down"),
    "ev_avail_mw": ("simulated", "MW of EV charging the program could turn down"),
    "homes_avail_mw": ("simulated", "total MW homes could turn down this hour"),
    "power_usd_mwh": ("real, daily", "PJM West hub real-time on-peak price for the day ($/MWh, EIA/ICE)"),
    "gas_usd_mmbtu": ("real, daily", "Henry Hub spot gas price for the day ($/MMBtu, EIA)"),
    "price_filled": ("flag", "true on days with no trading (weekends, holidays): nearest trading day's price used"),
    "limit_mw": ("assumption", "zone limit (MW)"),
    "over_mw": ("calc", "zone + data center - limit, when positive (MW)"),
    "cut_mw": ("calc", "MW the site must cut: over_mw, at most the site's own load"),
    "homes_called_mw": ("calc", "MW of homes called (up to home_hours_per_day hours a day, chosen day-ahead on a load "
                        "forecast with forecast_error_pct error)"),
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
    "weather model": "MODELED - least-squares fit of zone load on temperature (cooling above 68F, heating below 55F, "
                     "by hour of day); used to split out weather-driven load and to apply temp_shift_f. Tested on "
                     "held-out years it runs low at the very top hours, and three ways of measuring the response to "
                     "heat give 104-142 MW per F (the model uses about 126): heat what-ifs carry that band",
    "homes' share": f"REAL - {homes.RES_SHARE['source']}: residential {homes.RES_SHARE['share']:.1%} of sales across "
                    "the zone's two utilities (Pepco and SMECO)",
    "home load by device": "MODELED - HVAC = homes' share of weather-driven load; water heaters ~13% and EV charging "
                           "~2% of home energy on typical daily shapes; the rest is other home load",
    "home flexibility": "SIMULATED - device load x turn-down depth (HVAC 30%, water heaters and EVs 100%) x enrollment, "
                        "enrollment sized so the best hour in the real years = home_cap_mw. A real program's data "
                        "replaces this.",
    "power price": "REAL, DAILY - PJM West hub real-time on-peak, EIA wholesale market data (ICE). Not hourly, not the "
                   "Pepco zone itself: context on which days cuts land on. NOT used in any cost or NPV",
    "gas price": "REAL, DAILY - Henry Hub spot, EIA. Context only; backup cost moves with gas only when gas_usd_mmbtu is set",
    "costs": "CALCULATED from the case's flat $/MWh (homes $150, backup $250, pausing $600) unless changed",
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


@lru_cache(maxsize=4)
def weather_model(zone=ZONE):
    return homes.fit(base(zone))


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
    months = a["temp_shift_months"]
    if months is not None:
        if isinstance(months, (int, float)):
            months = [months]
        if not months or not all(isinstance(m, (int, float)) and 1 <= m <= 12 for m in months):
            raise ValueError("temp_shift_months must be a list of months 1-12, e.g. [1] for January")
        a["temp_shift_months"] = sorted({int(m) for m in months})
    if a["limit_mw"] is None:
        a["limit_mw"] = round(data.zone_peak(ZONE) - a["headroom_mw"])
    if a["backup_mw"] is None:
        a["backup_mw"] = a["dc_mw"]
    if a["margin_usd_mwh"] is None:
        a["margin_usd_mwh"] = a["pause_cost"]
    if a["gas_usd_mmbtu"] is not None:            # backup priced off gas; the non-fuel part keeps $250 at 2025 gas
        a["backup_cost"] = round(a["backup_heat_rate"] * a["gas_usd_mmbtu"] + backup_non_fuel(a), 2)
    return a


def backup_non_fuel(a):
    """Non-fuel part of backup $/MWh: the case's $250 minus fuel at 2025's average Henry Hub price."""
    return DEFAULTS["backup_cost"] - a["backup_heat_rate"] * gas_2025_avg()


@lru_cache(maxsize=1)
def gas_2025_avg():
    px = pd.read_parquet(PRICE_FILE)
    return round(float(px[pd.to_datetime(px.date).dt.year == 2025].gas_usd_mmbtu.mean()), 2)


def _engine_params(a):
    return {"dc_mw": a["dc_mw"], "limit_mw": a["limit_mw"], "homes_rule": "brief", "home_hours_per_day": a["home_hours_per_day"],
            "home_cost": a["home_cost"], "backup_cost": a["backup_cost"], "backup_mw": a["backup_mw"],
            "pause_cost": a["pause_cost"], "fcst_mape_pct": a["forecast_error_pct"], "permit_hours": None}


def _shift(b, a):
    """The temperature shift for each row: temp_shift_f in the chosen months (all months by default), 0 elsewhere."""
    months = a["temp_shift_months"]
    if months is None:
        return np.full(len(b), float(a["temp_shift_f"]))
    return np.where(b.month.isin(months).values, float(a["temp_shift_f"]), 0.0)


def _devices(b, model, a, shift):
    """Home load by device at a temperature shift (one number, or one per row), with this run's shares and depths."""
    wx0 = homes.weather_mw(b, model, 0.0)
    wx_shift = wx0 + (homes.weather_mw(b, model, shift) - wx0) * a["weather_response_pct"] / 100
    zone = b.zone_mw_2025.values + wx_shift - wx0
    return zone, wx_shift, homes.home_load(b, wx_shift, zone, a["res_share_pct"] / 100)


@lru_cache(maxsize=32)
def _run(key):
    a = json.loads(key)
    b = base(ZONE)
    model = weather_model(ZONE)
    p = _engine_params(a)
    _, _, dev0 = _devices(b, model, a, 0.0)                     # enrollment is sized on the real years
    depth = {d: a[f"{d}_turn_down_pct"] / 100 for d in ("hvac", "wh", "ev")}
    enrollment = homes.enrollment_for(dev0, a["home_cap_mw"], depth)
    shift = _shift(b, a)
    zone_all, wx_all, dev = _devices(b, model, a, shift)
    avail = homes.flexible(dev, enrollment, depth)
    if a.get("home_profile"):                                  # the program's own data replaces the simulated layer
        own, _ = homes.read_profile(a["home_profile"])
        avail = {d: own[d][b.month.values - 1, b.hour.values - 1] for d in own}
        enrollment = None
    frames = []
    for wy in data.YEARS:
        m = (b.weather_year == wy).values
        rows = b[m]
        flex = {d: avail[d][m].reshape(365, 24) for d in avail}
        for k in range(1, int(a["wait_years"]) + 1):
            zone = zone_all[m].reshape(365, 24) * (1 + a["growth_pct"] / 100) ** (k - 1)
            fcst = engine._forecast(zone, a["forecast_error_pct"], np.random.default_rng(wy * 10 + k))
            r = engine.run_year(zone, fcst, p, flex)        # homes chosen on a day-ahead forecast of the day's load
            f = rows.drop(columns="zone_mw_2025").assign(wait_year=k, zone_mw=zone.ravel())
            f["temp_f"] = (rows.temp_f + shift[m]).round(1)
            f["weather_mw"] = wx_all[m]
            f["home_hvac_mw"], f["home_wh_mw"], f["home_ev_mw"], f["home_other_mw"] = (dev[d][m] for d in ("hvac", "wh", "ev", "other"))
            f["home_mw"] = f.home_hvac_mw + f.home_wh_mw + f.home_ev_mw + f.home_other_mw
            f["hvac_avail_mw"], f["wh_avail_mw"], f["ev_avail_mw"] = (avail[d][m] for d in ("hvac", "wh", "ev"))
            f["homes_avail_mw"] = f.hvac_avail_mw + f.wh_avail_mw + f.ev_avail_mw
            f["limit_mw"] = a["limit_mw"]
            f["over_mw"], f["cut_mw"] = r["over"].ravel(), r["cut"].ravel()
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
    out = pd.concat(frames, ignore_index=True)[list(COLUMNS)]
    out.attrs["enrollment_pct"] = None if enrollment is None else round(100 * enrollment, 2)
    return out


def hours(a=None):
    """The full table for a set of assumptions (cached; changing an input reruns only the fast layer)."""
    a = a or assumptions()
    return _run(json.dumps({k: v for k, v in a.items() if k not in FINANCE}, sort_keys=True))   # money doesn't move hours


# ---- reading the table --------------------------------------------------------------------------------------------------
# Named views, defined once: every one is ONE year of the wait (wait_year = 1). At zero growth the wait years are
# identical copies, so a query over `hours` that forgets wait_year counts everything wait_years times.
_SUMS = ("sum((cut_mw > 0)::int) AS cut_hours, sum(cut_mw) AS cut_mwh, sum(homes_cover_mw) AS homes_mwh, "
         "sum(left_mw) AS left_mwh, sum(backup_mw) AS backup_mwh, sum(pause_mw) AS pause_mwh, "
         "sum(cost_homes) AS cost_homes_usd, sum(cost_backup) AS cost_backup_usd, sum(cost_pause) AS cost_pause_usd, "
         "sum(cost_homes + cost_backup + cost_pause) AS cost_usd")
VIEWS = {
    "year1": "SELECT * FROM hours WHERE wait_year = 1",
    "yearly": f"SELECT weather_year, {_SUMS} FROM year1 GROUP BY 1 ORDER BY 1",
    "monthly": f"SELECT weather_year, month, {_SUMS} FROM year1 GROUP BY 1, 2 ORDER BY 1, 2",
    "daily": f"SELECT weather_year, date, {_SUMS}, max(temp_f) AS max_temp_f, min(temp_f) AS min_temp_f "
             "FROM year1 GROUP BY 1, 2 ORDER BY 1, 2",
    "by_hour": f"SELECT weather_year, hour, {_SUMS} FROM year1 GROUP BY 1, 2 ORDER BY 1, 2",
}
VIEW_NOTES = {
    "year1": "every hourly row of wait year 1 (all columns of hours)",
    "yearly": "one row per weather year: cut hours, cut MWh, homes MWh covered, left MWh, backup MWh, pause MWh, costs",
    "monthly": "the same sums per weather year and month",
    "daily": "the same sums per weather year and date, plus that day's max and min temperature",
    "by_hour": "the same sums per weather year and hour of day (hour ending, EST)",
}


def sql(query, a=None, max_rows=200):
    """Run one read-only SELECT over the table `hours` and its views. No file or network access."""
    q = query.strip().rstrip(";")
    if not q.lower().startswith(("select", "with")) or ";" in q:
        raise ValueError("one SELECT (or WITH ... SELECT) statement over the table `hours`")
    con = duckdb.connect(config={"enable_external_access": False})
    try:
        con.register("hours", hours(a))
        for name, body in VIEWS.items():
            con.execute(f"CREATE VIEW {name} AS {body}")
        con.execute("SET lock_configuration=true")
        df = con.sql(q).df()
    finally:
        con.close()
    return df, len(df) > max_rows


def manifest():
    """Every data file the app reads: what it is, where it came from, what it covers, when it was fetched."""
    from datetime import datetime
    load = data._zone_hours(ZONE)
    wx, px = pd.read_parquet(WEATHER_FILE), pd.read_parquet(PRICE_FILE)
    fetched = lambda path: datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    share_file = data.ROOT / "data" / "residential_share.json"
    return [
        {"data": "Hourly zone load", "status": "Real", "source": "EIA-930, by sub-region", "file": data.ZONE_FILE.name,
         "covers": f"{load.est.min():%Y-%m-%d} to {load.est.max():%Y-%m-%d}, {len(load):,} hours for this zone (83 zones in the file)", "fetched": fetched(data.ZONE_FILE)},
        {"data": "Hourly temperature", "status": "Real (ERA5 fills gaps)", "source": "NOAA ISD, Reagan National; ERA5 via Open-Meteo",
         "file": WEATHER_FILE.name, "covers": f"{wx.utc.min():%Y-%m-%d} to {wx.utc.max():%Y-%m-%d}; {int(wx.temp_c.notna().sum()):,} station hours, "
                                               f"{int(wx.temp_c.isna().sum()):,} from ERA5", "fetched": fetched(WEATHER_FILE)},
        {"data": "Daily power and gas prices", "status": "Real, daily", "source": "EIA: PJM West on-peak (ICE), Henry Hub", "file": PRICE_FILE.name,
         "covers": f"{px.date.min()} to {px.date.max()}, {len(px):,} trading days", "fetched": fetched(PRICE_FILE)},
        {"data": "Homes' share of zone load", "status": "Real", "source": "EIA-861 2024, Pepco + SMECO", "file": share_file.name,
         "covers": f"{homes.RES_SHARE['share']:.1%} of sales; {homes.RES_SHARE['residential_customers']:,} residential customers", "fetched": fetched(share_file)},
        {"data": "PJM's peak-hour figures", "status": "Real, used for checking only", "source": "PJM, Summer 2025 Coincident Peaks", "file": "reference.json",
         "covers": "the zone's load at PJM's five 2025 peak hours", "fetched": fetched(data.ROOT / "data" / "reference.json")},
        {"data": "Weather-driven load, home load by device", "status": "Modeled", "source": "fitted in code (homes.py)", "file": "-",
         "covers": "all four weather years", "fetched": "built on each run"},
        {"data": "What homes can turn down", "status": "Simulated, or your own file", "source": "homes.py, or a home program's upload", "file": "-",
         "covers": "by device, month and hour", "fetched": "built on each run"},
    ]
