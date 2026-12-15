"""
Set up - the intake: the site's inputs, each with where it came from, your own files, and proposals waiting for you.
"""
import io

import streamlit as st

from flexconnect import connectors, data, homes, sites, table
from views import common

ss = st.session_state
MIN = {"dc_mw": 1.0, "wait_years": 1.0, "life_years": 1.0, "temp_shift_f": -30.0, "growth_pct": -5.0}
COLOUR = {"case": "blue", "data": "green", "chosen": "gray", "you": "violet", "analyst": "violet", "connector": "green"}


def _edit(name, key):
    s = common.site()
    try:
        sites.set_input(s, name, ss[key], "you", "set in Set up")
        common.save()
    except Exception as e:
        ss.setup_error = f"{table.LABELS.get(name, name)}: {e}"


def render():
    s, a = common.site(), common.assumptions()
    main, side = st.columns([2, 1], gap="large")
    with main:
        st.caption("Every input shows where its value came from. Change one and the brief gets a new version. The analyst can "
                   "propose changes too; they wait for your Accept.")
        if ss.get("setup_error"):
            st.error(ss.pop("setup_error"))
        name = st.text_input("Site name", s["name"], key=f"name_{s['id']}")
        if name and name != s["name"]:
            s["name"] = name
            common.save()
        st.caption(f"Zone: {data.ZONE_NAMES.get(s['zone'], s['zone'])} ({s['zone']}). This build carries weather and homes' data for this zone.")

        more = st.toggle("Show every input", key="more")
        for group, items in table.INPUT_GROUPS.items():
            shown = [i for i in items if i[3] or more or i[0] in s["inputs"]]
            if not shown:
                continue
            st.markdown(f"##### {group}")
            for n, label, step, _ in shown:
                tag, words, note = sites.source(s, n)
                c1, c2 = st.columns([3, 2])
                key = f"in_{s['id']}_{n}_{s.get('rev', 0)}"
                c1.number_input(label, value=None if a[n] is None else float(a[n]), step=float(step), min_value=MIN.get(n, 0.0),
                                key=key, on_change=_edit, args=(n, key))
                c2.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
                c2.markdown(f":{COLOUR[tag]}-badge[{words}]")
                if note:
                    c2.caption(note)

        st.markdown("##### Your own data")
        st.markdown("**Home program file.** If a home flexibility program has shared what its devices can turn down, upload it here "
                    "and it replaces the simulated layer. One row per month and hour: `month, hour, hvac_mw, wh_mw, ev_mw`.")
        if a.get("home_profile"):
            _, words, note = sites.source(s, "home_profile")
            st.success(f"In use: {note}")
            if st.button("Stop using this file"):
                sites.set_input(s, "home_profile", None)
                common.save()
                st.rerun()
        up = st.file_uploader("Home program file (CSV)", type="csv", key=f"up_{s['id']}_{s.get('rev', 0)}")
        if up is not None:
            content = up.getvalue()
            try:
                _, summary = homes.read_profile(io.BytesIO(content))
                st.markdown(f":material/check_circle: The file reads cleanly. Best hour {summary['best_hour_mw']:g} MW ({summary['best_hour']}); "
                            f"average {summary['average_mw']:g} MW; by device: HVAC {summary['share_by_device_pct']['hvac']}%, water heaters "
                            f"{summary['share_by_device_pct']['wh']}%, EV charging {summary['share_by_device_pct']['ev']}%.")
                if st.button("Use this file", type="primary"):
                    path = sites.store_upload(common.root(), s, content)
                    sites.set_input(s, "home_profile", path, "you", f"{up.name}: best hour {summary['best_hour_mw']:g} MW")
                    common.save()
                    st.rerun()
            except ValueError as e:
                st.error(f"This file can't be used yet: {e}")
        st.markdown("**Or connect a home program.** A program's own server can share its data over MCP, with no file to pass around. "
                    "The one connected here is a stand-in that serves the simulated program.")
        if st.button("Look for connected programs"):
            try:
                ss.programs = connectors.home_programs()
            except Exception as e:
                st.error(f"Could not reach the home-program connector: {e}")
        for prog in ss.get("programs", []):
            c1, c2 = st.columns([4, 1])
            c1.markdown(f"**{prog['name']}** · {prog['zone']} · best hour {prog['best_hour_mw']:g} MW")
            c1.caption(prog["basis"])
            if c2.button("Use", key=f"prog_{prog['id']}", width="stretch"):
                try:
                    text, meta = connectors.home_profile_csv(prog["id"])
                    _, summary = homes.read_profile(io.StringIO(text))               # checked exactly like an upload
                    path = sites.store_upload(common.root(), s, text.encode())
                    sites.set_input(s, "home_profile", path, "connector", f"{meta['name']} over MCP: best hour {summary['best_hour_mw']:g} MW")
                    common.save()
                    st.rerun()
                except Exception as e:
                    st.error(f"That program's data can't be used yet: {e}")
        template = data.ROOT / "data" / "home_program_template.csv"
        if template.exists():
            st.download_button("Download a template (the simulated program, averaged by month and hour)", template.read_bytes(),
                               file_name="home_program_template.csv", mime="text/csv")

        st.markdown("##### Research")
        team = common.runtime() == "sdk"
        st.caption(("Four researchers search the web at the same time (offer terms, load forecast, backup permits, home programs). "
                    if team else "The analyst searches the web for this site's terms. ")
                   + "What they find is proposed with its link, for you to accept.")
        if st.button("Research this site", disabled=not common.os.environ.get("ANTHROPIC_API_KEY")):
            ss.queued = "/research"
            st.rerun()

        if s["inputs"] and st.button("Reset every input to the case's values"):
            for n in list(s["inputs"]):
                sites.set_input(s, n, None)
            common.save()
            st.rerun()
    with side:
        common.chat("setup")
