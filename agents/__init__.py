"""
agents/ - the AI side.

  analyst.py      the orchestrator: the chatbot, its loop and the number check
  tools.py        everything the analyst can do (16 tools)
  skills/         know-how the analyst reads when it needs it
  research.py     the scraper agent: web search for figures no fixed source has
  lessons.py      the self-improvement loop: feedback and failures -> lessons a person approves
  recheck.py      a second, independent calculation of the headline numbers after every change
  evals.py        the regression set
  prompts.py      the three system prompts;  calls.py  the one place that talks to Claude
"""
