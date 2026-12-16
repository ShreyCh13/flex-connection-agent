"""
New project, in two steps.
  1 Where and how big: a name, a place, the site size, and the zone's load: fetched (EIA-930, 83 zones) or uploaded.
    Temperature is fetched for the place (51 years). Everything else starts as the case's values.
  2 Fill in what you know: every input with its source; research any of them; upload home device data.
Or tell the analyst ("set up a 300 MW site near Houston") and it does the same through its tools.
"""
import streamlit as st

from agents import recheck
from app import widgets
from data import database, fetchers, projects

widgets.header("New project", "A site in a zone. Fetch what's public, upload what you have, research the rest, or just "
          "tell the analyst.")
new = st.session_state.get("new_pid")

if not new:
    st.markdown("#### 1 · Where and how big")
    c1, c2, c3 = st.columns([2, 2, 1])
    name = c1.text_input("Project name", placeholder="e.g. Ashburn campus, phase 2")
    place = c2.text_input("Nearest city (for weather)", placeholder="e.g. Ashburn, Virginia")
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
        with st.status("Setting up…", expanded=True) as box:
            st.write("Finding the place, fetching zone load and 51 years of hourly temperature…")
            try:
                p = projects.create(name, place, zone, mw, load=load)
                st.write("Running every weather year and the independent recheck…")
                recheck.recheck(p["id"])
                st.session_state.new_pid = st.session_state.pid = p["id"]
                box.update(label="Created", state="complete")
                st.rerun()
            except Exception as e:
                box.update(label=f"Couldn't set it up: {e}", state="error")
    st.divider()
    st.markdown("**Or tell the analyst**, e.g. _“Set up a 300 MW site near Houston on ERCOT Coast, and find the "
                "residential share for CenterPoint.”_ It uses the same fetchers and the research agent.")
else:
    p = database.project(new)
    st.markdown(f"#### 2 · Fill in what you know · {p['name']}")
    st.caption("Fetched and case values are already in. Replace any with your own number, research it, or keep it.")
    c1, c2 = st.columns([1, 1], gap="large")
    with c1:
        widgets.inputs_panel(new, key="np")
    with c2:
        st.markdown("**Home device data** (Bijli's slot, or your own): columns are matched to devices by name")
        widgets.homes_upload(new, key="nph")
        st.markdown("**Notes**")
        note = st.text_area("Anything the analyst should know about this site", key="np_note")
        if note and st.button("Save note"):
            projects.add_note(new, note)
            st.toast("Saved")
    c1, c2 = st.columns([1, 4])
    if c1.button("Open the project", type="primary"):
        st.session_state.pop("new_pid")
        st.switch_page("app/project.py")
    if c2.button("Start another"):
        st.session_state.pop("new_pid")
        st.rerun()
