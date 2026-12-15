---
name: check-data
description: Run every data and calculation check and explain the results. Use when asked whether the numbers can be trusted, after any data refresh, or before sharing a brief.
---

# Check the data

1. Run the checks: the `checks` tool on the `flexconnect` MCP server, or
   `.venv/bin/python -c "from flexconnect import checks; [print(c['status'], '|', c['name'], '|', c['detail']) for c in checks.run()]"`.
2. Report every check: its status, its detail, and how it was done. Never drop a `review` or `fail` line.
3. For each `review`, say what it affects. Today two are expected, both about the weather model: it runs low at the
   hottest hours, and three ways of measuring the heat response disagree. Base numbers use real load and are not
   affected; temperature what-ifs carry a band.
4. A `fail` means stop: do not present a brief until it is understood. Look at the check's `how` and re-derive the
   number a third way before proposing a fix.
5. Then run the tests: `EVALS=offline .venv/bin/python evals.py`.
