"""
mcp_server.py - the same tools as an MCP server, so any MCP client (Claude Desktop, Claude Code,
another company's agent) can call them without this repo's app or agent loop.

Run:   .venv/bin/python mcp_server.py        (stdio; an MCP client launches it)
Test:  npx @modelcontextprotocol/inspector .venv/bin/python mcp_server.py
"""
from mcp.server.mcpserver import MCPServer   # mcp 2.x

from flexconnect import tools

mcp = MCPServer("flexconnect")

# Each function's docstring becomes the tool description.
for fn in (tools.analyze, tools.compare, tools.what_would_flip, tools.solve_for, tools.worst_week, tools.homes_curve,
           tools.day_detail, tools.cut_days, tools.breakdown, tools.yearly_outlook, tools.compare_sites, tools.data_check,
           tools.find_zone, tools.list_sites, tools.get_site, tools.create_site, tools.propose_input):
    mcp.tool()(fn)

if __name__ == "__main__":
    mcp.run()
