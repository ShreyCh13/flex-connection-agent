"""
Behind the numbers - for whoever wants to look: what each number means, where the data comes from, how it is checked.

Nothing here is needed to read the brief. It is kept off the top menu and reached from a link at the foot of each page.
"""
import json

import pandas as pd
import streamlit as st

from flexconnect import checks, data, feedback, metrics, sites, table
from views import common

ICON = {"pass": ":material/check_circle:", "review": ":material/info:", "fail": ":material/error:"}
WORD = {"pass": "agrees", "review": "worth knowing", "fail": "does not agree"}


def render():
    s = common.site()
    main, side = st.columns([2, 1], gap="large")
    with main:
        st.markdown("#### Behind the numbers")
        st.caption("Nothing here is needed to read the brief. It is here for anyone who wants to see what a number means, where the "
                   "data comes from and how it was checked.")
        t_means, t_sources, t_checks, t_feedback = st.tabs(["What each number means", "Where the data comes from", "How it is checked", "Flagged answers"])
        with t_means:
            d = metrics.dictionary()
            st.caption("Every figure the analyst can look up by name. Each has one definition, so the same question always gets the same number.")
            st.dataframe(pd.DataFrame([{"Figure": k.replace("_", " "), "What it means": v["meaning"], "Unit": v["unit"], "Rests on": "; ".join(v["rests_on"])}
                                       for k, v in d["metrics"].items()]), hide_index=True, width="stretch")
            st.markdown("**Ways to break a figure down**")
            st.dataframe(pd.DataFrame([{"By": k.replace("_", " "), "What it means": v["meaning"]} for k, v in d["dimensions"].items()]), hide_index=True, width="stretch")
        with t_sources:
            st.caption("Every file the app reads. The measured data was downloaded once and stored; nothing is fetched while you use the app.")
            st.dataframe(pd.DataFrame(table.manifest()).rename(columns=str.capitalize), hide_index=True, width="stretch")
            ref = checks.REFERENCE["pjm_summer_2025_peaks"]
            st.caption(f"Used for cross-checking: [{ref['source']}]({ref['url']}). The zone is {ref['zone_is']}.")
            st.markdown("**What was tidied in the raw data**")
            st.dataframe(pd.DataFrame(checks.cleaning_record()).rename(columns=lambda c: c.replace("_", " ").capitalize()), hide_index=True, width="stretch")
            st.caption("Each year keeps its own hourly shape and is scaled to 2025's total, so the years differ by weather and not by the size "
                       "of the zone. Feb 29 is dropped so every year has 8,760 hours. Times are Eastern standard time.")
        with t_checks:
            results = checks.run(sites.changes(s) or None)
            st.caption(f"{sum(c['status'] == 'pass' for c in results)} of {len(results)} agree. Each one works a figure out a second way, or "
                       "compares it with a second source, every time the app is built. \"Worth knowing\" marks a limit, not an error.")
            for c in results:
                st.markdown(f"{ICON[c['status']]} **{c['name']}** · {WORD[c['status']]}")
                st.caption(f"{c['detail']}. How: {c['how']}.")
            last = data.ROOT / "data" / "evals_last.json"
            if last.exists():
                st.markdown("**Tests of the whole system**")
                for mode, r in json.loads(last.read_text()).items():
                    st.markdown(f"- {mode.capitalize()}: {r['passed']} of {r['total']} passed · last run {r['at']}")
                    for f in r.get("failed", []):
                        st.caption(f"Failed: {f}")
                st.caption("Offline tests check the data, the figures and the analyst's rules without calling the AI. The others ask the "
                           "analyst real questions with known answers.")
        with t_feedback:
            st.caption("A thumbs-down on an answer lands here with how it was worked out. Turn it into a test and the analyst has to "
                       "pass it from then on.")
            items = feedback.queue(common.root())
            if not [i for i in items if i["status"] == "open"]:
                st.caption("Nothing waiting.")
            for item in items:
                if item["status"] != "open":
                    continue
                with st.container(border=True):
                    st.markdown(f"**{item['question'] or 'An answer'}** · {item['site']}")
                    st.caption(f"Flagged: {item['note']}")
                    with st.expander("The answer and how it was worked out"):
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
            st.markdown(f"**Tests that came from flagged answers ({len(learned)})**")
            for t in learned:
                st.markdown(f"- {t['question']} · must contain {t['must_contain'] or 'nothing fixed'}, must not contain {t['must_not_contain'] or 'nothing fixed'}")
                st.caption(f"Why: {t['why']} · learned {t['learned']}")
            kept = feedback.verified_lookups(common.root())
            st.markdown(f"**Lookups a person approved ({len(kept)})**")
            for v in kept:
                st.markdown(f"- {v['purpose']}")
                st.caption(f"`{v['sql'][:300]}`")
    with side:
        common.chat("data")
