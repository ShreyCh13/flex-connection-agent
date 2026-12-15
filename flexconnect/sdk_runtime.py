"""
sdk_runtime.py - the same analyst, run by the Claude Agent SDK instead of the hand-written loop in analyst.py.

Nothing about the analysis changes: the same tools, the same rulebook, the same numbers-by-reference check.
What the SDK adds:
  tools as MCP     the analyst's tools become an in-process MCP server the SDK calls
  hooks            rules enforced in code at the tool boundary: only this project's tools, web search and the
                   researchers may run, and the analyst cannot touch an uploaded file
  sub-agents       four researchers that search the web in parallel when asked to research a site
  sessions         the SDK keeps the conversation; the next question resumes it by id

    run("Why is 2024 worse than 2022?")            same result shape as analyst.run, plus session_id and cost
    run(RESEARCH_PROMPT, research=True)            the lead analyst delegates to the researchers

Needs `pip install claude-agent-sdk` (requirements-sdk.txt) and ANTHROPIC_API_KEY. The app uses this runtime when
AGENT_RUNTIME=sdk; otherwise it uses the direct loop, which needs nothing installed beyond the Anthropic client.
"""
import asyncio
import json
import os
import time
from datetime import datetime

from claude_agent_sdk import (AgentDefinition, AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher,
                              ResultMessage, TextBlock, create_sdk_mcp_server, tool)

from . import analyst, data, refs, table

SERVER = "flex"
OUTSIDE = ("WebSearch", "WebFetch", "Agent", "Task")          # the only tools allowed besides this project's own

# The research team: each looks for one kind of fact and returns it with its link. They run in parallel.
RESEARCHERS = {
    "offer-terms": "the utility's and grid operator's terms for large loads and flexible or non-firm connections in the "
                   "zone: how curtailment works, notice periods, caps on how often a site can be cut",
    "load-forecast": "the grid operator's latest load forecast for the zone: expected yearly growth in peak load and what "
                     "drives it (for example other data centers)",
    "backup-permits": "how many hours a year backup or emergency generators may run under federal, state and local air "
                      "permits where the site is, and what counts toward the limit",
    "home-programs": "home flexibility and demand response programs in the zone: who runs them, how many homes or MW are "
                     "enrolled, which devices, how often they can be called",
}
RESEARCH_PROMPT = ("Research this site. Ask all four researchers at the same time (offer-terms, load-forecast, backup-permits, "
                   "home-programs), each for the zone and site in question, and wait for all four reports before you answer. "
                   "Then tell the developer what was found, grouped by researcher, with links. For any fact that maps to an "
                   "input (for example the upgrade wait, or load growth), propose it with set_assumptions and pass its link in "
                   "sources. Say plainly what could not be found, and what the tool cannot express (for example a cap on "
                   "backup hours).")


def _agents():
    return {name: AgentDefinition(
        description=f"Researcher for {topic.split(':')[0]}. Use when the developer asks to research the site.",
        prompt=f"You research one thing for a data center developer weighing a flexible grid connection: {topic}. "
               "Search the web, prefer primary sources (the utility, the grid operator, regulators), and report at most "
               "six short facts, each with its link and date. Say plainly what you could not find. Do not give advice.",
        tools=["WebSearch", "WebFetch"], model="sonnet") for name, topic in RESEARCHERS.items()}


async def guard(input_data, tool_use_id=None, context=None):
    """PreToolUse hook: the rule at the tool boundary. This project's tools run (minus anything only the developer may
    set); web search and the researchers run; every other tool is denied."""
    name, args = input_data["tool_name"], input_data.get("tool_input") or {}
    if name.startswith(f"mcp__{SERVER}__"):
        changes = args.get("changes")
        if isinstance(changes, dict) and any(k in table.USER_ONLY for k in changes):     # uploads are the developer's only
            clean = {k: v for k, v in changes.items() if k not in table.USER_ONLY}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                           "updatedInput": {**args, "changes": clean}}}
        return {}
    if name in OUTSIDE:
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": "Only the analysis tools, web search and the researchers are allowed."}}


async def _run(question, history, current, verified, research, session_id, ledger, context=None):
    state = {"current": dict(current or {}), "steps": [], "outputs": [], "ui": []}
    started = time.time()

    # ---- the analyst's tools, wrapped as SDK tools: same functions, same tags on every number ---------------------------
    def wrap(spec):
        name = spec["name"]

        @tool(name, spec["description"], spec["input_schema"])
        async def handler(args):
            t0 = time.time()
            try:
                out, new = analyst._call(name, args, state["current"])
                if new is not None:
                    state["current"] = new
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {e}"}
            if out.get("ui"):
                state["ui"].append(out["ui"])
            state["outputs"].append(out)
            state["steps"].append({"tool": name, "input": dict(args), "label": analyst.LABEL.get(name),
                                   "purpose": (args or {}).get("purpose") or out.get("asked"), "sql": out.get("sql") or (args or {}).get("sql"),
                                   "changed": out.get("changed_assumptions"), "ms": round(1000 * (time.time() - t0)), "error": out.get("error")})
            return {"content": [{"type": "text", "text": json.dumps(refs.tag(out, ledger, len(state["steps"]) - 1), default=str)}],
                    "is_error": "error" in out}
        return handler

    server = create_sdk_mcp_server(name=SERVER, version="1.0.0", tools=[wrap(s) for s in analyst.TOOL_SPECS])

    # ---- a second hook records what ran outside this project's tools: web searches and researchers ---------------------------
    async def log_outside(input_data, tool_use_id, context):
        name, args = input_data["tool_name"], input_data.get("tool_input") or {}
        if name == "WebSearch":
            state["steps"].append({"tool": "web_search", "input": {"query": args.get("query", "")}})
        elif name in ("Agent", "Task"):
            state["steps"].append({"tool": "researcher", "input": {"who": args.get("subagent_type", ""), "asked": args.get("description", "")}})
        state["outputs"].append({"outside": str(input_data.get("tool_response", ""))[:30000]})     # web text may be quoted
        return {}

    system = analyst.SYSTEM.replace("Use web_search only", "Use WebSearch only")
    if verified:
        system += ("\n\nVerified lookups (a person approved these; when a question matches one, call query with exactly this "
                   "SQL):\n" + "\n".join(f"- {v['purpose']}: {v['sql']}" for v in verified))
    options = ClaudeAgentOptions(
        system_prompt=system, model=analyst.MODEL, mcp_servers={SERVER: server},
        tools=list(OUTSIDE[:3]), allowed_tools=[f"mcp__{SERVER}__*", *OUTSIDE[:3]], permission_mode="dontAsk",
        setting_sources=[], cwd=str(data.ROOT), max_turns=40 if research else 20, resume=session_id,
        agents=_agents() if research else None,
        wait_for_background_agents=research,                          # researchers work in the background: wait for their reports
        hooks={"PreToolUse": [HookMatcher(hooks=[guard])], "PostToolUse": [HookMatcher(matcher="WebSearch|WebFetch|Agent|Task", hooks=[log_outside])]})

    note = f"[Current assumptions changed from the case's values: {json.dumps(state['current'])}]\n\n" if state["current"] else ""
    earlier = ""
    if history and not session_id:                                    # no SDK session yet: hand over the chat so far
        earlier = "Earlier in this conversation:\n" + "\n".join(f"{m['role']}: {m['content']}" for m in history[-8:]) + "\n\n"
    said = [question, analyst.SYSTEM, context or ""] + [m["content"] for m in (history or []) if isinstance(m.get("content"), str)]
    said.append(json.dumps(table.assumptions(**analyst._merge(state["current"], None)), default=str))   # the case's own inputs
    info = {"session_id": session_id, "cost_usd": None}

    async def answer(client, prompt):
        await client.query(prompt)
        last, final = "", None
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                text = "".join(b.text for b in message.content if isinstance(b, TextBlock)).strip()
                last = text or last
            elif isinstance(message, ResultMessage):
                final, info["session_id"] = message.result, message.session_id
                info["cost_usd"] = (info["cost_usd"] or 0) + (message.total_cost_usd or 0)
        return (final or last or "").strip()

    if research or question.strip().startswith("/"):                 # a leading "/" would be read as an SDK command
        question = RESEARCH_PROMPT if research else question.strip().lstrip("/")
    async with ClaudeSDKClient(options=options) as client:
        raw = await answer(client, earlier + note + (context + "\n\n" if context else "") + question)
        inputs = [json.dumps(s["input"], default=str) for s in state["steps"]]
        typed, unknown = refs.problems(raw, ledger, refs.allowed_numbers(said + inputs, state["outputs"]))
        if typed or unknown:                                          # send it back once, in the same session
            state["steps"].append({"tool": "check", "input": {"not_in_any_tool_result": typed, "unknown_tags": unknown}})
            raw = await answer(client, (f"These numbers were typed instead of referenced: {typed}. " if typed else "")
                               + (f"These tags do not exist: {unknown}. " if unknown else "")
                               + "Every number from the data must be written as its tag (the {{n...}} right after it in the tool "
                               "result). A number with no tag needs a tool call first, or drop it. Then write the full answer again "
                               "for the developer, as if for the first time: don't mention this check.")
            inputs = [json.dumps(s["input"], default=str) for s in state["steps"]]
            typed, unknown = refs.problems(raw, ledger, refs.allowed_numbers(said + inputs, state["outputs"]))
    text, used = refs.fill(raw, ledger)
    if typed or unknown:
        text += f"\n\n_Check: {typed + unknown} could not be traced to a tool result._"
    result = {"answer": text, "steps": state["steps"], "numbers": used, "ui": state["ui"], "current": state["current"],
              "seconds": round(time.time() - started, 1), "runtime": "agent-sdk", **info}
    analyst._trace({"time": datetime.now().isoformat(timespec="seconds"), "question": question, **result})
    return result


def run(question, history=None, current=None, verified=None, research=False, session_id=None, ledger=None, context=None):
    """Answer one question on the Agent SDK. Pass the session_id and ledger from the last run to continue a conversation."""
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):       # the app's own key, straight to Anthropic
        os.environ.pop(name, None)
    os.environ["ANTHROPIC_API_KEY"] = analyst.clean_key(os.environ.get("ANTHROPIC_API_KEY")) or ""
    ledger = {int(k): v for k, v in (ledger or {}).items()}           # tags keep counting up across a session
    try:
        result = asyncio.run(_run(question, history, current, verified, research, session_id, ledger, context))
    except Exception:
        if not session_id:
            raise
        result = asyncio.run(_run(question, history, current, verified, research, None, ledger, context))   # the session is gone: start one
    result["ledger"] = ledger
    return result


if __name__ == "__main__":
    import sys
    r = run(" ".join(sys.argv[1:]) or "How many hours is the site cut in each weather year?")
    for s in r["steps"]:
        print(f"  {s['tool']}: {json.dumps(s['input'], default=str)[:140]}")
    print(f"\n{r['answer']}\n\n({len(r['steps'])} steps, {r['seconds']}s, session {r['session_id']}, ${r['cost_usd'] or 0:.3f}, {len(r['numbers'])} numbers by reference)")
