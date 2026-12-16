"""
projects.py - making and changing projects. A project = a zone + a site + inputs, each input carrying where it came
from (fetched, uploaded, researched, entered, assumed, or the case), plus its home devices and notes.

Three safety rails on every change:
  checked    inputs must sit in their allowed range (dictionary.RANGES; the limit against the zone's own peak)
  recorded   the project as it was is kept in its history, so any change can be undone (undo)
  proposed   changes from the AI (the analyst, the research agent) wait as proposals until a person applies them,
             possibly after editing them, or discards them. After applying, the app checks the change is in use.
"""
import copy
import uuid

import pandas as pd

from . import REFERENCE, database, dictionary, fetchers, parser

CASE = "the case"
CASE_INPUTS = ("dc_mw", "headroom_mw", "wait_years", "home_cap_mw", "home_hours", "home_cost", "backup_cost", "pause_cost")
KEPT = ("inputs", "sources", "devices", "notes", "zone", "zone_name", "place", "lat", "lon", "tz")
HISTORY = 15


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
                      note=f"ERA5 reanalysis for {g['place']}, 1975-2025")
    p["sources"].update({k: {"how": "case", "note": CASE} for k in CASE_INPUTS})
    if dc_mw != dictionary.DEFAULTS["dc_mw"]:
        p["sources"]["dc_mw"] = {"how": "entered", "note": "entered at setup"}
    if notes:
        p["notes"].append({"text": notes, "time": database.now()})
    return database.save_project(p)


def delete(pid):
    database.delete_project(pid)                          # the project and all its files, history included


# ---- history and undo ------------------------------------------------------------------------------------------------
def _remember(p, what, file=None):
    """Keep the project as it is now (and a copy of `file`, if a change replaces it) so it can be undone."""
    e = {"id": uuid.uuid4().hex[:6], "time": database.now(), "what": what,
         "before": copy.deepcopy({k: p.get(k) for k in KEPT}), "file": file}
    if file and (df := database.get_file(p["id"], file)) is not None:
        meta = database.file_list(p["id"])[file]
        database.put_file(p["id"], f"{file}@{e['id']}", df, how=meta.get("how"), note=meta.get("note", ""))
        e["had_file"] = True
    p.setdefault("history", []).append(e)
    for old in p["history"][:-HISTORY]:                   # keep the last 15
        if old.get("file"):
            database.delete_file(p["id"], f"{old['file']}@{old['id']}")
    p["history"] = p["history"][-HISTORY:]


def undo(pid):
    """Put back the project as it was before its last change. Returns what was undone, or None."""
    p = database.project(pid)
    if not p.get("history"):
        return None
    e = p["history"].pop()
    p.update(copy.deepcopy(e["before"]))
    if e.get("file"):
        backup = f"{e['file']}@{e['id']}"
        if e.get("had_file"):
            meta = database.file_list(pid)[backup]
            database.put_file(pid, e["file"], database.get_file(pid, backup), how=meta.get("how"), note=meta.get("note", ""))
            database.delete_file(pid, backup)
        else:
            database.delete_file(pid, e["file"])
    database.save_project(p)
    return e["what"]


# ---- checked, recorded changes (used by the screens directly, and by apply) ------------------------------------------
def check_inputs(pid, changes):
    """Refuse values outside their range, with a reason a person can act on."""
    for k, v in changes.items():
        if k not in dictionary.INPUTS:
            raise KeyError(f"unknown input '{k}'. Inputs: {', '.join(dictionary.INPUTS)}")
        if v in (None, ""):
            continue
        v = float(v)
        if k == "limit_mw":
            peak = float(database.get_file(pid, "zone_load").zone_mw.max())
            if not 0.5 * peak <= v <= 1.5 * peak:
                raise ValueError(f"a zone limit of {v:,.0f} MW is far from this zone's peak of {peak:,.0f} MW "
                                 f"(allowed {0.5 * peak:,.0f} to {1.5 * peak:,.0f})")
        elif k in dictionary.RANGES and not dictionary.RANGES[k][0] <= v <= dictionary.RANGES[k][1]:
            lo, hi = dictionary.RANGES[k]
            raise ValueError(f"{dictionary.INPUTS[k][0]} must be between {lo:,} and {hi:,} {dictionary.INPUTS[k][1]}")


def set_inputs(pid, changes, how="entered", note=""):
    check_inputs(pid, changes)
    p = database.project(pid)
    _remember(p, "changed " + ", ".join(dictionary.INPUTS[k][0].lower() for k in changes))
    for k, v in changes.items():
        p["inputs"][k] = None if v in ("", None) else float(v)
        p["sources"][k] = {"how": how, "note": note}
    return database.save_project(p)


def reset_inputs(pid, keys):
    """Back to the default (the case's value where it has one)."""
    p = database.project(pid)
    _remember(p, "reset " + ", ".join(dictionary.INPUTS[k][0].lower() for k in keys))
    for k in keys:
        p["inputs"].pop(k, None)
        p["sources"][k] = {"how": "case" if k in CASE_INPUTS else "assumed", "note": CASE if k in CASE_INPUTS else "default"}
    return database.save_project(p)


def set_devices(pid, shares, remember=True):
    bad = [k for k, v in shares.items() if not 0 <= float(v) <= 1]
    if bad:
        raise ValueError(f"a flexible share must be between 0 and 1 (homes can't turn down more than they use): {bad}")
    p = database.project(pid)
    if remember:
        _remember(p, "changed flexible shares")
    p["devices"].update({k: float(v) for k, v in shares.items()})
    return database.save_project(p)


def add_note(pid, text):
    p = database.project(pid)
    _remember(p, "added a note")
    p["notes"].append({"text": text, "time": database.now()})
    return database.save_project(p)


def put_homes(pid, df, mapping, shares, note):
    """Uploaded home loads: columns renamed to device keys through `mapping` {uploaded column: device}; new devices
    get their flexible share from `shares`."""
    keep = {c: d for c, d in mapping.items() if d}
    out = df[["utc", *keep]].rename(columns=keep).T.groupby(level=0).sum().T
    out["utc"] = df["utc"]
    p = database.project(pid)
    _remember(p, f"used home device data ({note})", file="homes")
    database.put_file(pid, "homes", out[["utc", *sorted(set(keep.values()))]], how="uploaded", note=note, mapping=keep)
    p["devices"].update({d: float(shares.get(d, dictionary.DEVICES.get(d, (0, 0.0))[1])) for d in set(keep.values())})
    p["sources"]["res_share_pct"] = {"how": "uploaded", "note": note}
    return database.save_project(p)


# ---- the hourly series behind a project: fetched again, uploaded, or dropped back to the model ---------------------
SERIES = {"zone_load": "zone_mw", "temperature": "temp_f", "site_load": "mw", "grid_price": "usd_mwh"}


def fetch_zone(pid, zone):
    """Swap the zone: its EIA-930 load replaces the old one (the limit follows its peak unless one was entered)."""
    p = database.project(pid)
    _remember(p, f"switched the zone to {fetchers.zone_name(zone)}", file="zone_load")
    database.put_file(pid, "zone_load", fetchers.zone_load(zone, pid), how="fetched", note=f"EIA-930 hourly demand, {zone}")
    p.update(zone=zone, zone_name=fetchers.zone_name(zone))
    return database.save_project(p)


def fetch_weather(pid, place):
    """Weather for another place (a US city): 51 years of hourly temperature there."""
    g = fetchers.geocode(place)
    p = database.project(pid)
    _remember(p, f"fetched weather for {g['place']}", file="temperature")
    database.put_file(pid, "temperature", fetchers.temperature(g["lat"], g["lon"], pid), how="fetched",
                      note=f"ERA5 reanalysis for {g['place']}, 1975-2025")
    p.update(g)
    return database.save_project(p)


def put_series(pid, name, df, note):
    """An uploaded hourly series. Temperature is merged into the 51-year record (uploaded hours win)."""
    df = df[["utc", SERIES[name]]].dropna()
    if name == "temperature":
        old = database.get_file(pid, "temperature")
        df = pd.concat([df, old[~old.utc.isin(df.utc)]]).sort_values("utc")
    p = database.project(pid)
    _remember(p, f"used {note} for {name.replace('_', ' ')}", file=name)
    database.put_file(pid, name, df, how="uploaded", note=note)
    database.log("fetch", f"{name.replace('_', ' ').capitalize()} uploaded: {len(df):,} hours ({note})", pid)
    return database.save_project(p)                       # a new stamp, so everything reruns


def drop_series(pid, name):
    """Back to the model: flat site load, modeled grid price, modeled home devices."""
    p = database.project(pid)
    _remember(p, f"went back to the modeled {name.replace('_', ' ')}", file=name)
    database.delete_file(pid, name)
    return database.save_project(p)


# ---- proposals: what the AI wants to change, waiting for a person ----------------------------------------------------
KINDS = {"inputs": "Change inputs", "reset": "Put inputs back to the case", "devices": "Change flexible shares",
         "zone": "Switch the zone", "place": "Fetch weather for another place", "note": "Add a note",
         "back_to_model": "Go back to the modeled series", "series": "Use an uploaded series",
         "homes": "Use uploaded home device data"}


def _validate(pid, kind, payload):
    """Refuse a proposal that couldn't be applied, before anyone sees it."""
    if kind == "inputs":
        check_inputs(pid, payload)
    elif kind == "devices" and any(not 0 <= float(v) <= 1 for v in payload.values()):
        raise ValueError("a flexible share must be between 0 and 1: homes can't turn down more than they use")
    elif kind == "zone" and payload["zone"] not in fetchers.zones():
        raise ValueError(f"no EIA-930 zone '{payload['zone']}'")
    elif kind == "place":
        payload["found"] = fetchers.geocode(payload["place"])          # shown on the card before anything is fetched
    elif kind == "series":                                             # a series staged from a chat upload
        _, meta = parser.staged(payload["staged"])
        if meta["kind"] not in SERIES:
            raise ValueError(f"staged series {payload['staged']} is {meta['kind']}; use kind='homes' for home devices")
        payload.update(series=meta["kind"], file=meta["file"], hours=meta["checks"]["hours"])
    elif kind == "homes":
        _, meta = parser.staged(payload["staged"], "homes")
        unknown = [c for c in payload.get("mapping", {}) if c not in meta["columns"]]
        if unknown or not payload.get("mapping"):
            raise ValueError(f"mapping must name the staged columns {meta['columns']}, each -> a device or ''")
        if any(not 0 <= float(v) <= 1 for v in payload.get("shares", {}).values()):
            raise ValueError("a flexible share must be between 0 and 1: homes can't turn down more than they use")
        from . import calculate
        ref, df = calculate.run(pid)["ref"], parser.staged(payload["staged"], "homes")[0]
        if (df.utc.dt.year == ref).sum() < 720:
            raise ValueError(f"the home loads have {(df.utc.dt.year == ref).sum()} hours in {ref}, the zone load's latest "
                             "year; at least 30 days of it are needed to line the two up hour by hour")
        payload["file"] = meta["file"]


def propose(pid, kind, payload, source, by="analyst", evidence=None):
    """Save a change for a person to apply, edit or discard. Returns the proposal."""
    _validate(pid, kind, payload)
    p = database.project(pid)
    prop = {"id": uuid.uuid4().hex[:6], "kind": kind, "payload": payload, "source": source, "by": by,
            "evidence": evidence or {}, "time": database.now()}
    p.setdefault("pending", []).append(prop)
    database.save_project(p)
    database.log("proposal", f"{by} proposed: {KINDS[kind].lower()} {payload}", pid, source=source)
    return prop


def discard(pid, prop_id):
    p = database.project(pid)
    p["pending"] = [x for x in p.get("pending", []) if x["id"] != prop_id]
    database.save_project(p)


def apply(pid, prop_id, payload=None):
    """Apply a proposal (with a person's edits, if any), then check the change is actually in use.
    Returns a list of problems; empty means it took effect."""
    from . import calculate
    prop = next(x for x in database.project(pid).get("pending", []) if x["id"] == prop_id)
    kind, payload = prop["kind"], prop["payload"] if payload is None else payload
    how, src = ("research" if prop["by"] == "research" else "entered"), prop["source"]
    {"inputs": lambda: set_inputs(pid, payload, how, src), "reset": lambda: reset_inputs(pid, payload),
     "devices": lambda: set_devices(pid, payload), "zone": lambda: fetch_zone(pid, payload["zone"]),
     "place": lambda: fetch_weather(pid, payload["place"]), "note": lambda: add_note(pid, payload["text"]),
     "back_to_model": lambda: [drop_series(pid, n) for n in payload],
     "series": lambda: put_series(pid, payload["series"], parser.staged(payload["staged"], payload["series"])[0],
                                  f"uploaded {payload['file']}"),
     "homes": lambda: put_homes(pid, parser.staged(payload["staged"], "homes")[0], payload["mapping"],
                                payload.get("shares", {}), f"uploaded {payload['file']}")}[kind]()
    discard(pid, prop_id)
    problems = []
    if kind == "inputs":                                  # the after-save check: is each new value the one in use?
        r = calculate.run(pid)
        for k, v in payload.items():
            used = r["limit"] if k == "limit_mw" else r["a"].get(k)
            if v not in (None, "") and (used is None or abs(float(used) - float(v)) > 1e-6):
                problems.append(f"{dictionary.INPUTS[k][0]} was saved as {v} but {used} is in use")
    database.log("proposal", f"applied: {KINDS[kind].lower()} {payload}" + (f" · PROBLEM {problems}" if problems else ""), pid)
    return problems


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
    for p in database.projects():                         # the starting point has nothing to undo
        database.save_project({**p, "history": []})
