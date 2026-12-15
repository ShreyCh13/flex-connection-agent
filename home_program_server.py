"""
home_program_server.py - a home flexibility program's data, served over MCP.

This is a stand-in for a real provider: it serves the simulated program this project builds. The app does not read a
file from it; it asks over MCP ("which programs do you have?", "give me this one's profile"), the same way it would
ask a real program's server. Pointing the app at a real provider is one setting (HOME_PROGRAM_MCP) and no code.

Run:   .venv/bin/python home_program_server.py        (stdio; the app launches it when asked)
"""
import csv
import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer   # mcp 2.x

FILE = Path(__file__).resolve().parent / "data" / "home_program_template.csv"
PROGRAM = {"id": "sample-pepco", "name": "Sample home flexibility program", "zone": "PJM-PEP",
           "basis": "SIMULATED stand-in: this project's home model, averaged by month and hour (2025 weather)",
           "devices": ["hvac", "water heaters", "EV chargers"], "max_hours_per_day": 4}

mcp = MCPServer("home-program")


def _rows():
    with FILE.open() as f:
        return [[float(r[c]) for c in ("month", "hour", "hvac_mw", "wh_mw", "ev_mw")] for r in csv.DictReader(f)]


@mcp.tool()
def list_programs() -> str:
    """The home flexibility programs this provider can share, with the zone each serves and how the data was made."""
    best = max(r[2] + r[3] + r[4] for r in _rows())
    return json.dumps([{**PROGRAM, "best_hour_mw": round(best, 1)}])


@mcp.tool()
def get_profile(program_id: str) -> str:
    """MW each device type can turn down, by month (1-12) and hour ending (1-24), for one program."""
    if program_id != PROGRAM["id"]:
        return json.dumps({"error": f"unknown program '{program_id}'"})
    return json.dumps({"program": PROGRAM, "columns": ["month", "hour", "hvac_mw", "wh_mw", "ev_mw"], "rows": _rows()})


if __name__ == "__main__":
    mcp.run()
