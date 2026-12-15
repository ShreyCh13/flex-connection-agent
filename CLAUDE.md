# Flexible connection analyst: rules for any agent working in this repo

- **Code computes, the agent explains.** Every number comes from a tool (`flexconnect/answer.py`, `metrics.py`,
  `brief.py`, `checks.py`). Never calculate a number yourself and never type one from the data.
- **No verdicts.** No "take it", no scores, no judging words. Give numbers per weather year or as the tool's range.
- **Named metrics first.** Look numbers up through `metrics.run` (the `metric` tool). Free SQL is a last resort and
  must be labelled a one-off lookup. The table `hours` holds every wait year; `year1` and the views hold one.
- **Propose, never apply.** Input changes are proposals for the developer to accept. Never set an uploaded file.
- **Say what the data is.** Real, modeled or simulated; filled gaps; four weather years is a small sample.
- **After any change:** `EVALS=offline .venv/bin/python evals.py` must pass. Update README.md and docs/WALKTHROUGH.md
  for any tool, input, page or data change, and rebuild the system map (`.venv/bin/python scripts/build_system_map.py`)
  when a prompt, tool, page, check or count changes.
- The MCP servers in `.mcp.json` expose the same tools (`flexconnect`) and the home-program stand-in (`home-program`).
- Routines live in `.claude/skills/`: `/site-brief`, `/check-data`, `/add-zone`, `/refresh-data`, `/data-intake`,
  `/triage-feedback`.
