"""
recheck.py - a second, deliberately plain calculation of the headline numbers, written apart from the engine: a loop
over days and hours in plain Python, from the hourly zone load and home flexibility. It runs after every project
change and logs whether it agrees with the engine (within 0.5%). Nobody sees it unless they look behind the scenes.
"""
from engine import calculate, database

TOLERANCE = 0.005


def recheck(pid, weather_year=None):
    r = calculate.run(pid)
    a = r["a"]
    y = weather_year or calculate.picks(r["summary"])["typical"]
    i = r["years"].index(y)
    zone, flex = r["cols"]["zone_mw"][i].tolist(), r["cols"]["flex_mw"][i].tolist()
    site, limit = r["cols"]["dc_mw"][i].tolist(), r["limit"]
    backup_cap = max(map(max, site)) if a.get("backup_mw") in (None, "") else a["backup_mw"]
    mine = {"cut_hours": 0, "cut_mwh": 0.0, "homes_mwh": 0.0, "backup_mwh": 0.0, "paused_mwh": 0.0, "cost": 0.0}
    for day in range(365):
        need = [min(max(zone[day][h] + site[day][h] - limit, 0.0), site[day][h]) for h in range(24)]
        called = sorted((h for h in range(24) if need[h] > 0), key=lambda h: -need[h])[:int(a["home_hours"])]
        for h in range(24):
            if need[h] <= 0:
                continue
            homes = min(need[h], flex[day][h]) if h in called else 0.0
            rest = need[h] - homes
            backup = min(rest, backup_cap) if a["backup_cost"] < a["pause_cost"] else 0.0
            mine["cut_hours"] += 1
            mine["cut_mwh"] += need[h]
            mine["homes_mwh"] += homes
            mine["backup_mwh"] += backup
            mine["paused_mwh"] += rest - backup
            mine["cost"] += homes * a["home_cost"] + backup * a["backup_cost"] + (rest - backup) * a["pause_cost"]
    s = r["summary"].set_index("weather_year").loc[y]
    theirs = {**{k: float(s[k]) for k in mine if k != "cost"}, "cost": float(s.cost_year)}
    off = {k: (round(mine[k], 1), round(theirs[k], 1)) for k in mine
           if abs(mine[k] - theirs[k]) > max(1.0, TOLERANCE * abs(theirs[k]))}
    ok = not off
    database.log("recheck", f"{'Agrees' if ok else 'DISAGREES'} with the engine for weather year {y}"
              + ("" if ok else f": {off}"), pid, ok=ok, weather_year=y, recheck=mine, engine=theirs)
    return {"ok": ok, "weather_year": y, "differences": off}
