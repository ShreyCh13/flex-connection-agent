"""
widgets.py - the pieces every page shares: number formats, metrics with their "?", the charts, and the chat (used in
the pop-up, on the Ask page and beside the data cards).
"""
import json
import time
from contextlib import contextmanager

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from agents import analyst, tools
from engine import calculate, database, dictionary

PART_COLORS = {"grid_fits_mw": "#CBD5E1", "grid_homes_mw": "#0F766E", "backup_mw": "#F59E0B", "paused_mw": "#7C3AED"}
INK, SOFT = "#334155", "#94A3B8"
CFG = {"displayModeBar": False}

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
    return calculate.headline(pid), calculate.run(pid)["summary"][["weather_year", "cut_hours"]]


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


def spread_chart(summary, picks, col="cut_hours", unit="hours cut", stressed=None):
    """51 years of weather, mildest to worst, one bar each; the typical, 1-in-10 bad and worst years named on the chart.
    stressed: the same years under a stress scenario, drawn as dots on top."""
    s = summary.set_index("weather_year")[col].sort_values(kind="stable")
    names = {v: k for k, v in picks.items()}
    x = list(range(1, len(s) + 1))
    fig = go.Figure(go.Bar(x=x, y=s.values, customdata=list(s.index), name="weather on record",
                           marker_color=["#0F766E" if y in names else "#CBD5E1" for y in s.index],
                           hovertemplate="%{customdata} weather: %{y:,.0f} " + unit + "<extra></extra>"))
    for xi, y in zip(x, s.index):
        if y in names:
            fig.add_annotation(x=xi, y=s[y], text=f"{names[y]}<br>({y})", showarrow=False, yshift=18, font_size=11)
    if stressed is not None:
        fig.add_scatter(x=x, y=stressed.reindex(s.index).values, mode="markers", name="with the stress",
                        marker=dict(color="#7C3AED", size=7), customdata=list(s.index),
                        hovertemplate="%{customdata} weather, stressed: %{y:,.0f} " + unit + "<extra></extra>")
    fig.update_xaxes(title_text="51 years of weather (1975-2025), from the mildest to the worst", showticklabels=False)
    fig.update_yaxes(title_text=unit.capitalize())
    return layout(fig, 320, showlegend=stressed is not None, margin=dict(l=0, r=0, t=40, b=0))


def heat_chart(summary, picks):
    """Each dot a year of weather: days in heat waves against hours cut."""
    names = {v: k for k, v in picks.items()}
    fig = go.Figure(go.Scatter(x=summary.heat_wave_days, y=summary.cut_hours, mode="markers+text",
                               text=[f"{names[y]} ({y})" if y in names else "" for y in summary.weather_year],
                               textposition="top center", customdata=summary.weather_year,
                               marker=dict(size=8, color=["#0F766E" if y in names else "#94A3B8" for y in summary.weather_year]),
                               hovertemplate="%{customdata}: %{x} heat-wave days, %{y} hours cut<extra></extra>"))
    fig.update_xaxes(title_text="Days in heat waves that year")
    fig.update_yaxes(title_text="Hours cut")
    return layout(fig, 300, showlegend=False)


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


# ---- the bottom-right "working on it" tab ---------------------------------------------------------------------------
STEP_WORDS = {"thinking": "reading the question", "answer": "working out the case's numbers", "compare": "running a what-if",
              "stress_test": "running a stress test", "query": "looking through the data", "chart": "drawing a chart",
              "research": "searching the web for sources", "web_search": "searching the web",
              "create_project": "setting up the project: fetching load and 51 years of weather",
              "change_data": "fetching new data", "set_inputs": "saving inputs", "reset_inputs": "resetting inputs",
              "set_devices": "saving flexible shares", "project_info": "reading the project", "list_projects": "looking at projects",
              "fetch": "fetching", "read_skill": "reading its know-how", "map_columns": "matching device names",
              "add_note": "saving a note", "number check": "checking every number against the data"}


@contextmanager
def working(what):
    """While something slow runs, a small tab in the bottom-right corner says what is happening; when it's done, a toast.
    Use:  with working("Research agent") as step:  step("searching…"); ..."""
    box, started = st.empty(), time.time()

    def step(text):
        box.markdown(f"<div class='working'><span class='dot'></span><b>{what}</b><br>{STEP_WORDS.get(text, text)}</div>",
                     unsafe_allow_html=True)
    step("starting…")
    try:
        yield step
    except Exception as e:
        box.empty()
        st.toast(f"{what} didn't finish: {e}", icon=":material/error:")
        raise
    box.empty()
    done = f"{what} · done in {time.time() - started:.0f} s"
    st.toast(done, icon=":material/check_circle:")
    st.session_state.done = (done, time.time())        # if the page redraws right away, app.py shows it again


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
            with st.chat_message("assistant"), st.spinner("Working it out from the data…"), working("Analyst") as step:
                try:
                    r = analyst.run(q, session, hist, on_step=step)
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

