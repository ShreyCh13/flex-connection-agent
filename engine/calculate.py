"""
calculate.py - a project's inputs -> its hourly table for every weather year, and the numbers people read.

  1 calendar     the latest full year of zone load, local standard time, 365 days x 24 hours
  2 weather fit  zone load against temperature, hour by hour: cooling above 65°F, heating below 55°F
  3 weather yrs  each of 51 years of real weather on today's grid: zone load = fit(that year's weather) + the latest
                 year's hour-to-hour noise. The latest weather year reproduces the real metered load exactly.
  4 homes        home load by device (modeled from the fit, or an uploaded profile); what homes can turn down =
                 device load x its flexible share x enrolled homes
  5 the rules    cut = zone + site - limit; homes take up to N hours a day; backup if cheaper; pausing the rest
  6 numbers      per weather year; typical (middle), 1-in-10 bad, worst; NPV over the wait with load growth
  7 stress       weather worse than any year on record: hotter or longer heat waves, more growth, a lower limit

Arrays are weather years x days x hours, so all 51 years run at once (well under a second).
"""
import json
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import dictionary, database

WEATHER_HOME_SHARE = 0.55     # homes' share of heating and cooling load (assumed; larger than their share of the rest)
WATER_SHARE, EV_SHARE = 0.13, 0.02    # of homes' non-weather energy (EIA RECS: water heating ~13%; EVs ~2% today)
SHAPE = {"water": [.6, .5, .5, .5, .6, .9, 1.5, 1.9, 1.7, 1.3, 1.0, .9, .8, .8, .8, .9, 1.0, 1.3, 1.6, 1.7, 1.5, 1.2, .9, .7],
         "ev": [1.9, 1.6, 1.2, .9, .6, .4, .3, .3, .3, .3, .3, .3, .3, .4, .5, .6, .8, 1.1, 1.5, 1.9, 2.3, 2.6, 2.6, 2.3]}


def inputs(p, changes=None):
    given = {**p.get("inputs", {}), **(changes or {})}           # a blank input means its default
    a = {**dictionary.DEFAULTS, **{k: v for k, v in given.items() if v not in (None, "") or dictionary.DEFAULTS.get(k) is None}}
    return {k: (float(v) if isinstance(v, (int, float)) and k in dictionary.INPUTS else v) for k, v in a.items()}


def _offset(tz):
    return ZoneInfo(tz).utcoffset(datetime(2025, 1, 15)).total_seconds() / 3600


def calendar(year):
    """Hour-ending times of one year, Feb 29 dropped: 8,760 hours."""
    idx = pd.date_range(f"{year}-01-01 01:00", f"{year + 1}-01-01 00:00", freq="h")
    beg = idx - pd.Timedelta(hours=1)
    return idx[~((beg.month == 2) & (beg.day == 29))]


def _grids(df, col, off):
    """A UTC series -> {year: 365 x 24 grid in local standard time} for years at least 95% covered (gaps filled)."""
    s = df.set_index(df.utc + pd.Timedelta(hours=off))[col]
    s = s[~s.index.duplicated()].sort_index()
    out = {}
    for y in range(s.index.min().year, s.index.max().year + 1):
        g = s.reindex(calendar(y))
        if g.notna().mean() > 0.95:
            out[y] = g.interpolate(limit_direction="both").to_numpy(np.float32).reshape(365, 24)
    return out


def _on_calendar(df, col, off, cal):
    """An uploaded hourly series (any year) -> the latest year's 365 x 24 calendar, matched by month, day and hour."""
    t = df.utc + pd.Timedelta(hours=off)
    s = df[col].groupby([t.dt.month, t.dt.day, t.dt.hour]).mean()
    keys = pd.MultiIndex.from_arrays([cal.month, cal.day, cal.hour])
    return s.reindex(keys).ffill().bfill().to_numpy(np.float32).reshape(365, 24)


def _stamp(pid):
    return json.dumps(sorted((k, v["updated"]) for k, v in database.file_list(pid).items()))


@lru_cache(maxsize=8)
def _prepared(pid, stamp):
    """Everything that depends only on the project's data, not its inputs: the calendar, the weather fit, 51 years."""
    p, files = database.project(pid), database.file_list(pid)
    off = _offset(p.get("tz", "America/New_York"))
    Lg = _grids(database.get_file(pid, "zone_load"), "zone_mw", off)
    Tg = _grids(database.get_file(pid, "temperature"), "temp_f", off)
    years_load = [y for y in sorted(Lg) if y in Tg]
    if not years_load:
        raise ValueError("zone load and temperature need at least one full year in common")
    ref, wyears = years_load[-1], sorted(Tg)
    T = np.stack([Tg[y] for y in wyears])                                                  # weather years x 365 x 24
    L = np.stack([Lg[y] for y in years_load])
    cal = calendar(ref)
    weekend = (cal - pd.Timedelta(hours=1)).dayofweek.to_numpy().reshape(365, 24) >= 5

    # fit: load = by hour + by hour x cooling degrees + by hour x heating degrees + daily mean terms + weekend + year
    Tl = np.stack([T[wyears.index(y)] for y in years_load])
    feats = lambda t: (np.maximum(t - 65, 0), np.maximum(55 - t, 0),                     # noqa: E731
                       np.repeat(np.maximum(t.mean(-1, keepdims=True) - 65, 0), 24, -1),
                       np.repeat(np.maximum(55 - t.mean(-1, keepdims=True), 0), 24, -1))
    cdd, hdd, cddd, hddd = feats(Tl)
    n, H = Tl.shape[0], np.tile(np.arange(24), (Tl.shape[0], 365, 1))
    X = np.zeros((n * 8760, 72 + 3 + n - 1), np.float32)
    rows = np.arange(n * 8760)
    X[rows, H.ravel()] = 1
    X[rows, 24 + H.ravel()] = cdd.ravel()
    X[rows, 48 + H.ravel()] = hdd.ravel()
    X[:, 72], X[:, 73], X[:, 74] = cddd.ravel(), hddd.ravel(), np.tile(weekend, (n, 1, 1)).ravel()
    for i in range(1, n):
        X[i * 8760:(i + 1) * 8760, 74 + i] = 1
    beta = np.linalg.lstsq(X, L.ravel(), rcond=None)[0]
    fitted = X @ beta
    r2 = 1 - ((L.ravel() - fitted) ** 2).sum() / ((L.ravel() - L.mean()) ** 2).sum()
    year_ref = beta[74 + n - 1] if n > 1 else 0.0

    def parts(t):
        c, h, cd, hd = feats(t)
        hr = np.arange(24)
        cool = np.maximum(beta[24 + hr] * c + beta[72] * cd, 0)
        heat = np.maximum(beta[48 + hr] * h + beta[73] * hd, 0)
        return cool, heat, beta[hr] + beta[74] * weekend + year_ref + (beta[24 + hr] * c + beta[72] * cd - cool) + \
            (beta[48 + hr] * h + beta[73] * hd - heat)

    cool_r, heat_r, base_r = parts(T[wyears.index(ref)])
    noise = L[-1] - (cool_r + heat_r + base_r)                     # the latest year's hour-to-hour noise
    homes = database.get_file(pid, "homes") if "homes" in files else None
    site = _on_calendar(database.get_file(pid, "site_load"), "mw", off, cal) if "site_load" in files else None
    price = _on_calendar(database.get_file(pid, "grid_price"), "usd_mwh", off, cal) if "grid_price" in files else None
    return dict(site=site, price=price, p=p, off=off, ref=ref, wyears=wyears, T=T, parts=parts, noise=noise, weekend=weekend,
                peak=float(L[-1].max()), r2=float(r2), load_years=years_load, homes=homes, cal=cal,
                L_ref=L[-1], hot=float(np.quantile(T.max(-1), .975)), cold=float(np.quantile(T.min(-1), .025)))


def events(T, hot, cold):
    """Heat waves and cold snaps: 3+ days in a row past the hot (cold) threshold. Returns per hour: 0, 1 heat, 2 cold."""
    out = np.zeros(T.shape[:2], np.int8)
    for code, flag in ((1, T.max(-1) >= hot), (2, T.min(-1) <= cold)):
        for y in range(T.shape[0]):
            run = 0
            for d in range(366):
                if d < 365 and flag[y, d]:
                    run += 1
                    continue
                if run >= 3:
                    out[y, d - run:d] = code
                run = 0
    return np.repeat(out[:, :, None], 24, -1)


def stress_weather(T, ev, hotter_f=0.0, longer_days=0):
    """Make every heat wave hotter by hotter_f and longer by longer_days (its hottest day repeated after it ends)."""
    T = T.copy()
    heat = ev[:, :, 0] == 1
    T[heat] += hotter_f
    if longer_days:
        for y, d in zip(*np.where(heat[:, :-1] & ~heat[:, 1:])):
            start = d
            while start > 0 and heat[y, start - 1]:
                start -= 1
            peak = T[y, start:d + 1].max(-1).argmax() + start
            T[y, d + 1:d + 1 + longer_days] = T[y, peak]
    return T


def run(pid, changes=None, hotter_f=0.0, longer_days=0, growth_years=0):
    return _run(pid, database.project(pid)["updated"], json.dumps(changes or {}, sort_keys=True), hotter_f, longer_days,
                growth_years)


@lru_cache(maxsize=16)
def _run(pid, stamp, changes, hotter_f, longer_days, growth_years):
    P = _prepared(pid, _stamp(pid))
    p = database.project(pid)                                  # today's inputs; P only holds what depends on the data
    a = inputs(p, json.loads(changes))
    ev = events(P["T"], P["hot"], P["cold"])
    T = stress_weather(P["T"], ev, hotter_f, longer_days) if (hotter_f or longer_days) else P["T"]
    if hotter_f or longer_days:
        ev = np.maximum(ev, events(T, P["hot"], P["cold"]))
    cool, heat, base = P["parts"](T)
    zone = (cool + heat + base + P["noise"]) * (1 + a["growth_pct"] / 100) ** growth_years

    # homes, by device
    share = a["res_share_pct"] / 100
    ref = P["wyears"].index(P["ref"])
    cw = WEATHER_HOME_SHARE * (cool + heat)
    sb = np.clip((share * zone[ref].sum() - cw[ref].sum()) / (zone[ref] - cool[ref] - heat[ref]).sum(), 0, 1)
    if P["homes"] is not None:                                     # uploaded: each device's share of zone load by month x hour
        h = P["homes"]
        z = pd.Series(P["L_ref"].ravel(), index=P["cal"])
        joined = h.set_index(h.utc + pd.Timedelta(hours=P["off"])).drop(columns="utc").join(z.rename("z"), how="inner")
        cols = [c for c in h.columns if c != "utc"]
        if joined.empty:
            raise ValueError("the uploaded home loads don't overlap the zone load's latest year")
        prof = joined[cols].div(joined.z, axis=0).groupby([joined.index.month, joined.index.hour]).mean()
        mh = pd.MultiIndex.from_arrays([P["cal"].month, P["cal"].hour])
        dev = {c: zone * prof[c].reindex(mh).ffill().bfill().to_numpy(np.float32).reshape(365, 24) for c in cols}
    else:
        b = sb * (zone - cool - heat)
        hr = np.arange(24)
        water = WATER_SHARE * b * np.array(SHAPE["water"])[hr] / np.mean(SHAPE["water"])
        evc = EV_SHARE * b * np.array(SHAPE["ev"])[hr] / np.mean(SHAPE["ev"])
        dev = {"cooling": WEATHER_HOME_SHARE * cool, "heating": WEATHER_HOME_SHARE * heat, "water": water, "ev": evc,
               "other": np.maximum(b - water - evc, 0)}
    shares = {**{k: v[1] for k, v in dictionary.DEVICES.items()}, **p.get("devices", {})}
    flexible = sum(dev[d] * shares.get(d, 0.0) for d in dev)
    enrolled = a["home_cap_mw"] / max(float(flexible[ref].max()), 1e-6)
    flex = flexible * enrolled
    res = sum(dev.values())

    # the rules. Site load: flat, or an uploaded hourly shape scaled so its peak is the site size.
    dc = np.full((365, 24), a["dc_mw"], np.float32) if P["site"] is None else P["site"] * (a["dc_mw"] / P["site"].max())
    limit = a["limit_mw"] if a.get("limit_mw") not in (None, "") else P["peak"] - a["headroom_mw"]
    cut = np.clip(zone + dc - limit, 0, dc)
    rank = np.argsort(np.argsort(-cut, -1, kind="stable"), -1)
    homes = np.where((rank < a["home_hours"]) & (cut > 0), np.minimum(cut, flex), 0)
    left = cut - homes
    backup_mw = dc.max() if a.get("backup_mw") in (None, "") else a["backup_mw"]
    backup = np.minimum(left, backup_mw) if a["backup_cost"] < a["pause_cost"] else np.zeros_like(left)
    paused = left - backup
    rel = zone / P["L_ref"].mean()                                 # grid price: uploaded, or rising with zone load
    price = np.broadcast_to(P["price"], zone.shape) if P["price"] is not None else \
        a["grid_price"] * rel ** 2 / float((rel[ref] ** 2).mean())
    cols = {"zone_mw": zone, "temp_f": T, "event": ev, "res_pct": 100 * res / zone,
            **{f"res_{d}_mw": v for d, v in dev.items()}, "flex_mw": flex, "dc_mw": np.broadcast_to(dc, zone.shape),
            "limit_mw": np.full_like(zone, limit), "cut_mw": cut, "grid_fits_mw": dc - cut, "grid_homes_mw": homes,
            "backup_mw": backup, "paused_mw": paused, "grid_price": price, "cost_homes": a["home_cost"] * homes,
            "cost_backup": a["backup_cost"] * backup, "cost_paused": a["pause_cost"] * paused,
            "grid_bill": price * (dc - backup - paused)}
    light = bool(hotter_f or longer_days or growth_years)          # stress and growth runs keep only their numbers
    return {"cols": None if light else {k: v.astype(np.float32) for k, v in cols.items()}, "a": a, "limit": float(limit),
            "years": P["wyears"], "ref": P["ref"], "enrolled_share": float(enrolled), "devices": list(dev),
            "fit_r2": P["r2"], "hot_f": P["hot"], "cold_f": P["cold"], "cal": P["cal"], "load_years": P["load_years"],
            "summary": _summary(cols, P["wyears"], a)}


def _summary(c, years, a):
    s = lambda k: c[k].sum((1, 2))                                                       # noqa: E731
    cut_h = (c["cut_mw"] > 0).sum((1, 2))
    df = pd.DataFrame({"weather_year": years, "cut_hours": cut_h, "cut_mwh": s("cut_mw"), "homes_mwh": s("grid_homes_mw"),
                       "left_mwh": s("backup_mw") + s("paused_mw"), "backup_mwh": s("backup_mw"),
                       "paused_mwh": s("paused_mw"), "cost_homes": s("cost_homes"), "cost_backup": s("cost_backup"),
                       "cost_paused": s("cost_paused"), "grid_bill": s("grid_bill"),
                       "event_cut_hours": ((c["cut_mw"] > 0) & (c["event"] > 0)).sum((1, 2)),
                       "cut_days": (c["cut_mw"].max(-1) > 0).sum(-1), "peak_cut_mw": c["cut_mw"].max((1, 2)),
                       "heat_wave_days": (c["event"][:, :, 0] == 1).sum(-1),
                       "cold_snap_days": (c["event"][:, :, 0] == 2).sum(-1)})
    df["cost_year"] = df.cost_homes + df.cost_backup + df.cost_paused
    df["mwh_run"] = s("dc_mw") - df.paused_mwh
    return df.round(1)


def picks(summary):
    """Typical (the middle year by hours cut), 1-in-10 bad, and worst."""
    s = summary.sort_values(["cut_hours", "cost_year"]).reset_index(drop=True)
    at = lambda q: int(s.weather_year[min(len(s) - 1, int(round(q * (len(s) - 1))))])           # noqa: E731
    return {"typical": at(.5), "1-in-10 bad": at(.9), "worst": int(s.weather_year.iloc[-1])}


def npv(pid, changes=None, growth_years=0, **stress):
    """Value of connecting now vs waiting, per weather year: margin on MWh run minus homes and backup, each wait year at
    that year's load, discounted. Waiting earns nothing until the upgrade."""
    a = inputs(database.project(pid), changes)
    total = 0
    for y in range(int(a["wait_years"])):
        s = run(pid, changes, growth_years=growth_years + y, **stress)["summary"]
        total = total + (a["pause_cost"] * s.mwh_run - s.cost_homes - s.cost_backup) / (1 + a["discount_rate_pct"] / 100) ** (y + 1)
    return pd.Series(total.to_numpy(), index=s.weather_year, name="npv")


def headline(pid, changes=None, **stress):
    """The numbers on a card and at the top of a project: typical, with the range across weather years."""
    r = run(pid, changes, **stress)
    s, v = r["summary"], npv(pid, changes, **stress)
    pk = picks(s)
    t = s.set_index("weather_year").loc[pk["typical"]]
    rng = lambda col: [float(s[col].min()), float(s[col].max())]                         # noqa: E731
    return {"weather_years": f"{r['years'][0]}-{r['years'][-1]} ({len(r['years'])} years)", "picks": pk,
            "limit_mw": round(r["limit"]), "typical": {k: float(t[k]) for k in ("cut_hours", "cut_mwh", "homes_mwh",
                                                                               "left_mwh", "backup_mwh", "paused_mwh",
                                                                               "cost_year", "cut_days", "peak_cut_mw")},
            "range": {k: rng(k) for k in ("cut_hours", "cut_mwh", "homes_mwh", "left_mwh", "cost_year")},
            "npv": {"typical": float(v.loc[pk["typical"]]), "range": [float(v.min()), float(v.max())]},
            "event_share_pct": round(100 * s.event_cut_hours.sum() / max(s.cut_hours.sum(), 1), 1)}


def table(r, years=None):
    """The hourly table as rows, for some weather years (default: all)."""
    idx = [r["years"].index(y) for y in (years or r["years"])]
    df = pd.DataFrame({k: v[idx].ravel() for k, v in r["cols"].items()})
    df.insert(0, "weather_year", np.repeat([r["years"][i] for i in idx], 8760))
    df.insert(0, "time", np.tile(r["cal"], len(idx)))
    df["event"] = df.event.map({0: "", 1: "heat wave", 2: "cold snap"})
    return df
