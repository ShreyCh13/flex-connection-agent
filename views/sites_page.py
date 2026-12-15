"""
Sites - every offer being looked at, and a way to start a new one.
"""
import streamlit as st

from flexconnect import data, sites, table
from views import common

ss = st.session_state


def render():
    main, side = st.columns([2, 1], gap="large")
    with main:
        st.caption("Every offer you are looking at. Each keeps its own inputs, what you handed over, its brief and its conversation.")
        for s in ss.all_sites:
            a = table.assumptions(**sites.changes(s))
            last = s["versions"][-1]["headline"] if s["versions"] else None
            with st.container(border=True):
                c1, c2 = st.columns([4, 1])
                c1.markdown(f"**{s['name']}**" + (" · open now" if s["id"] == ss.site_id else ""))
                c1.caption(f"{data.ZONE_NAMES.get(s['zone'], s['zone'])} · {a['dc_mw']:g} MW · limit {a['limit_mw']:,.0f} MW · "
                           f"{len(s['inputs'])} inputs set · "
                           + (f"cut {last['cut_hours']} hours a year, {last['cost']} a year to cover" if last else "no brief yet"))
                if c2.button("Open", key=f"open_{s['id']}", width="stretch"):
                    ss.site_id = s["id"]
                    st.switch_page(common.PAGES["brief"])
        st.markdown("##### New site")
        with st.form("new_site", clear_on_submit=True):
            name = st.text_input("Name", placeholder="Northern site, 300 MW")
            mw = st.number_input("Data center size (MW)", value=200.0, min_value=1.0, step=10.0)
            st.caption("It starts on the case's values in the Pepco zone. In Set up you can hand over whatever you have on it, or "
                       "just describe it to the analyst here. Other zones are not loaded yet.")
            if st.form_submit_button("Create and set up") and name.strip():
                ss.site_id = sites.new(common.root(), name.strip(), mw)["id"]
                st.switch_page(common.PAGES["setup"])
    with side:
        common.chat("sites")
