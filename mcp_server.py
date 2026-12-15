"""
mcp_server.py - the analyst's tools as an MCP server, so any MCP client (Claude Desktop, Claude Code, another
company's agent) can ask the same questions of the same hourly table without this repo's app or agent loop.

Run:   .venv/bin/python mcp_server.py        (stdio; an MCP client launches it)
Test:  npx @modelcontextprotocol/inspector .venv/bin/python mcp_server.py
"""
from mcp.server.mcpserver import MCPServer   # mcp 2.x

from flexconnect import answer, brief, checks, metrics

mcp = MCPServer("flexconnect")

# Each function's docstring becomes the tool description.
for fn in (answer.describe, metrics.run, answer.query, answer.one_minute_answer, answer.rerun, answer.value, answer.events,
           brief.build, checks.run):
    mcp.tool(name={"run": "metric" if fn is metrics.run else "checks", "build": "brief"}.get(fn.__name__, fn.__name__))(fn)

if __name__ == "__main__":
    mcp.run()
