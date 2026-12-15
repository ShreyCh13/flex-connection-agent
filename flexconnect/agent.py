"""
agent.py - the analyst: Claude reads the question, calls tools (tools.py), and writes the answer. Code computes every
number; a check sends the answer back once if it quotes a number no tool returned. Every run is traced.

    question -> Claude -> tool calls -> results -> ... -> answer -> number check -> answer + page actions
"""
import json
import os
import re
import time
from datetime import datetime

import anthropic

from . import data, tools

MODEL, MAX_TURNS = "claude-opus-5-5", 12
TRACE = data.ROOT / "traces" / "agent_trace.jsonl"
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}

SYSTEM = """You are an energy analyst working for a data center developer. They can connect a 200 MW site in a \
constrained zone now, on a flexible connection, instead of waiting about 4 years for a grid upgrade. In any hour where \
zone load + the site would go over the zone's limit, the site cuts its grid draw by the excess. Enrolled homes (AC, \
water heaters, EV chargers) can turn down up to 4 hours a day to take part of the cut; onsite backup or pausing compute \
covers the rest.

You have a workspace of tables. `hours` is the case: every hour of four real weather years (2022-2025) in the Pepco \
zone, from temperature through zone load, home load by device, what homes could turn down, to what the site must do \
and what it costs. The user can also upload their own data; it appears as new tables.

How you work:
- The case's main question (how often we're cut, what homes cover, what's left, the cheapest way to cover it, the \
cost against waiting): call case_answer and present it to read in about a minute, with one small table across years.
- Anything else about the case: run_sql (case_info lists the columns). Aggregate in SQL; use wait_year = 1 for one \
year unless the question is about the whole wait.
- A hypothetical ("what if summers are hotter / gas doubles / the program is bigger"): what_if with the assumption \
that expresses it. A fact ("the limit is 5,600", "our margin is $300"): set_assumptions. If nothing expresses the \
question, say so plainly.
- Money (NPV, cost per MWh, discount rate, margin, capex, the whole project): money. The 8% rate is a placeholder and \
the case gives no capex; use the developer's numbers when given.
- Uploaded data: profile_table first. Say what it is, its span, step, gaps, likely units and time zone. If it's an \
hourly load series, simulate_load runs the case's rules on it (scale kW to MW; say whether timestamps start or end the \
hour). Clean or reshape with save_table; never claim to have changed an upload.
- When a picture helps, draw it with chart (in the chat). Mention it in a few words.
- Outside facts (a grid operator's forecast, today's gas price): web_search, cited, then use them as assumptions.

Rules:
- Every number you write comes from a tool result. Don't do arithmetic in your head; ask the data.
- Numbers per weather year or as a range. Never pick a "likely" year. No verdicts, scores or recommendations ("take \
it"), and no judging words about results ("large", "small", "only", "worrying"). The developer decides.
- Be straight about what the data can't say, only where it matters: simulated home flexibility, filled gaps, four \
weather years is a small sample, prices are daily and context only.
- Plain words for a business reader. Short. Markdown; one table at most."""

NUM = re.compile(r"\$?(\d[\d,]*\.?\d*)\s*(%|[kKmMbB]\b|billion|million|thousand)?")
SCALE = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "million": 1e6, "b": 1e9, "B": 1e9, "billion": 1e9}


def numbers(text):
    return [abs(float(raw.replace(",", ""))) * SCALE.get(unit, 1) for raw, unit in NUM.findall(str(text))
            if raw.replace(",", "").replace(".", "", 1).isdigit()]


def check(answer, outputs, question):
    """Numbers in the answer that no tool returned, within 2%. Signs are ignored ("fell by $15.7M"); labels count
    ("$300/MWh"); years, hours of day and small counts are skipped."""
    seen = numbers(json.dumps(outputs, default=str)) + numbers(question)
    return sorted({v for v in numbers(answer) if v > 24 and not 1990 <= v <= 2100
                   and not any(abs(v - s) <= max(0.5, 0.02 * s) for s in seen)})


def client():
    """The app's own key, straight to Anthropic. A shell may carry a proxy or token meant for another tool, and a pasted
    secret may carry quotes or its own name; both would make the API refuse the key."""
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        os.environ.pop(name, None)
    return anthropic.Anthropic(api_key=clean_key(os.environ.get("ANTHROPIC_API_KEY")))


def clean_key(value):
    m = re.search(r"sk-ant-[A-Za-z0-9_\-]+", value or "")
    return m.group(0) if m else None


def run(question, session, history=(), llm=None, verbose=False):
    """Answer one question in a session. Returns the answer, the steps taken and the seconds; page actions are left in
    session.ui and changed assumptions in session.current."""
    llm = llm or client()
    note = f"[Assumptions changed from the case: {json.dumps(session.current)}]\n\n" if session.current else ""
    messages = [*history, {"role": "user", "content": note + question}]
    steps, outputs, checked, started, answer = [], [], False, time.time(), ""
    for turn in range(MAX_TURNS):
        resp = llm.beta.messages.create(model=MODEL, max_tokens=16000, system=SYSTEM, tools=tools.SPECS + [WEB_SEARCH],
                                        messages=messages, output_config={"effort": "medium"},
                                        betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason in ("refusal", "max_tokens"):
            answer = f"Stopped ({resp.stop_reason})."
            break
        for b in resp.content:
            if b.type == "server_tool_use":
                steps.append({"tool": b.name, "input": dict(b.input)})
            elif b.type == "text":
                outputs += [getattr(c, "cited_text", "") for c in getattr(b, "citations", None) or []]
        if resp.stop_reason == "pause_turn":                         # a long web search: let it continue
            continue
        calls = [b for b in resp.content if b.type == "tool_use"]
        if not calls:
            answer = "".join(b.text for b in resp.content if b.type == "text").strip()
            loose = check(answer, outputs, question)
            if loose and not checked:                                # send it back once
                checked = True
                steps.append({"tool": "check", "input": {"not_in_any_tool_result": loose}})
                messages.append({"role": "user", "content": f"These numbers are not in any tool result: {loose}. Get "
                                 "them from a tool or drop them, then write the full answer again (don't mention this)."})
                continue
            answer += f"\n\n_Could not trace {loose} to a tool result._" if loose else ""
            break
        results = []
        for b in calls:
            t0 = time.time()
            try:
                out = tools.TOOLS[b.name](session, **b.input)
            except Exception as e:                                   # bad SQL, unknown column: Claude reads it and fixes the call
                out = {"error": f"{type(e).__name__}: {e}"}
            outputs.append(out)
            steps.append({"tool": b.name, "input": dict(b.input), "ms": round(1000 * (time.time() - t0)), "error": out.get("error")})
            if verbose:
                print(f"[{turn}] {b.name} {json.dumps(dict(b.input))[:150]}" + (f"  ERROR {out['error'][:120]}" if "error" in out else ""))
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str), "is_error": "error" in out})
        messages.append({"role": "user", "content": results})
    result = {"answer": answer, "steps": steps, "seconds": round(time.time() - started, 1)}
    TRACE.parent.mkdir(exist_ok=True)
    with TRACE.open("a") as f:
        f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), "question": question, **result}, default=str) + "\n")
    return result


if __name__ == "__main__":
    import sys
    if (data.ROOT / ".env").exists() and not os.environ.get("ANTHROPIC_API_KEY"):
        os.environ["ANTHROPIC_API_KEY"] = (data.ROOT / ".env").read_text().split("ANTHROPIC_API_KEY=", 1)[-1].split()[0]
    r = run(" ".join(sys.argv[1:]) or "How often would we be cut, what do homes cover, what's left, and what does it "
            "cost compared with waiting four years?", tools.Session(), verbose=True)
    print(f"\n{r['answer']}\n\n({len(r['steps'])} steps, {r['seconds']}s)")
