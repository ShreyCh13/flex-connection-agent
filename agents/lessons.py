"""
lessons.py - the self-improvement loop.

    thumbs-down + comments, failed rechecks, tool errors, eval results  (the logs)
        -> Claude proposes lessons  -> a person approves or rejects each one
        -> approved lessons are added to the analyst's instructions on every run

The analyst learns from use without anyone editing code, and nothing changes without a person's yes.
"""
import json

from engine import database
from . import calls, prompts


def propose(llm=None):
    """Read the recent evidence and save up to 5 proposed lessons."""
    evidence = {"feedback": [f for f in database.feedback(60) if f["rating"] == 0 or f["comment"]],
                "failed_checks": [x for x in database.logs("recheck", 50) if not x["detail"].get("ok")],
                "agent_errors": [{"q": x["summary"], "errors": [s for s in x["detail"].get("steps", []) if s.get("error")]}
                                 for x in database.logs("agent", 60) if "tool errors" in x["summary"]],
                "evals": [x["summary"] for x in database.logs("eval", 10)],
                "current_lessons": [x["text"] for x in database.lessons()]}
    resp = calls.ask_claude(llm or calls.client(), max_tokens=4000, system=prompts.LESSONS,
                            messages=[{"role": "user", "content": json.dumps(evidence, default=str)[:60000]}])
    found = calls.json_in(calls.text_of(resp)) or []
    for x in found:
        database.add_lesson(x["lesson"], x.get("why", ""))
    database.log("lessons", f"Proposed {len(found)} lessons from {sum(len(v) for v in evidence.values())} pieces of evidence")
    return found


def as_instructions():
    """Approved lessons, as text for the end of the analyst's prompt."""
    learned = [x["text"] for x in database.lessons("approved")]
    return "\n\nLessons from past use (follow them):\n- " + "\n- ".join(learned) if learned else ""
