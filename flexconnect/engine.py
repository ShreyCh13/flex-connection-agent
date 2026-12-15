"""
engine.py - the hourly calculation for one site. Parameters in (from inputs.resolve), numbers out.

For each real weather year and each year of the wait (365 days x 24 hours):
  1. Over the limit   zone + data center - limit; the site cuts at most its own load
  2. Homes            up to N hours a day, chosen on the forecast where calling them saves the most money
  3. Settle           on actual load: what is left for the data center = cut - homes
  4. Cover            the cheaper of backup (up to its MW and any hour cap) and pausing compute
Results are averaged into an expected year; P90 across years gives a bad year.
"""
import json
from functools import lru_cache

import numpy as np
import pandas as pd

from . import data


def _forecast(actual, mape_pct, rng):
    """Forecast = actual x (1 + error): a daily bias plus an hourly wiggle, sized so the mean miss ~ mape_pct."""
    if mape_pct <= 0:
        return actual.copy()
    sig = mape_pct / 100 / 0.798
    bias = rng.normal(0, 0.7 * sig, (365, 1))
    wiggle = np.zeros((365, 24))
    wiggle[:, 0] = rng.normal(0, 0.7 * sig, 365)
    for h in range(1, 24):
        wiggle[:, h] = 0.8 * wiggle[:, h - 1] + rng.normal(0, 0.7 * sig * 0.6, 365)
    return actual * (1 + bias + wiggle)


def _dc_cut_after_homes(over, homes, dc, rule):
    """MW the data center still has to cut once homes turn down `homes` MW."""
    if rule == "brief":        # every home MW is one data center MW not cut
        return np.clip(np.minimum(over, dc) - homes, 0, None)
    return np.minimum(np.clip(over - homes, 0, None), dc)   # "physical": homes lower the zone itself


def run_year(zone, fcst, p, flex):
    """All hourly MW for one year. Returns a dict of 365 x 24 arrays."""
    dc, rule, limit = p["dc_mw"], p["homes_rule"], p["limit_mw"]
    over = np.clip(zone + dc - limit, 0, None)
    cut = np.minimum(over, dc)
    flex_tot = sum(flex.values())

    alt_cost = min(p["backup_cost"], p["pause_cost"]) if p["backup_mw"] > 0 else p["pause_cost"]
    homes = np.zeros_like(zone)
    if p["home_hours_per_day"] > 0 and flex_tot.max() > 0:
        f_over = np.clip(fcst + dc - limit, 0, None)
        sig = p["fcst_mape_pct"] / 100 / 0.798
        need = np.minimum(f_over, dc) if rule == "brief" else f_over
        call = np.minimum(flex_tot, need) if sig == 0 else flex_tot      # unsure of the MW: call all enrolled
        z, w = np.polynomial.hermite_e.hermegauss(9 if sig else 1)       # expected saving over the forecast error
        saved = 0
        for zi, wi in zip(z, w / w.sum()):
            o = np.clip(fcst * (1 - sig * zi) + dc - limit, 0, None)
            saved = saved + wi * (np.minimum(o, dc) - _dc_cut_after_homes(o, call, dc, rule))
        value = saved * alt_cost - call * p["home_cost"]                  # $ saved by calling homes this hour
        top = np.argsort(-value, axis=1)[:, : int(p["home_hours_per_day"])]
        chosen = np.zeros_like(zone, bool)
        np.put_along_axis(chosen, top, True, axis=1)
        homes = np.where(chosen & (value > 0), call, 0.0)

    left = _dc_cut_after_homes(over, homes, dc, rule)
    backup = np.minimum(left, p["backup_mw"]) if p["backup_cost"] <= p["pause_cost"] else np.zeros_like(left)
    cap = p["permit_hours"]                                            # backup may run only this many hours a year
    if cap is not None and (backup > 0).sum() > cap:                    # keep backup for the biggest hours
        flat = backup.ravel().copy()
        used = np.flatnonzero(flat > 0)
        flat[used[np.argsort(flat[used])][: len(used) - int(cap)]] = 0
        backup = flat.reshape(backup.shape)
    return {"over": over, "cut": cut, "zone_over": np.clip(zone - limit, 0, None), "homes": homes,
            "homes_useful": cut - left, "left": left, "backup": backup, "pause": left - backup}


def _longest_run(mask):
    """Longest stretch of consecutive True values (hours in a row, or days in a row)."""
    m = np.diff(np.concatenate([[0], mask.astype(int), [0]]))
    starts, ends = np.flatnonzero(m == 1), np.flatnonzero(m == -1)
    return int((ends - starts).max()) if len(starts) else 0


def totals(r, p):
    mwh, hrs = lambda a: float(a.sum()), lambda a: int((a > 1e-6).sum())
    t = {"cut_hours": hrs(r["cut"]), "cut_mwh": mwh(r["cut"]), "cut_days": int((r["cut"].sum(1) > 0).sum()),
         "max_cut_mw": float(r["cut"].max()), "zone_over_hours": hrs(r["zone_over"]),
         "homes_called_mwh": mwh(r["homes"]), "homes_useful_mwh": mwh(r["homes_useful"]), "homes_hours": hrs(r["homes"]),
         "left_mwh": mwh(r["left"]), "left_hours": hrs(r["left"]), "backup_mwh": mwh(r["backup"]),
         "backup_hours": hrs(r["backup"]), "pause_mwh": mwh(r["pause"]),
         "cost_homes": mwh(r["homes"]) * p["home_cost"], "cost_backup": mwh(r["backup"]) * p["backup_cost"],
         "cost_pause": mwh(r["pause"]) * p["pause_cost"]}
    t["cost_total"] = t["cost_homes"] + t["cost_backup"] + t["cost_pause"]
    t["longest_event_h"] = _longest_run(r["cut"].ravel() > 1e-6)          # hours in a row the site must cut
    t["longest_day_run"] = _longest_run(r["cut"].sum(1) > 1e-6)           # cut days in a row
    t["grid_energy_kept_pct"] = 100 * (1 - t["left_mwh"] / (p["dc_mw"] * 8760))
    return t


def flex_for(p):
    return data.home_flex(p["home_flex_peak_mw"], p.get("home_flex_file"))


def zone_year(p, weather_year, wait_year=1):
    return data.weather_case(p["zone"], weather_year) * (1 + p["growth_pct"] / 100) ** (wait_year - 1)


@lru_cache(maxsize=128)
def _simulate(key):
    p = json.loads(key)
    flex = flex_for(p)
    rng = np.random.default_rng(7)
    draws = 20 if p["fcst_mape_pct"] > 0 else 1
    rows, hourly, n = [], {}, 0
    for wy in p["weather_years"]:
        for k in range(1, int(p["wait_years"]) + 1):
            zone = zone_year(p, wy, k)
            for s in range(draws):
                r = run_year(zone, _forecast(zone, p["fcst_mape_pct"], rng), p, flex)
                rows.append({"weather_year": wy, "wait_year": k, "sim": s, **totals(r, p)})
                for name in ("cut", "homes_useful", "backup", "pause"):
                    hourly[name] = hourly.get(name, 0) + r[name]
                hourly["cut_flag"] = hourly.get("cut_flag", 0) + (r["cut"] > 0)
                share = r["homes_useful"] / np.where(sum(flex.values()) > 0, sum(flex.values()), 1)
                for d in data.DEVICES:
                    hourly[d] = hourly.get(d, 0) + share * flex[d]
                n += 1
    return pd.DataFrame(rows), {k: v / n for k, v in hourly.items()}


def simulate(p):
    """Every (weather year x wait year x forecast draw) run, and the average year hour by hour."""
    return _simulate(json.dumps(p, sort_keys=True, default=str))


def by_period(arr, by, digits=0):
    """Sum a 365 x 24 array by calendar month or by hour of day (EST hour-ending)."""
    if by == "month":
        names = pd.date_range("2025-01-01", periods=12, freq="MS").strftime("%b")
        vals = {names[i]: round(float(arr[data.MONTH_OF_DAY == i].sum()), digits) for i in range(12)}
    else:
        vals = {h + 1: round(float(arr[:, h].sum()), digits) for h in range(24)}
    return {k: v for k, v in vals.items() if v}


def forecast_for_day(p, weather_year):
    return _forecast(zone_year(p, weather_year), p["fcst_mape_pct"], np.random.default_rng(7))
