"""
agent.py - the agent. Claude reads the question, picks tools, the code runs them, results go back,
and it loops until Claude calls submit_answer.

The parts of the agent, each in one place:
  MODEL + SYSTEM   who it is and the rules                 (below)
  TOOLS            the engine functions it may call         (tools.py, described in TOOL_SPECS)
  MEMORY           short-term: chat history; long-term: memory.json (client-confirmed assumptions)
  GUARDRAILS       input checks (tools.validate), turn limit, number grounding check, needs_human
  TRACING          every tool call and answer appended to traces/agent_trace.jsonl
  OUTPUT SCHEMA    submit_answer: answer, key numbers, assumptions, confidence, needs_human
  EVALS            evals.py

Run:  .venv/bin/python agent.py "How many hours would we be cut, and what does it cost?"
Needs ANTHROPIC_API_KEY in the shell or in a .env file next to this script.
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import anthropic

import memory
import tools

HERE = Path(__file__).parent
if not os.environ.get("ANTHROPIC_API_KEY") and (HERE / ".env").exists():          # read a local .env, never print it
    for line in (HERE / ".env").read_text().splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            os.environ["ANTHROPIC_API_KEY"] = line.split("=", 1)[1].strip().strip('"')

MODEL = "claude-opus-5-5"
MAX_TURNS = 10
TRACE_FILE = HERE / "traces" / "agent_trace.jsonl"

SYSTEM = """You answer a data center developer's questions about a flexible grid connection: a 200 MW data center \
in the PJM Pepco zone connects now, but must cut its grid draw in any hour where zone load + data center > zone limit. \
Enrolled homes can turn down for up to 4 hours a day to reduce those cuts. The alternative is waiting 4 years for an upgrade.

Rules:
- Get every number from a tool. Never calculate, round into new figures, or estimate a number yourself.
- Broad questions: start with scenario_summary. "When": breakdown or cut_days. One day: day_detail.
  Several years or load growth: yearly_outlook. How to cover the shortfall: cover_options. Data quality: data_check.
- When the user changes an input, pass it in `overrides` (e.g. "limit 100 MW lower" -> peak_offset_mw 450;
  "homes cost $300" -> home_cost 300). Say which inputs you changed.
- If the user states a lasting fact about their site (e.g. "our permit allows 100 backup hours"), save it with remember_assumption.
- Zone load is REAL (EIA-930). Home flexibility and forecast error are SIMULATED. Say so when it matters to the answer.
- If a question is outside what the tools cover (site choice, legal or permitting advice, tariffs, financing), say so and set needs_human.
- Finish by calling submit_answer once. The answer must be readable in under a minute: lead with the answer, short sentences."""

# ---- tool schemas the model sees ------------------------------------------------------------------
OVERRIDES = {
    "type": "object",
    "description": "Inputs to change from the defaults. Leave out to use defaults and saved assumptions.",
    "additionalProperties": False,
    "properties": {
        "dc_mw": {"type": "number", "description": "Data center size, MW (default 200)"},
        "peak_offset_mw": {"type": "number", "description": "Zone limit = 2025 peak minus this (default 350)"},
        "limit_mw": {"type": ["number", "null"], "description": "Set the zone limit directly, MW"},
        "growth_pct": {"type": "number", "description": "Zone load growth per year during the wait, %"},
        "wait_years": {"type": "integer", "description": "Upgrade wait, years (default 4)"},
        "home_cost": {"type": "number", "description": "$/MWh for home turn-down (default 150)"},
        "backup_cost": {"type": "number", "description": "$/MWh onsite backup (default 250)"},
        "pause_cost": {"type": "number", "description": "$/MWh lost margin when pausing compute (default 600)"},
        "home_hours_per_day": {"type": "integer", "description": "Max hours a day homes can be called (default 4)"},
        "home_scale": {"type": "number", "description": "Multiplier on enrolled home MW (default 1)"},
        "homes_rule": {"type": "string", "enum": ["brief", "physical"],
                       "description": "brief: each home MW = one DC MW not cut. physical: homes can't help when the zone alone is over the limit"},
        "backup_mw": {"type": "number", "description": "Onsite backup capacity, MW (default 200)"},
        "backup_hour_cap": {"type": ["number", "null"], "description": "Max backup run hours a year (e.g. permit)"},
        "fcst_mape_pct": {"type": "number", "description": "Forecast error when scheduling homes, % (0 = perfect foresight, 3 = day-ahead)"},
        "weather_years": {"type": "array", "items": {"type": "integer", "enum": [2022, 2023, 2024, 2025]},
                          "description": "Which real weather years to use (default all four)"},
    },
}


def _spec(name, description, props=None, required=None):
    props = dict(props or {})
    props["overrides"] = OVERRIDES
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": props, "required": required or []}}


TOOL_SPECS = [
    _spec("scenario_summary", "The full answer for an expected year: cuts (hours, MWh, when, worst days), homes covered, "
          "what is left for the DC, cheapest cover, flex cost vs the cost of waiting, flags."),
    _spec("breakdown", "MWh of cuts split into homes / backup / pause, by month or by hour of day (EST).",
          {"by": {"type": "string", "enum": ["month", "hour"]}}, ["by"]),
    _spec("cut_days", "Days with cuts in one real weather year, worst first: date, hours, MWh.",
          {"weather_year": {"type": "integer", "enum": [2022, 2023, 2024, 2025]}, "top": {"type": "integer"}}, ["weather_year"]),
    _spec("day_detail", "One day hour by hour: zone load, forecast, homes called, DC cut, backup, pause, day cost.",
          {"date": {"type": "string", "description": "YYYY-MM-DD in 2022-2025"}}, ["date"]),
    _spec("cover_options", "Annual cost of three ways to cover what is left (backup first, capped backup, pause only) and the cheapest."),
    _spec("yearly_outlook", "Each wait year with load growth: cut hours P50/P90, backup hours P90, share of load the grid serves, cost."),
    {"name": "data_check", "description": "Data quality of the real zone load: hours, nulls, duplicates, peaks.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "remember_assumption", "description": "Save a client-confirmed input so later answers use it.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string", "enum": sorted(OVERRIDES["properties"])},
                                                       "value": {}, "reason": {"type": "string"}}, "required": ["name", "value"]}},
    {"name": "forget_assumption", "description": "Remove a saved assumption.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "submit_answer", "description": "Give the final answer. Call exactly once, at the end.",
     "input_schema": {"type": "object", "required": ["answer", "key_numbers", "confidence", "needs_human"], "properties": {
         "answer": {"type": "string", "description": "Plain English, readable in under a minute."},
         "key_numbers": {"type": "array", "description": "Each number used, copied from a tool result.", "items": {
             "type": "object", "required": ["label", "value", "unit", "tool"],
             "properties": {"label": {"type": "string"}, "value": {"type": "number"}, "unit": {"type": "string"},
                            "tool": {"type": "string"}}}},
         "inputs_changed": {"type": "object", "description": "Inputs changed from the defaults for this answer."},
         "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
         "needs_human": {"type": "boolean", "description": "True if out of scope or the data looked wrong."}}}},
]


# ---- running a tool: merge inputs, call the engine ------------------------------------------------
def _run_tool(name, args, base_overrides):
    if name == "data_check":
        return tools.data_check()
    if name == "remember_assumption":
        return memory.remember_assumption(args["name"], args["value"], args.get("reason", ""))
    if name == "forget_assumption":
        return memory.forget_assumption(args["name"])
    overrides = {**memory.as_overrides(), **base_overrides, **(args.pop("overrides", None) or {})}
    fn = {"scenario_summary": tools.scenario_summary, "breakdown": tools.breakdown, "cut_days": tools.cut_days,
          "day_detail": tools.day_detail, "cover_options": tools.cover_options, "yearly_outlook": tools.yearly_outlook}[name]
    out = fn(overrides=overrides, **args)
    return {"rows": out} if isinstance(out, list) else out


# ---- guardrail: every key number must appear in some tool result ----------------------------------
def _numbers_in(obj, found):
    if isinstance(obj, bool):
        return found
    if isinstance(obj, (int, float)):
        found.append(float(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _numbers_in(v, found)
            try:
                found.append(float(k))
            except (TypeError, ValueError):
                pass
    elif isinstance(obj, list):
        for v in obj:
            _numbers_in(v, found)
    return found


def ungrounded_numbers(key_numbers, tool_outputs):
    seen = _numbers_in(tool_outputs, [])
    return [k for k in key_numbers
            if not any(abs(k["value"] - v) <= max(0.5, 0.01 * abs(v)) for v in seen)]


def _trace(record):
    TRACE_FILE.parent.mkdir(exist_ok=True)
    with TRACE_FILE.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


# ---- the loop ----------------------------------------------------------------------------------------
def run(question, history=None, base_overrides=None, client=None, verbose=False):
    """Answer one question. history: earlier [{"role", "content"}] text turns. base_overrides: inputs set in the app."""
    client = client or anthropic.Anthropic()
    base_overrides = base_overrides or {}
    context = f"Inputs set in the app: {base_overrides or 'defaults'}. Saved client assumptions: {memory.as_overrides() or 'none'}."
    messages = list(history or []) + [{"role": "user", "content": f"{context}\n\nQuestion: {question}"}]
    steps, outputs, started = [], [], time.time()

    for turn in range(MAX_TURNS):
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM, tools=TOOL_SPECS, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")   # if a request is declined, retry on a fallback model
        if resp.stop_reason in ("refusal", "max_tokens"):
            result = {"answer": f"Stopped: {resp.stop_reason}.", "key_numbers": [], "confidence": "low", "needs_human": True}
            break
        messages.append({"role": "assistant", "content": resp.content})   # keep all blocks (incl. thinking) unchanged

        results, final = [], None
        for block in resp.content:
            if block.type != "tool_use":
                continue
            if block.name == "submit_answer":
                final = dict(block.input)
                continue
            t0 = time.time()
            try:
                out = _run_tool(block.name, dict(block.input), base_overrides)
            except Exception as e:                         # a tool crash goes back to the model as an error
                out = {"error": f"{type(e).__name__}: {e}"}
            steps.append({"tool": block.name, "input": block.input, "ms": round(1000 * (time.time() - t0)),
                          "error": out.get("error")})
            outputs.append(out)
            if verbose:
                print(f"[turn {turn}] {block.name}({json.dumps(block.input)[:120]}) -> {json.dumps(out, default=str)[:160]}")
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out, default=str),
                            "is_error": "error" in out})
        if final is not None:
            result = final
            break
        messages.append({"role": "user", "content": results or "Please finish by calling submit_answer."})
    else:
        result = {"answer": "Stopped: hit the turn limit.", "key_numbers": [], "confidence": "low", "needs_human": True}

    bad = ungrounded_numbers(result.get("key_numbers", []), outputs)
    if bad:                                                # a number the tools never produced: flag it, don't hide it
        result["ungrounded_numbers"] = bad
        result["confidence"], result["needs_human"] = "low", True
    result["steps"] = steps
    _trace({"time": datetime.now().isoformat(timespec="seconds"), "question": question, "base_overrides": base_overrides,
            "steps": steps, "result": {k: v for k, v in result.items() if k != "steps"}, "seconds": round(time.time() - started, 1)})
    return result


if __name__ == "__main__":
    r = run(" ".join(sys.argv[1:]) or "How often would we be cut, and what does it cost compared with waiting?", verbose=True)
    print("\n" + r["answer"])
    for k in r.get("key_numbers", []):
        print(f"  - {k['label']}: {k['value']:,} {k['unit']}  ({k['tool']})")
    print(f"confidence={r['confidence']} needs_human={r['needs_human']}")
