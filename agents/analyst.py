"""
analyst.py - the orchestrator: the chatbot that answers, sets up projects, runs what-ifs and stress tests.

    question -> Claude picks tools -> tools run -> results back -> ... -> answer
             -> number check: every number must appear in a tool result (one retry) -> logged

Run one question from the terminal:  .venv/bin/python -m agents.analyst "How often is Pepco cut?"
"""
import json
import re
import time

from engine import database
from . import calls, lessons, prompts, tools

MAX_TURNS = 14
NUM = re.compile(r"\$?(\d[\d,]*\.?\d*)\s*(%|[kKmMbB]\b|billion|million|thousand)?")
SCALE = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "million": 1e6, "b": 1e9, "B": 1e9, "billion": 1e9}


def numbers(text):
    """Every number in a text, with $1.2M read as 1,200,000."""
    return [abs(float(raw.replace(",", ""))) * SCALE.get(unit, 1) for raw, unit in NUM.findall(str(text))
            if raw.replace(",", "").replace(".", "", 1).isdigit()]


def check(answer, outputs, question):
    """Numbers in the answer that no tool returned (within 2%). Years, hours of day and small counts are skipped."""
    seen = numbers(json.dumps(outputs, default=str)) + numbers(question)
    return sorted({v for v in numbers(answer) if v > 24 and not 1970 <= v <= 2100
                   and not any(abs(v - s) <= max(0.5, 0.02 * s) for s in seen)})


def run(question, session, history=(), llm=None, verbose=False, on_step=lambda tool: None):
    """Answer one question. Returns the answer, the steps and the seconds; page actions are left in session.ui.
    on_step(tool) is called as each step starts, so the screen can say what is happening."""
    llm = llm or calls.client()
    on_step("thinking")
    system = prompts.ANALYST + lessons.as_instructions() + (
        f"\n\nOn screen now: project {session.project_id}." if session.project_id else "")
    messages = [*history, {"role": "user", "content": question}]
    steps, outputs, checked, started, answer = [], [], False, time.time(), ""
    for turn in range(MAX_TURNS):
        resp = calls.ask_claude(llm, max_tokens=16000, system=system, tools=tools.SPECS + [calls.WEB_SEARCH],
                                messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason in ("refusal", "max_tokens"):
            answer = f"Stopped ({resp.stop_reason})."
            break
        for b in resp.content:                                   # web searches and their citations count as sources
            if b.type == "server_tool_use":
                on_step(b.name)
                steps.append({"tool": b.name, "input": dict(b.input)})
            elif b.type == "text":
                outputs += [getattr(c, "cited_text", "") for c in getattr(b, "citations", None) or []]
        if resp.stop_reason == "pause_turn":                     # a long web search: let it carry on
            continue
        wanted = [b for b in resp.content if b.type == "tool_use"]
        if not wanted:                                           # Claude has written its answer
            answer = calls.text_of(resp)
            loose = check(answer, outputs, question)
            if loose and not checked:                            # send it back once to source or drop those numbers
                checked = True
                on_step("number check")
                steps.append({"tool": "number check", "input": {"not_in_any_tool_result": loose}})
                messages.append({"role": "user", "content": f"These numbers are not in any tool result: {loose}. Get "
                                 "them from a tool or drop them, then write the full answer again (don't mention this)."})
                continue
            answer += f"\n\n_Could not trace {loose} to a tool result._" if loose else ""
            break
        results = []
        for b in wanted:                                         # run each tool Claude asked for
            on_step(b.name)
            t0 = time.time()
            try:
                out = tools.TOOLS[b.name](session, **b.input)
            except Exception as e:                               # bad SQL, unknown input: Claude reads it and fixes the call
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
    errors = sum(1 for s in steps if s.get("error"))
    database.log("agent", f"{question[:120]} ({len(steps)} steps, {result['seconds']}s"
                 + (f", {errors} tool errors" if errors else "") + ")", session.project_id, steps=steps, answer=answer[:2000])
    return result


if __name__ == "__main__":
    import sys
    from engine import projects
    projects.seed()
    r = run(" ".join(sys.argv[1:]) or "For the Pepco project: how often are we cut, what do homes cover, what's left, "
            "and what does it cost compared with waiting?", tools.Session(), verbose=True)
    print(f"\n{r['answer']}\n\n({len(r['steps'])} steps, {r['seconds']}s)")
