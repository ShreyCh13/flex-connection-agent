"""
engine.py - the hour-by-hour mechanics of the flexible connection for one year (365 days x 24 hours).

  1. Over the limit   zone + data center - limit; the site cuts at most its own load
  2. Homes            up to N hours a day, the hours where calling them saves the most money. Chosen on a day-ahead
                      forecast of zone load: perfect when the forecast error is 0, otherwise the expected saving over
                      the error (the day-to-day side: homes must be scheduled before the day is known)
  3. Settle           on actual load: what is left for the data center = cut - what homes covered
  4. Cover            the cheaper of onsite backup (up to its MW, and any yearly hour cap) and pausing compute
"""
import numpy as np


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
