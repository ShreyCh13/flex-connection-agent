"""
memory.py - long-term memory for the agent: client-confirmed assumptions that persist between sessions.

Example: the client says "our diesel permit allows 100 hours a year". The agent saves
{"backup_hour_cap": 100}, and every later answer uses it until the client changes it.
Short-term memory is just the chat history, kept by agent.py / app.py.
Stored as plain JSON so a person can read and edit it.
"""
import json
from datetime import date
from pathlib import Path

import tools

MEMORY_FILE = Path(__file__).parent / "memory.json"


def load():
    if MEMORY_FILE.exists():
        return json.loads(MEMORY_FILE.read_text())
    return {"assumptions": {}}


def as_overrides():
    """Saved assumptions as engine inputs, e.g. {"backup_hour_cap": 100}."""
    return {k: v["value"] for k, v in load()["assumptions"].items()}


def remember_assumption(name, value, reason=""):
    """Save a client-confirmed input. Checked with the same guardrail as any other input."""
    _, err = tools.validate({name: value})
    if err:
        return {"error": err}
    mem = load()
    mem["assumptions"][name] = {"value": value, "reason": reason, "saved": date.today().isoformat()}
    MEMORY_FILE.write_text(json.dumps(mem, indent=2))
    return {"saved": {name: value}, "all_assumptions": as_overrides()}


def forget_assumption(name):
    mem = load()
    removed = mem["assumptions"].pop(name, None)
    MEMORY_FILE.write_text(json.dumps(mem, indent=2))
    return {"removed": name if removed else None, "all_assumptions": as_overrides()}
