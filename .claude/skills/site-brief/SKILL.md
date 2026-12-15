---
name: site-brief
description: Produce the standard flexible-connection brief for a site. Use when asked for "the brief", "the standard report", "the one-minute answer", or a first look at a site or a set of inputs.
---

# Site brief

The brief is built by code (`flexconnect/brief.py`), not written by you. Your job is to fetch it and lay it out.

1. Get it: call the `brief` tool on the `flexconnect` MCP server with the site's changes (inputs that differ from the
   case), or run `.venv/bin/python -c "from flexconnect import brief; print(brief.build({...}))"`.
2. Present its sections in this order, changing no number:
   - the answer in one minute (five lines, each with its tag: real, simulated, calculated, case input);
   - by weather year (the table);
   - when the cuts happen (months and hours);
   - how long events last;
   - what changes it (the six stress cases; heat cases keep their spread);
   - how far to trust it (every check that is not a pass, with its detail).
3. Do not add a recommendation or a summary judgment. If asked "should we take it?", give the numbers and say the
   decision is the developer's.
4. For a document to hand on, use `brief.to_markdown(...)`.
