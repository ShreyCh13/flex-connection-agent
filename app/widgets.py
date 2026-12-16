"""
widgets.py - the pieces every page shares: number formats, metrics with their "?", the charts, the input rows (used on New
project and in a project's Data tab), and the chat (used in the pop-up and on the Ask page).
"""
import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from agents import analyst, recheck, research, tools
from data import database, dictionary, engine, fetchers, projects

PART_COLORS = {"grid_fits_mw": "#CBD5E1", "grid_homes_mw": "#0F766E", "backup_mw": "#F59E0B", "paused_mw": "#7C3AED"}
INK, SOFT = "#334155", "#94A3B8"
CFG = {"displayModeBar": False}
SOURCE_BADGE = {"case": ":gray-badge[the case]", "fetched": ":blue-badge[fetched]", "uploaded": ":green-badge[uploaded]", "entered": ":green-badge[entered]",
                "research": ":violet-badge[researched]", "assumed": ":orange-badge[assumed]"}


def money(x):
    x = float(x)
    sign, x = ("-" if x < 0 else ""), abs(x)
    return sign + (f"${x / 1e9:,.2f}B" if x >= 1e9 else f"${x / 1e6:,.2f}M" if x >= 1e6 else
                   f"${x / 1e3:,.0f}k" if x >= 1e4 else f"${x:,.0f}")


def mwh(x):
    return f"{float(x):,.0f} MWh"


def hours(x):
    return f"{float(x):,.0f} h"


FMT = {"cut_hours": hours, "cut_mwh": mwh, "homes_mwh": mwh, "left_mwh": mwh, "cost_year": money, "npv": money}


def metric(key, value, rng=None):
    """A headline number with its "?" and, under it, the range across the 51 weather years."""
    label, help_ = dictionary.METRICS[key]
    st.metric(label, FMT.get(key, str)(value), help=help_)
    if rng is not None:
        st.caption(f"{FMT[key](rng[0])} – {FMT[key](rng[1])}")


def layout(fig, h=300, **kw):
    kw = {"margin": dict(l=0, r=0, t=30, b=0), "legend": dict(orientation="h", y=-0.18, x=0), **kw}
    fig.update_layout(height=h, dragmode=False, plot_bgcolor="white", font=dict(size=12, color=INK), **kw)
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#EEF2F6")
    return fig


@st.cache_data(ttl=600, show_spinner=False)
def card_data(pid, stamp):
    return engine.headline(pid), engine.run(pid)["summary"][["weather_year", "cut_hours"]]


# ---- charts -----------------------------------------------------------------------------------------------------------
def spread_bars(summary, picks, h=140):
    """Hours cut in each of the 51 weather years; the typical, 1-in-10 bad and worst years in colour."""
    mark = {v: k for k, v in picks.items()}
    fig = go.Figure(go.Bar(x=summary.weather_year, y=summary.cut_hours,
                           marker_color=["#0F766E" if y in mark else "#CBD5E1" for y in summary.weather_year],
                           customdata=[mark.get(y, "") for y in summary.weather_year],
                           hovertemplate="%{x} weather: %{y} hours cut %{customdata}<extra></extra>"))
    return layout(fig, h, showlegend=False, margin=dict(l=0, r=0, t=4, b=0), bargap=0.15)


def day_chart(day):
    """One day, two panels: zone load + site against the limit; and where the site's load came from, hour by hour."""
    x = list(range(1, 25))
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08, row_heights=[0.45, 0.55],
                        subplot_titles=("Zone load + site vs the limit (MW)", "Where the site's load came from (MW)"))
    fig.add_scatter(x=x, y=day.zone_mw, name="Zone load", line=dict(color=SOFT), row=1, col=1)
    fig.add_scatter(x=x, y=day.zone_mw + day.dc_mw, name="Zone + site", line=dict(color=INK), row=1, col=1)
    fig.add_scatter(x=x, y=day.limit_mw, name="Limit", line=dict(color="#B91C1C", dash="dash"), row=1, col=1)
    for c, col in PART_COLORS.items():
        fig.add_bar(x=x, y=day[c], name=dictionary.COLUMNS[c][0], marker_color=col, row=2, col=1)
    fig.update_layout(barmode="stack", legend_traceorder="normal")
    fig.update_xaxes(title_text="Hour of day (ending)", dtick=2, row=2, col=1)
    return layout(fig, 480)


def when_map(df):
    """Month x hour: how many hours have a cut."""
    m = (df.assign(cut=df.cut_mw > 0, month=df.time.dt.month, hour=df.time.dt.hour)
         .pivot_table(index="month", columns="hour", values="cut", aggfunc="sum").reindex(range(1, 13)).fillna(0))
    fig = go.Figure(go.Heatmap(z=m.values, x=m.columns, y=[pd.Timestamp(2025, i, 1).strftime("%b") for i in m.index],
                               colorscale=[[0, "#FFFFFF"], [0.01, "#CCFBF1"], [1, "#0F766E"]], showscale=False,
                               hovertemplate="%{y}, hour ending %{x}: %{z} cut hours<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(title_text="Hour of day (ending)", dtick=2)
    return layout(fig, 300)


def years_chart(summary, col, picks, other=None, label="", ranked=False):
    """One bar per weather year. ranked=True sorts worst first, so the x-axis reads as a chance: the share of weather
    years at least this bad."""
    s = summary.set_index("weather_year")[col]
    mark = {v: k for k, v in picks.items()}
    if ranked:
        s = s.sort_values(ascending=label.startswith("NPV"))        # worst = most hours or cost, least NPV
        x = [f"{100 * (i + 1) / len(s):.0f}%" for i in range(len(s))]
    else:
        x = list(s.index)
    fig = go.Figure(go.Bar(x=x, y=s.values, name="As is", marker_color=["#0F766E" if y in mark else "#CBD5E1"
                                                                         for y in s.index],
                           text=[mark.get(y, "") for y in s.index], textposition="outside", textfont_size=11,
                           customdata=list(s.index), hovertemplate="%{customdata} weather: %{y:,.0f}<extra></extra>"))
    if other is not None:
        o = other.reindex(s.index)
        fig.add_scatter(x=x, y=o.values, mode="markers", name="Stressed", customdata=list(s.index),
                        marker=dict(color="#7C3AED", size=7, symbol="diamond"),
                        hovertemplate="%{customdata} weather, stressed: %{y:,.0f}<extra></extra>")
    fig.update_yaxes(title_text=label)
    fig.update_xaxes(title_text="Share of weather years at least this bad" if ranked else "Weather year",
                     type="category" if ranked else None, dtick=5 if ranked else None)
    return layout(fig, 320, showlegend=other is not None)


def devices_chart(df, devices):
    """Average day of home load by device, summer and winter, with what enrolled homes can turn down."""
    fig = make_subplots(rows=1, cols=2, shared_yaxes=True, subplot_titles=("Summer (Jun-Aug)", "Winter (Dec-Feb)"))
    palette = ["#0F766E", "#B45309", "#2563EB", "#7C3AED", "#CBD5E1", "#DB2777", "#65A30D"]
    for j, months in enumerate(((6, 7, 8), (12, 1, 2))):
        d = df[df.time.dt.month.isin(months)].groupby(df.time.dt.hour).mean(numeric_only=True)
        for k, dev in enumerate(devices):
            fig.add_scatter(x=d.index, y=d[f"res_{dev}_mw"], stackgroup=f"s{j}", name=dictionary.device_label(dev),
                            line=dict(width=0.5, color=palette[k % 7]), showlegend=j == 0, row=1, col=j + 1)
        fig.add_scatter(x=d.index, y=d.flex_mw, name="Enrolled homes can turn down", showlegend=j == 0,
                        line=dict(color="#111827", dash="dot"), row=1, col=j + 1)
    fig.update_xaxes(dtick=4)
    fig.update_yaxes(title_text="MW", col=1)
    return layout(fig, 360, legend=dict(orientation="h", y=-0.12, x=0))


def draw(c, key):
    fig = go.Figure()
    for y in c["y"]:
        (fig.add_bar if c["kind"] == "bar" else fig.add_scatter)(
            x=[r[c["x"]] for r in c["data"]], y=[r[y] for r in c["data"]], name=y,
            **({"stackgroup": "a"} if c["kind"] == "area" else {}))
    st.plotly_chart(layout(fig, 300, title=dict(text=c["title"], font_size=14),
                           colorway=["#0F766E", "#F59E0B", "#7C3AED", "#2563EB", "#94A3B8"]),
                    width="stretch", key=key, config=CFG)


# ---- inputs -----------------------------------------------------------------------------------------------------------
def inputs_panel(pid, key="in"):
    """Every input as a row: value, where it came from, and Research where a source might exist."""
    p = database.project(pid)
    a = engine.inputs(p)
    with st.form(f"{key}_form", border=False):
        changed = {}
        for k, (label, unit, default, help_, ways) in dictionary.INPUTS.items():
            c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
            v = c1.number_input(f"{label} ({unit})", value=None if a.get(k) is None else float(a[k]), help=help_,
                                key=f"{key}_{k}_{p['updated']}", placeholder="worked out from the data",
                                format="%.2f" if "%" in unit else "%.0f")
            src = p["sources"].get(k, {"how": "assumed", "note": "default"})
            note = src.get("note", "") if src.get("note") not in ("the case", "default") else ""
            c2.markdown(f"{SOURCE_BADGE.get(src['how'], src['how'])} <span style='color:#64748B;font-size:0.85em'>"
                        f"{note[:80]}</span>", unsafe_allow_html=True)
            if (v is None) != (a.get(k) is None) or (v is not None and a.get(k) is not None and float(v) != float(a[k])):
                changed[k] = v
        if st.form_submit_button("Save changes", type="primary"):
            if changed:
                projects.set_inputs(pid, changed, "entered", "set by hand")
                recheck.recheck(pid)
            st.rerun()

    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    back = c1.multiselect("Put inputs back to their defaults", [k for k in p["inputs"] if k in dictionary.INPUTS],
                          format_func=lambda k: dictionary.INPUTS[k][0], key=f"{key}_reset")
    if c2.button("Reset", key=f"{key}_resetb", disabled=not back):
        projects.reset_inputs(pid, back)
        st.rerun()

    st.markdown("**Research an input**")
    opts = [k for k, v in dictionary.INPUTS.items() if "research" in v[4]]
    c1, c2 = st.columns([2, 3], vertical_alignment="bottom")
    which = c1.selectbox("Input", opts, format_func=lambda k: dictionary.INPUTS[k][0], key=f"{key}_rq")
    extra = c2.text_input("Anything to go on (a utility name, a link, pasted text)", key=f"{key}_rx")
    if st.button("Research it", key=f"{key}_rb", disabled=not st.session_state.get("has_key")):
        st.session_state.asked = st.session_state.get("asked", 0) + 1
        with st.spinner("The research agent is searching…"):
            q = f"{dictionary.INPUTS[which][0]} ({dictionary.INPUTS[which][1]}) for {p['zone_name']} near {p['place']}"
            st.session_state[f"{key}_found"] = (which, research.research(q, extra + f" Input: {which}. " +
                                                                      dictionary.INPUTS[which][3], pid))
    found = st.session_state.get(f"{key}_found")
    if found:
        which, out = found
        for f in out.get("findings", []):
            st.markdown(f"- **{f.get('value')} {f.get('unit', '')}** · {f.get('what', '')} · "
                        f"[{f.get('source', 'source')}]({f.get('url', '')})")
        if out.get("caveats"):
            st.caption(out["caveats"][:600])
        v = (out.get("suggested_inputs") or {}).get(which)
        label, unit = dictionary.INPUTS[which][:2]
        if v is not None and st.button(f"Use {v} {unit} for {label}", key=f"{key}_use", type="primary"):
            src = next((f for f in out.get("findings", []) if f.get("url")), {})
            projects.set_inputs(pid, {which: v}, "research", f"{src.get('source', 'research')} {src.get('url', '')}")
            st.session_state.pop(f"{key}_found")
            st.rerun()
        elif v is None:
            st.caption(f"No value suggested for {label}: the findings above are evidence only.")


def homes_upload(pid, key="hu"):
    """Home device data (a partner such as Bijli, or the developer's own): the columns are matched to devices."""
    f = st.file_uploader("Home load by device (CSV / Excel / Parquet): a time column and one column per device",
                         type=["csv", "xlsx", "xls", "parquet", "json"], key=f"{key}_f")
    if not f:
        return
    df, tcol, nums = fetchers.read_upload(f.name, f.getvalue())
    if not tcol or not nums:
        st.error("Need a time column and at least one number column.")
        return
    st.caption(f"{len(df):,} rows · time column `{tcol}` · {len(nums)} number columns. Check the matches:")
    known = list(dictionary.DEVICES)
    rows = pd.DataFrame({"uploaded column": nums, "device": [dictionary.match_device(n) or "" for n in nums],
                         "flexible share (new devices)": [None] * len(nums)})
    edited = st.data_editor(rows, hide_index=True, key=f"{key}_map", column_config={
        "uploaded column": st.column_config.TextColumn(disabled=True),
        "device": st.column_config.SelectboxColumn(options=known + [n.lower().replace(" ", "_") for n in nums] + [""],
                                                   help="Blank = ignore. A name not in the list = a new device."),
        "flexible share (new devices)": st.column_config.NumberColumn(min_value=0.0, max_value=1.0, step=0.05)})
    c1, c2 = st.columns(2)
    unit = c1.segmented_control("Unit", ["MW", "kW"], default="MW", key=f"{key}_u")
    off = c2.number_input("Clock vs UTC (hours, e.g. -5)", value=0, step=1, key=f"{key}_o")
    if st.button("Use this data", type="primary", key=f"{key}_go"):
        mapping = dict(zip(edited["uploaded column"], edited["device"]))
        shares = {d: s for d, s in zip(edited["device"], edited["flexible share (new devices)"]) if d and pd.notna(s)}
        series = fetchers.to_series(df, tcol, [c for c, d in mapping.items() if d], unit or "MW", off)
        projects.put_homes(pid, series, mapping, shares, f"uploaded {f.name}")
        database.log("fetch", f"Home device data from {f.name}: {len(series):,} hours, devices "
                  f"{sorted(set(d for d in mapping.values() if d))}", pid)
        st.rerun()


# ---- chat -------------------------------------------------------------------------------------------------------------
def chat(pid, key, height=None, in_dialog=False):
    """The analyst. Messages are kept in the database per project ('' = general)."""
    box = st.container(height=height, border=False) if height else st.container()
    with box:
        msgs = database.messages(pid)
        if not msgs:
            st.caption("Ask anything: how often the site is cut, what if the limit is lower, set up a project in "
                       "Phoenix, why a weather year is worse, what an assumption means.")
        for i, m in enumerate(msgs):
            with st.chat_message(m["role"]):
                st.markdown(m["content"])
                for j, c in enumerate(m.get("charts", [])):
                    draw(c, f"{key}_c{i}_{j}")
                if m["role"] == "assistant":
                    if m.get("steps"):
                        with st.expander(f"How it got there · {len(m['steps'])} steps · {m.get('seconds')}s"):
                            for s in m["steps"]:
                                inp = s.get("input") or {}
                                d = inp.get("sql") or json.dumps({k: v for k, v in inp.items() if k != "sql"}, default=str)
                                st.markdown(f"- `{s['tool']}` {d[:240]}" + (f" · error: {s['error'][:150]}" if s.get("error") else ""))
                    fb = st.feedback("thumbs", key=f"{key}_fb_{m['id']}")
                    if fb is not None and not st.session_state.get(f"fbdone_{m['id']}"):
                        note = st.text_input("What should it have done?", key=f"{key}_fbt_{m['id']}") if fb == 0 else ""
                        if fb == 1 or note:
                            database.add_feedback(m["id"], fb, note)
                            st.session_state[f"fbdone_{m['id']}"] = True
                            st.toast("Thanks, saved for the lessons loop.")
    q = st.chat_input("Ask the analyst", key=f"{key}_in", disabled=not st.session_state.get("has_key"))
    if q:
        st.session_state.asked = st.session_state.get("asked", 0) + 1
        hist = [{"role": m["role"], "content": m["content"]} for m in msgs][-10:]
        database.add_message(pid, "user", q)
        session = tools.Session(project_id=pid)
        with box:
            with st.chat_message("user"):
                st.markdown(q)
            with st.chat_message("assistant"), st.spinner("Working it out from the data…"):
                try:
                    r = analyst.run(q, session, hist)
                except Exception as e:
                    r = {"answer": f"Something went wrong: {type(e).__name__}: {e}", "steps": [], "seconds": 0}
        database.add_message(pid, "assistant", r["answer"] or "(no answer)", steps=r["steps"], seconds=r["seconds"],
                          charts=[u["chart"] for u in session.ui if "chart" in u])
        changed = any("changed" in u for u in session.ui)
        if changed:
            st.session_state.pid = next(u["changed"] for u in session.ui if "changed" in u)
            st.cache_data.clear()
        if in_dialog and not changed:
            st.rerun(scope="fragment")                  # just the pop-up: it stays open
        st.session_state.reopen_chat = in_dialog        # the page changed underneath: redraw it, then reopen
        st.rerun()


@st.dialog("Ask the analyst", width="large")
def ask_dialog(pid):
    p = database.project(pid) if pid else None
    st.caption(f"About **{p['name']}**" if p else "About all projects")
    chat(pid, "dlg", height=460, in_dialog=True)


def header(title, caption="", pid=""):
    c1, c2 = st.columns([5, 1], vertical_alignment="center")
    c1.markdown(f"## {title}")
    if caption:
        c1.caption(caption)
    if c2.button("Ask the analyst", icon=":material/forum:", key="ask_btn", width="stretch") or \
            st.session_state.pop("reopen_chat", False):
        ask_dialog(st.session_state.get("pid", pid) if pid else pid)


def stamp(pid):
    return database.project(pid)["updated"]

