"""
projects.py - making and changing projects. A project = a zone + a site + inputs, each input carrying where it came
from (fetched, uploaded, researched, assumed, or the case), plus its home devices and notes.
"""
import pandas as pd

from . import REFERENCE, database, dictionary, fetchers

CASE = "the case"
CASE_INPUTS = ("dc_mw", "headroom_mw", "wait_years", "home_cap_mw", "home_hours", "home_cost", "backup_cost", "pause_cost")


def create(name, place, zone=None, dc_mw=200, load=None, notes=""):
    """Fetch what can be fetched; assume the rest. `load`: an uploaded zone load (utc, zone_mw) instead of EIA-930."""
    g = fetchers.geocode(place)
    p = database.save_project({"name": name, "zone": zone or "uploaded", "zone_name": fetchers.zone_name(zone) if zone else
                            "Uploaded zone", **g, "inputs": {"dc_mw": dc_mw}, "devices": {}, "notes": [],
                            "sources": {k: {"how": "assumed", "note": "default"} for k in dictionary.INPUTS}})
    pid = p["id"]
    load = fetchers.zone_load(zone, pid) if load is None else load
    database.put_file(pid, "zone_load", load, how="fetched" if zone else "uploaded",
                   note="EIA-930 hourly demand" if zone else "uploaded by the user")
    database.put_file(pid, "temperature", fetchers.temperature(g["lat"], g["lon"], pid), how="fetched",
                   note="ERA5 reanalysis via Open-Meteo, 1975-2025")
    p["sources"].update({k: {"how": "case", "note": CASE} for k in CASE_INPUTS})
    if dc_mw != dictionary.DEFAULTS["dc_mw"]:
        p["sources"]["dc_mw"] = {"how": "entered", "note": "entered at setup"}
    if notes:
        p["notes"].append({"text": notes, "time": database.now()})
    return database.save_project(p)


def set_inputs(pid, changes, how="entered", note=""):
    p = database.project(pid)
    for k, v in changes.items():
        if k not in dictionary.INPUTS:
            raise KeyError(f"unknown input '{k}'. Inputs: {', '.join(dictionary.INPUTS)}")
        p["inputs"][k] = None if v in ("", None) else float(v)
        p["sources"][k] = {"how": how, "note": note}
    return database.save_project(p)


def reset_inputs(pid, keys):
    """Back to the default (the case's value where it has one)."""
    p = database.project(pid)
    for k in keys:
        p["inputs"].pop(k, None)
        p["sources"][k] = {"how": "case" if k in CASE_INPUTS else "assumed", "note": CASE if k in CASE_INPUTS else "default"}
    return database.save_project(p)


def set_devices(pid, shares):
    p = database.project(pid)
    for k, v in shares.items():
        if not 0 <= float(v) <= 1:
            raise ValueError(f"flexible share for {k} must be between 0 and 1")
        p["devices"][k] = float(v)
    return database.save_project(p)


def add_note(pid, text):
    p = database.project(pid)
    p["notes"].append({"text": text, "time": database.now()})
    return database.save_project(p)


def put_homes(pid, df, mapping, shares, note):
    """Uploaded home loads: columns renamed to device keys through `mapping` {uploaded column: device}; new devices
    get their flexible share from `shares`."""
    keep = {c: d for c, d in mapping.items() if d}
    out = df[["utc", *keep]].rename(columns=keep).T.groupby(level=0).sum().T
    out["utc"] = df["utc"]
    database.put_file(pid, "homes", out[["utc", *sorted(set(keep.values()))]], how="uploaded", note=note,
                   mapping=keep)
    set_devices(pid, {d: shares.get(d, dictionary.DEVICES.get(d, (0, 0.0))[1]) for d in set(keep.values())})
    p = database.project(pid)
    p["sources"]["res_share_pct"] = {"how": "uploaded", "note": note}
    return database.save_project(p)


def seed():
    """Two projects on the same pipeline: the case (Pepco) and a second zone, to show a new zone just plugs in."""
    if database.projects():
        return
    pep = create("Pepco 200 MW (the case)", "Washington, District of Columbia", "PJM-PEP",
                 notes="The case: limit = 2025 peak minus 350 MW; homes up to 4 hours a day.")
    prices = pd.read_parquet(REFERENCE / "prices_daily.parquet")
    avg = float(prices[pd.to_datetime(prices.date).dt.year == 2025].power_usd_mwh.mean())
    set_inputs(pep["id"], {"res_share_pct": 33.75}, "fetched", "EIA-861 2024: Pepco residential sales / all sales")
    set_inputs(pep["id"], {"grid_price": round(avg, 1)}, "fetched", "EIA: PJM West hub, 2025 average of daily prices")
    create("Dallas-Fort Worth 200 MW", "Dallas, Texas", "ERCO-NCEN",
           notes="Same rules on an ERCOT zone: summer-peaking and much larger than Pepco.")
