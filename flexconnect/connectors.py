"""
connectors.py - data that arrives over MCP instead of from a file.

The home-program connector asks a provider's MCP server which programs it has and fetches one's profile. By default
it launches the stand-in server in this repo (home_program_server.py). Set HOME_PROGRAM_MCP to a command line to talk
to a real provider's server instead; nothing else changes, and the profile is checked the same way as an upload.
"""
import asyncio
import json
import os
import shlex
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from . import data


def _server():
    cmd = os.environ.get("HOME_PROGRAM_MCP")
    parts = shlex.split(cmd) if cmd else [sys.executable, str(data.ROOT / "home_program_server.py")]
    return StdioServerParameters(command=parts[0], args=parts[1:], cwd=str(data.ROOT))


async def _call(tool, args):
    async with stdio_client(_server()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool, args)
            return json.loads(result.content[0].text)


def home_programs():
    """Programs the connected provider offers: [{"id", "name", "zone", "basis", "best_hour_mw", ...}]."""
    return asyncio.run(_call("list_programs", {}))


def home_profile_csv(program_id):
    """One program's profile as CSV text (month, hour, hvac_mw, wh_mw, ev_mw), plus what the provider says about it."""
    d = asyncio.run(_call("get_profile", {"program_id": program_id}))
    if "error" in d:
        raise ValueError(d["error"])
    lines = [",".join(d["columns"])] + [",".join(str(v) for v in row) for row in d["rows"]]
    return "\n".join(lines) + "\n", d["program"]
