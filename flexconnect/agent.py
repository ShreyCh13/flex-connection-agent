"""
agent.py - the three agents. Each is Claude with a job, tools and a log.

  analyst    answers anything about the projects, sets them up, runs what-ifs and stress tests, draws charts.
             Loop: question -> Claude -> tools -> ... -> answer -> number check (every number must come from a tool;
             one retry) -> logged.
  research   finds figures no fixed source has (a utility's limit, a residential share) on the web, with sources.
  lessons    reads feedback, failed checks and errors, and proposes lessons. Approved lessons join the analyst's
             instructions, so it learns from use without anyone editing code.
"""
import json
import os
import re
import time

import anthropic

from . import store, tools

MODEL, MAX_TURNS = "claude-opus-5-5", 14
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 4}
BETA = dict(betas=["server-side-fallback-2026-07-01"], fallbacks="default")

SYSTEM = """You are the analyst inside an app for data center developers. A developer can connect a site now on a \
flexible connection instead of waiting years for a grid upgrade; in any hour where zone load + the site would go over \
the zone's limit, the site must cut. Enrolled homes can take part of the cut for a few hours a day; backup or pausing \
covers the rest.

The app holds projects (a zone + a site + sourced inputs). Each project has an hourly table over 51 weather years. \
Read the skill `case` before explaining how a number is built; `setup` before creating a project; `research` before \
researching.

How you work:
- The case's question (how often cut, what homes cover, what's left, cheapest cover, cost vs waiting): answer.
- A hypothetical: compare (nothing saved). A fact the user states, or a researched value they accept: set_inputs.
- Worse than the record (hotter or longer heat waves, more growth): stress_test.
- Anything else: query (SQL); without a project_id it compares all projects. Draw with chart when a picture helps \
and say so in a few words (charts appear below your answer). chart is the only way to show a picture: never draw with code, never mention files or \
attachments, and never compute numbers in code.
- If no project fits the question, say so and offer to set one up.

Rules:
- Every number you write comes from a tool result. No arithmetic in your head.
- Typical weather year with the range. Never call a year "likely". No verdicts, scores or recommendations, and no \
judging words ("large", "only", "worrying"). The developer decides.
- Say what the data can't tell, only where it matters (home flexibility is simulated unless uploaded; weather \
years other than the latest are rebuilt from temperature).
- Short, plain words for a business reader. Markdown; one table at most."""

NUM = re.compile(r"\$?(\d[\d,]*\.?\d*)\s*(%|[kKmMbB]\b|billion|million|thousand)?")
SCALE = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "million": 1e6, "b": 1e9, "B": 1e9, "billion": 1e9}


def numbers(text):
    return [abs(float(raw.replace(",", ""))) * SCALE.get(unit, 1) for raw, unit in NUM.findall(str(text))
            if raw.replace(",", "").replace(".", "", 1).isdigit()]


def check(answer, outputs, question):
    """Numbers in the answer that no tool returned (within 2%; also as a share or a difference of two returned
    numbers is NOT allowed: those must come from a tool). Years, hours of day and small counts are skipped."""
    seen = numbers(json.dumps(outputs, default=str)) + numbers(question)
    return sorted({v for v in numbers(answer) if v > 24 and not 1970 <= v <= 2100
                   and not any(abs(v - s) <= max(0.5, 0.02 * s) for s in seen)})


def clean_key(value):
    m = re.search(r"sk-ant-[A-Za-z0-9_\-]+", value or "")
    return m.group(0) if m else None


def client():
    """The app's own key, straight to Anthropic (a shell may carry a proxy or a token meant for another tool)."""
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        os.environ.pop(name, None)
    return anthropic.Anthropic(api_key=clean_key(os.environ.get("ANTHROPIC_API_KEY")))


def _call(llm, **kw):
    return llm.beta.messages.create(model=MODEL, output_config={"effort": "medium"}, **BETA, **kw)


def system(session):
    learned = [lesson["text"] for lesson in store.lessons("approved")]
    page = f"\n\nOn screen now: project {session.project_id}." if session.project_id else ""
    return SYSTEM + ("\n\nLessons from past use (follow them):\n- " + "\n- ".join(learned) if learned else "") + page


def run(question, session, history=(), llm=None, verbose=False):
    """Answer one question. Returns answer, steps, seconds; page actions are left in session.ui."""
    llm = llm or client()
    messages = [*history, {"role": "user", "content": question}]
    steps, outputs, checked, started, answer = [], [], False, time.time(), ""
    for turn in range(MAX_TURNS):
        resp = _call(llm, max_tokens=16000, system=system(session), tools=tools.SPECS + [WEB_SEARCH], messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason in ("refusal", "max_tokens"):
            answer = f"Stopped ({resp.stop_reason})."
            break
        for b in resp.content:
            if b.type == "server_tool_use":
                steps.append({"tool": b.name, "input": dict(b.input)})
            elif b.type == "text":
                outputs += [getattr(c, "cited_text", "") for c in getattr(b, "citations", None) or []]
        if resp.stop_reason == "pause_turn":
            continue
        calls = [b for b in resp.content if b.type == "tool_use"]
        if not calls:
            answer = "".join(b.text for b in resp.content if b.type == "text").strip()
            loose = check(answer, outputs, question)
            if loose and not checked:
                checked = True
                steps.append({"tool": "number check", "input": {"not_in_any_tool_result": loose}})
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
            except Exception as e:                       # bad SQL, unknown input: Claude reads the error and fixes the call
                out = {"error": f"{type(e).__name__}: {e}"}
            outputs.append(out)
            steps.append({"tool": b.name, "input": dict(b.input), "ms": round(1000 * (time.time() - t0)),
                          "error": out.get("error")})
            if verbose:
                print(f"[{turn}] {b.name} {json.dumps(dict(b.input))[:140]}" + (f"  ERROR {out['error'][:120]}" if "error" in out else ""))
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str),
                            "is_error": "error" in out})
        messages.append({"role": "user", "content": results})
    result = {"answer": answer, "steps": steps, "seconds": round(time.time() - started, 1)}
    errors = [s for s in steps if s.get("error")]
    store.log("agent", f"{question[:120]} ({len(steps)} steps, {result['seconds']}s"
              + (f", {len(errors)} tool errors" if errors else "") + ")", session.project_id, steps=steps,
              answer=answer[:2000])
    return result


def _json(text):
    m = re.search(r"[\[{].*[\]}]", text, re.S)
    return json.loads(m.group(0)) if m else None


def research(question, context="", project_id="", llm=None):
    """The research agent: web search, then findings as JSON. Logged; nothing saved to the project."""
    llm, started = llm or client(), time.time()
    messages = [{"role": "user", "content": f"Question: {question}\n\nContext: {context or 'none'}"}]
    sys = ("You research facts for an energy analyst. Search the web, prefer primary sources (utilities, grid "
           "operators, regulators, EIA). Reply with JSON only: {\"findings\": [{\"value\": number or null, \"unit\": "
           "str, \"what\": str, \"source\": str, \"url\": str, \"quote\": str}], \"suggested_inputs\": {input: value}, "
           "\"caveats\": str}. Input names: " + ", ".join(tools.schema.INPUTS) + ". Don't guess: no source, no value.")
    for _ in range(6):
        resp = _call(llm, max_tokens=8000, system=sys, tools=[{**WEB_SEARCH, "max_uses": 8}], messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "pause_turn":
            break
    text = "".join(b.text for b in resp.content if b.type == "text")
    out = _json(text) or {"findings": [], "caveats": text[:1500]}
    store.log("research", f"{question[:120]} -> {len(out.get('findings', []))} findings "
              f"({round(time.time() - started)}s)", project_id, question=question, result=out)
    return out


def propose_lessons(llm=None):
    """The lessons agent: what went wrong lately, and what the analyst should do differently. Saved as 'proposed'."""
    llm = llm or client()
    evidence = {"feedback": [f for f in store.feedback(60) if f["rating"] == 0 or f["comment"]],
                "failed_checks": [x for x in store.logs("recheck", 50) if not x["detail"].get("ok")],
                "agent_errors": [{"q": x["summary"], "errors": [s for s in x["detail"].get("steps", []) if s.get("error")]}
                                 for x in store.logs("agent", 60) if "tool errors" in x["summary"]],
                "evals": [x["summary"] for x in store.logs("eval", 10)],
                "current_lessons": [x["text"] for x in store.lessons()]}
    resp = _call(llm, max_tokens=4000, messages=[{"role": "user", "content": json.dumps(evidence, default=str)[:60000]}],
                 system="You improve an analyst agent. From this evidence (thumbs-down answers and comments, failed "
                 "checks, tool errors, eval results), propose at most 5 short lessons: instructions the analyst should "
                 "follow next time. Don't repeat current lessons. Reply with JSON only: [{\"lesson\": str, \"why\": str "
                 "(cite the evidence)}]. If the evidence shows nothing to learn, reply [].")
    found = _json("".join(b.text for b in resp.content if b.type == "text")) or []
    for x in found:
        store.add_lesson(x["lesson"], x.get("why", ""))
    store.log("lessons", f"Proposed {len(found)} lessons from {sum(len(v) for v in evidence.values())} pieces of evidence")
    return found


if __name__ == "__main__":
    import sys
    from . import projects
    if not os.environ.get("ANTHROPIC_API_KEY") and (tools.ROOT / ".env").exists():
        os.environ["ANTHROPIC_API_KEY"] = (tools.ROOT / ".env").read_text().split("ANTHROPIC_API_KEY=", 1)[-1].split()[0]
    projects.seed()
    r = run(" ".join(sys.argv[1:]) or "For the Pepco project: how often are we cut, what do homes cover, what's left, "
            "and what does it cost compared with waiting?", tools.Session(), verbose=True)
    print(f"\n{r['answer']}\n\n({len(r['steps'])} steps, {r['seconds']}s)")
