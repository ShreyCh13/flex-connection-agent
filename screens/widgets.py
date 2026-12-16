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

from agents import analyst, recheck, tools
from engine import calculate, database, dictionary, fetchers, parser, projects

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
    r = calculate.run(pid)
    return calculate.headline(pid), r["summary"][["weather_year", "cut_hours"]], r["fit_r2"]


FIT_FLOOR = 0.7     # below this, the zone's load barely follows the local weather: the city is probably wrong


def weather_warning(r, place):
    """The sense check: does this zone's load follow the weather we fetched for it?"""
    if r["fit_r2"] < FIT_FLOOR:
        st.warning(f"**The weather may be from the wrong place.** This zone's load follows the temperature in {place} "
                   f"only {100 * r['fit_r2']:.0f}% (well-matched zones are 85-95%). The spread, heat waves and stress tests "
                   "depend on it. Check the city under Data and setup → Temperature → Fetch for another place.",
                   icon=":material/warning:")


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
              "add_note": "saving a note", "number check": "checking every number against the data",
              "read_file": "reading your file", "stage_series": "cleaning it into an hourly series and checking it"}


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


# ---- proposals: what the AI wants to change, waiting for Apply / Edit / Discard ---------------------------------------
def _fmt(k, v):
    return "back to the case" if v in (None, "") else f"{float(v):,.2f}".rstrip("0").rstrip(".") + f" {dictionary.INPUTS[k][1]}"


def proposals(pids, key):
    """One card per pending change, for these projects: what would change, from what to what, on whose evidence."""
    for pid in pids:
        p = database.project(pid)
        for prop in p.get("pending", []):
            k, pay, pk = prop["kind"], prop["payload"], f"{key}_{prop['id']}"
            with st.container(border=True):
                who = "The research agent" if prop["by"] == "research" else "The analyst"
                st.markdown(f"**{projects.KINDS[k]}** · {p['name']}  \n<span style='color:#64748B;font-size:.85em'>"
                            f"{who} proposed this · source: {prop['source'][:120]}</span>", unsafe_allow_html=True)
                a, limit = calculate.inputs(p), calculate.run(pid)["limit"]
                if k == "inputs":
                    for name, v in pay.items():
                        now = limit if name == "limit_mw" else a.get(name)
                        st.markdown(f"- {dictionary.INPUTS[name][0]}: {_fmt(name, now)} → **{_fmt(name, v)}**")
                elif k == "devices":
                    for d, v in pay.items():
                        st.markdown(f"- {dictionary.device_label(d)}: flexible share → **{float(v):.2f}**")
                elif k == "place":
                    f = pay.get("found", {})
                    st.markdown(f"- Weather from **{f.get('place', pay['place'])}** ({f.get('lat', 0):.2f}, {f.get('lon', 0):.2f})"
                                f" instead of {p['place']}")
                elif k == "zone":
                    st.markdown(f"- Zone: {p['zone_name']} → **{fetchers.zone_name(pay['zone'])}**")
                elif k == "note":
                    st.markdown(f"- “{pay['text']}”")
                elif k == "series":
                    st.markdown(f"- {pay['series'].replace('_', ' ').capitalize()} from **{pay['file']}** "
                                f"({pay['hours']:,} hours) instead of the current one")
                elif k == "homes":
                    used = {c: d for c, d in pay["mapping"].items() if d}
                    st.markdown(f"- Home loads by device from **{pay['file']}**: " + ", ".join(
                        f"{c} → {dictionary.device_label(d)}" for c, d in used.items())
                        + "".join(f"  \n- New device {dictionary.device_label(d)}: flexible share **{float(v):.2f}**"
                                  for d, v in pay.get("shares", {}).items()))
                else:
                    st.markdown("- " + ", ".join(str(x) for x in pay))
                found = (prop.get("evidence") or {}).get("findings")
                if found:
                    with st.expander(f"The evidence · {len(found)} sources"):
                        for f in found:
                            st.markdown(f"- **{f.get('value') if f.get('value') is not None else 'no figure'} "
                                        f"{f.get('unit', '') if f.get('value') is not None else ''}** · {f.get('what', '')} · "
                                        f"[{f.get('source', 'source')}]({f.get('url', '')})")
                edit = st.toggle("Edit before applying", key=f"{pk}_ed") if k in ("inputs", "devices", "note", "place") else False
                new = pay
                if edit and k in ("inputs", "devices"):
                    new = {n: st.number_input(dictionary.INPUTS[n][0] if k == "inputs" else dictionary.device_label(n),
                                              value=None if v in (None, "") else float(v), key=f"{pk}_{n}")
                           for n, v in pay.items()}
                elif edit and k == "note":
                    new = {"text": st.text_area("Note", pay["text"], key=f"{pk}_t")}
                elif edit and k == "place":
                    new = {"place": st.text_input("City, State", pay["place"], key=f"{pk}_p")}
                c1, c2 = st.columns(2)
                if c1.button("Apply", type="primary", key=f"{pk}_ok", icon=":material/check:", width="stretch"):
                    try:
                        with working(f"Applying: {projects.KINDS[k].lower()}") as step:
                            step("saving, rerunning 51 weather years and checking the change is in use")
                            problems = projects.apply(pid, prop["id"], new)
                            recheck.recheck(pid)
                        st.session_state.applied = problems
                        st.cache_data.clear()
                        st.rerun()
                    except (ValueError, KeyError) as e:
                        st.error(str(e))
                if c2.button("Discard", key=f"{pk}_no", icon=":material/close:", width="stretch"):
                    projects.discard(pid, prop["id"])
                    st.rerun()
    for problem in st.session_state.pop("applied", None) or []:
        st.error(f"Applied, but {problem}.")


def history(pid, key):
    """The last changes to a project, newest first, with Undo for the last one."""
    h = database.project(pid).get("history", [])
    if not h:
        st.caption("No changes yet.")
        return
    for e in h[::-1][:8]:
        st.caption(f"{e['time'][:16].replace('T', ' ')} · {e['what']}")
    if st.button(f"Undo: {h[-1]['what']}", key=f"{key}_undo", icon=":material/undo:"):
        with working("Undo") as step:
            step(h[-1]["what"])
            projects.undo(pid)
            recheck.recheck(pid)
        st.cache_data.clear()
        st.rerun()


def delete_button(pid, key):
    """Delete a project, after an "are you sure"."""
    with st.popover("Delete", icon=":material/delete:"):
        st.markdown(f"Delete **{database.project(pid)['name']}** with its data, chats and history? This can't be undone.")
        if st.button("Delete for good", type="primary", key=f"{key}_del"):
            projects.delete(pid)
            st.session_state.pop("pid", None)
            st.cache_data.clear()
            st.switch_page("screens/projects.py")


# ---- chat -------------------------------------------------------------------------------------------------------------
def chat(pid, key, height=None):
    """The analyst. Messages are kept in the database per project ('' = all projects)."""
    box = st.container(height=height, border=False) if height else st.container()
    with box:
        msgs = database.messages(pid)
        if not msgs:
            st.caption("Ask anything: how often the site is cut, what if the limit is lower, set up a project near "
                       "Houston, why a weather year is worse, what an assumption means. Changes it suggests wait for "
                       "you to apply them.")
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
        proposals([pid] if pid else [x["id"] for x in database.projects()], f"{key}_prop")
    q = st.chat_input("Ask the analyst, or drop files: load, weather, home devices, prices, a utility letter",
                      key=f"{key}_in", disabled=not st.session_state.get("has_key"), accept_file="multiple",
                      file_type=list(parser.TABLES + parser.DOCUMENTS))
    if q:
        files, q = q.files, q.text or ""
        try:                                                       # kept as they came; the analyst reads them by name
            got = [parser.save(f.name, f.getvalue()) for f in files]
        except ValueError as e:
            st.error(str(e))
            return
        if got:
            q = (q or "Here are some files.") + "\n\n[Attached: " + ", ".join(
                f"{g['file']} ({g['kind']}, {g['kb']:,} KB)" for g in got) + "]"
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
        if any("changed" in u for u in session.ui):                  # a new project was created
            st.session_state.pid = next(u["changed"] for u in session.ui if "changed" in u)
            if st.session_state.pid != pid:                          # the conversation carries on in its own chat
                database.add_message(st.session_state.pid, "user", q)
                database.add_message(st.session_state.pid, "assistant", r["answer"] or "(no answer)", steps=r["steps"],
                                     seconds=r["seconds"], charts=[u["chart"] for u in session.ui if "chart" in u])
            st.cache_data.clear()
        st.rerun()


# ---- the analyst panel on the right ----------------------------------------------------------------------------------
def header(title, caption="", pid=""):
    """A page's title, and the button that opens the analyst in a panel on the right."""
    st.session_state.page_pid = pid                      # what the panel is about
    c1, c2 = st.columns([5, 1], vertical_alignment="center")
    c1.markdown(f"## {title}")
    if caption:
        c1.caption(caption)
    is_open = st.session_state.get("panel", False)
    if c2.button("Close" if is_open else "Ask the analyst", icon=":material/right_panel_close:" if is_open
                 else ":material/right_panel_open:", key="ask_btn", width="stretch"):
        st.session_state.panel = not is_open
        st.rerun()


def side_panel():
    """The analyst, docked on the right of every page while open (app.py places it)."""
    ps = database.projects()
    ids = [""] + [p["id"] for p in ps]
    names = {"": "All projects", **{p["id"]: p["name"] for p in ps}}
    cur = st.session_state.get("page_pid", "")
    c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
    pid = c1.selectbox("The analyst · about", ids, index=ids.index(cur) if cur in ids else 0, format_func=names.get,
                       key=f"side_about_{cur}")
    if c2.button("", icon=":material/close:", key="side_close", help="Close the panel"):
        st.session_state.panel = False
        st.rerun()
    chat(pid, "side", height=640)


def stamp(pid):
    return database.project(pid)["updated"]
