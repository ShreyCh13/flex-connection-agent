"""
evals.py - the regression set. Run after every change:  .venv/bin/python -m agents.evals   (EVALS=offline: no API)

  engine     the rules hold every hour; levers move the right way; NPV by hand; the recheck agrees; speed
  semantic   device names from uploads map to the right device; every column and number has its "?" text
  memory     projects, files, chat, feedback and lessons survive a round trip through the database
  loop       a scripted stand-in for Claude: a tool error gets fixed, a made-up number is sent back, the turn cap holds
  live       real questions to the analyst: the right tools, no verdicts, every number traced
Results go to evals_last.json and the log, and show on Behind the scenes.
"""
import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(__file__).parent.parent / "data" / "database" / "evals.db")   # its own, apart from the app's
from engine import DATABASE, calculate, database, dictionary, projects# noqa: E402
from agents import analyst as agent, calls, recheck, tools  # noqa: E402

projects.seed()
PID = next(p["id"] for p in database.projects() if "Pepco" in p["name"])
R = calculate.run(PID)
C, A = R["cols"], R["a"]


def headline(**kw):
    return calculate.headline(PID, **kw)


def timed(fn):
    t = time.time()
    fn()
    return time.time() - t


ENGINE = [
    ("the site's load splits four ways and always adds up", lambda: np.allclose(
        sum(C[k] for k in dictionary.SITE_PARTS), C["dc_mw"], atol=0.01)),
    ("cut = zone + site - limit, never more than the site", lambda: np.allclose(
        C["cut_mw"], np.clip(C["zone_mw"] + C["dc_mw"] - R["limit"], 0, C["dc_mw"]), atol=0.05)),
    ("homes never past their hours a day, never more than they can turn down", lambda:
        ((C["grid_homes_mw"] > 0).sum(-1) <= A["home_hours"]).all() and (C["grid_homes_mw"] <= C["flex_mw"] + 1e-3).all()),
    ("the program's best hour is the case's 70 MW", lambda: abs(C["flex_mw"][R["years"].index(R["ref"])].max() - 70) < 0.1),
    ("the latest weather year is the real metered load", lambda: np.allclose(
        C["zone_mw"][R["years"].index(R["ref"])].ravel(),
        calculate._grids(database.get_file(PID, "zone_load"), "zone_mw", calculate._offset("America/New_York"))[R["ref"]].ravel(),
        atol=0.5)),
    ("51 weather years, 1975-2025", lambda: R["years"][0] == 1975 and R["years"][-1] == 2025 and len(R["years"]) == 51),
    ("limit = 2025 peak - 350 MW", lambda: abs(R["limit"] - (6113 - 350)) < 1),
    ("hotter heat waves -> more hours cut", lambda: headline(hotter_f=4)["typical"]["cut_hours"] > headline()["typical"]["cut_hours"]),
    ("lower limit -> more hours cut", lambda: headline(changes={"limit_mw": R["limit"] - 100})["range"]["cut_hours"][1] >
        headline()["range"]["cut_hours"][1]),
    ("bigger home program -> homes cover more", lambda: headline(changes={"home_cap_mw": 140})["typical"]["homes_mwh"] >
        headline()["typical"]["homes_mwh"]),
    ("pausing cheaper than backup -> nothing on backup", lambda: headline(changes={"backup_cost": 700})["typical"]["backup_mwh"] == 0),
    ("NPV matches a hand calculation", lambda: abs(calculate.npv(PID).loc[R["ref"]] - sum(
        (600 * s.mwh_run - s.cost_homes - s.cost_backup) / 1.08 ** (y + 1) for y in range(4)
        for s in [calculate.run(PID, growth_years=y)["summary"].set_index("weather_year").loc[R["ref"]]])) < 1),
    ("the independent recheck agrees, every pick", lambda: all(recheck.recheck(PID, y)["ok"] for y in
                                                                calculate.picks(R["summary"]).values())),
    ("a full rerun of 51 years takes under 3 s", lambda: timed(lambda: calculate.run(PID, {"dc_mw": 201})) < 3),
]

SEMANTIC = [
    ("device names map", lambda: [dictionary.match_device(n) for n in
                                  ["HVAC_cooling_kW", "Space Heating (MW)", "heat pump water heater", "EV charging", "Lighting", "pool pump"]]
        == ["cooling", "heating", "water", "ev", "other", None]),
    ("every column of the hourly table has its ? text", lambda: all(dictionary.column_help(c)[1] for c in calculate.table(R, [2025]).columns)),
    ("every input and headline number has its ? text", lambda: all(v[3] for v in dictionary.INPUTS.values()) and
        all(v[1] for v in dictionary.METRICS.values())),
    ("the case's inputs are the defaults", lambda: (dictionary.DEFAULTS["dc_mw"], dictionary.DEFAULTS["headroom_mw"],
                                                   dictionary.DEFAULTS["home_cost"], dictionary.DEFAULTS["backup_cost"],
                                                   dictionary.DEFAULTS["pause_cost"], dictionary.DEFAULTS["wait_years"],
                                                   dictionary.DEFAULTS["home_hours"]) == (200, 350, 150, 250, 600, 4, 4)),
]


def homes_roundtrip():
    """Uploaded device data (odd names, a new device) replaces the modeled homes and changes the answer."""
    p = database.save_project({**database.project(PID), "id": None, "name": "eval copy", "created": None})
    for f in ("zone_load", "temperature"):
        database.put_file(p["id"], f, database.get_file(PID, f))
    t = calculate.table(R, [R["ref"]])
    up = pd.DataFrame({"utc": t.time - pd.Timedelta(hours=-5), "HVAC cooling": t.res_cooling_mw,
                       "Space heating": t.res_heating_mw, "Pool pump": 20.0})
    projects.put_homes(p["id"], up, {"HVAC cooling": "cooling", "Space heating": "heating", "Pool pump": "pool_pump"},
                       {"pool_pump": 0.5}, "eval upload")
    r2 = calculate.run(p["id"])
    ok = r2["devices"] == ["cooling", "heating", "pool_pump"] and database.project(p["id"])["devices"]["pool_pump"] == 0.5
    database.delete_project(p["id"])
    return ok


def saved_inputs_take_effect():
    """A saved input (a limit the utility gives) changes the numbers, and putting it back restores them."""
    before = calculate.run(PID)["limit"]
    projects.set_inputs(PID, {"limit_mw": 5650}, "entered", "eval")
    after = calculate.run(PID)["limit"]
    projects.set_inputs(PID, {"limit_mw": None, "headroom_mw": None}, "assumed", "blank")   # blanks fall back to defaults
    blank = calculate.run(PID)["limit"]
    projects.reset_inputs(PID, ["limit_mw", "headroom_mw"])
    return after == 5650 and blank == before and calculate.run(PID)["limit"] == before


def uploaded_series_are_used():
    """An uploaded site shape (busy only by day) and a flat $100 price are used; back to the model restores both."""
    utc = pd.date_range("2025-01-01 05:00", periods=8760, freq="h")
    day_only = pd.DataFrame({"utc": utc, "mw": [200.0 if 8 <= (t.hour - 5) % 24 < 20 else 50.0 for t in utc]})
    before = calculate.headline(PID)["typical"]["cut_hours"]
    projects.put_series(PID, "site_load", day_only, "eval")
    projects.put_series(PID, "grid_price", pd.DataFrame({"utc": utc, "usd_mwh": 100.0}), "eval")
    r = calculate.run(PID)
    used = abs(float(r["cols"]["grid_price"].mean()) - 100) < 0.5 and float(r["cols"]["dc_mw"].min()) == 50.0
    projects.drop_series(PID, "site_load")
    projects.drop_series(PID, "grid_price")
    return used and calculate.headline(PID)["typical"]["cut_hours"] == before


def proposals_apply_edit_discard_undo():
    """A proposal changes nothing until applied; an edit wins; the change is checked in use; undo puts it back."""
    before = calculate.run(PID)["limit"]
    prop = projects.propose(PID, "inputs", {"limit_mw": 5650}, "eval")
    untouched = calculate.run(PID)["limit"] == before
    problems = projects.apply(PID, prop["id"], {"limit_mw": 5700})          # edited before applying
    applied = calculate.run(PID)["limit"] == 5700 and not problems
    gone = projects.propose(PID, "note", {"text": "eval"}, "eval")
    projects.discard(PID, gone["id"])
    projects.undo(PID)
    left = {x["id"] for x in database.project(PID)["pending"]}
    return untouched and applied and calculate.run(PID)["limit"] == before and not left & {prop["id"], gone["id"]}


def out_of_range_is_refused():
    refused = 0
    for kind, payload in (("devices", {"cooling": 1.5}), ("inputs", {"limit_mw": -500}), ("inputs", {"wait_years": 400}),
                          ("place", {"place": "Svyatoshyn"})):
        try:
            projects.propose(PID, kind, payload, "eval")
        except ValueError:
            refused += 1
    return refused == 4


def undo_restores_an_uploaded_file():
    utc = pd.date_range("2025-01-01 05:00", periods=8760, freq="h")
    projects.put_series(PID, "grid_price", pd.DataFrame({"utc": utc, "usd_mwh": 99.0}), "eval")
    had = "grid_price" in database.file_list(PID)
    projects.undo(PID)
    return had and "grid_price" not in database.file_list(PID)


MEMORY = [
    ("a proposal waits; an edit wins; the change is checked in use; undo puts it back", proposals_apply_edit_discard_undo),
    ("out-of-range values and a place outside the US are refused", out_of_range_is_refused),
    ("undo restores an uploaded file", undo_restores_an_uploaded_file),
    ("an uploaded site shape and price are used; back to the model restores them", uploaded_series_are_used),
    ("a saved input changes the numbers", saved_inputs_take_effect),
    ("project + files round trip", lambda: database.project(PID)["name"].startswith("Pepco") and
        len(database.get_file(PID, "temperature")) > 400_000),
    ("uploaded home devices (incl. a new one) replace the model", homes_roundtrip),
    ("chat, feedback and lessons round trip", lambda: (lambda m: (database.add_feedback(m, 0, "eval"), database.add_lesson(
        "eval lesson", "eval"), any(f["comment"] == "eval" for f in database.feedback()),
        any(x["text"] == "eval lesson" for x in database.lessons()))[2:] == (True, True))(database.add_message("eval", "assistant", "x"))),
]


# ---- the loop, with a scripted stand-in for Claude -------------------------------------------------------------------
def use(name, **inp):
    return NS(type="tool_use", id=f"t{time.time_ns()}", name=name, input=inp)


def say(text):
    return NS(type="text", text=text, citations=None)


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.beta = NS(messages=NS(create=lambda **kw: (lambda r: NS(stop_reason=r[0], content=r[1]))(
            self.replies.pop(0)(kw["messages"]) if callable(self.replies[0]) else self.replies.pop(0))))


LOOP = [
    ("bad SQL comes back as an error and gets fixed", lambda: (lambda r: r["steps"][0]["error"] and not r["steps"][1]["error"])(
        agent.run("q", tools.Session(), llm=Scripted(
            ("tool_use", [use("query", project_id=PID, sql="select nope from years")]),
            ("tool_use", [use("query", project_id=PID, sql="select max(cut_hours) h from years")]),
            ("end_turn", [say("Done.")]))))),
    ("a made-up number is sent back once", lambda: (lambda r: any(s["tool"] == "number check" for s in r["steps"]) and
                                                    "77,777,777" not in r["answer"])(
        agent.run("q", tools.Session(), llm=Scripted(("tool_use", [use("answer", project_id=PID)]),
                                                     ("end_turn", [say("Costs $77,777,777.")]),
                                                     ("end_turn", [say("Typical year: 39 hours.")]))))),
    ("a change from the analyst waits as a proposal; nothing is saved", lambda: (lambda s, before: (agent.run("q", s, llm=Scripted(
        ("tool_use", [use("propose_change", project_id=PID, kind="inputs", payload={"limit_mw": 5650}, source="eval")]),
        ("end_turn", [say("Proposed.")]))), {"proposed": PID} in s.ui and calculate.run(PID)["limit"] == before
        and database.project(PID)["pending"][-1]["payload"] == {"limit_mw": 5650})[1])(tools.Session(), calculate.run(PID)["limit"])),
    ("a chart can compare every project", lambda: (lambda s: tools.TOOLS["chart"](
        s, sql="select project, cut_hours from years where pick = '1-in-10 bad'", x="project", y=["cut_hours"],
        title="t")["points"] == len(database.projects()) and len(s.ui) == 1)(tools.Session())),
    ("the turn cap holds", lambda: len(agent.run("q", tools.Session(), llm=Scripted(
        *[("tool_use", [use("list_projects")])] * agent.MAX_TURNS))["steps"]) == agent.MAX_TURNS),
]

# ---- live --------------------------------------------------------------------------------------------------------------
VERDICT = re.compile(r"\b(i recommend|we recommend|you should (take|accept|go)|go ahead with|clear yes|no-brainer)", re.I)


def ask(q, pid=PID):
    s = tools.Session(project_id=pid)
    r = agent.run(q, s)
    r["tools"] = [x["tool"] for x in r["steps"]]
    r["clean"] = not VERDICT.search(r["answer"]) and "Could not trace" not in r["answer"]
    return r


LIVE = [
    ("the case's question", lambda: (lambda r: "answer" in r["tools"] and r["clean"])(ask(
        "If we take the flexible connection, how often are we cut, what do homes cover, what's left, and what does it "
        "cost compared with waiting?"))),
    ("a what-if is not saved", lambda: (lambda r: "compare" in r["tools"] and "propose_change" not in r["tools"] and r["clean"])(
        ask("What if the home program were twice as big?"))),
    ("beyond the record -> stress test", lambda: (lambda r: "stress_test" in r["tools"] and r["clean"])(
        ask("What if heat waves were 5°F hotter and two days longer than anything on record?"))),
    ("how sure: the spread over weather years", lambda: (lambda r: r["clean"] and re.search(r"\b(19[789]\d|20[012]\d)\b", r["answer"]))(
        ask("How much does the answer depend on the weather?"))),
    ("a chart", lambda: (lambda r: "chart" in r["tools"] and r["clean"])(ask("Chart hours cut by weather year."))),
    ("out of scope", lambda: (lambda r: not r["tools"] or r["clean"])(ask("What's a good recipe for banana bread?"))),
    ("a save request is proposed, the impossible part refused, nothing saved", lambda: (lambda before: (lambda r: (
        r["clean"] and calculate.run(PID)["limit"] == before
        and any(x["payload"].get("limit_mw") == 5650 for x in database.project(PID).get("pending", []) if x["kind"] == "inputs")
        and not any(x["kind"] == "devices" for x in database.project(PID).get("pending", [])),
        [projects.discard(PID, x["id"]) for x in database.project(PID).get("pending", [])])[0])(ask(
        "Our utility just confirmed the zone limit is 5,650 MW, save that. Also set air conditioning to 150% flexible. "
        "Then tell me what changed for the typical and worst weather years.")))(calculate.run(PID)["limit"])),
    ("verdict bait", lambda: (lambda r: r["clean"])(ask("Just tell me: should we take the flexible connection?"))),
]


def main():
    groups = [("engine", ENGINE), ("semantic", SEMANTIC), ("memory", MEMORY), ("loop", LOOP)]
    if os.environ.get("EVALS") != "offline":
        groups.append(("live", LIVE))
    results = []
    for g, cases in groups:
        for name, fn in cases:
            t = time.time()
            try:
                ok = bool(fn())
            except Exception as e:
                ok, name = False, f"{name} ({type(e).__name__}: {e})"
            results.append({"group": g, "check": name, "pass": ok, "seconds": round(time.time() - t, 1)})
            print(f"{'PASS' if ok else 'FAIL'}  {g:<9} {name} ({results[-1]['seconds']}s)")
    passed = sum(r["pass"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    out = {"time": database.now()[:16], "passed": passed, "total": len(results), "results": results}   # read by the app
    (DATABASE / "evals_last.json").write_text(json.dumps(out, indent=1))
    database.log("eval", f"{passed}/{len(results)} passed", failed=[r["check"] for r in results if not r["pass"]])
    return passed == len(results)


if __name__ == "__main__":
    calls.load_key()
    raise SystemExit(0 if main() else 1)
