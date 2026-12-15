---
name: site-brief
description: Produce the standard flexible-connection brief for a site. Use when asked for "the brief", "the standard report", "the one-minute answer", or a first look at a site or a set of inputs.
---

# Site brief

The brief is built by code (`flexconnect/brief.py`), not written by you. Your job is to fetch it and lay it out.

1. Get it: call the `brief` tool on the `flexconnect` MCP server with the site's changes (inputs that differ from the
   case), or run `.venv/bin/python -c "from flexconnect import brief; print(brief.build({...}))"`.
2. Present its sections in this order, changing no number and using the developer's words (the reader is a developer,
   not an analyst):
   - connect now, or wait: the two options side by side (`choice`);
   - a year on the flexible connection, in the weather of four real years (`per_year`);
   - who covers the cut: homes, backup generators, paused computing (`cover`);
   - when it happens (months and times of day);
   - how long it lasts;
   - what could change this (the six cases, with `stress_note` under them).
   Leave the checks out. They travel with the brief (`checks`); mention one only if its status is `fail`, or if the
   developer asks how the numbers were checked.
3. Do not add a recommendation or a summary judgment. If asked "should we take it?", give the numbers and say the
   decision is the developer's.
4. For a document to hand on, use `brief.to_markdown(...)`.
