"""
mcp_server.py - the same engine tools, exposed as an MCP server, so any MCP client
(Claude Desktop, Claude Code, another agent) can call them without this repo's agent loop.

Run:   .venv/bin/python mcp_server.py        (stdio; an MCP client launches it)
Test:  npx @modelcontextprotocol/inspector .venv/bin/python mcp_server.py
"""
from mcp.server.mcpserver import MCPServer   # mcp 2.x

import tools

mcp = MCPServer("flexconnect")

# Each function's docstring becomes the tool description.
for fn in (tools.scenario_summary, tools.breakdown, tools.cut_days, tools.day_detail,
           tools.cover_options, tools.yearly_outlook, tools.data_check):
    mcp.tool()(fn)

if __name__ == "__main__":
    mcp.run()
