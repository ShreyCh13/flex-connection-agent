"""
feedback.py - the learning loop.

  A thumbs-down goes to a queue with the full trail of the answer.
  A person turns a queued item into a test: what the answer must contain, and what it must not.
  Tests learned this way run with the live tests (evals.py), so the same mistake cannot come back unnoticed.
  A thumbs-up on an answer that used a one-off lookup can save that lookup as verified; the analyst is then shown it
  and reuses the same SQL the next time.

Everything is a small JSON file a person can read. Shipped lessons live in data/; new ones next to the sites.
"""
import json
from datetime import datetime
from pathlib import Path

from . import data

SHIPPED = data.ROOT / "data"


def _dir(root):
    """Feedback is kept in its own folder, apart from the site files."""
    return Path(root) / "learning"


def _read(path):
    return json.loads(Path(path).read_text()) if Path(path).exists() else []


def _write(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rows, indent=1, default=str))


def add(root, site, message, note):
    """Queue an answer a person flagged as wrong."""
    rows = _read(_dir(root) / "feedback.json")
    rows.append({"id": len(rows) + 1, "at": datetime.now().isoformat(timespec="seconds"), "site": site["name"],
                 "inputs": {k: v["value"] for k, v in site["inputs"].items()}, "question": message.get("question", ""),
                 "answer": message["content"], "note": note, "steps": message.get("steps", []), "status": "open"})
    _write(_dir(root) / "feedback.json", rows)
    return rows[-1]


def queue(root):
    return _read(_dir(root) / "feedback.json")


def to_test(root, item_id, must_contain, must_not_contain):
    """Turn a flagged answer into a test the analyst must pass from now on."""
    rows = queue(root)
    item = next(r for r in rows if r["id"] == item_id)
    tests = _read(_dir(root) / "learned_tests.json")
    tests.append({"question": item["question"], "inputs": item["inputs"], "must_contain": [x for x in must_contain if x],
                  "must_not_contain": [x for x in must_not_contain if x], "why": item["note"], "learned": item["at"][:10]})
    _write(_dir(root) / "learned_tests.json", tests)
    item["status"] = "became a test"
    _write(_dir(root) / "feedback.json", rows)
    return tests[-1]


def learned_tests(root=None):
    """Tests learned from feedback: the ones shipped with the repo, plus any made here."""
    return _read(SHIPPED / "learned_tests.json") + (_read(_dir(root) / "learned_tests.json") if root else [])


def verify_lookup(root, purpose, sql):
    """Keep a one-off lookup a person approved, so the same question runs the same SQL next time."""
    rows = _read(_dir(root) / "verified_lookups.json")
    if not any(r["sql"] == sql for r in rows):
        rows.append({"purpose": purpose, "sql": sql, "verified": datetime.now().strftime("%Y-%m-%d")})
        _write(_dir(root) / "verified_lookups.json", rows)
    return rows


def verified_lookups(root=None):
    return _read(SHIPPED / "verified_lookups.json") + (_read(_dir(root) / "verified_lookups.json") if root else [])
