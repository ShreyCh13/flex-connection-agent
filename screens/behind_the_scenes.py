"""
Behind the scenes: what keeps the numbers honest and the analyst improving. Kept off the main path.
  Checks      the independent recheck after every change, and the latest evals
  Feedback    thumbs and comments on answers
  Activity    every analyst run (its tool calls), every fetch and research run
  Lessons     proposed from feedback and failures by the lessons agent; approved ones join the analyst's instructions
"""
import json

import pandas as pd
import streamlit as st

from agents import lessons
from screens import widgets
from engine import DATABASE, database

widgets.header("Behind the scenes", "The checks, logs and lessons behind every number. The developer never has to look here.")
checks, fb, activity, learn = st.tabs(["Checks", "Feedback", "Activity", "Lessons"])

with checks:
    rc = database.logs("recheck", 50)
    ok = sum(x["detail"].get("ok", False) for x in rc)
    c1, c2 = st.columns(2)
    c1.metric("Independent recheck", f"{ok} of {len(rc)} agree", help="A second, plain calculation (agents/recheck.py) of "
              "hours cut, MWh, homes, backup, pausing and cost, run after every change. Agree = within 0.5%.")
    ev = DATABASE / "evals_last.json"
    if ev.exists():
        e = json.loads(ev.read_text())
        c2.metric("Evals", f"{e['passed']} of {e['total']} pass", help="agents/evals.py: engine, semantic layer, memory, "
                  "agent loop and live questions.")
        c2.caption(f"Last run {e['time']}")
    names = {p["id"]: p["name"] for p in database.projects()}
    st.dataframe(pd.DataFrame([{"when": x["created"][:16], "project": names.get(x["project_id"], x["project_id"]),
                                "result": x["summary"]} for x in rc]), hide_index=True, width="stretch")
    if ev.exists():
        st.dataframe(pd.DataFrame(e["results"]), hide_index=True, width="stretch")

with fb:
    f = database.feedback()
    st.metric("Answers rated", len(f), f"{sum(x['rating'] == 1 for x in f)} up · {sum(x['rating'] == 0 for x in f)} down",
              delta_color="off")
    st.dataframe(pd.DataFrame([{"when": x["created"][:16], "rating": "👍" if x["rating"] else "👎",
                                "comment": x["comment"], "answer": (x["answer"] or "")[:200]} for x in f]),
                 hide_index=True, width="stretch")

with activity:
    kind = st.segmented_control("Show", ["agent", "proposal", "research", "fetch", "upload", "lessons"], default="agent")
    for x in database.logs(kind or "agent", 60):
        with st.expander(f"{x['created'][:16]} · {x['summary'][:140]}"):
            st.json(x["detail"], expanded=False)

with learn:
    st.caption("The lessons agent reads thumbs-down answers and their comments, failed rechecks, tool errors and eval "
               "results, and proposes lessons. Approved lessons are added to the analyst's instructions.")
    if st.button("Propose lessons from recent use", disabled=not st.session_state.get("has_key")):
        with widgets.working("Lessons agent") as step:
            step("reading thumbs-down answers, failed checks and errors")
            found = lessons.propose()
        st.toast(f"{len(found)} lessons proposed")
    for x in database.lessons():
        with st.container(border=True):
            c1, c2, c3 = st.columns([6, 1, 1], vertical_alignment="center")
            c1.markdown(f"**{x['text']}**  \n<span style='color:#64748B'>{x['why']}</span> · `{x['status']}`",
                        unsafe_allow_html=True)
            if x["status"] != "approved" and c2.button("Approve", key=f"a{x['id']}"):
                database.set_lesson(x["id"], "approved")
                st.rerun()
            if x["status"] != "rejected" and c3.button("Reject", key=f"r{x['id']}"):
                database.set_lesson(x["id"], "rejected")
                st.rerun()
