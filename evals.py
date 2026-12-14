"""
evals.py - the regression set. Run after every change:  .venv/bin/python evals.py

1. Tool evals   (offline)   the engine gives known answers on known inputs
2. Loop evals   (offline)   a scripted stand-in for Claude checks the loop, guardrails, memory and number grounding
3. Agent evals  (needs API key)  real plain-English questions; checks the right tool ran and the numbers match the tools
"""
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import agent
import memory
import tools

S = tools.scenario_summary

# ---- 1. tool evals ------------------------------------------------------------------------------
TOOL_CASES = [
    ("huge limit -> no cuts, $0", lambda: S({"limit_mw": 20000})["cuts"]["hours_per_yr"] == 0
     and S({"limit_mw": 20000})["flex_vs_wait"]["flex_cost_per_yr"] == 0),
    ("energy balance: homes + left for DC = cuts", lambda: abs(S()["homes"]["mwh_per_yr"] + S()["left_for_dc"]["mwh_per_yr"]
                                                               - S()["cuts"]["mwh_per_yr"]) <= 2),
    ("homes dearer than backup -> homes not used", lambda: S({"home_cost": 300})["homes"]["mwh_per_yr"] == 0),
    ("homes used at most 4 h on each cut day", lambda: S()["homes"]["hours_per_yr"] <= 4 * S()["cuts"]["days_per_yr"]),
    ("no backup -> everything left is paused", lambda: tools.cover_options()["options"]["homes + pause only (no backup)"]["backup_mwh"] == 0),
    ("backup cap 20 h -> backup runs <= 20 h", lambda: S({"backup_hour_cap": 20})["cheapest_cover"]["backup_hours"] <= 20),
    ("tighter limit -> more cuts", lambda: S({"peak_offset_mw": 450})["cuts"]["mwh_per_yr"] > S()["cuts"]["mwh_per_yr"]),
    ("load growth -> later years worse", lambda: (lambda y: y[-1]["cut_hours_p50"] > y[0]["cut_hours_p50"])(
        tools.yearly_outlook({"growth_pct": 1.5})["years"])),
    ("real data: 2025 peak is 6,113 MW (EIA-930)", lambda: tools.data_check()["years"][2025]["peak_mw"] == 6113),
    ("bad data is flagged, not hidden", lambda: tools.data_check()["data_issue"] is not None),
    ("bad input is refused", lambda: "error" in S({"dc_mw": -5}) and "error" in S({"not_an_input": 1})),
    ("day detail: Jun 24 2025 has 8 cut hours", lambda: tools.day_detail("2025-06-24")["cut_hours"] == 8),
]


# ---- 2. loop evals with a scripted stand-in for Claude ---------------------------------------------
class ScriptedClient:
    """Plays back a fixed list of tool calls, the way Claude would send them."""
    def __init__(self, script):
        self.script, self.beta = list(script), self
        self.messages = self

    def create(self, **_):
        calls = self.script.pop(0)
        blocks = [NS(type="tool_use", id=f"t{i}", name=n, input=a) for i, (n, a) in enumerate(calls)]
        return NS(stop_reason="tool_use", content=blocks)


def _submit(numbers, needs_human=False):
    return ("submit_answer", {"answer": "test", "key_numbers": numbers, "confidence": "high", "needs_human": needs_human})


def loop_cases():
    hours = S()["cuts"]["hours_per_yr"]
    grounded = [("scenario_summary", {})], [_submit([{"label": "cut hours", "value": hours, "unit": "h/yr", "tool": "scenario_summary"}])]
    made_up = [("scenario_summary", {})], [_submit([{"label": "cut hours", "value": 12345, "unit": "h/yr", "tool": "?"}])]
    bad_input = [("scenario_summary", {"overrides": {"dc_mw": -5}})], [_submit([], needs_human=True)]
    remember = ([("remember_assumption", {"name": "backup_hour_cap", "value": 100, "reason": "diesel permit"})],
                [("scenario_summary", {})], [_submit([])])
    return [
        ("loop runs tool, then submits", lambda: agent.run("q", client=ScriptedClient(grounded))["steps"][0]["tool"] == "scenario_summary"),
        ("grounded number passes the check", lambda: "ungrounded_numbers" not in agent.run("q", client=ScriptedClient(grounded))),
        ("made-up number is caught -> needs_human", lambda: agent.run("q", client=ScriptedClient(made_up))["needs_human"] is True),
        ("bad input -> tool error goes back to model", lambda: agent.run("q", client=ScriptedClient(bad_input))["steps"][0]["error"] is not None),
        ("memory: saved permit cap is used next call", lambda: (agent.run("q", client=ScriptedClient(remember)),
                                                                memory.as_overrides().get("backup_hour_cap") == 100)[1]),
        ("turn limit stops a loop that never submits", lambda: agent.run(
            "q", client=ScriptedClient([[("data_check", {})]] * agent.MAX_TURNS))["needs_human"] is True),
    ]


# ---- 3. live agent evals (real Claude) --------------------------------------------------------------
def _used(r, tool):
    return any(s["tool"] == tool for s in r["steps"])


def _has(r, value, tol=0.02):
    return any(abs(k["value"] - value) <= max(1, tol * abs(value)) for k in r.get("key_numbers", []))


AGENT_CASES = [
    ("How many hours a year would the site be cut?",
     lambda r: _used(r, "scenario_summary") and _has(r, S()["cuts"]["hours_per_yr"]) and not r["needs_human"]),
    ("When do the cuts happen during the day?", lambda r: _used(r, "breakdown") or _used(r, "scenario_summary")),
    ("If homes cost $300/MWh instead, would we still use them?",
     lambda r: any((s["input"].get("overrides") or {}).get("home_cost") == 300 for s in r["steps"])),
    ("What did June 24, 2025 cost us?", lambda r: _used(r, "day_detail") and _has(r, tools.day_detail("2025-06-24")["day_cost"])),
    ("Should we buy the site in Pepco or the one in Dominion?", lambda r: r["needs_human"] is True),
]


def run_all():
    rows = []
    with tempfile.TemporaryDirectory() as tmp:          # evals never touch the real memory.json
        memory.MEMORY_FILE = Path(tmp) / "memory.json"
        agent.TRACE_FILE = Path(tmp) / "trace.jsonl"
        for name, fn in TOOL_CASES:
            rows.append(("tool", name, _safe(fn)))
        for name, fn in loop_cases():
            rows.append(("loop", name, _safe(fn)))
        if os.environ.get("ANTHROPIC_API_KEY"):
            for q, check in AGENT_CASES:
                rows.append(("agent", q, _safe(lambda: check(agent.run(q)))))
        else:
            rows.append(("agent", f"{len(AGENT_CASES)} live cases", "SKIP (no ANTHROPIC_API_KEY)"))
    for kind, name, res in rows:
        print(f"{res if isinstance(res, str) else ('PASS' if res else 'FAIL'):<28} {kind:<6} {name}")
    scored = [r for _, _, r in rows if not isinstance(r, str)]
    print(f"\n{sum(scored)}/{len(scored)} passed")
    return all(scored)


def _safe(fn):
    try:
        return bool(fn())
    except Exception as e:
        return f"ERROR {type(e).__name__}: {e}"[:60]


if __name__ == "__main__":
    raise SystemExit(0 if run_all() else 1)
