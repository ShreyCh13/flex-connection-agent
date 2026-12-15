"""
analyst.py - the agent. A developer asks anything about the flexible connection; Claude answers from the hourly table.

The loop: Claude picks a tool -> code runs it -> the result goes back -> repeat until Claude writes its answer.
  describe            what data there is, where it comes from, its gaps, the assumptions
  query               any read-only SQL over the hourly table (what happened, why, compare, how sure)
  one_minute_answer   the case's question answered the same way every time, for every weather year
  web_search          outside facts only (Anthropic server tool)
Checks: every number in the answer must appear in a tool result (one chance to fix); every run is traced.
No verdicts: the analyst lays out what the data says across cases and what it can't say; the developer decides.
"""
import json
import os
import time
from datetime import datetime
from pathlib import Path

import anthropic

from . import answer
from .agent import _grounded, _numbers, _numbers_in_text      # number-grounding helpers

ROOT = Path(__file__).resolve().parent.parent
if not os.environ.get("ANTHROPIC_API_KEY") and (ROOT / ".env").exists():          # read a local .env, never print it
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            os.environ["ANTHROPIC_API_KEY"] = line.split("=", 1)[1].strip().strip('"')

MODEL = "claude-opus-5-5"
MAX_TURNS = 12
TRACE_FILE = ROOT / "traces" / "analyst_trace.jsonl"

SYSTEM = """You are an analyst working for a data center developer. They can connect a 200 MW site in a constrained \
load zone now, on a flexible connection, instead of waiting about 4 years for a grid upgrade. In any hour where zone \
load + the site would exceed the zone's limit, the site must cut its grid draw by the excess. Enrolled homes (HVAC, EV \
chargers, water heaters) can turn down up to 4 hours a day to take some of that cut; the rest is covered by onsite \
backup or by pausing compute.

Everything you know comes from one hourly table (call describe to see it) built from real zone load, real temperature \
and real daily prices for four weather years, plus simulated home flexibility. Each weather year is a case.

How you answer:
- For the developer's main question (how often we're cut, what homes cover, what's left, the cheapest way to cover it, \
the cost against waiting), call one_minute_answer and present it so it reads in about a minute: a few lines and one \
small table across the weather years. Lead with what happens, not with a judgment.
- For anything else, use query: write one SELECT over the table `hours` and aggregate in SQL (counts, sums, by month or \
hour, top days). Use describe first if you need column names. Filter wait_year = 1 for one year of a case unless the \
question is about the whole wait.
- Every number you write must come from a tool result. Don't do arithmetic in your head; ask the table.
- Give numbers per weather year or as a range. Never pick a "likely" year, and never give a verdict, score or \
recommendation like "take it". Lay out the numbers; the developer decides. "Cheapest" is just the arithmetic.
- Be straight about what the data can and can't say, in plain words and only where it matters to the question: which \
numbers are real, simulated or filled, that four weather years are a small sample, that prices here are daily and for \
the PJM West hub, not hourly Pepco prices.
- If something is outside what the table holds, say so and say what data would answer it. Use web_search only for \
outside facts, and cite them.
- Write plainly for a business reader. Short. Markdown is fine: one table at most."""

TOOL_SPECS = [
    {"name": "describe", "description": "What the hourly table holds: cases, every column with its source tag "
     "(real / simulated / calc / flag), sources, filled gaps per weather year, and the current assumptions.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "query", "description": "Run ONE read-only SQL SELECT (DuckDB) over the table `hours` (one row per "
     "weather_year x wait_year x hour). Aggregate in SQL; at most 200 rows come back.",
     "input_schema": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}},
    {"name": "one_minute_answer", "description": "The developer's main question answered for every weather year: "
     "cut hours / MWh / when, what homes cover and when, what's left, the cost of covering it with backup or pausing, "
     "the range across years, and the cost against waiting. Also says which data is real or simulated.",
     "input_schema": {"type": "object", "properties": {}}},
]
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
FUNCS = {"describe": answer.describe, "query": answer.query, "one_minute_answer": answer.one_minute_answer}


def check(text, outputs, question):
    """Numbers in the answer that no tool returned (years, hours of day and small counts excepted)."""
    seen = _numbers(outputs, []) + _numbers_in_text(question)
    return sorted({v for v in _numbers_in_text(text) if v > 24 and not 1990 <= v <= 2100 and not _grounded(v, seen)})


def _trace(record):
    TRACE_FILE.parent.mkdir(exist_ok=True)
    with TRACE_FILE.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


def run(question, history=None, client=None, verbose=False):
    """Answer one question. history: earlier turns of this chat as plain-text messages."""
    client = client or anthropic.Anthropic()
    messages = list(history or []) + [{"role": "user", "content": question}]
    steps, outputs, checked, started, text = [], [], False, time.time(), ""
    for turn in range(MAX_TURNS):
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM, tools=TOOL_SPECS + [WEB_SEARCH], messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason in ("refusal", "max_tokens"):
            text = f"Stopped ({resp.stop_reason})."
            break
        for b in resp.content:
            if b.type == "server_tool_use" and b.name == "web_search":
                steps.append({"tool": "web_search", "input": dict(b.input)})
            elif b.type == "text":
                for c in getattr(b, "citations", None) or []:
                    outputs.append({"cited": getattr(c, "cited_text", "")})
        if resp.stop_reason == "pause_turn":
            continue
        calls = [b for b in resp.content if b.type == "tool_use"]
        if not calls:                                            # Claude has written its answer
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            loose = check(text, outputs, question)
            if loose and not checked:                            # send it back once
                checked = True
                steps.append({"tool": "check", "input": {"not_in_any_tool_result": loose}})
                messages.append({"role": "user", "content": f"Check failed: these numbers are not in any tool result: "
                                 f"{loose}. Get them from a tool (query) or drop them. Then write the full answer again for the "
                                 f"developer, as if for the first time: don't mention this check."})
                continue
            if loose:
                text += f"\n\n_Check: {loose} could not be traced to a tool result._"
            break
        results = []
        for b in calls:
            t0 = time.time()
            try:
                out = FUNCS[b.name](**b.input) if b.name in FUNCS else {"error": f"unknown tool {b.name}"}
            except Exception as e:                               # bad SQL etc.: tell Claude, let it fix the call
                out = {"error": f"{type(e).__name__}: {e}"}
            outputs.append(out)
            steps.append({"tool": b.name, "input": dict(b.input), "ms": round(1000 * (time.time() - t0)), "error": out.get("error")})
            if verbose:
                print(f"[{turn}] {b.name} {json.dumps(dict(b.input))[:160]}" + (f"  ERROR {out['error'][:120]}" if out.get("error") else ""))
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str),
                            "is_error": "error" in out})
        messages.append({"role": "user", "content": results})
    result = {"answer": text, "steps": steps, "seconds": round(time.time() - started, 1)}
    _trace({"time": datetime.now().isoformat(timespec="seconds"), "question": question, **result})
    return result


if __name__ == "__main__":
    import sys
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Set ANTHROPIC_API_KEY in the shell or in .env to run the analyst.")
    r = run(" ".join(sys.argv[1:]) or "If we take the flexible connection, how often would we have to cut, how much of "
            "that can local homes cover, what's left for us to cover with backup power or by pausing work, and what does "
            "that cost compared with waiting four years?", verbose=True)
    print(f"\n{r['answer']}\n\n({len(r['steps'])} steps, {r['seconds']}s)")
