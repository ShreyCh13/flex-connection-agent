# agents/ — the AI

| File | What it does |
|---|---|
| `analyst.py` | **The chatbot.** Reads a question, picks tools, runs them, writes the answer, then checks every number in it came from a tool |
| `tools.py` | **What the chatbot can do**: 13 tools to look up projects, research, query, run what-ifs and stress tests, and draw charts. One tool, `propose_change`, suggests changes: they wait for a person to apply them |
| `skills/` | **What the chatbot knows how to do**: short written guides it reads when needed (how the numbers are built, setting up a project, researching) |
| `prompts.py` | **The instructions** each agent is given, side by side |
| `research.py` | **The research agent**: searches the web for figures no public dataset has (a utility's limit, a residential share), with sources |
| `lessons.py` | **The learning loop**: reads thumbs-down answers and failures, proposes lessons, and approved lessons go into the chatbot's instructions |
| `recheck.py` | **A second calculation** of the headline numbers, done a different way after every change, to catch mistakes |
| `evals.py` | **The test set**: 31 checks plus 8 live questions. Run `.venv/bin/python -m agents.evals` |
| `calls.py` | The one place that talks to Claude |
