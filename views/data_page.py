"""
Data and checks - where every number comes from and how it is checked.
"""
import json

import pandas as pd
import streamlit as st

from flexconnect import checks, data, feedback, metrics, sites, table
from views import common

ICON = {"pass": ":material/check_circle:", "review": ":material/warning:", "fail": ":material/error:"}


def render():
    s = common.site()
    main, side = st.columns([2, 1], gap="large")
    with main:
        t_checks, t_sources, t_clean, t_metrics, t_tests, t_feedback = st.tabs(
            ["Checks", "Sources", "Cleaning record", "Metric dictionary", "Tests", "Feedback"])
        with t_checks:
            results = checks.run(sites.changes(s) or None)
            st.caption(f"{sum(c['status'] == 'pass' for c in results)} of {len(results)} agree. Each check compares a number with a second "
                       "method or a second source, on every build. 'Review' means a reader should know about it, not that it is wrong.")
            for c in results:
                st.markdown(f"{ICON[c['status']]} **{c['name']}** · {c['status']}")
                st.caption(f"{c['detail']}. How: {c['how']}.")
        with t_sources:
            st.caption("Every file the app reads. Real data is fetched once by the scripts in scripts/ and stored; nothing is fetched while you use the app.")
            st.dataframe(pd.DataFrame(table.manifest()).rename(columns=str.capitalize), hide_index=True, width="stretch")
            ref = checks.REFERENCE["pjm_summer_2025_peaks"]
            st.caption(f"Checking source: [{ref['source']}]({ref['url']}). The zone is {ref['zone_is']}.")
        with t_clean:
            st.caption("What was done to the raw data before any analysis, per weather year. Filled values are flagged in the hourly table.")
            st.dataframe(pd.DataFrame(checks.cleaning_record()).rename(columns=lambda c: c.replace("_", " ").capitalize()), hide_index=True, width="stretch")
            st.caption("Each year keeps its own hourly shape and is rescaled to 2025's total energy, so the weather years differ by weather, "
                       "not by the size of the zone. Feb 29 is dropped so every year has 8,760 hours. Hours are hour-ending, Eastern standard time.")
        with t_metrics:
            d = metrics.dictionary()
            st.caption("Every number the analyst can look up by name. Each is defined once (flexconnect/metrics.yml) and compiled to the same "
                       "SQL every time. Anything outside this list is a one-off lookup and is labelled so.")
            st.dataframe(pd.DataFrame([{"Metric": k, "Meaning": v["meaning"], "Unit": v["unit"], "Rests on": "; ".join(v["rests_on"])}
                                       for k, v in d["metrics"].items()]), hide_index=True, width="stretch")
            st.markdown("**Ways to break a metric down or filter it**")
            st.dataframe(pd.DataFrame([{"Name": k, "Meaning": v["meaning"]} for k, v in d["dimensions"].items()]), hide_index=True, width="stretch")
        with t_tests:
            last = data.ROOT / "data" / "evals_last.json"
            if last.exists():
                runs = json.loads(last.read_text())
                for mode, r in runs.items():
                    st.markdown(f"**{mode.capitalize()} tests:** {r['passed']} of {r['total']} passed · run {r['at']}")
                    for f in r.get("failed", []):
                        st.caption(f"Failed: {f}")
            st.caption("Offline tests check the data, the metrics and the agent's loop without calling the model. Live tests ask the analyst "
                       "real questions with known answers. Run them with `.venv/bin/python evals.py`.")
        with t_feedback:
            st.caption("The learning loop. A thumbs-down on an answer lands here with its full trail. Turn it into a test and the "
                       "analyst has to pass it from then on. A thumbs-up can keep a one-off lookup as verified.")
            items = feedback.queue(common.root())
            if not [i for i in items if i["status"] == "open"]:
                st.caption("Nothing waiting for review.")
            for item in items:
                if item["status"] != "open":
                    continue
                with st.container(border=True):
                    st.markdown(f"**{item['question'] or 'An answer'}** · {item['site']}")
                    st.caption(f"Flagged: {item['note']}")
                    with st.expander("The answer and how it got there"):
                        st.markdown(item["answer"])
                        for step in item["steps"]:
                            st.markdown(f"- {common.step_line(step)}")
                    c1, c2 = st.columns(2)
                    must = c1.text_input("A right answer must contain", key=f"must_{item['id']}", placeholder="89")
                    must_not = c2.text_input("and must not contain", key=f"mustnot_{item['id']}", placeholder="356")
                    if st.button("Turn into a test", key=f"totest_{item['id']}") and (must.strip() or must_not.strip()):
                        feedback.to_test(common.root(), item["id"], [must.strip()], [must_not.strip()])
                        st.rerun()
            learned = feedback.learned_tests(common.root())
            st.markdown(f"**Tests learned from feedback ({len(learned)})**")
            for t in learned:
                st.markdown(f"- {t['question']} · must contain {t['must_contain'] or 'nothing fixed'}, must not contain {t['must_not_contain'] or 'nothing fixed'}")
                st.caption(f"Why: {t['why']} · learned {t['learned']}")
            kept = feedback.verified_lookups(common.root())
            st.markdown(f"**Verified lookups ({len(kept)})**")
            for v in kept:
                st.markdown(f"- {v['purpose']}")
                st.caption(f"`{v['sql'][:300]}`")
    with side:
        common.chat("data")
