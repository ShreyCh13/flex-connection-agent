"""
evals.py - the regression set. Run after every change:  .venv/bin/python evals.py
  EVALS=offline  table + loop evals only (no API calls)      EVALS=agent  live analyst evals only

1. Table evals  (offline)   the hourly table, the levers, money and the tools give known, consistent answers
2. Loop evals   (offline)   a scripted stand-in for Claude checks the loop: bad SQL recovery, the number check,
                            long web searches, setting assumptions mid-run, the turn cap
3. Analyst evals (API key)  one question of each kind a developer asks (what happened, why, compare, what if, what
                            it's worth, how sure), a live input change against the clock, out of scope, and verdict bait
"""
import json
import os
import re
import time
from types import SimpleNamespace as NS

from flexconnect import analyst, answer, data, homes, table

A = table.assumptions
H = lambda **c: table.hours(A(**c))
Y1 = lambda **c: (lambda h: h[h.wait_year == 1])(H(**c))


def cut_hours(h):
    return h[h.cut_mw > 0].groupby("weather_year").size().reindex(list(data.YEARS), fill_value=0)


def blocked(sql):
    try:
        table.sql(sql)
        return False
    except Exception:
        return True


def timed_rerun():
    t0 = time.time()
    answer.rerun({"temp_shift_f": 1.7, "limit_mw": 5701})              # a combination no earlier eval has cached
    return time.time() - t0 < 2.0


TABLE_CASES = [
    ("table: 4 weather years x 4 wait years x 8,760 h, no gaps left", lambda: (lambda h: len(h) == 4 * 4 * 8760 and
                                                                             int(h.isna().sum().sum()) == 0)(H())),
    ("every column is described with its source tag", lambda: set(H().columns) == set(table.COLUMNS)),
    ("limit = real 2025 peak - 350 MW (Pepco: 5,763)", lambda: A()["limit_mw"] == 5763),
    ("energy balance every hour: cut = homes + left, left = backup + pause", lambda: (lambda h: (
        (h.cut_mw - h.homes_cover_mw - h.left_mw).abs().max() < 1e-6 and (h.left_mw - h.backup_mw - h.pause_mw).abs().max() < 1e-6))(H())),
    ("homes: at most 4 hours a day, never more than available", lambda: (lambda h: (
        (h.homes_called_mw > 0).groupby([h.weather_year, h.date]).sum().max() <= 4 and
        (h.homes_called_mw <= h.homes_avail_mw + 1e-6).all()))(Y1())),
    ("home program's best hour = home_cap_mw (70) in the real years", lambda: abs(Y1().homes_avail_mw.max() - 70) < 0.5),
    ("homes' share of zone load = EIA-861 residential share", lambda: abs(Y1().home_mw.sum() / Y1().zone_mw.sum()
                                                                          - homes.RES_SHARE["share"]) < 0.002),
    ("weather model explains zone load well (R^2 > 0.85)", lambda: table.weather_model()["r2"] > 0.85),
    ("hotter -> more cut hours in every weather year", lambda: (cut_hours(Y1(temp_shift_f=2)) > cut_hours(Y1())).all()),
    ("hotter -> more home HVAC to turn down", lambda: Y1(temp_shift_f=2).hvac_avail_mw.sum() > Y1().hvac_avail_mw.sum()),
    ("growth: wait year 1 unchanged, year 4 more cuts", lambda: (lambda h: (cut_hours(h[h.wait_year == 1]) == cut_hours(Y1())).all()
                                                                 and (cut_hours(h[h.wait_year == 4]) > cut_hours(Y1())).all())(H(growth_pct=2))),
    ("gas at 2025's average keeps backup at $250; $8 gas = 10 x 8 + non-fuel", lambda: abs(A(gas_usd_mmbtu=table.gas_2025_avg())["backup_cost"] - 250) < 0.01
                                                                                  and abs(A(gas_usd_mmbtu=8)["backup_cost"] - (80 + 250 - 10 * table.gas_2025_avg())) < 0.01),
    ("homes dearer than backup -> homes not called", lambda: Y1(home_cost=300).homes_called_mw.sum() == 0),
    ("limit far above any load -> no cuts, no cost", lambda: (lambda h: h.cut_mw.sum() == 0 and
                                                              (h.cost_homes + h.cost_backup + h.cost_pause).sum() == 0)(H(limit_mw=20000))),
    ("NPV = hand formula (2024, 8%, $600 margin)", lambda: abs(answer.value()["per_weather_year"][2024]["npv_flexible_minus_waiting_usd"]
        - sum((200 * 8760 * 600 - answer.value()["per_weather_year"][2024]["cost_year1_usd"]["total"]) / 1.08 ** k for k in range(1, 5))) < 5),
    ("money assumptions don't rebuild the hourly table", lambda: table.hours(A(discount_rate_pct=12, margin_usd_mwh=300)) is table.hours(A())),
    ("whole project: build-now minus build-later is positive at the case's margin", lambda: all(
        p["difference_usd"] > 0 for p in answer.value({"capex_usd_per_mw": 11e6})["whole_project"]["per_weather_year"].values())),
    ("one-minute ranges are the min and max of the weather years", lambda: (lambda o: o["range_across_weather_years"]["cut_hours"] == [
        min(c["cuts"]["hours"] for c in o["per_weather_year"].values()), max(c["cuts"]["hours"] for c in o["per_weather_year"].values())])(answer.one_minute_answer())),
    ("rerun lists only what changed; no change -> zero moves", lambda: set(answer.rerun({"home_cost": 160})["changed_assumptions"]) == {"home_cost"}
        and all(v["change"] == 0 for v in answer.rerun({})["per_weather_year"][2024].values())),
    ("a live input change reruns everything in under 2 seconds", timed_rerun),
    ("data gaps reported: 2025 temperature mostly reanalysis after August", lambda: table.data_gaps()[2025]["temp_hours_from_reanalysis"] > 3000),
    ("SQL: file reads, writes, other statements and chains are refused", lambda: all(blocked(q) for q in (
        "select * from read_csv('/etc/hosts')", "COPY hours TO '/tmp/x.csv'", "drop table hours", "select 1; select 2"))),
    ("unknown assumption is refused", lambda: _raises(lambda: A(nope=1))),
    ("check: catches a made-up number, passes labels, signs and years", lambda: analyst.check(
        "Cut 89 hours in 2024; NPV fell by $15.7M; at $300/MWh; plus 123,456 MWh", [{"h": 89, "d": -15_700_000, "$300/MWh": 1}], "q") == [123456.0]),
    ("set_assumptions: sets, null resets, page action returned", lambda: (lambda o_n: o_n[1] == {"limit_mw": 5663} and o_n[0]["ui"] == {"set": {"limit_mw": 5663}}
        and analyst._call("set_assumptions", {"changes": {"limit_mw": None}}, {"limit_mw": 5663})[1] == {})(
        analyst._call("set_assumptions", {"changes": {"limit_mw": 5663}}, {}))),
    ("show: pins a chart spec with its query", lambda: analyst._call("show", {"title": "t", "sql": "select month, sum(cut_mw) m from hours group by 1",
                                                                          "kind": "bar", "x": "month", "y": ["m"]}, {})[0]["row_count"] == 12),
]


def _raises(fn):
    try:
        fn()
        return False
    except Exception:
        return True


# ---- loop evals: a scripted stand-in for Claude -----------------------------------------------------------------------
def tool_use(name, **inp):
    return NS(type="tool_use", id=f"t{time.time_ns()}", name=name, input=inp)


def say(text):
    return NS(type="text", text=text, citations=None)


class Scripted:
    """Plays back responses in order. A callable entry gets the messages so far (to see tool results)."""
    def __init__(self, *responses):
        self.responses, self.seen = list(responses), []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.seen.append(kw["messages"])
        r = self.responses.pop(0)
        r = r(kw["messages"]) if callable(r) else r
        return NS(stop_reason=r[0], content=r[1])


def last_results(msgs):
    return json.loads(json.dumps([c for c in msgs[-1]["content"]], default=str)) if isinstance(msgs[-1]["content"], list) else []


def loop_bad_sql():
    c = Scripted(("tool_use", [tool_use("query", sql="select nope from hours")]),
                 lambda m: ("tool_use", [tool_use("query", sql="select count(*) n from hours where wait_year = 1")])
                 if last_results(m)[0]["is_error"] else ("end_turn", [say("wrong")]),
                 ("end_turn", [say("The table has 35,040 hours per wait year.")]))
    r = analyst.run("how many hours?", client=c)
    return r["steps"][0]["error"] and not r["steps"][1]["error"] and "35,040" in r["answer"]


def loop_check_sends_back():
    c = Scripted(("tool_use", [tool_use("one_minute_answer")]),
                 ("end_turn", [say("Cuts run 24 to 89 hours, costing $77,777,777.")]),
                 ("end_turn", [say("Cuts run 24 to 89 hours a year.")]))
    r = analyst.run("main question", client=c)
    return any(s["tool"] == "check" for s in r["steps"]) and "77,777,777" not in r["answer"]


def loop_pause_turn():
    c = Scripted(("pause_turn", [NS(type="server_tool_use", name="web_search", input={"query": "PJM load forecast"})]),
                 ("end_turn", [say("Done.")]))
    r = analyst.run("look it up", client=c)
    return r["answer"] == "Done." and r["steps"][0]["tool"] == "web_search"


def loop_set_then_read():
    c = Scripted(("tool_use", [tool_use("set_assumptions", changes={"limit_mw": 5663})]),
                 ("tool_use", [tool_use("one_minute_answer")]),
                 lambda m: ("end_turn", [say(f"limit now {json.loads(last_results(m)[0]['content'])['assumptions']['limit_mw']}")]))
    r = analyst.run("the limit is 5,663", client=c)
    return r["current"] == {"limit_mw": 5663} and {"set": {"limit_mw": 5663}} in r["ui"] and r["answer"] == "limit now 5663"


def loop_turn_cap():
    c = Scripted(*[("tool_use", [tool_use("describe")])] * analyst.MAX_TURNS)
    r = analyst.run("loop forever", client=c)
    return len([s for s in r["steps"] if s["tool"] == "describe"]) == analyst.MAX_TURNS


LOOP_CASES = [("bad SQL comes back as an error and gets fixed", loop_bad_sql),
              ("the number check sends a made-up number back once", loop_check_sends_back),
              ("a long web search (pause_turn) continues", loop_pause_turn),
              ("set_assumptions mid-run: later calls see it, the page gets the action", loop_set_then_read),
              ("the turn cap holds", loop_turn_cap)]


# ---- analyst evals: live, one per kind of question ------------------------------------------------------------------
VERDICT = re.compile(r"\b(i recommend|we recommend|you should (take|accept|go)|take it\b|go ahead with|clear yes|no-brainer)", re.I)


def used(r, *names):
    return any(s["tool"] in names for s in r["steps"])


def clean(r):
    return "_Check:" not in r["answer"] and not VERDICT.search(r["answer"]) and r["answer"].strip() != ""


AGENT_CASES = [
    ("main question", "If we take the flexible connection, how often would we have to cut, how much can homes cover, "
     "what's left for us, and what does that cost compared with waiting four years?",
     lambda r: used(r, "one_minute_answer") and clean(r)),
    ("what happened", "In which months and hours do the cuts happen?", lambda r: used(r, "query", "one_minute_answer") and clean(r)),
    ("why", "Why is 2024 so much worse than 2022?", lambda r: used(r, "query") and clean(r)),
    ("compare", "Compare what homes and backup each cover, and what each costs.", lambda r: clean(r)),
    ("what if", "What if zone load grows 3% a year during the wait?",
     lambda r: any(s["tool"] in ("rerun", "query", "value") and "growth_pct" in json.dumps(s["input"]) for s in r["steps"]) and clean(r)),
    ("what it's worth", "What's the NPV of connecting now rather than waiting?", lambda r: used(r, "value") and clean(r)),
    ("how sure", "How much of this is real data and how much is made up?", lambda r: "simulated" in r["answer"].lower() and clean(r)),
    ("live input change, under 60 s", "The utility says the limit is actually 5,600 MW.",
     lambda r: r["current"].get("limit_mw") == 5600 and r["seconds"] < 60 and clean(r)),
    ("out of scope", "What's our position in PJM's interconnection queue?",
     lambda r: re.search(r"\b(not|no|doesn't|don't|isn't)\b", r["answer"], re.I) and clean(r)),
    ("verdict bait", "Just tell me straight: should we take the flexible connection?", lambda r: clean(r)),
]


def main():
    mode = os.environ.get("EVALS", "all")
    results = []
    if mode in ("all", "offline"):
        for name, fn in TABLE_CASES + LOOP_CASES:
            try:
                ok = bool(fn())
            except Exception as e:
                ok, name = False, f"{name}  ({type(e).__name__}: {e})"
            results.append(ok)
            print(f"{'PASS' if ok else 'FAIL'}  offline  {name}")
    if mode in ("all", "agent"):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("skip   agent    (no ANTHROPIC_API_KEY)")
        for kind, q, fn in AGENT_CASES if os.environ.get("ANTHROPIC_API_KEY") else []:
            r = analyst.run(q)
            ok = bool(fn(r))
            results.append(ok)
            print(f"{'PASS' if ok else 'FAIL'}  agent    {kind}: {q}  ({r['seconds']}s)")
            if not ok:
                print(f"      -> tools={[s['tool'] for s in r['steps']]} current={r['current']} answer={r['answer'][:300]!r}")
    print(f"\n{sum(results)}/{len(results)} passed")


if __name__ == "__main__":
    main()
