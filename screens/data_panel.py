"""
data_panel.py - the data behind a project, one card per column of its hourly table, with the analyst beside them.

  Zone load + limit · Temperature + weather events · Homes by device · Site load · Grid price
Each card says what the data is, where it came from, shows the series itself, and offers only what fits it:
Fetch (again, for another zone or place) · Upload (with what the file needs, a preview, then "use it") · Research.
The case's single numbers (costs, wait, growth, discount) sit folded away at the bottom.
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from agents import recheck, research
from screens import widgets
from engine import calculate, database, dictionary, fetchers, projects

FILE_TYPES = ["csv", "xlsx", "xls", "parquet", "json"]
SOURCE = {"fetched": ":blue-badge[fetched]", "uploaded": ":green-badge[uploaded]", "modeled": ":orange-badge[modeled]",
          "case": ":gray-badge[the case]", "research": ":violet-badge[researched]", "entered": ":green-badge[entered]",
          "assumed": ":orange-badge[assumed]"}


def spark(x, lines, h=150, dash=None):
    """A small chart of a series: {name: values}, plus an optional dashed line {name: value}."""
    fig = go.Figure()
    for (name, y), color in zip(lines.items(), ["#0F766E", "#94A3B8", "#F59E0B"]):
        fig.add_scatter(x=x, y=y, name=name, line=dict(color=color, width=1.5))
    for name, v in (dash or {}).items():
        fig.add_hline(y=v, line=dict(color="#B91C1C", dash="dash", width=1), annotation_text=name,
                      annotation_position="top left", annotation_font_size=11)
    st.plotly_chart(widgets.layout(fig, h, showlegend=len(lines) > 1, margin=dict(l=0, r=0, t=10, b=0)),
                    width="stretch", config=widgets.CFG)


def card(title, kind, how, note):
    """A card's head: the column, what kind of data it is, and where it came from."""
    box = st.container(border=True)
    box.markdown(f"**{title}** <span style='color:#64748B'>· {kind}</span>", unsafe_allow_html=True)
    box.markdown(f"{SOURCE.get(how, how)} <span style='color:#64748B;font-size:0.9em'>{note}</span>",
                 unsafe_allow_html=True)
    return box


def upload(pid, name, key, needs, units, out_col):
    """Upload an hourly series: say what the file needs, read it, preview it, and use it only on a click."""
    f = st.file_uploader(needs, type=FILE_TYPES, key=f"{key}_f")
    if not f:
        return
    df, tcol, nums = fetchers.read_upload(f.name, f.getvalue())
    if not tcol or not nums:
        st.error("This file needs a column of dates/times and at least one column of numbers.")
        return
    c1, c2, c3 = st.columns(3)
    col = c1.selectbox("Column", nums, key=f"{key}_c")
    unit = c2.segmented_control("Unit", units, default=units[0], key=f"{key}_u") or units[0]
    off = c3.number_input("Clock vs UTC (h)", value=-5, step=1, key=f"{key}_o", help="Eastern standard = -5, Central = -6.")
    s = fetchers.to_series(df, tcol, [col], "kW" if unit == "kW" else "MW", off).rename(columns={col: out_col})
    if unit == "°C":
        s[out_col] = s[out_col] * 9 / 5 + 32
    st.caption(f"{len(s):,} hours · {s.utc.min():%d %b %Y} to {s.utc.max():%d %b %Y} · "
               f"{s[out_col].min():,.1f} to {s[out_col].max():,.1f} {unit.replace('kW', 'MW')}")
    daily = s.set_index("utc")[out_col].resample("D").mean()
    spark(daily.index, {"daily average": daily.values}, h=110)
    if st.button(f"Use {f.name}", type="primary", key=f"{key}_go"):
        with widgets.working(f"Using {f.name}") as step:
            step("saving the series and rerunning 51 weather years")
            projects.put_series(pid, name, s, f"uploaded {f.name}")
            step("rechecking the numbers a second way")
            recheck.recheck(pid)
        st.rerun()


def research_button(pid, which, key, label):
    """Ask the research agent for one input. A value a source supports becomes a proposal (Apply / Edit / Discard on
    the right); if nothing supports a value, say so plainly, keep the current one, and let the person enter their own."""
    p = database.project(pid)
    name, unit = dictionary.INPUTS[which][:2]
    if st.button(label, key=f"{key}_r", icon=":material/travel_explore:", disabled=not st.session_state.get("has_key")):
        st.session_state.asked = st.session_state.get("asked", 0) + 1
        with widgets.working("Research agent") as step:
            step(f"searching the web: {name.lower()} for {p['zone_name']}")
            out = research.research(f"{name} ({unit}) for {p['zone_name']} near {p['place']}",
                                    f"Input: {which}. {dictionary.INPUTS[which][3]}", pid)
        v = (out.get("suggested_inputs") or {}).get(which)
        src = next((f for f in out.get("findings", []) if f.get("url")), {})
        if v is not None:
            try:
                projects.propose(pid, "inputs", {which: v}, f"{src.get('source', 'research')} {src.get('url', '')}".strip(),
                                 by="research", evidence=out)
                st.rerun()
            except ValueError as e:
                out["caveats"] = f"It suggested {v} {unit}, which was refused: {e}. " + out.get("caveats", "")
        st.session_state[f"{key}_none"] = out
    out = st.session_state.get(f"{key}_none")
    if not out:
        return
    now = calculate.run(pid)["limit"] if which == "limit_mw" else calculate.inputs(p).get(which)
    st.info(f"**No published figure for {name.lower()}.** Nothing changes: it stays at {now:,.2f} {unit}. "
            "What it found is below, as evidence only.".replace(".00 ", " "))
    for f in out.get("findings", []):
        st.markdown(f"- **{f['value']} {f.get('unit', '')}**" if f.get("value") is not None else "- **no figure**",
                    unsafe_allow_html=False)
        st.caption(f"{f.get('what', '')} · [{f.get('source', 'source')}]({f.get('url', '')})")
    if out.get("caveats"):
        st.caption(out["caveats"][:600])
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    mine = c1.number_input(f"Have a figure? {name} ({unit})", value=None, key=f"{key}_mine")
    if c2.button("Use mine", key=f"{key}_use", disabled=mine is None):
        try:
            projects.set_inputs(pid, {which: mine}, "entered", "entered after research found no figure")
            st.session_state.pop(f"{key}_none")
            st.rerun()
        except ValueError as e:
            st.error(str(e))


def homes_upload(pid, key):
    """Home device data (Bidgely's slot, or your own): each column is matched to a device by its name."""
    f = st.file_uploader("A time column and one column per device, in MW or kW. Names like HVAC_Cooling_kW or "
                         "Space_Heat are matched for you; new ones become new devices.", type=FILE_TYPES, key=f"{key}_f")
    if not f:
        return
    df, tcol, nums = fetchers.read_upload(f.name, f.getvalue())
    if not tcol or not nums:
        st.error("This file needs a column of dates/times and at least one column of numbers.")
        return
    rows = pd.DataFrame({"uploaded column": nums, "device": [dictionary.match_device(n) or "" for n in nums],
                         "flexible share (new devices)": [None] * len(nums)})
    edited = st.data_editor(rows, hide_index=True, key=f"{key}_map", column_config={
        "uploaded column": st.column_config.TextColumn(disabled=True),
        "device": st.column_config.SelectboxColumn(options=list(dictionary.DEVICES) + [n.lower().replace(" ", "_") for n in nums] + [""],
                                                   help="Blank = ignore. A name not in the list = a new device."),
        "flexible share (new devices)": st.column_config.NumberColumn(min_value=0.0, max_value=1.0, step=0.05)})
    c1, c2 = st.columns(2)
    unit = c1.segmented_control("Unit", ["kW", "MW"], default="kW", key=f"{key}_u") or "kW"
    off = c2.number_input("Clock vs UTC (h)", value=0, step=1, key=f"{key}_o")
    if st.button(f"Use {f.name}", type="primary", key=f"{key}_go"):
        mapping = dict(zip(edited["uploaded column"], edited["device"]))
        shares = {d: s for d, s in zip(edited["device"], edited["flexible share (new devices)"]) if d and pd.notna(s)}
        with widgets.working(f"Using {f.name}") as step:
            step("matching devices and rerunning 51 weather years")
            projects.put_homes(pid, fetchers.to_series(df, tcol, [c for c, d in mapping.items() if d], unit, off), mapping,
                               shares, f"uploaded {f.name}")
            recheck.recheck(pid)
        st.rerun()


def cards(pid, key):
    """Every column of the project's hourly table as a card, in the order the table reads."""
    p, files = database.project(pid), database.file_list(pid)
    r = calculate.run(pid)
    a, t = r["a"], calculate.table(r, [r["ref"]])                   # the latest year: real metered load
    day = t.groupby(t.time.dt.date)

    # 1 · Zone load and the limit
    z = files["zone_load"]
    with card("Zone load and limit", "hourly MW", z["how"], z.get("note", "")):
        src = p["sources"].get("limit_mw", {})
        st.caption(f"{p['zone_name']} · {', '.join(map(str, r['load_years']))} · limit **{r['limit']:,.0f} MW** "
                   + (f"({src.get('note')})" if a.get("limit_mw") else f"= {r['ref']} peak − {a['headroom_mw']:,.0f} MW ("
                      + ("the case" if p["sources"].get("headroom_mw", {}).get("how") == "case" else "entered") + ")"))
        spark(list(day.groups), {"daily peak, " + str(r["ref"]): day.zone_mw.max().values}, dash={"limit": r["limit"]})
        fz, up, rs = st.tabs(["Fetch another zone", "Upload zone load", "Research the limit"])
        with fz:
            zs = fetchers.zones()
            c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
            zone = c1.selectbox("EIA-930 zone", zs, index=zs.index(p["zone"]) if p["zone"] in zs else 0, key=f"{key}_z",
                                format_func=lambda v: f"{fetchers.zone_name(v)} · {v}" if fetchers.zone_name(v) != v else v)
            if c2.button("Fetch", key=f"{key}_zf", disabled=zone == p["zone"]):
                with widgets.working("Fetcher") as step:
                    step(f"fetching EIA-930 hourly load for {fetchers.zone_name(zone)}")
                    projects.fetch_zone(pid, zone)
                    step("rerunning 51 weather years and rechecking")
                    recheck.recheck(pid)
                st.rerun()
        with up:
            upload(pid, "zone_load", f"{key}_zu", "A time column and an hourly load column (MW or kW), a year or more.",
                   ["MW", "kW"], "zone_mw")
        with rs:
            research_button(pid, "limit_mw", f"{key}_lim", "Find the utility's limit")

    # 2 · Temperature and weather events
    tf = files["temperature"]
    with card("Temperature and weather events", "hourly °F, 1975-2025", tf["how"], tf.get("note", "")):
        st.caption(f"{p['place']} · heat wave = 3+ days reaching {r['hot_f']:.0f}°F · cold snap = 3+ days down to "
                   f"{r['cold_f']:.0f}°F")
        spark(list(day.groups), {"daily high, " + str(r["ref"]): day.temp_f.max().values},
              dash={"heat-wave level": r["hot_f"]})
        fw, up = st.tabs(["Fetch for another place", "Upload temperatures"])
        with fw:
            place = st.text_input("A US city, as 'City, State'", placeholder="e.g. Ashburn, Virginia", key=f"{key}_pl")
            if place:
                try:
                    g = fetchers.geocode(place)
                    if st.button(f"Fetch weather for {g['place']} ({g['lat']:.2f}, {g['lon']:.2f})", key=f"{key}_wf",
                                 type="primary"):
                        with widgets.working("Fetcher") as step:
                            step(f"fetching 51 years of hourly weather for {g['place']}")
                            projects.fetch_weather(pid, place)
                            step("refitting load to the new weather and rechecking")
                            recheck.recheck(pid)
                        st.rerun()
                except ValueError as e:
                    st.error(str(e))
        with up:
            upload(pid, "temperature", f"{key}_tu", "A time column and an hourly temperature column. Your hours replace "
                   "those in the 51-year record.", ["°F", "°C"], "temp_f")

    # 3 · Homes by device, and how flexible each device is
    hf = files.get("homes")
    share = p["sources"].get("res_share_pct", {})
    with card("Homes by device", "hourly MW per device · flexible share 0-1 each", "uploaded" if hf else "modeled",
              hf["note"] if hf else f"from the weather fit; homes = {a['res_share_pct']:.2f}% of zone energy "
              f"({share.get('note', 'assumed')})"):
        st.caption(f"Homes' share of zone load moves from {t.res_pct.min():.0f}% to {t.res_pct.max():.0f}% by hour · "
                   f"program: best hour {a['home_cap_mw']:.0f} MW, up to {a['home_hours']:.0f} h a day, "
                   f"${a['home_cost']:,.0f}/MWh · enrolled homes {100 * r['enrolled_share']:.1f}%")
        st.plotly_chart(widgets.devices_chart(t, r["devices"]), width="stretch", config=widgets.CFG, key=f"{key}_dev")
        shares = {**{k: v[1] for k, v in dictionary.DEVICES.items()}, **p["devices"]}
        dev = pd.DataFrame({"device": [dictionary.device_label(d) for d in r["devices"]], "key": r["devices"],
                            "flexible share": [shares.get(d, 0.0) for d in r["devices"]],
                            "average MW": [round(float(t[f"res_{d}_mw"].mean()), 1) for d in r["devices"]]})
        ed = st.data_editor(dev, hide_index=True, disabled=["device", "key", "average MW"], key=f"{key}_dev_ed",
                            column_config={"key": None, "flexible share": st.column_config.NumberColumn(
                                min_value=0.0, max_value=1.0, step=0.05,
                                help="Share of this device's load enrolled homes can turn down (0 to 1).")})
        if not ed["flexible share"].equals(dev["flexible share"]) and st.button("Save flexible shares", key=f"{key}_ds"):
            projects.set_devices(pid, dict(zip(ed.key, ed["flexible share"])))
            recheck.recheck(pid)
            st.rerun()
        up, rs = st.tabs(["Upload device data (Bidgely's slot)", "Research the homes' share"])
        with up:
            homes_upload(pid, f"{key}_hu")
            if hf and st.button("Back to the modeled homes", key=f"{key}_hd"):
                projects.drop_series(pid, "homes")
                st.rerun()
        with rs:
            research_button(pid, "res_share_pct", f"{key}_rsh", "Find the residential share of sales")

    # 4 · Site load
    sf = files.get("site_load")
    with card("Site load", "hourly MW", "uploaded" if sf else "case",
              f"{sf['note']}, scaled to a {a['dc_mw']:,.0f} MW peak" if sf else f"flat {a['dc_mw']:,.0f} MW around the clock"):
        if sf:
            spark(list(day.groups), {"daily average": day.dc_mw.mean().values}, h=110)
        upload(pid, "site_load", f"{key}_su", "Upload your site's hourly load shape (a time column and MW). It is "
               "scaled so its peak is the site size.", ["MW", "kW"], "mw")
        if sf and st.button("Back to flat", key=f"{key}_sd"):
            projects.drop_series(pid, "site_load")
            st.rerun()

    # 5 · Grid price
    pf = files.get("grid_price")
    with card("Grid price", "hourly $/MWh · context only", "uploaded" if pf else "modeled",
              pf["note"] if pf else f"average ${a['grid_price']:,.0f}/MWh ({p['sources'].get('grid_price', {}).get('note', 'assumed')}), "
              "rising with zone load"):
        spark(list(day.groups), {"daily average": day.grid_price.mean().values}, h=110)
        up, rs = st.tabs(["Upload hourly prices", "Research the average price"])
        with up:
            upload(pid, "grid_price", f"{key}_pu", "A time column and an hourly price column in $/MWh.", ["$/MWh"], "usd_mwh")
            if pf and st.button("Back to modeled", key=f"{key}_pd"):
                projects.drop_series(pid, "grid_price")
                st.rerun()
        with rs:
            research_button(pid, "grid_price", f"{key}_rgp", "Find the zone's average wholesale price")

    # The case's single numbers, folded away
    with st.expander("The case's numbers: costs, wait, growth, discount"):
        numbers = ["dc_mw", "wait_years", "growth_pct", "home_cap_mw", "home_hours", "home_cost", "backup_cost",
                   "backup_mw", "pause_cost", "discount_rate_pct", "headroom_mw", "limit_mw", "res_share_pct", "grid_price"]
        changed, cols = {}, st.columns(3)
        for i, k in enumerate(numbers):
            label, unit, _, help_, _ = dictionary.INPUTS[k]
            v = cols[i % 3].number_input(f"{label} ({unit})", value=None if a.get(k) is None else float(a[k]), help=help_,
                                         key=f"{key}_{k}_{p['updated']}", placeholder="from the data",
                                         format="%.2f" if "%" in unit else "%.0f")
            if v != a.get(k) and not (v is not None and a.get(k) is not None and float(v) == float(a[k])):
                changed[k] = v
        c1, c2 = st.columns([1, 3], vertical_alignment="bottom")
        if c1.button("Save", type="primary", key=f"{key}_save", disabled=not changed):
            try:
                projects.set_inputs(pid, changed, "entered", "set by hand")
                recheck.recheck(pid)
                st.rerun()
            except ValueError as e:
                st.error(str(e))
        back = c2.multiselect("Back to the case's value", [k for k in p["inputs"] if k in dictionary.INPUTS],
                              format_func=lambda k: dictionary.INPUTS[k][0], key=f"{key}_reset")
        if back and st.button("Reset", key=f"{key}_resetb"):
            projects.reset_inputs(pid, back)
            st.rerun()


def panel(pid, key):
    """The cards on the left; on the right, changes waiting to be applied and what has changed so far."""
    left, right = st.columns([3, 2], gap="large")
    with left:
        cards(pid, key)
    with right, st.container(key="dock"):                     # pinned: it stays in view while the cards scroll
        st.markdown("**Proposed changes**")
        if not database.project(pid).get("pending"):
            st.caption("None waiting. Changes the analyst or the research agent suggest appear here for you to apply, "
                       "edit or discard. Or open the analyst and say: “The utility says the limit is 5,600 MW.”")
        widgets.proposals([pid], f"{key}_prop")
        st.markdown("**History**")
        widgets.history(pid, f"{key}_hist")
