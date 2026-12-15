"""
agent.py - the deal analyst. Claude turns a question about a flexible-connection offer into a verdict, the numbers that
decide it, and what to ask the utility. Code does all the maths and sets the verdict; Claude plans, picks tools,
explains, and composes the canvas.

The agentic patterns, each in one place:
  PLANNER / EXECUTOR   note_plan first (shown to the user), then tool calls
  TOOL USE             TOOL_SPECS -> tools.py (deterministic engine)
  GOAL-SEEKING         solve_for ("how much home flex keeps backup under the permit?")
  CRITIC / REFLECTION  critique(): every number in the memo must come from a tool, the verdict must match the rule,
                       the answer must stay short. One chance to fix, then flagged.
  STRUCTURED OUTPUT    submit_memo schema
  GENERATIVE UI        the memo picks metric cards and charts from a fixed block library (charts.py)
  HUMAN IN THE LOOP    propose_input: nothing is saved to the deal card until the user approves in the app
  MEMORY               short-term: chat history; long-term: the deal card (sites.py)
  TRACING              traces/agent_trace.jsonl
"""
import json
import os
import re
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
MAX_WORDS = 150
TRACE_FILE = ROOT / "traces" / "agent_trace.jsonl"

SYSTEM = """You are a deal analyst for data center developers weighing a flexible grid connection: the site connects now, \
but in any hour where zone load + the site would exceed the zone limit, it must cut its grid draw. Enrolled homes can turn \
down for a few hours a day to share the cut. The alternative is waiting years for an upgrade.

What decides these deals is rarely cost (covering cuts costs millions; waiting costs billions of margin). It is whether the \
site can live with the cuts: backup hours against the air-permit line, the longest event, energy the grid still supplies, \
and what home flexibility buys. Lead with that.

How you work:
1. First call note_plan with 2-4 short steps.
2. Know the site: use the selected site. For a new site, look the zone up with find_zone and create_site; if something
   essential is missing (where, how many MW), ask one short question in the memo instead.
3. Run the tools. analyze gives the verdict and the numbers. For an input change, use compare with what_if so the user
   sees was -> now. Use what_would_flip to say what to confirm first. Use solve_for to turn a goal into a design
   ("how much home flex keeps the worst year under the permit?").
4. A lasting fact about the user's site (from their permit, offer letter or own numbers): propose_input, with a note.
   It is saved only if the user approves.
5. Finish with submit_memo. The verdict must be exactly the tool's. Lead with it in one line, then about 100 words
   (never more than 150): the deciding numbers, what to confirm first, nothing else.
   Pick up to 4 metric cards and up to 2 charts that show the answer best.

Rules:
- Every number must come from a tool result. Never calculate, round into new figures, or combine numbers yourself.
- Zone load is real (EIA-930). Home flexibility is a simulated sample program unless the site uploaded its own; say so
  when it matters. The permit line is a placeholder until the user confirms it from their air permit.
- Legal or permitting advice, site selection, financing, tariff negotiation strategy beyond the listed asks: say so
  and set needs_human."""

# ---- tool schemas the model sees -------------------------------------------------------------------------------
WHAT_IF = {"type": "object", "description": "Inputs changed for this question only (not saved), e.g. {\"limit_mw\": 5663}.",
           "properties": {i.name: {"description": f"{i.label} ({i.unit}). {i.why}"} for i in inputs.INPUTS}, "additionalProperties": False}
SITE = {"type": "string", "description": "Site id, e.g. example-pepco-200"}


def _spec(name, props=None, required=("site_id",), what_if=False, description=None):
    props = {"site_id": SITE, **(props or {})}
    if what_if:
        props["what_if"] = WHAT_IF
    return {"name": name, "description": description or getattr(tools, name).__doc__.strip(),
            "input_schema": {"type": "object", "properties": props, "required": list(required)}}


TOOL_SPECS = [
    {"name": "note_plan", "description": "Write your plan (2-4 short steps) before using other tools. Shown to the user.",
     "input_schema": {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"}}}, "required": ["steps"]}},
    {"name": "find_zone", "description": tools.find_zone.__doc__.strip(),
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    _spec("create_site", {"name": {"type": "string"}, "developer": {"type": "string"}, "zone": {"type": "string"}, "dc_mw": {"type": "number"}},
          ("site_id", "name", "developer", "zone")),
    _spec("propose_input", {"name": {"type": "string", "enum": list(inputs.BY_NAME)}, "value": {}, "note": {"type": "string"}},
          ("site_id", "name", "value")),
    _spec("analyze", what_if=True),
    _spec("compare", required=("site_id", "what_if"), what_if=True),
    _spec("what_would_flip"),
    _spec("solve_for", {"goal": {"type": "string", "enum": list(tools.SOLVE_GOALS)}, "target": {"type": "number"},
                        "lever": {"type": "string", "enum": list(tools.SOLVE_LEVERS)}}, ("site_id", "goal", "target", "lever"), what_if=True),
    _spec("day_detail", {"date": {"type": "string", "description": "YYYY-MM-DD, 2022-2025"}}, ("site_id", "date"), what_if=True),
    {"name": "submit_memo", "description": "Give the final memo (or one short question back). Call exactly once, at the end.",
     "input_schema": {"type": "object", "required": ["verdict", "headline", "answer", "confidence", "needs_human"], "properties": {
         "verdict": {"type": "string", "enum": [*tools.VERDICTS, "none"], "description": "Exactly the tool's verdict; 'none' if no site was analyzed."},
         "headline": {"type": "string", "description": "One line: the verdict and the reason."},
         "answer": {"type": "string", "description": f"Plain English, at most {MAX_WORDS} words."},
         "metrics": {"type": "array", "description": "Up to 4 metric cards, each copied from a tool result.", "items": {
             "type": "object", "required": ["label", "value", "unit"],
             "properties": {"label": {"type": "string"}, "value": {"type": "number"}, "unit": {"type": "string"}}}},
         "asks_for_utility": {"type": "array", "items": {"type": "string"}, "description": "From analyze, if relevant."},
         "confirm_first": {"type": "string", "description": "The input to confirm first, from what_would_flip, if run."},
         "charts": {"type": "array", "description": "Up to 2 charts.", "items": {
             "type": "object", "required": ["type", "site_id"],
             "properties": {"type": {"type": "string", "enum": list(charts.CHART_TYPES),
                                     "description": "; ".join(f"{k}: {v}" for k, v in charts.CHART_TYPES.items())},
                            "site_id": {"type": "string"}, "date": {"type": "string"}, "what_if": {"type": "object"}}}},
         "follow_up": {"type": "string", "description": "One useful next question."},
         "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
         "needs_human": {"type": "boolean", "description": "True if out of scope or the data looked wrong."}}}},
]
FUNCS = {s["name"]: getattr(tools, s["name"]) for s in TOOL_SPECS if s["name"] not in ("note_plan", "submit_memo")}

TRAIL = {   # plain words for each step, shown in the app
    "note_plan": lambda a: "Planned: " + " -> ".join(a.get("steps", [])),
    "find_zone": lambda a: f"Looked up the grid zone for '{a.get('query')}'",
    "create_site": lambda a: f"Set up a deal card: {a.get('name')} in {a.get('zone')}",
    "propose_input": lambda a: f"Proposed saving {a.get('name')} = {a.get('value')} (needs your approval)",
    "analyze": lambda a: "Ran the deal: verdict and the numbers that decide it" + (f", with {a['what_if']}" if a.get("what_if") else ""),
    "compare": lambda a: f"Compared before and after {a.get('what_if')}",
    "what_would_flip": lambda a: "Checked which input would flip the verdict",
    "solve_for": lambda a: f"Solved for {a.get('lever')} so {a.get('goal')} meets {a.get('target')}",
    "day_detail": lambda a: f"Looked at {a.get('date')} hour by hour",
}


# ---- the critic: numbers, verdict, length --------------------------------------------------------------------------
NUM = re.compile(r"\$?(\d[\d,]*\.?\d*)\s*(%|[kKmMbB]\b|billion|million|thousand)?")
SCALE = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "million": 1e6, "b": 1e9, "B": 1e9, "billion": 1e9}


def _numbers_in_text(text):
    out = []
    for raw, unit in NUM.findall(text):
        try:
            v = float(raw.replace(",", ""))
        except ValueError:
            continue
        out.append(v * SCALE.get(unit, 1))
    return out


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
    elif isinstance(obj, str):
        found.extend(_numbers_in_text(obj))
    return found


def _grounded(v, seen):
    return any(abs(v - s) <= max(0.5, 0.02 * abs(s)) for s in seen)


def critique(memo, outputs, question):
    """Return (serious, minor) problems: ungrounded numbers or a verdict unlike the tool's are serious; length is minor."""
    seen = _numbers(outputs, []) + _numbers_in_text(question)
    problems = []
    text = f"{memo.get('headline', '')} {memo.get('answer', '')}"
    loose = sorted({v for v in _numbers_in_text(text) if v > 24 and not 2000 <= v <= 2100 and not _grounded(v, seen)})
    if loose:
        problems.append(f"these numbers are not in any tool result: {loose}. Use the tool's numbers or drop them.")
    bad_cards = [m for m in memo.get("metrics", []) if not _grounded(m["value"], seen)]
    if bad_cards:
        problems.append(f"these metric cards are not in any tool result: {[m['label'] for m in bad_cards]}.")
    calls = [o["verdict"]["call"] for o in outputs if isinstance(o.get("verdict"), dict)] + \
            [r["now"] for o in outputs for r in o.get("rows", []) if r.get("metric") == "Verdict"]
    if calls and memo.get("verdict") != calls[-1]:
        problems.append(f"the verdict must be the tool's latest: '{calls[-1]}', not '{memo.get('verdict')}'.")
    minor = []
    if len(memo.get("answer", "").split()) > MAX_WORDS:
        minor.append(f"the answer is {len(memo['answer'].split())} words; keep it to {MAX_WORDS}.")
    return problems, minor


def _trace(record):
    TRACE_FILE.parent.mkdir(exist_ok=True)
    with TRACE_FILE.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


# ---- the loop -------------------------------------------------------------------------------------------------------
def run(question, site_id=None, history=None, client=None, verbose=False):
    """Answer one question about the selected site (may be None). history: earlier text turns of this chat."""
    client = client or anthropic.Anthropic()
    messages = list(history or []) + [{"role": "user", "content": f"Selected site: {site_id or 'none'}.\n\n{question}"}]
    steps, outputs, plan, proposals, critiques, started = [], [], [], [], [], time.time()
    last_compare = None
    memo = None
    for turn in range(MAX_TURNS):
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM, tools=TOOL_SPECS, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")      # a declined request retries on a fallback model
        if resp.stop_reason in ("refusal", "max_tokens"):
            memo = {"verdict": "none", "headline": f"Stopped: {resp.stop_reason}.", "answer": "", "confidence": "low", "needs_human": True}
            break
        messages.append({"role": "assistant", "content": resp.content})      # keep every block (thinking too) unchanged
        results, submitted = [], None
        for block in resp.content:
            if block.type != "tool_use":
                continue
            args = dict(block.input)
            if block.name == "submit_memo":
                submitted = (block.id, args)
                continue
            t0 = time.time()
            if block.name == "note_plan":
                plan = args.get("steps", [])
                out = {"ok": True}
            else:
                try:
                    out = FUNCS[block.name](**args) if block.name in FUNCS else {"error": f"unknown tool {block.name}"}
                except TypeError as e:
                    out = {"error": str(e)}
            if block.name == "propose_input" and "proposed" in out:
                proposals.append(out["proposed"])
            if block.name == "compare" and "rows" in out:
                last_compare = out                            # the app shows it as was -> now
            steps.append({"tool": block.name, "input": args, "said": TRAIL.get(block.name, lambda a: block.name)(args),
                          "ms": round(1000 * (time.time() - t0)), "error": out.get("error")})
            outputs.append(out)
            if verbose:
                print(f"[{turn}] {steps[-1]['said']}" + (f"  ERROR {out['error']}" if out.get("error") else ""))
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out, default=str), "is_error": "error" in out})
        if submitted:
            serious, minor = critique(submitted[1], outputs, question)
            problems = serious + minor
            if problems and not critiques:                    # the critic sends it back once
                critiques.append(problems)
                steps.append({"tool": "critic", "input": {}, "said": "Critic sent the memo back: " + " ".join(problems), "ms": 0, "error": None})
                if verbose:
                    print(f"[{turn}] critic: {problems}")
                results.append({"type": "tool_result", "tool_use_id": submitted[0], "is_error": True,
                                "content": "Not accepted. Fix and call submit_memo again: " + " ".join(problems)})
                messages.append({"role": "user", "content": results})
                continue
            memo = submitted[1]
            if serious:                                       # still wrong after one fix: flag it for a person
                memo["critic_flags"], memo["confidence"], memo["needs_human"] = serious, "low", True
            elif minor:
                memo["critic_notes"] = minor
            break
        messages.append({"role": "user", "content": results or "Please finish by calling submit_memo."})
    if memo is None:
        memo = {"verdict": "none", "headline": "Stopped: hit the turn limit.", "answer": "", "confidence": "low", "needs_human": True}
    memo.setdefault("metrics", [])
    memo.setdefault("charts", [])
    memo.update({"plan": plan, "steps": steps, "proposals": proposals, "critiques": critiques, "compare": last_compare,
                 "seconds": round(time.time() - started, 1)})
    _trace({"time": datetime.now().isoformat(timespec="seconds"), "site": site_id, "question": question,
            "memo": {k: v for k, v in memo.items() if k != "steps"}, "steps": steps})
    return memo


if __name__ == "__main__":
    import sys
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Set ANTHROPIC_API_KEY in the shell or in .env (see .env.example) to run the agent.")
    m = run(" ".join(sys.argv[1:]) or "Should we take this flexible connection?", site_id="example-pepco-200", verbose=True)
    print(f"\n{m['verdict'].upper()}: {m['headline']}\n\n{m['answer']}")
    for c in m["metrics"]:
        print(f"  - {c['label']}: {c['value']:,} {c['unit']}")
    for a in m.get("asks_for_utility", []):
        print(f"  ask: {a}")
    print(f"charts={[c['type'] for c in m['charts']]} confidence={m['confidence']} needs_human={m['needs_human']} {m['seconds']}s")
