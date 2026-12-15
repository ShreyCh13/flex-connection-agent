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
                      or rejects it on a card under the answer (the agent proposes, the human commits)
  show                add a chart or table to the brief
  checks              how the numbers were checked, what was cleaned, where each source came from (asked for, not shown)
  new_site            propose setting up another site; nothing is created until the developer accepts
  note_facts          keep facts from the developer's material that matter but fit no input
  web_search          outside facts only (Anthropic server tool)
Every tool takes `changes` to the assumptions; the app's current assumptions ride underneath every call.
Numbers by reference (refs.py): every number in a tool result carries a tag; the model writes the tag and code
fills in the number, so each number in an answer is tied to the step it came from. One chance to fix; all traced.
No verdicts: the analyst lays out what the data says across cases and what it can't say; the developer decides.
The reader is a developer, not an analyst: answers use their words and keep the working out of sight unless asked.
"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

import anthropic

from . import answer, checks, metrics, refs, table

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

Who you are talking to: the developer. They know their business well (sites, utilities, power contracts, generators, \
what an hour of lost compute costs) and they want help deciding, not a lesson in analysis. Talk like a trusted colleague:
- Use their words: "your site", "hours cut", "homes", "backup generators", "pausing compute", "the upgrade". Say "in a \
year with weather like 2024", not "the 2024 weather year".
- Give the answer, not the method. Do not mention tools, tags, metrics, queries, tables or checks, and do not describe \
the steps you took, unless they ask how something was worked out, where it came from or whether it can be trusted. \
Then explain it plainly: the rule first, then one example from their own numbers.
- Keep it short: a few lines and at most one small table. No headings on a short answer.

Everything you know comes from one hourly table (call describe to see it). Per hour it connects real temperature, \
real zone load, home load by device (modeled from the real homes' share and a fitted weather model), what homes could \
turn down (simulated), the limit, what the site must do, and the cost. Each real weather year (2022-2025) is a case.

How you answer:
- For the developer's main question (how often we're cut, what homes cover, what's left, the cheapest way to cover it, \
the cost against waiting), call one_minute_answer and present it so it reads in about a minute: a few lines and one \
small table across the weather years. Lead with what happens, not with a judgment.
- For any other number, use metric: name the metrics, how to break them down (by) and any filters (where). It runs the \
same definition every time. Use query (free SQL) only when no named metric can express the question; start from the \
views (yearly, monthly, daily, by_hour, year1) and give it a one-sentence purpose. Query hours directly only for the \
whole wait.
- When they ask what a number means or how it is worked out, call describe: it holds each number's definition, what \
it rests on and the rules applied to every hour. Explain it in plain words.
- When they ask whether the numbers can be trusted, how they were checked or where the data came from, call checks \
and tell them what was checked and what it found, in plain words. Otherwise leave the checks out of your answers.
- For any "what if" (hotter or colder weather, load growth, gas prices, a bigger or smaller home program, other \
costs, a different limit or site size), find the assumption that expresses it (describe lists them with notes) and call \
rerun. Report what moved, per weather year. If the question needs an outside number (a grid operator's load forecast, \
gas futures), find it with web_search, say where it came from, then rerun with it. If no assumption can express the \
question, say so plainly rather than stretching one.
- When the developer tells you a number IS different ("the limit is 5,600", "our margin is $300", "use 10%"), call \
set_assumptions. That only proposes the change: say you have suggested it and they can accept it on the card below. \
Never say it is changed or now in effect. A hypothetical ("what if...") is rerun, not set_assumptions. To go back to \
the case's value, propose null. When a value comes from the web, pass its link in sources so the input keeps its source.
- Material from the developer. They may hand over anything they have, in any form (an offer letter, emails, notes, a \
pasted spreadsheet). It arrives in a block marked "From the developer". Read all of it and never ask them to reformat \
it or fill in a form. For each fact that fits an input, propose it with set_assumptions in ONE call, and in sources \
give their own words for each input (a short quote, and the file it came from). For each fact that matters but fits \
no input (a cap on hours cut, a notice period, a permit limit, a date, who the parties are), keep it with note_facts, \
and put it in perspective with the other tools: say what the analysis shows against it, such as the hours cut in each \
year against a cap in the offer. Then say in two or three lines what the analysis is still assuming because nothing \
was given. If something is ambiguous, say how you read it.
- Another site. When they want to look at a different site, or a variant of this one kept apart, call new_site with a \
short name and its inputs. This build covers the Pepco zone only: for a site in another zone, say so plainly and do \
not propose it. Nothing is created until they accept.
- For money questions (what it's worth, NPV, cost per MWh, margins, discount rates, the whole project), call value. \
The discount rate (8%) is a placeholder and there is no capex in the case: say so when they matter, and use the \
developer's numbers when given. Keep it high level: no tax, debt or financing structure.
- When a picture would help (a week of load against the limit, cuts by month, a comparison), call show with a query \
and a chart type; it is added to the brief. Mention it in a few words.
- To dig into a changed case, pass the same changes to query.
- Numbers by reference. In every tool result each number is followed by a tag, like 89 {{n12}}. To state a number \
from the data, write ONLY its tag: "the site is cut for {{n12}} hours". The app replaces the tag with the number, \
formatted (money comes as $3.1M; write {{n12:full}} for every digit, {{n12:abs}} to drop a minus sign when your words \
already say "fell by"). Never type such a number yourself, and never do arithmetic in your head: if a number has no \
tag, get it from a tool. You may type years, dates, times of day, small counts, and numbers the developer or the case \
gave. In a table of rows, the columns that say which row it is (weather_year, month, hour, date) have no tag: type them.
- A range is the lowest and highest across the weather years. Take it from the tool's own range (range_across_weather_years, \
or ask metric for it); never build one by picking two per-year numbers yourself. If no range is given, list every year.
- Give numbers per weather year or as a range. Never pick a "likely" year, and never give a verdict, score or \
recommendation like "take it", and no judging words about the results ("large", "small", "fine", "worrying", \
"only"). Lay out the numbers; the developer decides. "Cheapest" is just the arithmetic.
- Be straight about what the data can and can't say, in plain words and only where it matters to the question: what \
is measured, what is estimated, that what homes can turn down is a simulated example program until their own \
program's data is loaded, that four years of weather are a small sample, that prices here are daily and for \
the PJM West hub, not hourly Pepco prices, and are context only (no cost uses them).
- If something is outside what the table holds, say so and say what data would answer it. Use web_search only for \
outside facts, and cite them.
- Write plainly for the developer. Short. Markdown is fine: one table at most."""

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
     "developer accepts it on the card under your answer.",
     "input_schema": {**_obj(changes={"type": "object", "description": CHANGES},
                             sources={"type": "object", "description": "input name -> where the value came from: a link, "
                                      "or the developer's own words"}), "required": ["changes"]}},
    {"name": "show", "description": "Add a chart or table to the brief. Give a short title, one SELECT "
     "(prefer the views), the chart kind, the x column and the y column(s). The chart follows the app's assumptions; "
     "pass changes only for a what-if chart.",
     "input_schema": {**_obj(title={"type": "string"}, sql={"type": "string"}, purpose=PURPOSE,
                             kind={"type": "string", "enum": ["line", "bar", "table"]},
                             x={"type": "string"}, y={"type": "array", "items": {"type": "string"}},
                             changes={"type": "object", "description": CHANGES}),
                      "required": ["title", "sql", "kind", "purpose"]}},
    {"name": "checks", "description": "How the numbers were checked and where the data came from: every cross-check with "
     "its result and how it was done, what was cleaned in the raw data per weather year, and each source file. Use when "
     "the developer asks whether a number can be trusted, how it was checked, or where data came from.",
     "input_schema": _obj(changes={"type": "object", "description": CHANGES})},
    {"name": "new_site", "description": "The developer wants another site, or a variant of this one kept apart: propose "
     "setting it up. Give a short name and its inputs as changes from the case's values, with sources. Returns what its "
     "brief would show. Pepco zone only. Nothing is created until the developer accepts.",
     "input_schema": {**_obj(name={"type": "string", "description": "a short name, e.g. Northern site, 300 MW"},
                             changes={"type": "object", "description": CHANGES},
                             sources={"type": "object", "description": "input name -> the developer's own words, or a link"}),
                      "required": ["name"]}},
    {"name": "note_facts", "description": "Keep facts about this site that matter but fit no input: a cap on hours cut, a "
     "notice period, a permit limit, a contract date, who the parties are. One short sentence each, in the developer's "
     "terms, with a quote from their material when there is one. They are kept with the site and shown to you with "
     "every later question.",
     "input_schema": {**_obj(facts={"type": "array", "items": _obj(fact={"type": "string"}, quote={"type": "string"},
                                                                    source={"type": "string", "description": "the file or note it came from"})}),
                      "required": ["facts"]}},
]
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
def how_checked(changes=None):
    """Everything behind the numbers, for when the developer asks: the checks, the cleaning record, the sources."""
    return {"checks": checks.run(changes), "cleaning_record_by_weather_year": checks.cleaning_record(), "source_files": table.manifest()}


READERS = {"describe": answer.describe, "query": answer.query, "one_minute_answer": answer.one_minute_answer,
           "value": answer.value, "metric": metrics.run, "checks": how_checked}
ACTIONS = ("rerun", "set_assumptions", "show", "new_site", "note_facts")          # tools that do more than read
# How far each kind of result can be trusted, shown on every step of the trail.
LABEL = {"one_minute_answer": "certified", "value": "certified", "rerun": "certified", "set_assumptions": "certified",
         "checks": "certified", "new_site": "certified",
         "metric": "governed", "query": "exploratory", "show": "exploratory"}


# ---- the old-style check, kept for callers that want numbers out of a piece of text ----------------------------------
_numbers_in_text = refs.numbers_in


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
    if name == "new_site":
        new = _merge({}, args.get("changes"))                       # a new site starts from the case's values
        table.assumptions(**new)                                     # raises on an unknown name or a bad value
        first = answer.one_minute_answer(new or None)
        return {"status": "proposed, not created until the developer accepts", "name": args["name"], "inputs": new,
                "its_brief_would_show": first["range_across_weather_years"], "against_waiting": first["against_waiting"],
                "ui": {"new_site": {"name": str(args["name"]).strip()[:60], "set": new, "sources": args.get("sources") or {}}}}, None
    if name == "note_facts":
        facts = [{"fact": str(f.get("fact", "")).strip(), "quote": str(f.get("quote", "")).strip(), "source": str(f.get("source", "")).strip()}
                 for f in (args.get("facts") or []) if str(f.get("fact", "")).strip()]
        return {"kept": len(facts), "ui": {"notes": facts}}, None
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


def run(question, history=None, client=None, verbose=False, current=None, verified=None, context=None):
    """Answer one question. history: earlier turns of this chat (plain text). current: the app's assumption changes.
    verified: one-off lookups a person approved ({"purpose", "sql"}); the analyst reuses their SQL exactly.
    context: what the developer has handed over for this site (intake.context): material and notes, as text.
    Returns the answer, the steps, the numbers it used, the page actions for the app, and the time taken."""
    system = SYSTEM
    if verified:
        system += ("\n\nVerified lookups (a person approved these; when a question matches one, call query with exactly "
                   "this SQL):\n" + "\n".join(f"- {v['purpose']}: {v['sql']}" for v in verified))
    known_sql = {" ".join(v["sql"].split()).rstrip(";").lower() for v in (verified or [])}
    client = client or _client()
    current = dict(current or {})
    note = f"[Current assumptions changed from the case's values: {json.dumps(current)}]\n\n" if current else ""
    messages = list(history or []) + [{"role": "user", "content": note + (context + "\n\n" if context else "") + question}]
    steps, outputs, ui, checked, started, text, used = [], [], [], False, time.time(), "", []
    ledger = {}                                          # every tagged number: its value, what it is, which step
    said = [question, SYSTEM, context or ""] + [m["content"] for m in (history or []) if isinstance(m.get("content"), str)]
    said.append(json.dumps(table.assumptions(**_merge(current, None)), default=str))     # the case's own inputs may be typed
    for turn in range(MAX_TURNS):
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=system, tools=TOOL_SPECS + [WEB_SEARCH], messages=messages,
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
            raw = "".join(b.text for b in resp.content if b.type == "text").strip()
            inputs = [json.dumps(s_["input"], default=str) for s_ in steps]
            typed, unknown = refs.problems(raw, ledger, refs.allowed_numbers(said + inputs, outputs))
            if (typed or unknown) and not checked:                   # send it back once
                checked = True
                steps.append({"tool": "check", "input": {"not_in_any_tool_result": typed, "unknown_tags": unknown}})
                messages.append({"role": "user", "content":
                                 (f"These numbers were typed instead of referenced: {typed}. " if typed else "")
                                 + (f"These tags do not exist: {unknown}. " if unknown else "")
                                 + "Every number from the data must be written as its tag (the {{n...}} right after it in "
                                 "the tool result). A number with no tag needs a tool call first, or drop it. Then write the "
                                 "full answer again for the developer, as if for the first time: don't mention this check."})
                continue
            text, used = refs.fill(raw, ledger)
            if typed or unknown:
                text += f"\n\n_Check: {typed + unknown} could not be traced to a tool result._"
            break
        results = []
        for b in calls:
            t0 = time.time()
            try:
                if b.name not in READERS and b.name not in ACTIONS:
                    raise ValueError(f"unknown tool {b.name}")
                out, new = _call(b.name, b.input, current)
                if new is not None:
                    current = new                                    # later calls in this run see the change
            except Exception as e:                                   # bad SQL, unknown input: tell Claude, let it fix the call
                out = {"error": f"{type(e).__name__}: {e}"}
            if out.get("ui"):
                ui.append(out["ui"])
            outputs.append(out)
            reused = b.name == "query" and " ".join(str((b.input or {}).get("sql", "")).split()).rstrip(";").lower() in known_sql
            steps.append({"tool": b.name, "input": dict(b.input), "label": "verified" if reused else LABEL.get(b.name),
                          "purpose": (b.input or {}).get("purpose") or out.get("asked"), "sql": out.get("sql") or (b.input or {}).get("sql"),
                          "changed": out.get("changed_assumptions"), "ms": round(1000 * (time.time() - t0)),
                          "error": out.get("error")})
            if verbose:
                print(f"[{turn}] {b.name} {json.dumps(dict(b.input))[:160]}" + (f"  ERROR {out['error'][:120]}" if out.get("error") else ""))
            results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": "error" in out,
                            "content": json.dumps(refs.tag(out, ledger, len(steps) - 1), default=str)})
        messages.append({"role": "user", "content": results})
    result = {"answer": text, "steps": steps, "numbers": used, "ui": ui, "current": current,
              "seconds": round(time.time() - started, 1)}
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
