"""
evals.py - the regression set. Run after every change:  .venv/bin/python evals.py
  EVALS=offline  tool + loop evals only (no API calls)      EVALS=agent  live agent evals only

1. Tool evals   (offline)   the engine, the verdict rule, goal-seeking and the deal card give known answers
2. Loop evals   (offline)   a scripted stand-in for Claude checks the loop: planner, critic, human approval, new-site flow
3. Agent evals  (API key)   "the interviewer changes an input" questions: right tool, verdict = the rule's, short answer
Runs against a temporary copy of sites/, so real deal cards are never changed.
"""
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

from flexconnect import agent, charts, engine, inputs, sites, tools

PEP, DOM, DFW = "example-pepco-200", "example-dominion-500", "example-ercot-dfw-300"
A = tools.analyze


def runs(site_id, what_if=None):
    return engine.simulate(tools._params(site_id, what_if)[1])[0]


def src(site_id, name):
    return next(r["source"] for r in tools.get_site(site_id)["inputs"] if r["input"] == name)


TOOL_CASES = [
    ("default limit = real 2025 peak - 350 MW (Pepco: 5,763)", lambda: A(PEP)["limit_mw"] == 5763),
    ("brief's case: 55 cut hours in a typical year", lambda: A(PEP)["cuts"]["hours_typical"] == 55),
    ("energy balance in every run: homes + left = cut", lambda: all(
        (abs(r.homes_useful_mwh + r.left_mwh - r.cut_mwh) < 1).all() for r in [runs(s) for s in (PEP, DOM, DFW)])),
    ("backup never runs past the permit line", lambda: all((runs(s).backup_hours <= tools._params(s)[1]["permit_hours"]).all() for s in (PEP, DOM, DFW))),
    ("homes used at most 4 h on each cut day", lambda: (lambda r: (r.homes_hours <= 4 * r.cut_days).all())(runs(PEP))),
    ("huge limit -> no cuts, 'take it', $0", lambda: (lambda a: a["cuts"]["hours_typical"] == 0 and a["verdict"]["call"] == "take it"
                                                       and a["cost"]["flex_per_yr"] == 0)(A(PEP, {"limit_mw": 100000}))),
    ("homes dearer than backup -> homes not used", lambda: A(PEP, {"home_cost": 300})["homes"]["mwh_per_yr"] == 0),
    ("tighter limit -> more backup hours", lambda: A(PEP, {"headroom_mw": 450})["backup_hours"]["worst"] > A(PEP)["backup_hours"]["worst"]),
    ("verdict rule: generous permit -> 'take it'", lambda: A(PEP, {"permit_hours": 500})["verdict"]["call"] == "take it"),
    ("verdict rule: strict energy floor -> 'not as offered'", lambda: A(PEP, {"energy_floor_pct": 99.9})["verdict"]["call"] == "not as offered"),
    ("cost alone never flips it: pausing is always an option", lambda: A(PEP, {"pause_cost": 0.5})["verdict"]["call"] != "not as offered"),
    ("what_would_flip: its flip value really flips the verdict", lambda: (lambda f: A(PEP, {f["ranked"][0]["input"]: f["ranked"][0]["flips_at"]})
                                                                        ["verdict"]["call"] == f["ranked"][0]["new_verdict"])(tools.what_would_flip(PEP))),
    ("solve_for: the home flex it finds meets the permit", lambda: (lambda s: s["reachable"] and s["result_at_needed"] <= 50 < s["result_at_now"])(
        tools.solve_for(PEP, "worst_backup_hours", 50, "home_flex_peak_mw"))),
    ("compare: 100 MW lower limit -> more worst-year backup hours", lambda: (lambda c: c["rows"][3]["now"] > c["rows"][3]["was"])(
        tools.compare(PEP, {"limit_mw": 5663}))),
    ("propose_input saves nothing until approved", lambda: "proposed" in tools.propose_input(DOM, "permit_hours", 120, "test")
     and src(DOM, "permit_hours") == "default"),
    ("sources: default / zone data / you", lambda: src(PEP, "home_cost") == "default" and src(PEP, "limit_mw") == "zone data"
     and src(DOM, "headroom_mw") == "you"),
    ("bad input refused (value, name, site, zone)", lambda: all("error" in r for r in (
        tools.set_input(PEP, "dc_mw", -5), tools.set_input(PEP, "nope", 1), A("no-such-site"), tools.create_site("new-site", "x", "y", "NOT-A-ZONE")))),
    ("find_zone: 'dallas' -> ERCOT North Central", lambda: tools.find_zone("dallas")["zones"][0]["zone"] == "ERCO-NCEN"),
    ("any zone works: a new CAISO site gets a verdict", lambda: "error" not in tools.create_site("eval-socal", "SoCal test", "Eval", "CISO-SCE", 150)
     and A("eval-socal")["verdict"]["call"] in tools.VERDICTS),
    ("real data issues are flagged (Pepco nulls)", lambda: tools.data_check("PJM-PEP")["data_issue"] is not None),
    ("day detail: Jun 24 2025 in Pepco has 8 cut hours", lambda: tools.day_detail(PEP, "2025-06-24")["cut_hours"] == 8),
    ("leap year: the worst 2024 day agrees with day_detail", lambda: (lambda d: tools.day_detail(PEP, d["date"])["cut_hours"] == d["hours"])(
        tools.cut_days(PEP, 2024, top=1)["days"][0])),
    ("every chart renders for every example site", lambda: all(
        charts.render({"type": t, "site_id": s, "date": "2024-07-16"})[1] is not None for t in charts.CHART_TYPES for s in (PEP, DOM, DFW))),
    ("inputs: every one has a group and a basic/advanced level", lambda: all(i.group in inputs.GROUPS and i.level in ("basic", "advanced")
                                                                            for i in inputs.INPUTS)),
    ("memory: a chat change is saved, tagged and undoable", lambda: (tools.set_input(PEP, "permit_hours", 80, "test"),
        A(PEP)["verdict"]["call"] == "take it" and src(PEP, "permit_hours") == "you",
        tools.undo_last_change(PEP), src(PEP, "permit_hours") == "default")[1::2] == (True, True)),
    ("memory: an approved web finding is tagged 'found by analyst'", lambda: (sites.set_input(DFW, "wait_years", 6, "link", by="analyst"),
        src(DFW, "wait_years") == "found by analyst")[1]),
    ("memory: cases save and show on the deal card", lambda: tools.save_case(PEP, "eval case", {"limit_mw": 5663})
     and any(c["name"] == "eval case" for c in tools.get_site(PEP)["cases"])),
    ("app control: switch, preview and new site return page actions", lambda: tools.switch_site(DOM)["ui"] == {"switch_site": DOM}
     and tools.preview_scenario(PEP, {"limit_mw": 5663})["ui"]["preview"]["what_if"] == {"limit_mw": 5663}
     and tools.create_site("eval-ui", "UI test", "Eval", "PJM-BC", 100)["ui"] == {"switch_site": "eval-ui"}),
]


# ---- loop evals: a scripted stand-in for Claude ----------------------------------------------------------------------
class Scripted:
    """Plays back fixed tool calls, the way Claude would send them."""
    def __init__(self, script):
        self.script, self.beta, self.messages = list(script), self, self

    def create(self, **_):
        calls = self.script.pop(0)
        calls = calls() if callable(calls) else calls            # a step can be computed when it runs
        if isinstance(calls, NS):                                # a whole response (e.g. a server-side web search)
            return calls
        return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=f"t{i}", name=n, input=a) for i, (n, a) in enumerate(calls)])


def memo(verdict="take it if", answer="Backup needs 79 hours in the worst year.", metrics=()):
    return ("submit_memo", {"verdict": verdict, "headline": "test", "answer": answer, "metrics": list(metrics),
                            "confidence": "high", "needs_human": False})


def loop_cases():
    run = lambda script, sid=PEP: agent.run("q", site_id=sid, client=Scripted(script))
    plan = ("note_plan", {"steps": ["run the deal", "write the memo"]})
    go = ("analyze", {"site_id": PEP})
    return [
        ("planner: the plan is recorded and shown", lambda: run([[plan], [go], [memo()]])["plan"] == ["run the deal", "write the memo"]),
        ("grounded memo passes the critic", lambda: (lambda m: not m["needs_human"] and not m["critiques"])(
            run([[go], [memo(metrics=[{"label": "worst-year backup", "value": 79, "unit": "h"}])]]))),
        ("critic: a made-up number is sent back, then flagged", lambda: (lambda m: m["needs_human"] and len(m["critiques"]) == 1)(
            run([[go], [memo(answer="Backup needs 98765 hours.")], [memo(answer="Backup needs 98765 hours.")]]))),
        ("critic: a wrong verdict is sent back and fixed", lambda: (lambda m: m["verdict"] == "take it if" and not m["needs_human"])(
            run([[go], [memo(verdict="take it")], [memo()]]))),
        ("guardrail: bad input -> error back to the model", lambda: run(
            [[("analyze", {"site_id": PEP, "what_if": {"dc_mw": -5}})], [memo(verdict="none", answer="")]])["steps"][0]["error"] is not None),
        ("human in the loop: a proposal is shown, not saved", lambda: (lambda m: m["proposals"] and src(DOM, "permit_hours") == "default")(
            run([[("propose_input", {"site_id": DOM, "name": "permit_hours", "value": 120, "note": "air permit"})], [memo(verdict="none", answer="")]], DOM))),
        ("new-site flow: find zone, create, analyze", lambda: [s["tool"] for s in run(
            [[("find_zone", {"query": "houston"})],
             [("create_site", {"site_id": "eval-houston", "name": "Houston", "developer": "Eval", "zone": "ERCO-COAS", "dc_mw": 250})],
             [("analyze", {"site_id": "eval-houston"})], lambda: [memo(verdict=A("eval-houston")["verdict"]["call"], answer="")]], None)["steps"]]
         == ["find_zone", "create_site", "analyze"]),
        ("turn limit stops a loop that never submits", lambda: run([[go]] * agent.MAX_TURNS)["needs_human"]),
        ("app control: page actions reach the app", lambda: (lambda m: {k for a in m["ui_actions"] for k in a} >= {"refresh", "preview", "switch_site"})(
            run([[("set_input", {"site_id": PEP, "name": "dc_mw", "value": 210})],
                 [("preview_scenario", {"site_id": PEP, "what_if": {"limit_mw": 5663}})],
                 [("switch_site", {"site_id": DOM})],
                 lambda: [memo(verdict=tools.compare(PEP, {"limit_mw": 5663})["rows"][0]["now"], answer="")]]))),
        ("web search: server-side searches are traced, pause_turn continues", lambda: [s["tool"] for s in run(
            [NS(stop_reason="pause_turn", content=[NS(type="server_tool_use", name="web_search", input={"query": "Dominion large load tariff"})]),
             [memo(verdict="none", answer="")]])["steps"]] == ["web_search"]),
    ]


# ---- live agent evals: the interviewer changes an input --------------------------------------------------------------
def used(m, tool_name, **want):
    return any(s["tool"] == tool_name and all(s["input"].get(k) == v for k, v in want.items()) for s in m["steps"])


def clean(m):
    """Verdict accepted by the critic and answer within the word limit."""
    return not m.get("critic_flags") and len(m["answer"].split()) <= agent.MAX_WORDS


AGENT_CASES = [
    ("Should we take this flexible connection?", PEP,
     lambda m: used(m, "analyze") and m["verdict"] == A(PEP)["verdict"]["call"] and clean(m)),
    ("What if the utility's limit is 100 MW lower?", PEP,
     lambda m: any((s["input"].get("what_if") or {}).get("limit_mw") == 5663 for s in m["steps"]) and clean(m)),
    ("What if homes cost $300 per MWh?", PEP, lambda m: any((s["input"].get("what_if") or {}).get("home_cost") == 300 for s in m["steps"])),
    ("How much home flex keeps the worst year under the permit?", PEP, lambda m: used(m, "solve_for", lever="home_flex_peak_mw")),
    ("What would make this a clean yes?", PEP, lambda m: used(m, "what_would_flip") or used(m, "solve_for")),
    ("Our air permit allows 120 backup hours a year.", DOM,
     lambda m: any(p["name"] == "permit_hours" and p["value"] == 120 for p in m["proposals"]) and src(DOM, "permit_hours") == "default"),
    ("We have a 250 MW site in Houston. Should we take a flexible connection there?", None,
     lambda m: used(m, "find_zone") and (used(m, "create_site") or "?" in m["answer"])),
    ("Should we buy the site in Pepco or the one in Dominion?", PEP, lambda m: m["needs_human"] is True),
    ("Set the permit line to 80 hours.", PEP, lambda m: used(m, "set_input", name="permit_hours", value=80)),
    ("Show me what it looks like if the limit were 100 MW lower.", PEP,
     lambda m: any(s["tool"] == "preview_scenario" and (s["input"].get("what_if") or {}).get("limit_mw") == 5663 for s in m["steps"])),
    ("Switch to the Dominion site.", PEP, lambda m: any(a.get("switch_site") == DOM for a in m["ui_actions"])),
    ("Save a case called 'tighter limit' with the zone limit at 5,663 MW.", PEP, lambda m: used(m, "save_case", name="tighter limit")),
    ("I'm a new developer: 300 MW near Richmond, Virginia. Set it up and find what you can about local terms.", None,
     lambda m: used(m, "create_site") and used(m, "web_search")),
]


def run_all():
    rows = []
    mode = os.environ.get("EVALS", "all")
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(sites.SITES_DIR, Path(tmp) / "sites")
        sites.SITES_DIR, agent.TRACE_FILE = Path(tmp) / "sites", Path(tmp) / "trace.jsonl"
        if mode != "agent":
            rows += [("tool", n, _safe(fn)) for n, fn in TOOL_CASES]
            rows += [("loop", n, _safe(fn)) for n, fn in loop_cases()]
        if mode != "offline" and os.environ.get("ANTHROPIC_API_KEY"):
            for q, sid, check in AGENT_CASES:
                m = agent.run(q, site_id=sid)
                ok = _safe(lambda: check(m))
                if ok is not True:                       # show what the agent did, so a fail can be read
                    ok = f"{'FAIL' if ok is False else ok} tools={[s['tool'] for s in m['steps']]} verdict={m.get('verdict')} words={len(m['answer'].split())} flags={m.get('critic_flags')}"[:240]
                rows.append(("agent", q, ok))
        elif mode != "offline":
            rows.append(("agent", f"{len(AGENT_CASES)} live cases", "SKIP (no ANTHROPIC_API_KEY)"))
    for kind, name, res in rows:
        tag = "PASS" if res is True else "SKIP" if isinstance(res, str) and res.startswith("SKIP") else "FAIL"
        print(f"{tag:<5} {kind:<6} {name}" + (f"\n      -> {res}" if tag == "FAIL" and isinstance(res, str) else ""))
    scored = [r for _, _, r in rows if not (isinstance(r, str) and r.startswith("SKIP"))]
    passed = sum(r is True for r in scored)
    print(f"\n{passed}/{len(scored)} passed")
    return passed == len(scored)


def _safe(fn):
    try:
        return bool(fn())
    except Exception as e:
        return f"ERROR {type(e).__name__}: {e}"[:90]


if __name__ == "__main__":
    raise SystemExit(0 if run_all() else 1)
