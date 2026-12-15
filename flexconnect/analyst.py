"""
analyst.py - the agent. A developer asks anything about the flexible connection; Claude answers from the hourly table.

The loop: Claude picks a tool -> code runs it -> the result goes back -> repeat until Claude writes its answer.
  describe            what data there is, where it comes from, its gaps, the assumptions
  metric              named metrics from the dictionary (metrics.yml), compiled to the same SQL every time
  query               free read-only SQL, for what no named metric can express (labelled exploratory)
  one_minute_answer   the case's question answered the same way every time, for every weather year
  rerun               any "what if": before and after a change to the assumptions, per weather year (incl. NPV)
  value               costs by resource, NPV of connecting flexibly now against waiting, how it moves with
                      discount rate and margin; a whole-project view when capex is given
  set_assumptions     propose new assumptions when the developer says a number is different; the developer accepts
                      or rejects it in the panel (the agent proposes, the human commits)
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

from . import answer, metrics, table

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
- For any other number, use metric: name the metrics, how to break them down (by) and any filters (where). It runs the \
same definition every time. Use query (free SQL) only when no named metric can express the question; start from the \
views (yearly, monthly, daily, by_hour, year1), give it a one-sentence purpose, and say in your answer that it was a \
one-off lookup. Query hours directly only for the whole wait.
- For any "what if" (hotter or colder weather, load growth, gas prices, a bigger or smaller home program, other \
costs, a different limit or site size), find the assumption that expresses it (describe lists them with notes) and call \
rerun. Report what moved, per weather year. If the question needs an outside number (a grid operator's load forecast, \
gas futures), find it with web_search, say where it came from, then rerun with it. If no assumption can express the \
question, say so plainly rather than stretching one.
- When the developer tells you a number IS different ("the limit is 5,600", "our margin is $300", "use 10%"), call \
set_assumptions. That only proposes the change: say you have proposed it and the developer can accept it in the panel. \
Never say it is changed or now in effect. A hypothetical ("what if...") is rerun, not set_assumptions. To go back to \
the case's value, propose null. When a value comes from the web, pass its link in sources so the input keeps its source.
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

PURPOSE = {"type": "string", "description": "One sentence for the developer on what this lookup finds, e.g. Cut hours in each weather year, one year of the wait."}
CHANGES = ("assumption -> value, e.g. {\"temp_shift_f\": 4} or {\"gas_usd_mmbtu\": 8, \"growth_pct\": 2}. "
           "Names: " + ", ".join(table.DEFAULTS))
_obj = lambda **props: {"type": "object", "properties": props}
TOOL_SPECS = [
    {"name": "describe", "description": "What the hourly table holds: cases, every column with its source tag "
     "(real / modeled / simulated / calc / flag), sources, filled gaps per weather year, the assumptions with notes.",
     "input_schema": _obj(changes={"type": "object", "description": CHANGES})},
    {"name": "metric", "description": "Look up named metrics (the governed way to get a number). Metrics: "
     + ", ".join(metrics.dictionary()["metrics"]) + ". Break down by / filter on: " + ", ".join(metrics.dictionary()["dimensions"])
     + ". One year of the wait per weather year unless whole_wait is true (then wait_year is also available).",
     "input_schema": {**_obj(metrics={"type": "array", "items": {"type": "string"}},
                             by={"type": "array", "items": {"type": "string"}},
                             where={"type": "object", "description": "filter -> a value, a list of values, or {\"min\": x, \"max\": y}, "
                                    "e.g. {\"weather_year\": 2024, \"month\": [6, 7, 8], \"temp_f\": {\"min\": 95}}"},
                             cut_hours_only={"type": "boolean", "description": "count only hours with a cut"},
                             order_by={"type": "string"}, descending={"type": "boolean"}, limit={"type": "integer"},
                             whole_wait={"type": "boolean"}, changes={"type": "object", "description": CHANGES}),
                      "required": ["metrics"]}},
    {"name": "query", "description": "Free SQL, for what no named metric can express. Run ONE read-only SQL SELECT (DuckDB). Views, each one year of the wait: yearly, "
     "monthly, daily, by_hour (sums per weather year and period) and year1 (every hourly row). The table hours holds "
     "every wait year; use it only for the whole wait. Aggregate in SQL; at most 200 rows come back.",
     "input_schema": {**_obj(sql={"type": "string"}, purpose=PURPOSE, changes={"type": "object", "description": CHANGES}),
                      "required": ["sql", "purpose"]}},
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
    {"name": "set_assumptions", "description": "The developer says a number is different: propose changing the app's "
     "assumptions (null = back to the case's value). Returns what would move, like rerun. Nothing changes until the "
     "developer accepts the proposal in the side panel.",
     "input_schema": {**_obj(changes={"type": "object", "description": CHANGES},
                             sources={"type": "object", "description": "input name -> where the value came from: a link, "
                                      "or the developer's own words"}), "required": ["changes"]}},
    {"name": "show", "description": "Pin a chart or table to the app's side panel. Give a short title, one SELECT "
     "(prefer the views), the chart kind, the x column and the y column(s). The chart follows the app's assumptions; "
     "pass changes only for a what-if chart.",
     "input_schema": {**_obj(title={"type": "string"}, sql={"type": "string"}, purpose=PURPOSE,
                             kind={"type": "string", "enum": ["line", "bar", "table"]},
                             x={"type": "string"}, y={"type": "array", "items": {"type": "string"}},
                             changes={"type": "object", "description": CHANGES}),
                      "required": ["title", "sql", "kind", "purpose"]}},
]
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
READERS = {"describe": answer.describe, "query": answer.query, "one_minute_answer": answer.one_minute_answer,
           "value": answer.value, "metric": metrics.run}
# How far each kind of result can be trusted, shown on every step of the trail.
LABEL = {"one_minute_answer": "certified", "value": "certified", "rerun": "certified", "set_assumptions": "certified",
         "metric": "governed", "query": "exploratory", "show": "exploratory"}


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
    asked = {k: v for k, v in (changes or {}).items() if k not in table.USER_ONLY}      # uploads are the developer's only
    out = {**(current or {}), **asked}
    return {k: v for k, v in out.items() if v is not None}


def _call(name, args, current):
    """Run one tool. Returns (result, new current assumptions or None)."""
    args = dict(args)
    if name == "rerun":
        return answer.rerun(args.get("changes") or {}, base_changes=current or None), None
    args.pop("purpose", None)                                        # for the trail only; the tools don't take it
    if name == "set_assumptions":
        new = _merge(current, args.get("changes"))
        table.assumptions(**new)                                     # raises on an unknown name
        if new == (current or {}):
            return {"note": "nothing would change"}, None
        out = answer.rerun(new | {k: None for k in (current or {}) if k not in new}, base_changes=current or None)
        impact = {y: {m: out["per_weather_year"][y][m] for m in ("cut_hours", "cost_per_year_usd", "npv_flexible_minus_waiting_usd")}
                  for y in out["per_weather_year"]}
        out["status"] = "proposed, not applied until the developer accepts"
        out["ui"] = {"propose": {"set": new, "was": dict(current or {}), "changed": out["changed_assumptions"], "impact": impact,
                                 "sources": args.get("sources") or {}}}
        return out, new
    if name == "show":
        pin_changes = args.pop("changes", None) or {}               # only what Claude asked for: the pin follows the app
        rows = answer.query(args["sql"], _merge(current, pin_changes) or None)
        spec = {"title": args["title"], "sql": args["sql"], "kind": args["kind"], "x": args.get("x"),
                "y": args.get("y") or [], "changes": pin_changes}
        out = {"pinned": args["title"], "row_count": rows["row_count"], "ui": {"pin": spec}}
        if rows.get("warning"):
            out["warning"] = rows["warning"]
        return out, None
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
            steps.append({"tool": b.name, "input": dict(b.input), "label": LABEL.get(b.name),
                          "purpose": (b.input or {}).get("purpose") or out.get("asked"), "sql": out.get("sql") or (b.input or {}).get("sql"),
                          "changed": out.get("changed_assumptions"), "ms": round(1000 * (time.time() - t0)),
                          "error": out.get("error")})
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
