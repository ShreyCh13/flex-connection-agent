"""
sites.py - one profile per developer site: the agent's long-term memory.

A profile holds the site's zone and every input the developer has confirmed, with a note on where it
came from ("utility offer letter, March"). Inputs not set here use the defaults in inputs.py.
Stored as JSON files in sites/ so a person can read them; in production this is a table keyed by customer.
"""
import contextvars
import json
import re
from datetime import date
from pathlib import Path

from . import data, inputs

SITES_DIR = Path(__file__).resolve().parent.parent / "sites"
ID_OK = re.compile(r"^[a-z0-9][a-z0-9-]{2,40}$")
_session_dir = contextvars.ContextVar("sites_dir", default=None)


def sites_dir():
    """Where profiles live for this caller: a visitor's own sandbox in the public app, else sites/."""
    return _session_dir.get() or SITES_DIR


def use_dir(path):
    """Point this session (thread) at its own copy of the profiles, so public visitors never share edits."""
    _session_dir.set(Path(path))


def _path(site_id):
    if not ID_OK.match(str(site_id)):
        raise ValueError("site_id must be 3-41 lowercase letters, digits or dashes")
    return sites_dir() / f"{site_id}.json"


def list_sites():
    sites_dir().mkdir(exist_ok=True)
    out = []
    for f in sorted(sites_dir().glob("*.json")):
        s = json.loads(f.read_text())
        out.append({k: s[k] for k in ("site_id", "name", "developer", "zone")} | {"dc_mw": s["inputs"].get("dc_mw", {}).get("value", 200)})
    return out


def load(site_id):
    path = _path(site_id)
    if not path.exists():
        raise KeyError(f"no site '{site_id}'. Sites: {[s['site_id'] for s in list_sites()]}")
    return json.loads(path.read_text())


def _save(site):
    sites_dir().mkdir(exist_ok=True)
    _path(site["site_id"]).write_text(json.dumps(site, indent=2))
    return site


def create(site_id, name, developer, zone, dc_mw=None):
    if _path(site_id).exists():
        raise ValueError(f"site '{site_id}' already exists")
    if not data.zone_exists(zone):
        raise ValueError(f"unknown zone '{zone}'. Use find_zone to look it up")
    site = {"site_id": site_id, "name": name, "developer": developer, "zone": zone, "inputs": {},
            "home_flex_file": None, "created": date.today().isoformat()}
    if dc_mw is not None:
        _set(site, "dc_mw", dc_mw, "given at setup")
    return _save(site)


def _set(site, name, value, note):
    err = inputs.validate(name, value)
    if err:
        raise ValueError(err)
    site["inputs"][name] = {"value": value, "note": note, "set_on": date.today().isoformat()}


def set_input(site_id, name, value, note=""):
    site = load(site_id)
    if value is None:
        site["inputs"].pop(name, None)            # back to the default
    else:
        _set(site, name, value, note)
    return _save(site)


def attach_home_flex(site_id, csv_bytes):
    """Store a developer's own home-flex profile (columns: month, hour, hvac_mw, ev_mw, wh_mw)."""
    site = load(site_id)
    path = sites_dir() / f"{site_id}.home_flex.csv"
    path.write_bytes(csv_bytes)
    data.home_flex(1.0, str(path))                # raises if columns are missing
    site["home_flex_file"] = path.name            # stored by name, next to the profile
    return _save(site)


def home_flex_path(site):
    return str(sites_dir() / site["home_flex_file"]) if site.get("home_flex_file") else None
