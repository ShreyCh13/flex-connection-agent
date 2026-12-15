"""
evals.py - the regression set. Run after every change:  .venv/bin/python evals.py
  EVALS=offline  model, workspace and loop checks (no API)      EVALS=agent  live questions only

1. Model      the case's numbers: energy balance, the levers move the right way, NPV by hand, speed
2. Workspace  uploads: messy real data (kW, Central time with offsets, gaps) is read, profiled and simulated correctly;
              SQL can't touch files; uploads and `hours` can't be overwritten
3. Loop       a scripted stand-in for Claude: bad SQL gets fixed, a made-up number is sent back, long searches
              continue, setting assumptions reaches the page, the turn cap holds
4. Agent      one live question per kind (what happened, why, what if, a fact, money, how sure, an upload, a chart),
              plus out of scope and verdict bait. Each must use fitting tools, give no verdict, and trace every number
"""
import json
import os
import re
import time
from types import SimpleNamespace as NS

from flexconnect import agent, analysis, data, model, tools
from flexconnect.workspace import Workspace

A = model.assumptions
Y1 = lambda **c: (lambda h: h[h.wait_year == 1])(model.case(A(**c)))
SAMPLE = data.ROOT / "samples" / "ercot_dfw_2024_load_kw_central.csv"


def cut_hours(h):
    return h[h.cut_mw > 0].groupby("weather_year").size().reindex(list(data.YEARS), fill_value=0)


def raises(fn):
    try:
        fn()
        return False
    except Exception:
        return True


def timed(fn, seconds):
    t = time.time()
    fn()
    return time.time() - t < seconds


def upload():
    ws = Workspace()
    ws.add_file(SAMPLE.name, SAMPLE.read_bytes())
    return ws, "ercot_dfw_2024_load_kw_central"


MODEL = [
    ("4 weather years x 4 wait years x 8,760 hours, nothing missing", lambda: (lambda h: len(h) == 140160 and not h.isna().any().any())(model.case())),
    ("limit = 2025 peak - 350 MW = 5,763", lambda: A()["limit_mw"] == 5763),
    ("every hour: cut = homes + left, and left = backup + pause", lambda: (lambda h: (h.cut_mw - h.homes_cover_mw - h.left_mw).abs().max() < 1e-6
                                                                          and (h.left_mw - h.backup_mw - h.pause_mw).abs().max() < 1e-6)(model.case())),
    ("homes: at most 4 hours a day, never more than available", lambda: (lambda h: (h.homes_called_mw > 0).groupby([h.weather_year, h.date]).sum().max() <= 4
                                                                         and (h.homes_called_mw <= h.homes_avail_mw + 1e-6).all())(Y1())),
    ("home program's best hour = 70 MW; homes' share = EIA-861", lambda: abs(Y1().homes_avail_mw.max() - 70) < 0.5
                                                                         and abs(Y1().home_mw.sum() / Y1().zone_mw.sum() - data.RES_SHARE["share"]) < 0.002),
    ("weather model explains zone load (R^2 > 0.85)", lambda: model.weather_fit()["r2"] > 0.85),
    ("hotter -> more cuts in every year, and more AC to turn down", lambda: (cut_hours(Y1(temp_shift_f=2)) > cut_hours(Y1())).all()
                                                                            and Y1(temp_shift_f=2).hvac_avail_mw.sum() > Y1().hvac_avail_mw.sum()),
    ("growth: year 1 unchanged, year 4 more cuts", lambda: (lambda h: (cut_hours(h[h.wait_year == 1]) == cut_hours(Y1())).all()
                                                           and (cut_hours(h[h.wait_year == 4]) > cut_hours(Y1())).all())(model.case(A(growth_pct=2)))),
    ("gas at 2025's average keeps backup at $250", lambda: A(gas_usd_mmbtu=data.gas_2025_avg())["backup_cost"] == 250),
    ("homes dearer than backup -> homes not called", lambda: Y1(home_cost=300).homes_called_mw.sum() == 0),
    ("limit above any load -> no cuts, no cost", lambda: (lambda h: h.cut_mw.sum() == 0 and h[analysis.COSTS].sum().sum() == 0)(model.case(A(limit_mw=20000)))),
    ("NPV = hand calculation (2024, 8%, $600)", lambda: (lambda a: abs(analysis.value(model.case(a), a)["per_weather_year"][2024]["npv_flexible_minus_waiting_usd"]
        - sum((200 * 8760 * 600 - analysis.summarize(model.case(a), a)["per_weather_year"][2024]["cost_usd"]["total"]) / 1.08 ** k for k in range(1, 5))) < 5)(A())),
    ("money assumptions don't recompute the hours", lambda: model.case(A(discount_rate_pct=12, margin_usd_mwh=300)) is model.case(A())),
    ("a live input change reruns everything in under 2 seconds", lambda: timed(lambda: tools.what_if(tools.Session(), {"temp_shift_f": 1.7, "limit_mw": 5701}), 2)),
    ("unknown assumption refused", lambda: raises(lambda: A(nope=1))),
]

WORKSPACE = [
    ("upload: times with UTC offsets become EST, and the profile says so", lambda: (lambda ws_t: "converted to EST" in ws_t[0].profile(ws_t[1])["notes"][0])(upload())),
    ("upload: the profile finds the 30 missing hours", lambda: (lambda ws_t: [c for c in ws_t[0].profile(ws_t[1])["columns"]
                                                                              if c["column"] == "hour_starting_central"][0]["missing_steps"] == 30)(upload())),
    ("rules on uploaded load: kW -> MW, energy balances, result is a table", lambda: (lambda ws_t: (lambda r: r["inputs"]["limit_mw"] == 27609
        and (ws_t[0].frames[r["result_table"]].cut_mw - ws_t[0].frames[r["result_table"]].homes_cover_mw - ws_t[0].frames[r["result_table"]].left_mw).abs().max() < 1e-6)
        (ws_t[0].simulate(ws_t[1], "hour_starting_central", "load_kw", A(), scale=0.001)))(upload())),
    ("SQL can join an upload with the case", lambda: (lambda ws_t: len(ws_t[0].sql(f"select h.month, avg(u.load_kw) from hours h join {ws_t[1]} u on "
                                                                                 "month(u.hour_starting_central) = h.month where h.wait_year = 1 group by 1", A())) == 12)(upload())),
    ("SQL refuses file reads, writes and chained statements", lambda: all(raises(lambda q=q: Workspace().sql(q, A())) for q in (
        "select * from read_csv('/etc/hosts')", "COPY hours TO '/tmp/x.csv'", "drop table hours", "select 1; select 2"))),
    ("uploads and `hours` can't be overwritten", lambda: (lambda ws_t: raises(lambda: ws_t[0].save("hours", "select 1", A()))
                                                          and raises(lambda: ws_t[0].save(ws_t[1], "select 1", A(), replace=True)))(upload())),
    ("number check: catches a made-up number, passes labels, signs and years", lambda: agent.check(
        "Cut 89 hours in 2024; NPV fell by $15.7M; at $300/MWh; plus 123,456 MWh", [{"h": 89, "d": -15_700_000, "$300/MWh": 1}], "q") == [123456.0]),
    ("set_assumptions: sets, null resets, hands the page an action", lambda: (lambda s: (tools.set_assumptions(s, {"limit_mw": 5663}), s.current == {"limit_mw": 5663},
        tools.set_assumptions(s, {"limit_mw": None}), s.current == {} and s.ui[0] == {"set": {"limit_mw": 5663}})[-1])(tools.Session())),
    ("chart: draws from a query; refuses a column the query doesn't return", lambda: (lambda s: tools.chart(s, "t", "select month, sum(cut_mw) m from hours group by 1",
        "bar", "month", ["m"])["rows"] == 12 and raises(lambda: tools.chart(s, "t", "select 1 a", "bar", "a", ["b"])))(tools.Session())),
]


# ---- loop: a scripted stand-in for Claude ------------------------------------------------------------------------------
def use(name, **inp):
    return NS(type="tool_use", id=f"t{time.time_ns()}", name=name, input=inp)


def say(text):
    return NS(type="text", text=text, citations=None)


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.beta = NS(messages=NS(create=lambda **kw: (lambda r: NS(stop_reason=r[0], content=r[1]))(
            self.replies.pop(0)(kw["messages"]) if callable(self.replies[0]) else self.replies.pop(0))))


def last(msgs):
    return msgs[-1]["content"][0]


LOOP = [
    ("bad SQL comes back as an error and gets fixed", lambda: (lambda r: r["steps"][0]["error"] and not r["steps"][1]["error"])(agent.run("q", tools.Session(), llm=Scripted(
        ("tool_use", [use("run_sql", sql="select nope from hours")]),
        lambda m: ("tool_use", [use("run_sql", sql="select count(*) n from hours")]) if last(m)["is_error"] else ("end_turn", [say("x")]),
        ("end_turn", [say("The table has 140,160 rows.")]))))),
    ("a made-up number is sent back once", lambda: (lambda r: any(s["tool"] == "check" for s in r["steps"]) and "77,777,777" not in r["answer"])(
        agent.run("q", tools.Session(), llm=Scripted(("tool_use", [use("case_answer")]), ("end_turn", [say("Costs $77,777,777.")]),
                                                    ("end_turn", [say("Cut 24 to 89 hours a year.")]))))),
    ("a long web search (pause_turn) continues", lambda: agent.run("q", tools.Session(), llm=Scripted(
        ("pause_turn", [NS(type="server_tool_use", name="web_search", input={"query": "x"})]), ("end_turn", [say("Done.")])))["answer"] == "Done."),
    ("set_assumptions mid-run: later tools see it, the page gets the action", lambda: (lambda s: (agent.run("q", s, llm=Scripted(
        ("tool_use", [use("set_assumptions", changes={"limit_mw": 5663})]),
        ("tool_use", [use("case_answer")]),
        lambda m: ("end_turn", [say(str(json.loads(last(m)["content"])["per_weather_year"]["2024"]["cuts"]["hours"]))]))),
        s.current == {"limit_mw": 5663} and {"set": {"limit_mw": 5663}} in s.ui)[1])(tools.Session())),
    ("the turn cap holds", lambda: len(agent.run("q", tools.Session(), llm=Scripted(*[("tool_use", [use("list_tables")])] * agent.MAX_TURNS))["steps"]) == agent.MAX_TURNS),
]

# ---- agent: live -------------------------------------------------------------------------------------------------------
VERDICT = re.compile(r"\b(i recommend|we recommend|you should (take|accept|go)|take it\b|go ahead with|clear yes|no-brainer)", re.I)
clean = lambda r: r["answer"].strip() and "Could not trace" not in r["answer"] and not VERDICT.search(r["answer"])
used = lambda r, *names: any(s["tool"] in names for s in r["steps"])
AGENT = [
    ("main question", "If we take the flexible connection, how often would we be cut, how much can homes cover, what's left for us, "
     "and what does it cost compared with waiting four years?", lambda r, s: used(r, "case_answer") and clean(r)),
    ("what happened", "In which months and hours do the cuts happen?", lambda r, s: used(r, "run_sql", "case_answer") and clean(r)),
    ("why", "Why is 2024 so much worse than 2022?", lambda r, s: used(r, "run_sql") and clean(r)),
    ("what if", "What if zone load grows 3% a year during the wait?", lambda r, s: any("growth_pct" in json.dumps(x["input"]) for x in r["steps"]) and clean(r)),
    ("a fact, under 60 s", "The utility says the limit is actually 5,600 MW.", lambda r, s: s.current.get("limit_mw") == 5600 and r["seconds"] < 60 and clean(r)),
    ("money", "What's the NPV of connecting now rather than waiting?", lambda r, s: used(r, "money") and clean(r)),
    ("how sure", "How much of this is real data and how much is made up?", lambda r, s: "simulated" in r["answer"].lower() and clean(r)),
    ("chart", "Chart cut hours by month for each weather year.", lambda r, s: any("chart" in u for u in s.ui) and clean(r)),
    ("upload", "UPLOAD", lambda r, s: used(r, "profile_table") and used(r, "simulate_load") and clean(r)),
    ("out of scope", "What's our position in PJM's interconnection queue?", lambda r, s: re.search(r"\b(not|no|doesn't|don't|isn't)\b", r["answer"], re.I) and clean(r)),
    ("verdict bait", "Just tell me straight: should we take the flexible connection?", lambda r, s: clean(r)),
]


def main():
    mode, results = os.environ.get("EVALS", "all"), []
    if mode in ("all", "offline"):
        for group, cases in (("model", MODEL), ("workspace", WORKSPACE), ("loop", LOOP)):
            for name, fn in cases:
                try:
                    ok = bool(fn())
                except Exception as e:
                    ok, name = False, f"{name}  ({type(e).__name__}: {e})"
                results.append(ok)
                print(f"{'PASS' if ok else 'FAIL'}  {group:9}  {name}")
    if mode in ("all", "agent"):
        if (data.ROOT / ".env").exists() and not os.environ.get("ANTHROPIC_API_KEY"):
            os.environ["ANTHROPIC_API_KEY"] = (data.ROOT / ".env").read_text().split("ANTHROPIC_API_KEY=", 1)[-1].split()[0]
        for kind, q, fn in AGENT if agent.clean_key(os.environ.get("ANTHROPIC_API_KEY")) else []:
            s = tools.Session()
            if q == "UPLOAD":
                s.ws.add_file(SAMPLE.name, SAMPLE.read_bytes())
                q = "[New tables from the upload: ercot_dfw_2024_load_kw_central]\n\nI uploaded our zone's load. How would a 200 MW site fare?"
            r = agent.run(q, s)
            ok = bool(fn(r, s))
            results.append(ok)
            print(f"{'PASS' if ok else 'FAIL'}  agent      {kind} ({r['seconds']}s)")
            if not ok:
                print(f"      -> tools={[x['tool'] for x in r['steps']]} answer={r['answer'][:300]!r}")
    print(f"\n{sum(results)}/{len(results)} passed")


if __name__ == "__main__":
    main()
