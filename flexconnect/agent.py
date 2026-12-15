"""
agent.py - the analyst agent. Claude reads the question, decides what to do (find the site, set it up, analyze,
test what matters, pick charts), calls tools, and loops until it submits an answer.

The parts, each in one place:
  MODEL + SYSTEM    who it is, how it works through a question, its rules
  TOOLS             tools.py, described to the model in TOOL_SPECS
  MEMORY            short-term: the chat history; long-term: site profiles (sites.py)
  GUARDRAILS        input checks (inputs.validate), turn limit, number grounding, needs_human
  TRACING           every question, tool call and answer appended to traces/agent_trace.jsonl
  OUTPUT SCHEMA     submit_answer: answer, metric cards, charts, inputs changed, follow-up, confidence, needs_human
"""
import json
import os
import time
from datetime import datetime
from pathlib import Path

import anthropic

from . import charts, inputs, tools

ROOT = Path(__file__).resolve().parent.parent
if not os.environ.get("ANTHROPIC_API_KEY") and (ROOT / ".env").exists():          # read a local .env, never print it
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            os.environ["ANTHROPIC_API_KEY"] = line.split("=", 1)[1].strip().strip('"')

MODEL = "claude-opus-5-5"
MAX_TURNS = 12
TRACE_FILE = ROOT / "traces" / "agent_trace.jsonl"

SYSTEM = """You are an analyst for data center developers weighing a flexible grid connection: the site connects now, \
but in any hour where zone load + the site would exceed the zone limit, it must cut its grid draw by the excess. \
Enrolled homes can turn down for a few hours a day to share the cut. The alternative is waiting years for an upgrade.

You serve many developers. Each has site profiles that hold their confirmed inputs; everything else uses defaults.

How you work through a question:
1. Know the site. Use the site the app says is selected. For a new site, get only what is missing (where it is, how many MW),
   look the zone up with find_zone, and create it. If you must ask, ask one short question in submit_answer.
2. Answer with tools: analyze for the full picture; breakdown or cut_days for "when"; day_detail for one day;
   yearly_outlook for the years of the wait; cover_options for how to cover the shortfall; compare_sites across sites.
3. Be clear about defaults. Say which inputs behind the answer are still defaults. When you give a recommendation for a site
   for the first time, or the user asks how sure you are, run sensitivity and name the input worth confirming first.
4. Input changes: a one-question "what if" goes in what_if. A lasting fact about their site (from an offer letter, a permit,
   their own numbers) is saved with set_input, with a note on where it came from.
5. Finish with submit_answer: lead with the answer in plain words, under a minute to read. Add up to 4 metric cards and up to
   2 charts that show the answer best. Suggest one useful next question.

Rules:
- Every number comes from a tool. Never calculate, combine or estimate numbers yourself.
- Zone load is real (EIA-930). Home flexibility is a simulated sample unless the site uploaded its own. Say so when it matters.
- Outside what the tools cover (which site to buy, legal or permitting advice, tariff negotiation, financing): say so and set needs_human."""

# ---- tool schemas the model sees -------------------------------------------------------------------------
WHAT_IF = {"type": "object", "description": "Inputs changed for this question only (not saved), e.g. {\"home_cost\": 300}.",
           "properties": {i.name: {"description": f"{i.label} ({i.unit}). {i.why}"} for i in inputs.INPUTS}, "additionalProperties": False}
SITE = {"type": "string", "description": "Site id, e.g. example-pepco-200"}


def _spec(name, description, props=None, required=("site_id",), what_if=True):
    props = {"site_id": SITE, **(props or {})}
    if what_if:
        props["what_if"] = WHAT_IF
    return {"name": name, "description": description, "input_schema": {"type": "object", "properties": props, "required": list(required)}}


TOOL_SPECS = [
    {"name": "find_zone", "description": tools.find_zone.__doc__.strip(),
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "list_sites", "description": tools.list_sites.__doc__.strip(), "input_schema": {"type": "object", "properties": {}}},
    _spec("get_site", tools.get_site.__doc__.strip(), what_if=False),
    _spec("create_site", tools.create_site.__doc__.strip(),
          {"name": {"type": "string"}, "developer": {"type": "string"}, "zone": {"type": "string"}, "dc_mw": {"type": "number"}},
          ("site_id", "name", "developer", "zone"), what_if=False),
    _spec("set_input", tools.set_input.__doc__.strip(),
          {"name": {"type": "string", "enum": list(inputs.BY_NAME)}, "value": {}, "note": {"type": "string"}}, ("site_id", "name", "value"), what_if=False),
    _spec("analyze", tools.analyze.__doc__.strip()),
    _spec("breakdown", tools.breakdown.__doc__.strip(), {"by": {"type": "string", "enum": ["month", "hour"]}}),
    _spec("cut_days", tools.cut_days.__doc__.strip(), {"weather_year": {"type": "integer", "enum": [2022, 2023, 2024, 2025]}, "top": {"type": "integer"}}),
    _spec("day_detail", tools.day_detail.__doc__.strip(), {"date": {"type": "string", "description": "YYYY-MM-DD, 2022-2025"}}, ("site_id", "date")),
    _spec("cover_options", tools.cover_options.__doc__.strip()),
    _spec("yearly_outlook", tools.yearly_outlook.__doc__.strip()),
    _spec("sensitivity", tools.sensitivity.__doc__.strip(), what_if=False),
    {"name": "compare_sites", "description": tools.compare_sites.__doc__.strip(),
     "input_schema": {"type": "object", "properties": {"site_ids": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "data_check", "description": tools.data_check.__doc__.strip(),
     "input_schema": {"type": "object", "properties": {"zone": {"type": "string"}}, "required": ["zone"]}},
    {"name": "submit_answer", "description": "Give the final answer (or one short question back). Call exactly once, at the end.",
     "input_schema": {"type": "object", "required": ["answer", "confidence", "needs_human"], "properties": {
         "answer": {"type": "string", "description": "Plain English, readable in under a minute. Lead with the answer."},
         "metrics": {"type": "array", "description": "Up to 4 metric cards, each copied from a tool result.", "items": {
             "type": "object", "required": ["label", "value", "unit"],
             "properties": {"label": {"type": "string"}, "value": {"type": "number"}, "unit": {"type": "string"}}}},
         "charts": {"type": "array", "description": "Up to 2 charts.", "items": {
             "type": "object", "required": ["type", "site_id"],
             "properties": {"type": {"type": "string", "enum": list(charts.CHART_TYPES),
                                     "description": "; ".join(f"{k}: {v}" for k, v in charts.CHART_TYPES.items())},
                            "site_id": {"type": "string"}, "date": {"type": "string"}, "what_if": {"type": "object"},
                            "site_ids": {"type": "array", "items": {"type": "string"}}}}},
         "inputs_changed": {"type": "object", "description": "What-ifs used or inputs saved for this answer."},
         "follow_up": {"type": "string", "description": "One useful next question the developer could ask."},
         "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
         "needs_human": {"type": "boolean", "description": "True if out of scope or the data looked wrong."}}}},
]
FUNCS = {s["name"]: getattr(tools, s["name"]) for s in TOOL_SPECS if s["name"] != "submit_answer"}


# ---- guardrail: every metric must match a number some tool returned ----------------------------------------
def _numbers(obj, found):
    if isinstance(obj, bool):
        return found
    if isinstance(obj, (int, float)):
        found.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _numbers(v, found)
    return found


def ungrounded(metrics, outputs):
    seen = _numbers(outputs, [])
    return [m for m in metrics if not any(abs(m["value"] - v) <= max(0.5, 0.01 * abs(v)) for v in seen)]


def _trace(record):
    TRACE_FILE.parent.mkdir(exist_ok=True)
    with TRACE_FILE.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


# ---- the loop ----------------------------------------------------------------------------------------------
def run(question, site_id=None, history=None, client=None, verbose=False):
    """Answer one question. site_id: the site selected in the app (may be None). history: earlier text turns."""
    client = client or anthropic.Anthropic()
    context = f"Selected site: {site_id or 'none'}."
    messages = list(history or []) + [{"role": "user", "content": f"{context}\n\n{question}"}]
    steps, outputs, started = [], [], time.time()

    for turn in range(MAX_TURNS):
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM, tools=TOOL_SPECS, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")      # a declined request retries on a fallback model
        if resp.stop_reason in ("refusal", "max_tokens"):
            result = {"answer": f"Stopped: {resp.stop_reason}.", "confidence": "low", "needs_human": True}
            break
        messages.append({"role": "assistant", "content": resp.content})      # keep every block (thinking too) unchanged
        results, final = [], None
        for block in resp.content:
            if block.type != "tool_use":
                continue
            if block.name == "submit_answer":
                final = dict(block.input)
                continue
            t0 = time.time()
            fn = FUNCS.get(block.name)
            try:
                out = fn(**block.input) if fn else {"error": f"unknown tool {block.name}"}
            except TypeError as e:                     # wrong arguments go back to the model
                out = {"error": str(e)}
            steps.append({"tool": block.name, "input": block.input, "ms": round(1000 * (time.time() - t0)), "error": out.get("error")})
            outputs.append(out)
            if verbose:
                print(f"[{turn}] {block.name}({json.dumps(block.input)[:100]}) -> {json.dumps(out, default=str)[:140]}")
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out, default=str), "is_error": "error" in out})
        if final is not None:
            result = final
            break
        messages.append({"role": "user", "content": results or "Please finish by calling submit_answer."})
    else:
        result = {"answer": "Stopped: hit the turn limit.", "confidence": "low", "needs_human": True}

    result.setdefault("metrics", [])
    result.setdefault("charts", [])
    bad = ungrounded(result["metrics"], outputs)
    if bad:                                            # a number no tool produced: flag it, never hide it
        result["ungrounded_numbers"] = bad
        result["confidence"], result["needs_human"] = "low", True
    result["steps"] = steps
    _trace({"time": datetime.now().isoformat(timespec="seconds"), "site": site_id, "question": question, "steps": steps,
            "result": {k: v for k, v in result.items() if k != "steps"}, "seconds": round(time.time() - started, 1)})
    return result


if __name__ == "__main__":
    import sys
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Set ANTHROPIC_API_KEY in the shell or in .env (see .env.example) to run the agent.")
    r = run(" ".join(sys.argv[1:]) or "How often would we be cut, and what does it cost compared with waiting?",
            site_id="example-pepco-200", verbose=True)
    print("\n" + r["answer"])
    for m in r["metrics"]:
        print(f"  - {m['label']}: {m['value']:,} {m['unit']}")
    print(f"charts={[c['type'] for c in r['charts']]} confidence={r['confidence']} needs_human={r['needs_human']}")
