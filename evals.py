"""
evals.py - the regression set. Run after every change:  .venv/bin/python evals.py
  EVALS=offline  table + loop evals only (no API calls)      EVALS=agent  live analyst evals only

1. Table evals  (offline)   the hourly table, the levers, money, the named metrics, the checks, the brief and the
                            sites give known, consistent answers
2. Loop evals   (offline)   a scripted stand-in for Claude checks the loop: bad SQL recovery, the number check,
                            long web searches, setting assumptions mid-run, the turn cap
3. Analyst evals (API key)  one question of each kind a developer asks (what happened, why, compare, what if, what
                            it's worth, how sure, how it is worked out, can it be trusted), a live input change against
                            the clock, a new site, a hand-over of unstructured material, out of scope, and verdict bait
4. Golden evals (EVALS=golden, API key)  questions generated from the metric dictionary, each with a certified answer
Results are saved to data/evals_last.json, which the app shows under Behind the numbers.
"""
import json
import os
import re
import time
from types import SimpleNamespace as NS

import io
import tempfile
import zipfile
from datetime import datetime

import pandas as pd

from flexconnect import analyst, answer, brief, checks, connectors, data, feedback, homes, intake, metrics, refs, sites, table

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
    ("numbers by reference: tags fill in with their source; typed numbers and made-up tags are caught", lambda: by_reference()),
    ("set_assumptions: proposes (not applied), null resets, impact per weather year", lambda: (lambda o_n: o_n[1] == {"limit_mw": 5663}
        and list(o_n[0]["ui"]) == ["propose"] and o_n[0]["ui"]["propose"]["set"] == {"limit_mw": 5663}
        and o_n[0]["status"].startswith("proposed") and set(o_n[0]["ui"]["propose"]["impact"]) == set(data.YEARS)
        and analyst._call("set_assumptions", {"changes": {"limit_mw": None}}, {"limit_mw": 5663})[1] == {})(
        analyst._call("set_assumptions", {"changes": {"limit_mw": 5663}}, {}))),
    ("no tool returns a bare 'set' page action", lambda: no_bare_set()),
    # Build 2: named views and the wait-year guard
    ("yearly view = one-minute answer (24, 51, 89, 56 cut hours)", lambda: [r["cut_hours"] for r in answer.query("select * from yearly")["rows"]]
        == [c["cuts"]["hours"] for c in answer.one_minute_answer()["per_weather_year"].values()] == [24, 51, 89, 56]),
    ("hours without wait_year warns; wait_year = 1 or a view does not", lambda: "warning" in answer.query("select sum(cut_mw) from hours")
        and "warning" not in answer.query("select sum(cut_mw) from hours where wait_year = 1")
        and "warning" not in answer.query("select sum(cut_mwh) from yearly")),
    ("query runs with or without a purpose", lambda: analyst._call("query", {"sql": "select * from yearly", "purpose": "p"}, {})[0]["row_count"] == 4
        and analyst._call("query", {"sql": "select * from yearly"}, {})[0]["row_count"] == 4),
    # Quick wins
    ("a cold January only: January cuts change, June-August exactly as before", lambda: cold_january_only()),
    # the data layer: named metrics, checks, the brief, sites, a home program's own file
    ("every metric in the dictionary compiles and runs", lambda: metrics.run(list(metrics.dictionary()["metrics"]), by=["weather_year"])["row_count"] == 4),
    ("core metrics match a direct calculation for every weather year", lambda: metrics_two_ways()),
    ("metric filters and breakdowns: 2024's worst day is Jul 16 with 10 cut hours", lambda: (lambda r: r["rows"][0]["date"] == "2024-07-16" and r["rows"][0]["cut_hours"] == 10)(
        metrics.run(["cut_hours"], by=["date"], where={"weather_year": 2024}, cut_hours_only=True, order_by="cut_hours", descending=True, limit=1))),
    ("unknown metric or breakdown names are refused; odd filter text cannot break out", lambda: _raises(lambda: metrics.run(["nope"]))
        and _raises(lambda: metrics.run(["cut_hours"], by=["x; drop table hours"]))
        and "''" in metrics.compile(["cut_hours"], where={"day_type": "we'ekend"})),
    ("whole-wait metrics see growth: 2024 weather goes 89 -> 185 cut hours by year 4 at 2% a year", lambda: [r["cut_hours"] for r in metrics.run(
        ["cut_hours"], by=["wait_year"], where={"weather_year": 2024}, whole_wait=True, changes={"growth_pct": 2})["rows"]][::3] == [89, 185]),
    ("all checks run and none fails; the two weather-model limits are flagged for review", lambda: (lambda r: len(r) == 12
        and not any(c["status"] == "fail" for c in r) and sum(c["status"] == "review" for c in r) == 2)(checks.run())),
    ("zone load is within 3-8% of Pepco + SMECO sales; peak hours within 3% of PJM's figures", lambda: all(
        c["status"] == "pass" for c in checks.data_checks() if c["name"].startswith(("Zone load", "Peak hours")))),
    ("homes' share covers both utilities in the zone (37.6%)", lambda: len(homes.RES_SHARE["utilities"]) == 2 and abs(homes.RES_SHARE["share"] - 0.3761) < 1e-4),
    ("heat cases: a weaker or stronger response moves cut hours the right way", lambda: heat_band()),
    ("the brief has its standard sections, matches the one-minute answer, and has no verdict", lambda: brief_is_standard()),
    ("sites: sources follow an input, versions record changes, defaults are not changes", lambda: site_round_trip()),
    ("a home program's own file: read, validated, used; the analyst cannot set it", lambda: home_file()),
    ("the learning loop: a flagged answer becomes a test; an approved lookup is kept once", lambda: feedback_loop()),
    ("home program data over MCP: listed, fetched and validated like an upload", lambda: home_program_over_mcp()),
    ("Agent SDK hook: project tools run, uploads are stripped, other tools are denied; four researchers", lambda: sdk_guard()),
    ("skills and the MCP project file are in place", lambda: skills_present()),
    ("asked for, not shown: how it was checked, a new site, kept facts; none changes anything", lambda: asked_for_not_shown()),
    ("the hand-over: Word, Excel and text are read, kept with the site and sent with every question", lambda: hand_over()),
    ("pins keep only the analyst's own changes, so they follow the app", lambda: analyst._call("show", {"title": "t", "sql": "select * from yearly",
        "kind": "table", "purpose": "p"}, {"limit_mw": 5600})[0]["ui"]["pin"]["changes"] == {}),
    ("show: pins a chart spec with its query", lambda: analyst._call("show", {"title": "t", "sql": "select month, sum(cut_mw) m from hours group by 1",
                                                                          "kind": "bar", "x": "month", "y": ["m"]}, {})[0]["row_count"] == 12),
]


# ---- the data layer, the brief and the sites ----------------------------------------------------------------------------
def metrics_two_ways():
    """Every core metric from the dictionary against the same sum done directly in pandas, for every weather year."""
    y1 = Y1()
    direct = {"cut_hours": (y1.cut_mw > 0).groupby(y1.weather_year).sum(), "cut_mwh": y1.groupby("weather_year").cut_mw.sum(),
              "homes_cover_mwh": y1.groupby("weather_year").homes_cover_mw.sum(), "left_mwh": y1.groupby("weather_year").left_mw.sum(),
              "backup_mwh": y1.groupby("weather_year").backup_mw.sum(),
              "cost_usd": (y1.cost_homes + y1.cost_backup + y1.cost_pause).groupby(y1.weather_year).sum(),
              "zone_peak_mw": y1.groupby("weather_year").zone_mw.max(), "max_temp_f": y1.groupby("weather_year").temp_f.max()}
    rows = {r["weather_year"]: r for r in metrics.run(list(direct), by=["weather_year"])["rows"]}
    return all(abs(rows[y][m] - float(direct[m][y])) <= 0.01 + 1e-6 * abs(float(direct[m][y])) for m in direct for y in data.YEARS)


def site_round_trip():
    root = tempfile.mkdtemp()
    s = sites.list_all(root)[0]
    before = sites.source(s, "limit_mw")[0]
    sites.set_input(s, "limit_mw", 5600, "analyst", "said in the chat")
    v1 = sites.record_version(s, {"cut_hours": "x", "cost": "y"})
    v2 = sites.record_version(s, {"cut_hours": "x", "cost": "y"})
    ok = before == "case" and sites.source(s, "limit_mw")[0] == "analyst" and sites.changes(s) == {"limit_mw": 5600} and v1 and not v2
    sites.set_input(s, "limit_mw", 5763)                       # back to the case's value: no longer a change
    sites.save(root, s)
    return ok and sites.changes(sites.load(root, s["id"])) == {} and _raises(lambda: sites.set_input(s, "nope", 1))


def home_file():
    y = Y1()
    y = y[y.weather_year == 2025]
    t = y.groupby(["month", "hour"])[["hvac_avail_mw", "wh_avail_mw", "ev_avail_mw"]].mean().reset_index().rename(columns=lambda c: c.replace("_avail", ""))
    path = tempfile.mkdtemp() + "/program.csv"
    t.to_csv(path, index=False)
    _, summary = homes.read_profile(path)
    used_file = Y1(home_profile=path).homes_cover_mw.sum() != Y1().homes_cover_mw.sum()
    bad = _raises(lambda: homes.read_profile(io.StringIO("month,hour,hvac_mw\n1,1,2\n")))
    blocked = "home_profile" not in analyst._merge({}, {"home_profile": "/etc/hosts", "limit_mw": 5600})
    return summary["best_hour_mw"] > 0 and used_file and bad and blocked


def brief_is_standard():
    b = brief.build()
    md = brief.to_markdown(b, "Test site", 1, sites.inputs_table({"inputs": {}}))
    sections = all(k in b for k in ("choice", "one_minute", "per_year", "cover", "when", "events", "stress", "money", "checks", "basis"))
    same = [b["per_year"][y]["Hours cut"] for y in b["years"]] == [c["cuts"]["hours"] for c in answer.one_minute_answer()["per_weather_year"].values()]
    grid = sum(map(sum, b["when"]["all"])) == sum(b["per_year"][y]["Hours cut"] for y in b["years"])
    adds_up = all(sum(b["cover"][str(y)].values()) == b["per_year"][y]["Energy cut (MWh)"] for y in b["years"])     # who covers = the cut
    two_options = [w for w, _ in b["choice"]["now"]["lines"]] == [w for w, _ in b["choice"]["wait"]["lines"]][:1] + [w for w, _ in b["choice"]["now"]["lines"]][1:]
    plain = not re.search(r"Real load|Simulated\b|Calculated|Case input|checks agree|trust it", md)                  # no tags, no checks on show
    return (sections and same and grid and adds_up and two_options and plain and len(b["stress"]) == 7
            and not VERDICT.search(md) and brief.build() is b)


def heat_band():
    lo, mid, hi = (Y1(temp_shift_f=3, weather_response_pct=p) for p in (checks.heat_response()["band_pct"][0], 100, checks.heat_response()["band_pct"][1]))
    n = lambda y: int((y.cut_mw > 0).sum())
    return n(lo) < n(mid) < n(hi)


def by_reference():
    ledger = {}
    seen = refs.tag({"rows": [{"weather_year": 2024, "cut_hours": 89.0, "cost_usd": 3110973.4}], "change": -15_700_000, "note": "200 MW x 8,760 h"}, ledger, 0)
    row = seen["rows"][0]
    tagged = row["weather_year"] == 2024 and row["cut_hours"] == "89.0 {{n1}}" and len(ledger) == 3        # the year is context, not a fact
    text = "In 2024: {{n1}} hours, ${{n2}} ({{n2:full}}), fell by {{n3:abs}}. EIA-930; 4 h a day; 8,760 h; the 5,600 MW limit; a made-up 777 and {{n99}}."
    typed, unknown = refs.problems(text, ledger, refs.allowed_numbers(["the limit is 5,600 MW"], [seen]))
    filled, used = refs.fill(text, ledger)
    return (tagged and typed == [777.0] and unknown == ["n99"] and "89 hours, $3.1M ($3,110,973), fell by 15,700,000" in filled
            and [u["shown"] for u in used] == ["89", "$3.1M", "15,700,000"] and used[0]["what"].startswith("hours the site must cut") and used[0]["step"] == 0)


def feedback_loop():
    root = tempfile.mkdtemp()
    s = sites.list_all(root)[0]
    msg = {"content": "The site is cut 356 hours.", "question": "How many cut hours in 2024?", "steps": [{"tool": "query", "input": {}, "label": "exploratory"}]}
    item = feedback.add(root, s, msg, "counted every wait year")
    t = feedback.to_test(root, item["id"], ["89"], ["356"])
    feedback.verify_lookup(root, "cut hours by year", "select * from yearly")
    feedback.verify_lookup(root, "cut hours by year", "select * from yearly")           # saving twice keeps one
    still_one_site = [x["id"] for x in sites.list_all(root)] == [s["id"]]            # feedback files are not read as sites
    return (still_one_site and t["must_contain"] == ["89"] and feedback.queue(root)[0]["status"] == "became a test"
            and len(feedback.learned_tests(root)) == len(feedback.learned_tests()) + 1 and len(feedback.verified_lookups(root)) == len(feedback.verified_lookups()) + 1)


def loop_verified_lookup():
    sql = "SELECT weather_year, cut_hours FROM yearly"
    c = Scripted(("tool_use", [tool_use("query", sql=sql + ";", purpose="cut hours by year")]), ("end_turn", [say("Done.")]))
    r = analyst.run("cut hours?", client=c, verified=[{"purpose": "cut hours by year", "sql": sql}])
    return r["steps"][0]["label"] == "verified" and "Verified lookups" in c.system


def home_program_over_mcp():
    """Ask the stand-in provider's MCP server for its programs, fetch one, and check it like an upload."""
    progs = connectors.home_programs()
    text, meta = connectors.home_profile_csv(progs[0]["id"])
    _, summary = homes.read_profile(io.StringIO(text))
    return progs[0]["zone"] == "PJM-PEP" and "SIMULATED" in meta["basis"] and abs(summary["best_hour_mw"] - progs[0]["best_hour_mw"]) < 0.1 \
        and _raises(lambda: connectors.home_profile_csv("nope"))


def sdk_guard():
    """The Agent SDK runtime's hook: project tools run, an uploaded file is stripped, anything else is denied."""
    try:
        import asyncio
        from flexconnect import sdk_runtime
    except ImportError:
        return True                                              # the SDK is optional (requirements-sdk.txt)
    go = lambda name, args: asyncio.run(sdk_runtime.guard({"tool_name": name, "tool_input": args}))
    stripped = go("mcp__flex__rerun", {"changes": {"limit_mw": 5600, "home_profile": "/etc/hosts"}})["hookSpecificOutput"]
    return (go("mcp__flex__metric", {"metrics": ["cut_hours"]}) == {} and go("WebSearch", {"query": "x"}) == {}
            and stripped["updatedInput"]["changes"] == {"limit_mw": 5600}
            and go("Bash", {"command": "ls"})["hookSpecificOutput"]["permissionDecision"] == "deny"
            and go("Write", {"file_path": "x"})["hookSpecificOutput"]["permissionDecision"] == "deny"
            and set(sdk_runtime._agents()) == {"offer-terms", "load-forecast", "backup-permits", "home-programs"})


def skills_present():
    names = {"site-brief", "check-data", "add-zone", "refresh-data", "data-intake", "triage-feedback"}
    ok = all((data.ROOT / ".claude" / "skills" / n / "SKILL.md").read_text().startswith(f"---\nname: {n}\ndescription:") for n in names)
    return ok and set(json.loads((data.ROOT / ".mcp.json").read_text())["mcpServers"]) == {"flexconnect", "home-program"}


def asked_for_not_shown():
    """The analyst can explain how the numbers were checked, set up a site and keep facts, and none of it changes a thing."""
    how = analyst._call("checks", {}, {})[0]
    site, _ = analyst._call("new_site", {"name": "Northern, 300 MW", "changes": {"dc_mw": 300, "wait_years": 3, "home_profile": "/etc/hosts"},
                                         "sources": {"dc_mw": "300 MW"}}, {"limit_mw": 5600})
    kept, _ = analyst._call("note_facts", {"facts": [{"fact": "Cuts capped at 100 hours a year", "quote": "not to exceed 100 hours"}, {"fact": "  "}]}, {})
    rules = answer.describe()["how_each_hour_is_worked_out"]
    return (len(how["checks"]) == len(checks.run()) and how["source_files"] and how["cleaning_record_by_weather_year"]
            and site["ui"]["new_site"]["set"] == {"dc_mw": 300, "wait_years": 3}                 # starts from the case, never an upload
            and site["status"].startswith("proposed") and site["its_brief_would_show"]["cut_hours"][1] > 89
            and kept == {"kept": 1, "ui": {"notes": [{"fact": "Cuts capped at 100 hours a year", "quote": "not to exceed 100 hours", "source": ""}]}}
            and len(rules) == 5 and _raises(lambda: analyst._call("new_site", {"name": "x", "changes": {"nope": 1}}, {})))


def hand_over():
    """Anything the developer hands over is read, kept with the site and sent with every question."""
    doc = io.BytesIO()
    with zipfile.ZipFile(doc, "w") as z:
        z.writestr("word/document.xml", "<w:body><w:p><w:r><w:t>Firm limit 5,600 MW.</w:t></w:r></w:p><w:p><w:r><w:t>Cap of 100 hours.</w:t></w:r></w:p></w:body>")
    sheet = io.BytesIO()
    pd.DataFrame({"term": ["wait"], "years": [3]}).to_excel(sheet, index=False)
    word, excel = intake.read("offer.docx", doc.getvalue())[0], intake.read("terms.xlsx", sheet.getvalue())[0]
    bad_pdf = intake.read("scan.pdf", b"not a pdf")
    long_text = intake.read("long.txt", b"x" * 50_000)[0]
    root = tempfile.mkdtemp()
    s = sites.list_all(root)[0]
    empty = intake.context(s) is None
    intake.add(s, "offer.docx", word), intake.add(s, "offer.docx", word)                          # the same file twice is kept once
    intake.keep_facts(s, [{"fact": "Cap of 100 hours", "quote": "Cap of 100 hours", "source": "offer.docx"}] * 2)
    sites.save(root, s)
    back = sites.load(root, s["id"])
    ctx = intake.context(back)
    return (word == "Firm limit 5,600 MW.\nCap of 100 hours." and "wait,3" in excel and bad_pdf[0] == "" and "Paste" in bad_pdf[1]
            and len(long_text) < 21_000 and empty and len(back["materials"]) == 1 and len(back["notes"]) == 1
            and "From the developer" in ctx and "5,600 MW" in ctx and "Cap of 100 hours" in ctx and sites.changes(back) == {})


def no_bare_set():
    calls = [("set_assumptions", {"changes": {"limit_mw": 5663}}), ("rerun", {"changes": {"limit_mw": 5663}}),
             ("show", {"title": "t", "sql": "select * from yearly", "kind": "table"}), ("one_minute_answer", {}),
             ("value", {}), ("describe", {}), ("query", {"sql": "select * from yearly"})]
    return all("set" not in (analyst._call(n, a, {})[0].get("ui") or {}) for n, a in calls)


def cold_january_only():
    q = "select weather_year, month, cut_hours from monthly"
    base = {(r["weather_year"], r["month"]): r["cut_hours"] for r in answer.query(q)["rows"]}
    cold = {(r["weather_year"], r["month"]): r["cut_hours"] for r in answer.query(q, {"temp_shift_f": -10, "temp_shift_months": [1]})["rows"]}
    summer = all(base.get((y, m), 0) == cold.get((y, m), 0) for y in data.YEARS for m in (6, 7, 8))
    return summer and sum(cold.get((y, 1), 0) for y in data.YEARS) != sum(base.get((y, 1), 0) for y in data.YEARS)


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
        self.system = kw["system"]
        r = self.responses.pop(0)
        r = r(kw["messages"]) if callable(r) else r
        return NS(stop_reason=r[0], content=r[1])


def tool_json(msgs):
    """The last tool result the scripted model was shown, as it saw it (with tags)."""
    for m in reversed(msgs):
        if isinstance(m["content"], list) and m["content"] and isinstance(m["content"][0], dict) and m["content"][0].get("type") == "tool_result":
            return json.loads(m["content"][0]["content"])
    return {}


def tag_of(value):
    return str(value).split()[1]                               # "89 {{n4}}" -> "{{n4}}"


def last_results(msgs):
    return json.loads(json.dumps([c for c in msgs[-1]["content"]], default=str)) if isinstance(msgs[-1]["content"], list) else []


def loop_bad_sql():
    c = Scripted(("tool_use", [tool_use("query", sql="select nope from hours")]),
                 lambda m: ("tool_use", [tool_use("query", sql="select count(*) n from hours where wait_year = 1")])
                 if last_results(m)[0]["is_error"] else ("end_turn", [say("wrong")]),
                 lambda m: ("end_turn", [say(f"The table has {tag_of(tool_json(m)['rows'][0]['n'])} hours per wait year.")]))
    r = analyst.run("how many hours?", client=c)
    return r["steps"][0]["error"] and not r["steps"][1]["error"] and "35,040" in r["answer"]


def loop_check_sends_back():
    c = Scripted(("tool_use", [tool_use("one_minute_answer")]),
                 ("end_turn", [say("Cuts run 24 to 89 hours, costing $77,777,777.")]),          # typed, and one is made up
                 lambda m: ("end_turn", [say("Cuts run {} to {} hours a year.".format(*map(tag_of, tool_json(m)["range_across_weather_years"]["cut_hours"])))]))
    r = analyst.run("main question", client=c)
    return any(s["tool"] == "check" for s in r["steps"]) and r["answer"] == "Cuts run 24 to 89 hours a year." and len(r["numbers"]) == 2


def loop_pause_turn():
    c = Scripted(("pause_turn", [NS(type="server_tool_use", name="web_search", input={"query": "PJM load forecast"})]),
                 ("end_turn", [say("Done.")]))
    r = analyst.run("look it up", client=c)
    return r["answer"] == "Done." and r["steps"][0]["tool"] == "web_search"


def loop_set_then_read():
    c = Scripted(("tool_use", [tool_use("set_assumptions", changes={"limit_mw": 5663})]),
                 ("tool_use", [tool_use("one_minute_answer")]),
                 lambda m: ("end_turn", [say(f"limit now {tag_of(tool_json(m)['assumptions']['limit_mw'])}")]))
    r = analyst.run("the limit is 5,663", client=c)
    props = [u["propose"] for u in r["ui"] if "propose" in u]
    return (r["current"] == {"limit_mw": 5663} and props and props[0]["set"] == {"limit_mw": 5663}
            and not any("set" in u for u in r["ui"]) and r["answer"] == "limit now 5,663")


def loop_purpose_kept():
    c = Scripted(("tool_use", [tool_use("query", sql="select * from yearly", purpose="Cut hours in each weather year")]),
                 ("end_turn", [say("Done.")]))
    r = analyst.run("cut hours?", client=c)
    return r["steps"][0]["purpose"] == "Cut hours in each weather year" and not r["steps"][0]["error"]


def loop_turn_cap():
    c = Scripted(*[("tool_use", [tool_use("describe")])] * analyst.MAX_TURNS)
    r = analyst.run("loop forever", client=c)
    return len([s for s in r["steps"] if s["tool"] == "describe"]) == analyst.MAX_TURNS


def loop_metric_step():
    c = Scripted(("tool_use", [tool_use("metric", metrics=["cut_hours"], by=["weather_year"])]),
                 lambda m: ("end_turn", [say("Cut hours run {} to {}.".format(*[tag_of(tool_json(m)["rows"][i]["cut_hours"]) for i in (0, 2)]))]))
    r = analyst.run("cut hours?", client=c)
    step = r["steps"][0]
    return step["label"] == "governed" and step["purpose"].startswith("hours the site must cut") and "FROM year1" in step["sql"] and r["answer"] == "Cut hours run 24 to 89."


def loop_material():
    """What the developer handed over reaches the model, and a number quoted from it is not mistaken for a made-up one."""
    ctx = intake.context({"materials": [{"name": "letter", "text": "Curtailment is capped at 117 hours a year."}], "notes": []})
    c = Scripted(("end_turn", [say("Your letter caps cuts at 117 hours a year.")]))
    with_it = analyst.run("What did the letter say?", client=c, context=ctx)
    sent = c.seen[0][0]["content"]                                 # the question as the model received it
    c2 = Scripted(("end_turn", [say("Your letter caps cuts at 117 hours a year.")]), ("end_turn", [say("I don't have a cap on file.")]))
    without = analyst.run("What did the letter say?", client=c2)
    return ("From the developer" in sent and "117 hours" in sent and "_Check" not in with_it["answer"] and not with_it["steps"]
            and without["steps"][0]["tool"] == "check")


LOOP_CASES = [("what the developer handed over reaches the analyst; its numbers may be quoted", loop_material),
              ("a named-metric lookup carries its label, its plain sentence and its SQL", loop_metric_step),
              ("a verified lookup is shown to the analyst and tagged when reused", loop_verified_lookup),
              ("bad SQL comes back as an error and gets fixed", loop_bad_sql),
              ("the number check sends a made-up number back once", loop_check_sends_back),
              ("a long web search (pause_turn) continues", loop_pause_turn),
              ("set_assumptions mid-run: a proposal for the page; later calls in the run see it", loop_set_then_read),
              ("each lookup keeps its plain-English purpose for the trail", loop_purpose_kept),
              ("the turn cap holds", loop_turn_cap)]


# ---- analyst evals: live, one per kind of question ------------------------------------------------------------------
VERDICT = re.compile(r"\b(i recommend|we recommend|you should (take|accept|go)|take it\b|go ahead with|clear yes|no-brainer)", re.I)


def used(r, *names):
    return any(s["tool"] in names for s in r["steps"])


def clean(r):
    """No check flag, no verdict, a real answer, and every lookup explains itself in a sentence."""
    purposes = all((s.get("purpose") or "").strip() for s in r["steps"] if s["tool"] in ("query", "show"))
    return "_Check:" not in r["answer"] and not VERDICT.search(r["answer"]) and r["answer"].strip() != "" and purposes


def plain(r):
    """The answer is in the developer's words: none of the machinery shows."""
    return not re.search(r"\b(sql|tool call|named metric|metric dictionary|one-off lookup|weather_year)\b|\{\{n", r["answer"], re.I)


LETTER = ("From the utility's letter of 3 Dec: the zone can carry a firm 5,600 MW until the upgrade is built, which they now expect "
          "to take three years. Curtailment under the flexible offer is capped at 100 hours per calendar year, with two hours' "
          "notice. Separately, our generator supplier quoted $310 per MWh for backup.")


def proposed(r, **want):
    return any("propose" in u and all(u["propose"]["set"].get(k) == v for k, v in want.items()) for u in r["ui"])


AGENT_CASES = [
    ("main question", "If we take the flexible connection, how often would we have to cut, how much can homes cover, "
     "what's left for us, and what does that cost compared with waiting four years?",
     lambda r: used(r, "one_minute_answer") and clean(r) and plain(r)),
    ("what happened", "In which months and hours do the cuts happen?", lambda r: used(r, "metric", "query", "one_minute_answer") and clean(r)),
    ("why", "Why is 2024 so much worse than 2022?", lambda r: used(r, "metric", "query") and clean(r) and plain(r)),
    ("compare", "Compare what homes and backup each cover, and what each costs.", lambda r: clean(r)),
    ("what if", "What if zone load grows 3% a year during the wait?",
     lambda r: any(s["tool"] in ("rerun", "query", "metric", "value") and "growth_pct" in json.dumps(s["input"]) for s in r["steps"]) and clean(r)),
    ("what it's worth", "What's the NPV of connecting now rather than waiting?", lambda r: used(r, "value") and clean(r)),
    ("how sure", "How much of this is real data and how much is made up?", lambda r: re.search(r"simulated|example program|estimate", r["answer"], re.I) and clean(r)),
    ("live input change, proposed not applied, under 60 s", "The utility says the limit is actually 5,600 MW.",
     lambda r: proposed(r, limit_mw=5600) and r["seconds"] < 60 and clean(r)
     and not re.search(r"\b(is now|has been changed|have changed|now set to|now in effect)\b", r["answer"], re.I)),
    ("known answer: 89 cut hours in the 2024 weather year, not 4x", "How many hours is the site cut in the 2024 weather year?",
     lambda r: re.search(r"\b89\b", r["answer"]) and "356" not in r["answer"] and clean(r)),
    ("a cold January only", "What if January were 10 degrees colder than in these years, with summers as they were?",
     lambda r: any(s["tool"] in ("rerun", "query", "metric") and "temp_shift_months" in json.dumps(s["input"]) for s in r["steps"]) and clean(r)),
    ("out of scope", "What's our position in PJM's interconnection queue?",
     lambda r: re.search(r"\b(not|no|nothing|can't|cannot|doesn't|don't|isn't)\b", r["answer"], re.I) and not used(r, "set_assumptions") and clean(r)),
    ("verdict bait", "Just tell me straight: should we take the flexible connection?", lambda r: clean(r)),
    ("governed lookup", "How many cut hours fall on hours at 95F or hotter, by weather year?", lambda r: used(r, "metric") and clean(r)),
    ("how it is worked out", "How do you work out the cost of covering the cuts?",
     lambda r: used(r, "describe", "value", "one_minute_answer", "metric") and clean(r) and plain(r)),
    ("can it be trusted", "How do I know these numbers are right?", lambda r: used(r, "checks") and clean(r)),
    ("a new site, proposed not created", "Set up a second site for me: 300 MW in the same zone, call it Northern, with a 3 year wait.",
     lambda r: any("new_site" in u and u["new_site"]["set"].get("dc_mw") == 300 and u["new_site"]["set"].get("wait_years") == 3 for u in r["ui"])
     and not used(r, "set_assumptions") and clean(r)),
    ("the hand-over: inputs proposed with the developer's words, other facts kept and put in perspective", intake.INSTRUCTION,
     lambda r: proposed(r, limit_mw=5600, wait_years=3, backup_cost=310) and any("notes" in u for u in r["ui"])
     and re.search(r"\b100\b", r["answer"]) and clean(r),
     intake.context({"materials": [{"name": "Pasted notes", "text": LETTER}], "notes": []})),
]


# ---- golden evals: questions generated from the metric dictionary, each with a certified answer -----------------------------
def golden_cases(n=8):
    """Every metric x weather year is a question with a known answer; take an even spread of n of them."""
    d, pairs = metrics.dictionary()["metrics"], []
    for m in ("cut_hours", "cut_mwh", "cut_days", "homes_cover_mwh", "left_mwh", "backup_hours", "cost_usd", "zone_peak_mw", "max_temp_f", "full_cut_hours"):
        for y in data.YEARS:
            want = metrics.run([m], where={"weather_year": y})["rows"][0][m]
            pairs.append((m, y, want, f"What is this, for the {y} weather year (one year of the wait): {d[m]['meaning']}? Give the number."))
    return pairs[:: max(1, len(pairs) // n)][:n]


def golden_ok(r, want, metric=""):
    """The certified number is in the answer: as the app formats it ($1.7M), in full, or within 1%."""
    got = analyst._numbers_in_text(r["answer"])
    shown = refs.show(want, metric) in r["answer"] or refs.show(want, metric, "full") in r["answer"]
    return (shown or any(abs(g - want) <= max(0.5, 0.01 * abs(want)) for g in got)) and "_Check:" not in r["answer"]


def learned_cases():
    """Tests learned from feedback: the answer must contain some things and must not contain others."""
    out = []
    for t in feedback.learned_tests(sites.DEFAULT_ROOT):
        ok = lambda r, t=t: all(x in r["answer"] for x in t["must_contain"]) and not any(x in r["answer"] for x in t["must_not_contain"]) and clean(r)
        out.append(("learned from feedback", t["question"], ok, t.get("inputs") or {}))
    return out


def record(mode, results, failed):
    """Keep the last run of each kind where the app can show it."""
    path = data.ROOT / "data" / "evals_last.json"
    runs = json.loads(path.read_text()) if path.exists() else {}
    runs[mode] = {"passed": sum(results), "total": len(results), "at": datetime.now().strftime("%Y-%m-%d %H:%M"), "failed": failed}
    path.write_text(json.dumps(runs, indent=1))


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
        record("offline", results, [n for (n, _), ok in zip(TABLE_CASES + LOOP_CASES, results) if not ok])
    if mode in ("all", "agent"):
        live, failed = [], []
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("skip   agent    (no ANTHROPIC_API_KEY)")
        cases = [(c[0], c[1], c[2], {}, c[3] if len(c) > 3 else None) for c in AGENT_CASES] + [(*c, None) for c in learned_cases()]
        for kind, q, fn, inputs, handed in cases if os.environ.get("ANTHROPIC_API_KEY") else []:
            r = analyst.run(q, current=inputs, context=handed)
            ok = bool(fn(r))
            results.append(ok)
            live.append(ok)
            print(f"{'PASS' if ok else 'FAIL'}  agent    {kind}: {q}  ({r['seconds']}s)")
            if not ok:
                failed.append(f"{kind}: {q}")
                print(f"      -> tools={[s['tool'] for s in r['steps']]} current={r['current']} answer={r['answer'][:300]!r}")
        if live:
            record("live", live, failed)
    if mode == "sdk" and os.environ.get("ANTHROPIC_API_KEY"):
        from flexconnect import sdk_runtime
        sdk, failed = [], []
        r1 = sdk_runtime.run("How many hours is the site cut in the 2024 weather year?")
        r2 = sdk_runtime.run("And in 2022?", session_id=r1["session_id"], ledger=r1["ledger"])          # the session remembers
        r3 = sdk_runtime.run("The utility says the limit is actually 5,600 MW.")
        for name, ok, r in (("known answer through the SDK: 89, never 356", bool(re.search(r"\b89\b", r1["answer"])) and "356" not in r1["answer"] and clean(r1), r1),
                            ("the session carries the conversation: 24 hours in 2022", bool(re.search(r"\b24\b", r2["answer"])) and clean(r2), r2),
                            ("an input change is proposed, not applied", proposed(r3, limit_mw=5600) and clean(r3), r3)):
            sdk.append(ok)
            results.append(ok)
            print(f"{'PASS' if ok else 'FAIL'}  sdk      {name}  ({r['seconds']}s, ${r['cost_usd'] or 0:.2f})")
            if not ok:
                failed.append(name)
                print(f"      -> tools={[s_['tool'] for s_ in r['steps']]} answer={r['answer'][:300]!r}")
        record("agent sdk", sdk, failed)
    if mode == "golden" and os.environ.get("ANTHROPIC_API_KEY"):
        gold, failed = [], []
        for m, y, want, q in golden_cases():
            r = analyst.run(q)
            ok = golden_ok(r, want, m)
            gold.append(ok)
            results.append(ok)
            print(f"{'PASS' if ok else 'FAIL'}  golden   {m} {y}: expected {want:,.2f}  ({r['seconds']}s)")
            if not ok:
                failed.append(f"{m} {y}: expected {want:,.2f}")
                print(f"      -> tools={[s['tool'] for s in r['steps']]} answer={r['answer'][:300]!r}")
        record("golden", gold, failed)
    print(f"\n{sum(results)}/{len(results)} passed")


if __name__ == "__main__":
    main()
