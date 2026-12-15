"""
analyst.py - the agent. A developer asks anything about the flexible connection; Claude answers from the hourly table.

The loop: Claude picks a tool -> code runs it -> the result goes back -> repeat until Claude writes its answer.
  describe            what data there is, where it comes from, its gaps, the assumptions
  query               any read-only SQL over the hourly table (what happened, why, compare, how sure)
  one_minute_answer   the case's question answered the same way every time, for every weather year
  rerun               any "what if": before and after a change to the assumptions, per weather year (incl. NPV)
  value               costs by resource, NPV of connecting flexibly now against waiting, how it moves with
                      discount rate and margin; a whole-project view when capex is given
  set_assumptions     change the app's assumptions when the developer says a number is different (the panel updates)
  show                pin a chart or table to the app's side panel
  web_search          outside facts only (Anthropic server tool)
Every tool takes `changes` to the assumptions; the app's current assumptions ride underneath every call.
Checks: every number in the answer must appear in a tool result (one chance to fix); every run is traced.
No verdicts: the analyst lays out what the data says across cases and what it can't say; the developer decides.
"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

import anthropic

from . import answer, table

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

Everything you know comes from one hourly table (call describe to see it). Per hour it connects real temperature, \
real zone load, home load by device (modeled from the real homes' share and a fitted weather model), what homes could \
turn down (simulated), the limit, what the site must do, and the cost. Each real weather year (2022-2025) is a case.

How you answer:
- For the developer's main question (how often we're cut, what homes cover, what's left, the cheapest way to cover it, \
the cost against waiting), call one_minute_answer and present it so it reads in about a minute: a few lines and one \
small table across the weather years. Lead with what happens, not with a judgment.
- For anything else, use query: write one SELECT over the table `hours` and aggregate in SQL (counts, sums, by month or \
hour, top days). Use describe first if you need column names. Filter wait_year = 1 for one year of a case unless the \
question is about the whole wait.
- For any "what if" (hotter or colder weather, load growth, gas prices, a bigger or smaller home program, other \
costs, a different limit or site size), find the assumption that expresses it (describe lists them with notes) and call \
rerun. Report what moved, per weather year. If the question needs an outside number (a grid operator's load forecast, \
gas futures), find it with web_search, say where it came from, then rerun with it. If no assumption can express the \
question, say so plainly rather than stretching one.
- When the developer tells you a number IS different ("the limit is 5,600", "our margin is $300", "use 10%"), call \
set_assumptions: the app's assumptions change and everything after uses them. A hypothetical ("what if...") is rerun, \
not set_assumptions. To go back to the case's value, set it to null.
- For money questions (what it's worth, NPV, cost per MWh, margins, discount rates, the whole project), call value. \
The discount rate (8%) is a placeholder and there is no capex in the case: say so when they matter, and use the \
developer's numbers when given. Keep it high level: no tax, debt or financing structure.
- When a picture would help (a week of load against the limit, cuts by month, a comparison), call show with a query \
and a chart type; it appears in the side panel. Mention it in a few words.
- To dig into a changed case, pass the same changes to query.
- Every number you write must come from a tool result. Don't do arithmetic in your head; ask the table.
- Give numbers per weather year or as a range. Never pick a "likely" year, and never give a verdict, score or \
recommendation like "take it", and no judging words about the results ("large", "small", "fine", "worrying", \
"only"). Lay out the numbers; the developer decides. "Cheapest" is just the arithmetic.
- Be straight about what the data can and can't say, in plain words and only where it matters to the question: which \
numbers are real, simulated or filled, that four weather years are a small sample, that prices here are daily and for \
the PJM West hub, not hourly Pepco prices, and are context only (no cost uses them).
- If something is outside what the table holds, say so and say what data would answer it. Use web_search only for \
outside facts, and cite them.
- Write plainly for a business reader. Short. Markdown is fine: one table at most."""

CHANGES = ("assumption -> value, e.g. {\"temp_shift_f\": 4} or {\"gas_usd_mmbtu\": 8, \"growth_pct\": 2}. "
           "Names: " + ", ".join(table.DEFAULTS))
_obj = lambda **props: {"type": "object", "properties": props}
TOOL_SPECS = [
    {"name": "describe", "description": "What the hourly table holds: cases, every column with its source tag "
     "(real / modeled / simulated / calc / flag), sources, filled gaps per weather year, the assumptions with notes.",
     "input_schema": _obj(changes={"type": "object", "description": CHANGES})},
    {"name": "query", "description": "Run ONE read-only SQL SELECT (DuckDB) over the table `hours` (one row per "
     "weather_year x wait_year x hour). Aggregate in SQL; at most 200 rows come back.",
     "input_schema": {**_obj(sql={"type": "string"}, changes={"type": "object", "description": CHANGES}), "required": ["sql"]}},
    {"name": "one_minute_answer", "description": "The developer's main question answered for every weather year: "
     "cut hours / MWh / when, what homes cover and when, what's left, the cost of covering it with backup or pausing, "
     "the range across years, and the cost against waiting. Also says which data is real or simulated.",
     "input_schema": _obj(changes={"type": "object", "description": CHANGES})},
    {"name": "value", "description": "Money: cost by resource per weather year (homes, backup, pausing), cost per MWh "
     "the site ran, NPV of connecting flexibly now minus waiting (wait years only; both paths match afterwards), its "
     "range by discount rate and by margin, and the margin at which both paths are equal. With capex_usd_per_mw in "
     "changes, also the whole project built now against built after the wait.",
     "input_schema": _obj(changes={"type": "object", "description": CHANGES})},
    {"name": "rerun", "description": "What if: the one-minute numbers and NPV per weather year before and after "
     "changing assumptions, with what moved and when the cuts now happen. Does not change the app.",
     "input_schema": {**_obj(changes={"type": "object", "description": CHANGES}), "required": ["changes"]}},
    {"name": "set_assumptions", "description": "The developer says a number is different: change the app's "
     "assumptions (null = back to the case's value). Returns what moved, like rerun, and updates the side panel.",
     "input_schema": {**_obj(changes={"type": "object", "description": CHANGES}), "required": ["changes"]}},
    {"name": "show", "description": "Pin a chart or table to the app's side panel. Give a short title, one SELECT over "
     "`hours`, the chart kind, the x column and the y column(s).",
     "input_schema": {**_obj(title={"type": "string"}, sql={"type": "string"},
                             kind={"type": "string", "enum": ["line", "bar", "table"]},
                             x={"type": "string"}, y={"type": "array", "items": {"type": "string"}},
                             changes={"type": "object", "description": CHANGES}),
                      "required": ["title", "sql", "kind"]}},
]
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
READERS = {"describe": answer.describe, "query": answer.query, "one_minute_answer": answer.one_minute_answer,
           "value": answer.value}


# ---- the number check: every number in the answer must come from a tool ----------------------------------------------
NUM = re.compile(r"\$?(\d[\d,]*\.?\d*)\s*(%|[kKmMbB]\b|billion|million|thousand)?")
SCALE = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "million": 1e6, "b": 1e9, "B": 1e9, "billion": 1e9}


def _numbers_in_text(text):
    out = []
    for raw, unit in NUM.findall(text):
        try:
            out.append(abs(float(raw.replace(",", ""))) * SCALE.get(unit, 1))
        except ValueError:
            pass
    return out


def _numbers(obj, found):
    if isinstance(obj, bool):
        return found
    if isinstance(obj, (int, float)):
        found.append(abs(float(obj)))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            found.extend(_numbers_in_text(str(k)))           # labels count too ("$300/MWh")
            _numbers(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _numbers(v, found)
    elif isinstance(obj, str):
        found.extend(_numbers_in_text(obj))
    return found


def check(text, outputs, question):
    """Numbers in the answer that no tool returned, within 2% (years, hours of day and small counts excepted).
    Signs are ignored: answers say 'fell by $15.7M' for a change of -15,700,000."""
    seen = _numbers(outputs, []) + _numbers_in_text(question)
    near = lambda v: any(abs(v - s) <= max(0.5, 0.02 * s) for s in seen)
    return sorted({v for v in _numbers_in_text(text) if v > 24 and not 1990 <= v <= 2100 and not near(v)})


# ---- running tools ---------------------------------------------------------------------------------------------------
def _merge(current, changes):
    """Current assumptions with changes on top; None means back to the case's value."""
    out = {**(current or {}), **(changes or {})}
    return {k: v for k, v in out.items() if v is not None}


def _call(name, args, current):
    """Run one tool. Returns (result, new current assumptions or None)."""
    args = dict(args)
    if name == "rerun":
        return answer.rerun(args.get("changes") or {}, base_changes=current or None), None
    if name == "set_assumptions":
        new = _merge(current, args.get("changes"))
        table.assumptions(**new)                                     # raises on an unknown name
        out = answer.rerun({k: v for k, v in new.items()} | {k: None for k in (current or {}) if k not in new},
                           base_changes=current or None) if new != (current or {}) else {"note": "nothing changed"}
        out["ui"] = {"set": new}
        return out, new
    if name == "show":
        a = _merge(current, args.pop("changes", None))
        rows = answer.query(args["sql"], a or None)
        spec = {"title": args["title"], "sql": args["sql"], "kind": args["kind"], "x": args.get("x"),
                "y": args.get("y") or [], "changes": a}
        return {"pinned": args["title"], "row_count": rows["row_count"], "ui": {"pin": spec}}, None
    args["changes"] = _merge(current, args.get("changes")) or None
    return READERS[name](**args), None


def _trace(record):
    TRACE_FILE.parent.mkdir(exist_ok=True)
    with TRACE_FILE.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


def _client():
    """The app's own key, sent straight to Anthropic. A shell can carry a proxy address or a token meant for another
    tool (ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN); the SDK would pick those up and the key would be refused."""
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        os.environ.pop(name, None)
    return anthropic.Anthropic(api_key=clean_key(os.environ.get("ANTHROPIC_API_KEY")))


def clean_key(value):
    """The Anthropic key inside whatever was pasted: quotes, spaces or the whole 'NAME = "..."' line around it are
    dropped. None if there is no key in it (the API then answers 401 Invalid bearer token)."""
    m = re.search(r"sk-ant-[A-Za-z0-9_\-]+", value or "")
    return m.group(0) if m else None


def run(question, history=None, client=None, verbose=False, current=None):
    """Answer one question. history: earlier turns of this chat (plain text). current: the app's assumption changes.
    Returns the answer, the steps, the page actions for the app (set assumptions, pin), and the time taken."""
    client = client or _client()
    current = dict(current or {})
    note = f"[Current assumptions changed from the case's values: {json.dumps(current)}]\n\n" if current else ""
    messages = list(history or []) + [{"role": "user", "content": note + question}]
    steps, outputs, ui, checked, started, text = [], [], [], False, time.time(), ""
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
        if resp.stop_reason == "pause_turn":                         # a long server-side search: let it continue
            continue
        calls = [b for b in resp.content if b.type == "tool_use"]
        if not calls:                                                # Claude has written its answer
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            loose = check(text, outputs, question)
            if loose and not checked:                                # send it back once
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
                if b.name not in READERS and b.name not in ("rerun", "set_assumptions", "show"):
                    raise ValueError(f"unknown tool {b.name}")
                out, new = _call(b.name, b.input, current)
                if new is not None:
                    current = new                                    # later calls in this run see the change
            except Exception as e:                                   # bad SQL, unknown input: tell Claude, let it fix the call
                out = {"error": f"{type(e).__name__}: {e}"}
            if out.get("ui"):
                ui.append(out["ui"])
            outputs.append(out)
            steps.append({"tool": b.name, "input": dict(b.input), "ms": round(1000 * (time.time() - t0)), "error": out.get("error")})
            if verbose:
                print(f"[{turn}] {b.name} {json.dumps(dict(b.input))[:160]}" + (f"  ERROR {out['error'][:120]}" if out.get("error") else ""))
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str),
                            "is_error": "error" in out})
        messages.append({"role": "user", "content": results})
    result = {"answer": text, "steps": steps, "ui": ui, "current": current, "seconds": round(time.time() - started, 1)}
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
