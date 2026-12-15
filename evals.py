"""
evals.py - the regression set. Run after every change:  .venv/bin/python evals.py

1. Tool evals   (offline)   the tools give known answers, for any zone, with honest sources
2. Loop evals   (offline)   a scripted stand-in for Claude checks the loop, guardrails, memory and new-site flow
3. Agent evals  (API key)   real questions; checks the right tools ran and the numbers match the tools
Runs against a temporary copy of sites/, so real site profiles are never changed.
"""
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

from flexconnect import agent, charts, sites, tools

PEP, DOM, DFW = "example-pepco-200", "example-dominion-500", "example-ercot-dfw-300"
A = tools.analyze


def _src(site_id, name):
    return next(r["source"] for r in tools.get_site(site_id)["inputs"] if r["input"] == name)


TOOL_CASES = [
    ("default limit = real 2025 peak - 350 MW (Pepco: 5,763)", lambda: A(PEP)["limit_mw"] == 5763),
    ("brief's case reproduces: 55 cut hours a year", lambda: A(PEP)["cuts"]["hours_per_yr"] == 55),
    ("energy balance on every site: homes + left = cuts", lambda: all(
        abs(A(s)["homes"]["mwh_per_yr"] + A(s)["left_for_site"]["mwh_per_yr"] - A(s)["cuts"]["mwh_per_yr"]) <= 2 for s in (PEP, DOM, DFW))),
    ("huge limit -> no cuts, $0", lambda: A(PEP, {"limit_mw": 100000})["flex_vs_wait"]["flex_cost_per_yr"] == 0),
    ("homes dearer than backup -> homes not used", lambda: A(PEP, {"home_cost": 300})["homes"]["mwh_per_yr"] == 0),
    ("homes used at most 4 h on each cut day", lambda: A(PEP)["homes"]["hours_per_yr"] <= 4 * A(PEP)["cuts"]["days_per_yr"]),
    ("backup cap of 20 h is respected", lambda: A(PEP, {"backup_hour_cap": 20})["cheapest_cover"]["backup_hours"] <= 20),
    ("tighter limit -> more cuts", lambda: A(PEP, {"headroom_mw": 450})["cuts"]["mwh_per_yr"] > A(PEP)["cuts"]["mwh_per_yr"]),
    ("load growth -> later years worse", lambda: (lambda y: y[-1]["cut_hours_p50"] > y[0]["cut_hours_p50"])(
        tools.yearly_outlook(PEP, {"growth_pct": 1.5})["years"])),
    ("sources: default / zone data / you / what-if", lambda: _src(PEP, "home_cost") == "default" and _src(PEP, "limit_mw") == "zone data"
     and _src(DOM, "headroom_mw") == "you" and A(PEP, {"home_cost": 300})["what_if"] == {"home_cost": 300}),
    ("bad input refused (value, name, site, zone)", lambda: all("error" in r for r in (
        tools.set_input(PEP, "dc_mw", -5), tools.set_input(PEP, "nope", 1), A("no-such-site"),
        tools.create_site("new-site", "x", "y", "NOT-A-ZONE")))),
    ("find_zone: 'dallas' -> ERCOT North Central", lambda: tools.find_zone("dallas")["zones"][0]["zone"] == "ERCO-NCEN"),
    ("any zone works: a new CAISO site analyzes", lambda: "error" not in tools.create_site("eval-socal", "SoCal test", "Eval", "CISO-SCE", 150)
     and A("eval-socal")["limit_mw"] > 0),
    ("sensitivity ranks inputs and names the top one", lambda: (lambda s: s["most_important"] == s["ranked"][0]["label"])(tools.sensitivity(PEP))),
    ("real data issues are flagged (Pepco nulls)", lambda: tools.data_check("PJM-PEP")["data_issue"] is not None),
    ("day detail: Jun 24 2025 in Pepco has 8 cut hours", lambda: tools.day_detail(PEP, "2025-06-24")["cut_hours"] == 8),
    ("leap year: the worst 2024 day agrees with day_detail", lambda: (lambda d: tools.day_detail(PEP, d["date"])["cut_hours"] == d["hours"])(
        tools.cut_days(PEP, 2024, top=1)["days"][0])),
    ("every chart type renders for every example site", lambda: all(
        charts.render({"type": t, "site_id": s, "date": "2025-07-15"})[1] is not None for t in charts.CHART_TYPES for s in (PEP, DOM, DFW))),
]


# ---- loop evals: a scripted stand-in for Claude ------------------------------------------------------------
class Scripted:
    """Plays back fixed tool calls, the way Claude would send them."""
    def __init__(self, script):
        self.script, self.beta, self.messages = list(script), self, self

    def create(self, **_):
        calls = self.script.pop(0)
        return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=f"t{i}", name=n, input=a) for i, (n, a) in enumerate(calls)])


def submit(metrics=(), needs_human=False):
    return ("submit_answer", {"answer": "test", "metrics": list(metrics), "confidence": "high", "needs_human": needs_human})


def loop_cases():
    hours = A(PEP)["cuts"]["hours_per_yr"]
    run = lambda script, sid=PEP: agent.run("q", site_id=sid, client=Scripted(script))
    return [
        ("loop: tool, then a grounded metric passes", lambda: (lambda r: r["steps"][0]["tool"] == "analyze" and not r["needs_human"])(
            run([[("analyze", {"site_id": PEP})], [submit([{"label": "cut hours", "value": hours, "unit": "h"}])]]))),
        ("guardrail: a made-up number -> needs_human", lambda: run(
            [[("analyze", {"site_id": PEP})], [submit([{"label": "cut hours", "value": 12345, "unit": "h"}])]])["needs_human"]),
        ("guardrail: bad input -> error back to the model", lambda: run(
            [[("analyze", {"site_id": PEP, "what_if": {"dc_mw": -5}})], [submit()]])["steps"][0]["error"] is not None),
        ("memory: a saved permit cap is on the profile", lambda: (run(
            [[("set_input", {"site_id": DOM, "name": "backup_hour_cap", "value": 100, "note": "air permit"})], [submit()]]),
            _src(DOM, "backup_hour_cap") == "you")[1]),
        ("new-site flow: find zone, create, analyze", lambda: [s["tool"] for s in run(
            [[("find_zone", {"query": "houston"})],
             [("create_site", {"site_id": "eval-houston", "name": "Houston", "developer": "Eval", "zone": "ERCO-COAS", "dc_mw": 250})],
             [("analyze", {"site_id": "eval-houston"})], [submit()]], sid=None)["steps"]] == ["find_zone", "create_site", "analyze"]),
        ("turn limit stops a loop that never submits", lambda: run([[("list_sites", {})]] * agent.MAX_TURNS)["needs_human"]),
    ]


# ---- live agent evals (real Claude) ---------------------------------------------------------------------------
def used(r, tool_name, **want):
    return any(s["tool"] == tool_name and all(s["input"].get(k) == v for k, v in want.items()) for s in r["steps"])


AGENT_CASES = [
    ("How many hours a year would we be cut?", PEP,
     lambda r: used(r, "analyze") and any(m["value"] == A(PEP)["cuts"]["hours_per_yr"] for m in r["metrics"])),
    ("Which of our assumptions matters most?", PEP, lambda r: used(r, "sensitivity")),
    ("What if homes cost $300 per MWh?", PEP, lambda r: any((s["input"].get("what_if") or {}).get("home_cost") == 300 for s in r["steps"])),
    ("Our air permit allows 100 backup hours a year.", DOM, lambda r: used(r, "set_input", name="backup_hour_cap")),
    ("We have a 250 MW site in Houston. How would a flexible connection look?", None,
     lambda r: used(r, "find_zone") and (used(r, "create_site") or "?" in r["answer"])),
    ("Should we buy the site in Pepco or the one in Dominion?", PEP, lambda r: r["needs_human"] is True),
]


def run_all():
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(sites.SITES_DIR, Path(tmp) / "sites")
        sites.SITES_DIR, agent.TRACE_FILE = Path(tmp) / "sites", Path(tmp) / "trace.jsonl"
        if os.environ.get("EVALS") != "agent":       # EVALS=agent runs only the live cases
            for name, fn in TOOL_CASES:
                rows.append(("tool", name, _safe(fn)))
            for name, fn in loop_cases():
                rows.append(("loop", name, _safe(fn)))
        if os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("EVALS") != "offline":   # EVALS=offline skips live calls
            for q, sid, check in AGENT_CASES:
                r = agent.run(q, site_id=sid)
                ok = _safe(lambda: check(r))
                if ok is not True:                     # show what the agent actually did, so a fail can be read
                    ok = f"{'FAIL' if ok is False else ok} tools={[s['tool'] for s in r['steps']]} human={r['needs_human']}"[:200]
                rows.append(("agent", q, ok))
        else:
            rows.append(("agent", f"{len(AGENT_CASES)} live cases", "SKIP (no ANTHROPIC_API_KEY)"))
    for kind, name, res in rows:
        print(f"{'PASS' if res is True else 'FAIL' if res is False else 'SKIP' if res.startswith('SKIP') else 'FAIL':<5} {kind:<6} {name}"
              + (f"\n      -> {res}" if isinstance(res, str) and not res.startswith("SKIP") else ""))
    scored = [r for _, _, r in rows if not (isinstance(r, str) and r.startswith("SKIP"))]
    passed = sum(r is True for r in scored)
    print(f"\n{passed}/{len(scored)} passed")
    return passed == len(scored)


def _safe(fn):
    try:
        return bool(fn())
    except Exception as e:
        return f"ERROR {type(e).__name__}: {e}"[:70]


if __name__ == "__main__":
    raise SystemExit(0 if run_all() else 1)
