"""
app.py - one screen. Run:  .venv/bin/streamlit run app.py

Left (about two thirds)  the analyst: ask anything; it answers from the hourly table, runs what-ifs, proposes new
                         assumptions when you say a number is different (you accept or reject them in the panel), and
                         pins charts to the right. Every step reads as one plain sentence, with the SQL underneath.
Right                    the defaults: the case's question for every weather year, one week of load against the
                         limit, what the analyst pinned, and the assumptions (editable).
No verdicts anywhere: numbers per weather year and as ranges; the developer decides.
"""
import importlib
import os
import sys
import time
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

# Streamlit Cloud reruns app.py after a git pull but keeps old copies of our modules in memory: reload changed ones.
for _name in ("data", "engine", "homes", "table", "answer", "analyst"):
    _mod = sys.modules.get(f"flexconnect.{_name}")
    if _mod and getattr(_mod, "_loaded_at", 0) < Path(_mod.__file__).stat().st_mtime:
        importlib.reload(_mod)
        _mod._loaded_at = time.time()

from flexconnect import analyst, answer, data, table  # noqa: E402

st.set_page_config(page_title="Flexible connection analyst", layout="wide")

try:                                                   # Streamlit Cloud keeps the key in st.secrets
    for _k in ("ANTHROPIC_API_KEY", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:
    pass
_raw_key = os.environ.get("ANTHROPIC_API_KEY")
KEY_PROBLEM = bool(_raw_key) and analyst.clean_key(_raw_key) is None     # something is set, but it isn't a key
if _raw_key and not KEY_PROBLEM:
    os.environ["ANTHROPIC_API_KEY"] = analyst.clean_key(_raw_key)        # drop stray quotes or a pasted "NAME = " part
PUBLIC = os.environ.get("PUBLIC_MODE") == "1"
MAX_QUESTIONS = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15"))

ss = st.session_state
ss.setdefault("chat", [])          # [{"role", "content", "steps"}]
ss.setdefault("current", {})       # assumptions changed from the case's values
ss.setdefault("pins", [])          # charts the analyst pinned
ss.setdefault("asked", 0)
ss.setdefault("proposal", None)    # the analyst's last proposed change, waiting for Accept or Reject

# Assumptions shown in the panel: (name, label, step, shown without "Show all")
GROUPS = {
    "Site and offer": [("dc_mw", "Data center size (MW)", 10, True), ("limit_mw", "Zone limit (MW)", 10, True),
                       ("wait_years", "Upgrade wait (years)", 1, True)],
    "Weather and growth": [("temp_shift_f", "Every hour hotter by (°F)", 0.5, True),
                           ("growth_pct", "Zone load growth (%/yr)", 0.5, True)],
    "Homes": [("home_cap_mw", "Home program at its best hour (MW)", 5, True), ("home_hours_per_day", "Home hours per day", 1, True),
              ("home_cost", "Home turn-down ($/MWh)", 10, True), ("res_share_pct", "Homes' share of zone load (%)", 1, False),
              ("forecast_error_pct", "Day-ahead forecast error when calling homes (%)", 0.5, False),
              ("hvac_turn_down_pct", "HVAC turn-down depth (%)", 5, False), ("wh_turn_down_pct", "Water heater turn-down (%)", 5, False),
              ("ev_turn_down_pct", "EV charging turn-down (%)", 5, False)],
    "Costs": [("backup_cost", "Onsite backup ($/MWh)", 10, True), ("pause_cost", "Pausing compute ($/MWh)", 10, True),
              ("gas_usd_mmbtu", "Price backup off gas ($/MMBtu, optional)", 0.5, False),
              ("backup_heat_rate", "Backup heat rate (MMBtu/MWh)", 0.5, False), ("backup_mw", "Backup capacity (MW)", 10, False)],
    "Money": [("margin_usd_mwh", "Margin ($/MWh run)", 10, True), ("discount_rate_pct", "Discount rate (%)", 0.5, True),
              ("capex_usd_per_mw", "Capex ($/MW, optional)", 500_000, False), ("life_years", "Project life (years)", 1, False)],
}
LABELS = {name: label for items in GROUPS.values() for name, label, *_ in items} | {
    "temp_shift_months": "Months the temperature shift applies to", "headroom_mw": "Headroom below the 2025 peak (MW)"}


def fmt(v):
    if v is None:
        return "the case's value"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return f"{v:,.6g}" if isinstance(v, (int, float)) else str(v)


def change_line(name, was, now):
    return f"{LABELS.get(name, name)}: {fmt(was)} → {fmt(now)}"


def step_line(s):
    """One plain sentence per step of the analyst's work."""
    inp, tool = s.get("input") or {}, s["tool"]
    changes = "; ".join(change_line(k, v["was"], v["now"]) for k, v in (s.get("changed") or {}).items())
    line = {"query": f"Looked up: {s.get('purpose') or inp.get('purpose') or 'a lookup in the data'}",
            "show": f"Pinned a chart: {inp.get('title', '')}",
            "rerun": f"What if: {changes or 'no change'}",
            "set_assumptions": f"Proposed: {changes or 'no change'}",
            "one_minute_answer": "Answered the main question for each weather year",
            "value": "Priced it: costs and NPV",
            "describe": "Checked what the data holds",
            "web_search": f"Searched the web: {inp.get('query', '')}",
            "check": "Checked the numbers and sent the answer back once to fix "
                     f"{', '.join(fmt(v) for v in inp.get('not_in_any_tool_result', []))}"}.get(tool, tool)
    return line + (f" · error: {s['error'][:200]}" if s.get("error") else "")


STARTERS = ["If we take the flexible connection, how often would we have to cut, how much can homes cover, what's left "
            "for us, and what does it cost compared with waiting four years?",
            "Why are some weather years so much worse than others?",
            "What if summers run hotter than anything in this data?",
            "What's it worth to connect now rather than wait?"]


# ---- apply what the analyst asked the page to do, before any widget is drawn ------------------------------------------
def _set_current(new):
    ss.current = dict(new)
    a = table.assumptions(**ss.current)
    for group in GROUPS.values():
        for name, *_ in group:
            v = a[name]
            ss[f"in_{name}"] = float(v) if v is not None else None


if "pending_set" in ss:
    _set_current(ss.pop("pending_set"))
if "in_dc_mw" not in ss:
    _set_current(ss.current)


def _on_edit(name):
    value = ss[f"in_{name}"]
    case = table.assumptions(**{k: v for k, v in ss.current.items() if k != name})[name]
    cur = dict(ss.current)
    if value is None or (case is not None and float(value) == float(case)):
        cur.pop(name, None)
    else:
        cur[name] = value
    ss.current = cur


def money(x):
    x = float(x)
    return f"${x / 1e9:,.2f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.2f}M" if abs(x) >= 1e6 else f"${x:,.0f}"


# ---- header ------------------------------------------------------------------------------------------------------------
a = table.assumptions(**ss.current)
st.markdown(f"#### Flexible connection analyst · {data.ZONE_NAMES[table.ZONE]} · {a['dc_mw']:g} MW site")
st.caption("Ask anything about connecting now on a flexible connection instead of waiting for the upgrade. "
           "Real: zone load (EIA-930), temperature (NOAA), daily prices and the homes' share (EIA) · "
           "Modeled: home load by device · Simulated: what homes can turn down · Every weather year 2022–2025 is a case.")
if ss.current:
    st.caption("Assumptions changed from the case: " + "; ".join(f"{LABELS.get(k, k)} = {fmt(v)}" for k, v in ss.current.items()))

left, right = st.columns([2, 1], gap="large")

# ---- right: the defaults --------------------------------------------------------------------------------------------------
with right:
    if ss.proposal:                                    # the agent proposes, the developer commits
        pr = ss.proposal
        with st.container(border=True):
            st.markdown("**Proposed by the analyst** · nothing changes until you accept")
            for k, v in pr["changed"].items():
                st.markdown(f"- {change_line(k, v['was'], v['now'])}")
            imp = pr["impact"]
            st.table(pd.DataFrame({
                "Cut hours, now": [imp[y]["cut_hours"]["was"] for y in imp],
                "Cut hours, proposed": [imp[y]["cut_hours"]["now"] for y in imp],
                "Cost / yr, now": [money(imp[y]["cost_per_year_usd"]["was"]) for y in imp],
                "Cost / yr, proposed": [money(imp[y]["cost_per_year_usd"]["now"]) for y in imp]}, index=[str(y) for y in imp]))
            accept, reject = st.columns(2)
            if accept.button("Accept", type="primary", key="accept_proposal", width="stretch"):
                new = dict(ss.current)                 # apply only what the proposal changes, on top of today's inputs
                for k in pr["changed"]:
                    if k in pr["set"]:
                        new[k] = pr["set"][k]
                    else:
                        new.pop(k, None)
                ss.pending_set = new
                ss.chat.append({"role": "assistant", "content": "Accepted: " + "; ".join(
                    f"{LABELS.get(k, k)} {fmt(v['now'])}" for k, v in pr["changed"].items()) + "."})
                ss.proposal = None
                st.rerun()
            if reject.button("Reject", key="reject_proposal", width="stretch"):
                ss.chat.append({"role": "assistant", "content": "Kept: " + "; ".join(
                    f"{LABELS.get(k, k)} {fmt(v['was'])}" for k, v in pr["changed"].items()) + "."})
                ss.proposal = None
                st.rerun()

    one = answer.one_minute_answer(ss.current or None)
    val = answer.value(ss.current or None)
    st.markdown("**The case's question, per weather year** (one year of the wait)")
    per = one["per_weather_year"]
    lines = [("Cut hours", lambda c: f"{c['cuts']['hours']:,}"), ("Cut MWh", lambda c: f"{c['cuts']['mwh']:,}"),
             ("Homes cover, MWh", lambda c: f"{c['homes']['mwh_covered']:,}"),
             ("Left for the site, MWh", lambda c: f"{c['left_for_data_center']['mwh']:,}"),
             ("Cost per year", lambda c: money(c["cheapest_total_usd"]["with_backup_capacity_limit"]))]
    st.table(pd.DataFrame({str(y): [f(c) for _, f in lines] for y, c in per.items()}, index=[n for n, _ in lines]))
    w = one["against_waiting"]
    be = [v["margin_at_which_both_paths_are_equal_usd_mwh"] for v in val["per_weather_year"].values()]
    st.caption(f"Waiting: {money(w['waiting_margin_lost_per_year_usd'])} of margin a year "
               f"({a['dc_mw']:g} MW × 8,760 h × ${a['margin_usd_mwh']:g}/MWh). "
               f"NPV of connecting now minus waiting: {money(val['npv_range_usd'][0])}–{money(val['npv_range_usd'][1])} "
               f"at {a['discount_rate_pct']:g}%. Connecting now and waiting come out equal at a margin of "
               f"${min(be):,.2f}–${max(be):,.2f}/MWh.")

    st.markdown("**A cut day, hour by hour**")
    h = table.hours(a)
    y1 = h[h.wait_year == 1]
    year = st.segmented_control("Weather year", list(data.YEARS), default=data.YEARS[-1], key="year",
                                label_visibility="collapsed") or data.YEARS[-1]
    hy = y1[y1.weather_year == year]
    by_day = hy.groupby("date").cut_mw.sum().sort_values(ascending=False)
    cut_days = by_day[by_day > 0]
    if len(cut_days):
        options = list(cut_days.index[:15])                 # the worst cut days of that year, worst first
        label = lambda d: f"{pd.Timestamp(d):%a %b %d} · {cut_days[d]:,.0f} MWh cut"
    else:
        options = [hy.loc[hy.temp_f.idxmax(), "date"]]       # no cuts at all: show the hottest day
        label = lambda d: f"{pd.Timestamp(d):%a %b %d} · hottest day, no cuts"
    day = st.selectbox("Day", options, format_func=label, key=f"day_{year}", label_visibility="collapsed")
    d = hy[hy.date == day].sort_values("hour")
    x = d.hour - 1                                          # hour starting: 0 = midnight-1am
    with_site = d.zone_mw + a["dc_mw"]

    # Top: zone load + the site against the limit; the shaded part above the limit is what the site must cut.
    # Bottom: that cut, hour by hour, split into who covers it. Neutral colours: nothing is "good" or "bad".
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.55, 0.45], vertical_spacing=0.08,
                        subplot_titles=("Zone load + the site, against the limit", "The site's cut: who covers each hour"))
    fig.add_scatter(x=x, y=d.limit_mw, name="Zone limit", line=dict(width=1.5, color="#888888", dash="dash"), row=1, col=1)
    fig.add_scatter(x=x, y=with_site.clip(lower=d.limit_mw), fill="tonexty", fillcolor="rgba(157,117,93,0.35)",
                    line=dict(width=0), name="Over the limit (site cuts this)", hoverinfo="skip", row=1, col=1)
    fig.add_scatter(x=x, y=with_site, name="Zone load + site", line=dict(width=2, color="#4c78a8"), row=1, col=1)
    for name, y_, colour in (("Homes turn down", d.homes_cover_mw, "#72b7b2"), ("Onsite backup", d.backup_mw, "#9d755d"),
                             ("Paused compute", d.pause_mw, "#b279a2")):
        fig.add_bar(x=x, y=y_, name=name, marker_color=colour, marker_line_width=0, row=2, col=1)
    lo = min(with_site.min(), d.limit_mw.min())
    fig.update_yaxes(range=[lo - 0.05 * (with_site.max() - lo + 200), with_site.max() + 100], title_text="MW", row=1, col=1)
    fig.update_yaxes(range=[0, a["dc_mw"] * 1.05], title_text="MW", row=2, col=1)
    fig.update_xaxes(tickvals=list(range(0, 24, 3)), ticktext=[f"{h_}:00" for h_ in range(0, 24, 3)], range=[-0.5, 23.5])
    fig.update_layout(barmode="stack", bargap=0.15, height=460, margin=dict(l=0, r=0, t=30, b=0), dragmode=False,
                      legend=dict(orientation="h", y=-0.1, font=dict(size=11)), hovermode="x unified")
    fig.update_annotations(font_size=12)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "scrollZoom": False})

    cut_h = d[d.cut_mw > 0]
    if len(cut_h):
        st.caption(f"{pd.Timestamp(day):%b %d}, {year} weather: the site was over the limit for {len(cut_h)} hours "
                   f"({cut_h.hour.min() - 1}:00–{cut_h.hour.max()}:00), up to {d.temp_f.max():.0f}°F. Of the "
                   f"{d.cut_mw.sum():,.0f} MWh cut, homes covered {d.homes_cover_mw.sum():,.0f}, backup "
                   f"{d.backup_mw.sum():,.0f} and pausing {d.pause_mw.sum():,.0f}. Homes can be called at most "
                   f"{a['home_hours_per_day']:g} hours a day.")
    else:
        st.caption(f"No cuts in the {year} weather year with these assumptions; this is its hottest day.")

    for k, pin in enumerate(ss.pins):
        st.markdown(f"**{pin['title']}**")
        try:
            df, _ = table.sql(pin["sql"], table.assumptions(**{**ss.current, **(pin.get("changes") or {})}))
            if pin["kind"] == "table" or not pin.get("x") or not pin.get("y"):
                st.dataframe(df.head(200), hide_index=True, width="stretch")
            else:
                pf = go.Figure()
                for ycol in pin["y"]:
                    (pf.add_bar if pin["kind"] == "bar" else pf.add_scatter)(x=df[pin["x"]], y=df[ycol], name=ycol)
                pf.update_layout(height=260, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=-0.2),
                                 colorway=["#4c78a8", "#72b7b2", "#9d755d", "#b279a2", "#bab0ac", "#54a24b"])
                st.plotly_chart(pf, width="stretch", key=f"pin{k}")
            if pin.get("changes"):
                st.caption("What-if: " + "; ".join(f"{LABELS.get(a_, a_)} = {fmt(v)}" for a_, v in pin["changes"].items()))
        except Exception as e:
            st.caption(f"Could not draw this one: {e}")
    if ss.pins and st.button("Clear pinned charts"):
        ss.pins = []
        st.rerun()

    with st.expander("Assumptions", expanded=False):
        more = st.toggle("Show all assumptions", key="more")
        for group, items in GROUPS.items():
            st.markdown(f"**{group}**")
            for name, label, step, basic in items:
                if not (basic or more or name in ss.current):
                    continue
                tag = " · changed" if name in ss.current else ""
                st.number_input(label + tag, step=float(step), key=f"in_{name}", on_change=_on_edit, args=(name,))
        if ss.current and st.button("Reset to the case's values"):
            ss.pending_set = {}
            st.rerun()

# ---- left: the analyst ------------------------------------------------------------------------------------------------------
with left:
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY")) and not KEY_PROBLEM
    box = st.container(height=640)
    with box:
        if not ss.chat:
            st.markdown("Ask the analyst anything about this connection. Some places to start:")
            for n, q in enumerate(STARTERS):
                if st.button(q, key=f"start_{n}", disabled=not has_key):
                    ss.queued = q
                    st.rerun()
        for m in ss.chat:
            with st.chat_message(m["role"]):
                st.markdown(m["content"])
                if m.get("steps"):
                    with st.expander(f"How it got there ({len(m['steps'])} steps, {m.get('seconds', 0)}s)"):
                        for s in m["steps"]:
                            st.markdown(f"- {step_line(s)}")
                            if (s.get("input") or {}).get("sql"):
                                st.caption(f"`{s['input']['sql'][:600]}`")
    if KEY_PROBLEM:
        st.warning("The ANTHROPIC_API_KEY secret is set but doesn't contain an Anthropic key (one starts with sk-ant-). "
                   "Fix it in the host's secrets. The panel works without it.")
    elif not has_key:
        st.info("The analyst needs ANTHROPIC_API_KEY (shell, .env, or the host's secrets). The panel works without it.")
    limit_hit = PUBLIC and ss.asked >= MAX_QUESTIONS
    if limit_hit:
        st.caption(f"This public demo allows {MAX_QUESTIONS} questions per visitor.")
    typed = st.chat_input("Ask anything, or tell it a number is different", disabled=not has_key or limit_hit)
    question = typed or ss.pop("queued", None)
    if question:
        ss.chat.append({"role": "user", "content": question})
        history = [{"role": m["role"], "content": m["content"]} for m in ss.chat[:-1]][-8:]
        with box:
            with st.chat_message("user"):
                st.markdown(question)
            with st.chat_message("assistant"), st.spinner("Working it out from the data…"):
                try:
                    r = analyst.run(question, history=history, current=ss.current)
                except Exception as e:
                    r = {"answer": f"Something went wrong: {type(e).__name__}: {e}", "steps": [], "ui": [], "seconds": 0}
        ss.asked += 1
        ss.chat.append({"role": "assistant", "content": r["answer"] or "(no answer)", "steps": r["steps"], "seconds": r["seconds"]})
        for act in r.get("ui", []):
            if "propose" in act:
                ss.proposal = act["propose"]          # a second proposal replaces the first
            if "pin" in act:
                ss.pins = [p for p in ss.pins if p["title"] != act["pin"]["title"]] + [act["pin"]]
        st.rerun()
