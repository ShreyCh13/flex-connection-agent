"""
New project, in two steps.
  1 Where and how big: a name, a place, the site size, and the zone's load: fetched (EIA-930, 83 zones) or uploaded.
    Temperature is fetched for the place (51 years). Everything else starts as the case's values.
  2 Fill in what you know: every input with its source; research any of them; upload home device data.
Or tell the analyst ("set up a 300 MW site near Houston") and it does the same through its tools.
"""
import streamlit as st

from agents import recheck
from screens import data_panel, widgets
from engine import database, fetchers, projects

widgets.header("New project", "A site in a zone. Fetch what's public, upload what you have, research the rest, or just "
          "tell the analyst.")
new = st.session_state.get("new_pid")

if not new:
    st.markdown("#### 1 · Where and how big")
    c1, c2, c3 = st.columns([2, 2, 1])
    name = c1.text_input("Project name", placeholder="e.g. Ashburn campus, phase 2")
    place = c2.text_input("Nearest US city (for weather)", placeholder="e.g. Ashburn, Virginia")
    if place:
        try:
            g = fetchers.geocode(place)
            c2.caption(f"Found: **{g['place']}** ({g['lat']:.2f}, {g['lon']:.2f})")
        except ValueError as e:
            c2.error(str(e))
    mw = c3.number_input("Site size (MW)", 10, 2000, 200, 10)
    how = st.segmented_control("Zone load", ["Fetch from EIA-930", "Upload my own"], default="Fetch from EIA-930")
    load, zone = None, None
    if how == "Upload my own":
        f = st.file_uploader("Hourly zone load (CSV / Excel / Parquet / JSON)", type=["csv", "xlsx", "xls", "parquet", "json"])
        if f:
            df, tcol, nums = fetchers.read_upload(f.name, f.getvalue())
            c1, c2, c3 = st.columns(3)
            col = c1.selectbox("Load column", nums)
            unit = c2.segmented_control("Unit", ["MW", "kW"], default="kW" if df[col].max() > 200_000 else "MW")
            off = c3.number_input("Clock vs UTC (hours)", value=-5, step=1, help="Eastern standard = -5, Central = -6.")
            load = fetchers.to_series(df, tcol, [col], unit or "MW", off).rename(columns={col: "zone_mw"})
            st.caption(f"{len(load):,} hours, {load.utc.min():%Y-%m-%d} to {load.utc.max():%Y-%m-%d}, peak "
                       f"{load.zone_mw.max():,.0f} MW")
    else:
        zs = fetchers.zones()
        zone = st.selectbox("Zone", zs, index=zs.index("PJM-DOM"), format_func=lambda z: f"{fetchers.zone_name(z)} · {z}"
                            if fetchers.zone_name(z) != z else z, help="EIA-930 balancing-authority subregions, hourly "
                            "2022-2025.")
    if st.button("Create project", type="primary", disabled=not (name and place and (zone or load is not None))):
        try:
            with widgets.working(f"Setting up {name}") as step:
                step(f"finding {place}, fetching zone load and 51 years of hourly weather")
                p = projects.create(name, place, zone, mw, load=load)
                step("running every weather year and the independent recheck")
                recheck.recheck(p["id"])
            st.session_state.new_pid = st.session_state.pid = p["id"]
            st.rerun()
        except Exception as e:
            st.error(f"Couldn't set it up: {e}")
    st.divider()
    st.markdown("**Or tell the analyst**, e.g. _“Set up a 300 MW site near Houston on ERCOT Coast, and find the "
                "residential share for CenterPoint.”_ It uses the same fetchers and the research agent.")
else:
    p = database.project(new)
    st.markdown(f"#### 2 · Check the data · {p['name']}")
    st.caption("Zone load and 51 years of weather are fetched; the rest starts at the case's values. Swap any card's "
               "data, upload your own, research it, or just tell the analyst.")
    data_panel.panel(new, "np")
    c1, c2 = st.columns([1, 4])
    if c1.button("Open the project", type="primary"):
        st.session_state.pop("new_pid")
        st.switch_page("screens/project.py")
    if c2.button("Start another"):
        st.session_state.pop("new_pid")
        st.rerun()
