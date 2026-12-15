"""
sites.py - a site is one offer being looked at: its inputs (each with where it came from), the versions of its
brief, its chat, anything waiting for the developer's decision, the material they handed over and the facts kept
from it. One JSON file per site, readable by a person.

Where an input can come from:
  case      given by the case study           data      read from real data
  chosen    a choice made in this project     you       typed or uploaded by the developer
  analyst   proposed by the analyst in the chat and accepted by the developer (the note says why, or gives the link)
  connector fetched from a connected source over MCP (for example a home program's server)
"""
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from . import data, table

DEFAULT_ROOT = data.ROOT / "sites"
SOURCE_WORDS = {"case": "given in the case", "data": "from measured data", "chosen": "a starting assumption",
                "you": "set by you", "analyst": "suggested by the analyst, accepted by you",
                "connector": "from a connected home program"}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def new(root, name, dc_mw=None):
    """A new site in the zone this build covers, on the case's defaults."""
    sid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "site"
    sid = f"{sid}-{hashlib.sha1(f'{name}{_now()}'.encode()).hexdigest()[:5]}"
    site = {"id": sid, "name": name, "zone": table.ZONE, "created": _now(), "inputs": {}, "versions": [], "chat": [],
            "pins": [], "proposals": [], "materials": [], "notes": [], "rev": 0}
    if dc_mw is not None and float(dc_mw) != table.DEFAULTS["dc_mw"]:
        set_input(site, "dc_mw", float(dc_mw), "you", "given when the site was set up")
    return save(root, site)


def save(root, site):
    Path(root).mkdir(parents=True, exist_ok=True)
    (Path(root) / f"{site['id']}.json").write_text(json.dumps(site, indent=1, default=str))
    return site


def load(root, sid):
    return json.loads((Path(root) / f"{sid}.json").read_text())


def list_all(root):
    Path(root).mkdir(parents=True, exist_ok=True)
    out = [json.loads(f.read_text()) for f in sorted(Path(root).glob("*.json"))]
    out = [s for s in out if isinstance(s, dict) and "inputs" in s]           # only site files
    for s in out:                                                            # sites saved before these existed
        s.setdefault("materials", []), s.setdefault("notes", [])
    if not out:
        out = [new(root, "Pepco 200 MW (the case)")]
    return sorted(out, key=lambda s: s["created"])


def changes(site):
    """The site's inputs as the engine takes them: only what differs from the defaults."""
    return {k: v["value"] for k, v in site["inputs"].items()}


def set_input(site, name, value, source="you", note=""):
    """Set an input, or put it back to its default with value=None. Records who and why."""
    if name not in table.DEFAULTS:
        raise ValueError(f"unknown input '{name}'")
    rest = {k: v for k, v in changes(site).items() if k != name}
    default = table.assumptions(**rest)[name]
    same = value is None or value == default or (isinstance(value, (int, float)) and isinstance(default, (int, float)) and float(value) == float(default))
    if same:
        site["inputs"].pop(name, None)
    else:
        table.assumptions(**{**rest, name: value})                    # raises on a bad value
        site["inputs"][name] = {"value": value, "source": source, "note": note, "at": _now()}
    site["rev"] = site.get("rev", 0) + 1
    return site


def source(site, name):
    """(short tag, plain words, note) for one input."""
    if name in site["inputs"]:
        s = site["inputs"][name]
        return s["source"], SOURCE_WORDS[s["source"]], s.get("note", "")
    origin = table.ORIGIN.get(name, "chosen")
    return origin, SOURCE_WORDS[origin], table.ORIGIN_NOTE.get(name, "")


def inputs_table(site, names=None):
    """Every input with its value and where it came from."""
    a = table.assumptions(**changes(site))
    names = names or [n for items in table.INPUT_GROUPS.values() for n, *_ in items]
    rows = []
    for n in names:
        tag, words, note = source(site, n)
        rows.append({"input": table.LABELS.get(n, n), "value": a[n], "source": words, "note": note, "name": n, "tag": tag})
    return rows


def record_version(site, headline):
    """A new brief version whenever the inputs differ from the last one. Returns True if one was added."""
    now = changes(site)
    if site["versions"] and site["versions"][-1]["inputs"] == now:
        return False
    site["versions"].append({"n": len(site["versions"]) + 1, "at": _now(), "inputs": now, "headline": headline})
    return True


def store_upload(root, site, content):
    """Keep an uploaded file next to the sites, named by its content so a changed file is a new input."""
    folder = Path(root) / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{site['id']}_{hashlib.sha1(content).hexdigest()[:10]}.csv"
    path.write_bytes(content)
    return str(path)
