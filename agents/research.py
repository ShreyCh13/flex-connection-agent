"""
research.py - the scraper agent: finds figures no fixed source has (a utility's limit, a zone's residential share)
by searching the web, and returns them with sources. It saves nothing: the person decides what to use.
The fixed public sources (zone load, weather) are plain code in engine/fetchers.py; no AI needed there.
"""
import time

from engine import database
from . import calls, prompts


def research(question, context="", project_id="", llm=None):
    """Findings as {"findings": [...], "suggested_inputs": {...}, "caveats": "..."}. Logged."""
    llm, started = llm or calls.client(), time.time()
    messages = [{"role": "user", "content": f"Question: {question}\n\nContext: {context or 'none'}"}]
    for _ in range(6):                                           # a long search pauses; let it carry on
        resp = calls.ask_claude(llm, max_tokens=8000, system=prompts.RESEARCH,
                                tools=[{**calls.WEB_SEARCH, "max_uses": 8}], messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "pause_turn":
            break
    text = calls.text_of(resp)
    out = calls.json_in(text) or {"findings": [], "caveats": text[:1500]}
    database.log("research", f"{question[:120]} -> {len(out.get('findings', []))} findings "
                 f"({round(time.time() - started)}s)", project_id, question=question, result=out)
    return out
