"""Projects: every project as a card. The numbers are the typical weather year, with the range under each."""
import streamlit as st

from screens import widgets
from engine import calculate, database

widgets.header("Projects", "Each project: a site in a zone, run against 51 years of real weather on today's grid.")
ps = database.projects()
if st.button("New project", icon=":material/add:"):
    st.switch_page("screens/new_project.py")

for row in range(0, len(ps), 2):
    for col, p in zip(st.columns(2), ps[row:row + 2]):
        with col.container(border=True):
            try:
                h, spread, fit = widgets.card_data(p["id"], widgets.stamp(p["id"]))
            except Exception as e:
                st.markdown(f"**{p['name']}**")
                st.error(f"Can't run this project yet: {e}")
                continue
            a = calculate.inputs(p)
            st.markdown(f"#### {p['name']}")
            st.caption(f"{p['zone_name']} · {p['place']} · {a['dc_mw']:,.0f} MW site · limit {h['limit_mw']:,} MW")
            c1, c2, c3 = st.columns(3)
            with c1:
                widgets.metric("cut_hours", h["typical"]["cut_hours"], h["range"]["cut_hours"])
            with c2:
                widgets.metric("cost_year", h["typical"]["cost_year"], h["range"]["cost_year"])
            with c3:
                widgets.metric("npv", h["npv"]["typical"], h["npv"]["range"])
            st.caption(f"Typical weather year ({h['picks']['typical']}), with the range over 51 years of weather "
                       "under each. Below: hours cut with each year's weather, 1975-2025.")
            st.plotly_chart(widgets.spread_bars(spread, h["picks"]), width="stretch", config=widgets.CFG, key=f"m_{p['id']}")
            if fit < widgets.FIT_FLOOR:
                st.caption(f":orange[⚠ The weather may be from the wrong place ({p['place']}): check the city.]")
            c1, c2 = st.columns([1, 1])
            if c1.button("Open", key=f"open_{p['id']}", type="primary", icon=":material/arrow_forward:"):
                st.session_state.pid = p["id"]
                st.switch_page("screens/project.py")
            with c2:
                widgets.delete_button(p["id"], f"card_{p['id']}")
