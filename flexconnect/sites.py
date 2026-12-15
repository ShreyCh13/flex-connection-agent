"""
sites.py - the product's memory. One deal card per site, grouped by developer.

A deal card holds:
  inputs    every input someone confirmed, with who set it (you / via chat / found by analyst) and a note or link
  history   every change, oldest first: when, what, old -> new, by whom (an audit trail, and what undo uses)
  cases     saved scenarios ("tighter limit", "bigger home program"): a name, the what-if inputs and a note
  chat      the conversation with the analyst, kept across sessions (stored next to the card, in chats/)
Inputs not set here use the defaults in inputs.py. Stored as JSON files a person can read; in production these
are tables keyed by customer and user.
"""
import contextvars
import json
import re
from datetime import date, datetime
from pathlib import Path

from . import data, inputs

SITES_DIR = Path(__file__).resolve().parent.parent / "sites"
ID_OK = re.compile(r"^[a-z0-9][a-z0-9-]{2,40}$")
_session_dir = contextvars.ContextVar("sites_dir", default=None)


def sites_dir():
    """Where deal cards live for this caller: a visitor's own sandbox in the public app, else sites/."""
    return _session_dir.get() or SITES_DIR


def use_dir(path):
    """Point this session (thread) at its own copy of the deal cards, so public visitors never share edits."""
    _session_dir.set(Path(path))


def _path(site_id):
    if not ID_OK.match(str(site_id)):
        raise ValueError("site_id must be 3-41 lowercase letters, digits or dashes")
    return sites_dir() / f"{site_id}.json"


def list_sites(developer=None):
    sites_dir().mkdir(exist_ok=True)
    out = []
    for f in sorted(sites_dir().glob("*.json")):
        s = json.loads(f.read_text())
        if developer and s["developer"] != developer:
            continue
        out.append({k: s[k] for k in ("site_id", "name", "developer", "zone")} | {"dc_mw": s["inputs"].get("dc_mw", {}).get("value", 200)})
    return out


def developers():
    return sorted({s["developer"] for s in list_sites()})


def load(site_id):
    path = _path(site_id)
    if not path.exists():
        raise KeyError(f"no site '{site_id}'. Sites: {[s['site_id'] for s in list_sites()]}")
    site = json.loads(path.read_text())
    site.setdefault("history", [])
    site.setdefault("cases", [])
    return site


def _save(site):
    sites_dir().mkdir(exist_ok=True)
    _path(site["site_id"]).write_text(json.dumps(site, indent=2))
    return site


def _now():
    return datetime.now().isoformat(timespec="seconds")


def create(site_id, name, developer, zone, dc_mw=None):
    if _path(site_id).exists():
        raise ValueError(f"site '{site_id}' already exists")
    if not data.zone_exists(zone):
        raise ValueError(f"unknown zone '{zone}'. Use find_zone to look it up")
    site = {"site_id": site_id, "name": name, "developer": developer, "zone": zone, "inputs": {},
            "home_flex_file": None, "created": date.today().isoformat(), "history": [], "cases": []}
    site["history"].append({"at": _now(), "event": "created", "by": "user", "note": f"{name} in {zone}"})
    if dc_mw is not None:
        _set(site, "dc_mw", dc_mw, "given at setup", "user")
    return _save(site)


def _set(site, name, value, note, by):
    err = inputs.validate(name, value)
    if err:
        raise ValueError(err)
    old = site["inputs"].get(name)
    if value is None:
        site["inputs"].pop(name, None)                 # back to the default
    else:
        site["inputs"][name] = {"value": value, "note": note, "by": by, "set_on": date.today().isoformat()}
    site["history"].append({"at": _now(), "event": "set", "input": name, "old": old, "new": site["inputs"].get(name),
                            "by": by, "note": note})


def set_input(site_id, name, value, note="", by="user"):
    """by: 'user' (in the app), 'chat' (the user told the analyst) or 'analyst' (found by the analyst, approved by the user)."""
    site = load(site_id)
    _set(site, name, value, note, by)
    return _save(site)


def undo(site_id):
    """Reverse the last input change. Returns what was undone, or None."""
    site = load(site_id)
    last = next((h for h in reversed(site["history"]) if h.get("event") == "set" and not h.get("undone")), None)
    if last is None:
        return None
    if last["old"] is None:
        site["inputs"].pop(last["input"], None)
    else:
        site["inputs"][last["input"]] = last["old"]
    last["undone"] = True
    site["history"].append({"at": _now(), "event": "undo", "input": last["input"], "by": "user",
                            "note": f"restored {last['old']['value'] if last['old'] else 'the default'}"})
    _save(site)
    return last


def save_case(site_id, name, what_if, note=""):
    """Save a scenario under a name, so it can be reloaded and compared later."""
    for k, v in what_if.items():
        err = inputs.validate(k, v)
        if err:
            raise ValueError(err)
    site = load(site_id)
    site["cases"] = [c for c in site["cases"] if c["name"] != name] + [{"name": name, "what_if": what_if, "note": note, "saved": _now()}]
    site["history"].append({"at": _now(), "event": "case saved", "by": "user", "note": f"{name}: {what_if}"})
    _save(site)
    return site["cases"][-1]


def delete_case(site_id, name):
    site = load(site_id)
    site["cases"] = [c for c in site["cases"] if c["name"] != name]
    return _save(site)


def load_chat(site_id):
    path = sites_dir() / "chats" / f"{site_id}.json"
    return json.loads(path.read_text()) if path.exists() else []


def save_chat(site_id, log):
    path = sites_dir() / "chats" / f"{site_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(log, default=str))


def attach_home_flex(site_id, csv_bytes):
    """Store a developer's own home-flex profile (columns: month, hour, hvac_mw, ev_mw, wh_mw)."""
    site = load(site_id)
    path = sites_dir() / f"{site_id}.home_flex.csv"
    path.write_bytes(csv_bytes)
    data.home_flex(1.0, str(path))                     # raises if columns are missing
    site["home_flex_file"] = path.name                 # stored by name, next to the card
    site["history"].append({"at": _now(), "event": "home flex uploaded", "by": "user", "note": path.name})
    return _save(site)


def home_flex_path(site):
    return str(sites_dir() / site["home_flex_file"]) if site.get("home_flex_file") else None
