"""
common.py - what every page shares: the current site, the analyst docked beside the page, and small formatters.
"""
import os
import tempfile

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from flexconnect import analyst, feedback, sites, table

ss = st.session_state
PAGES = {}                                   # filled by app.py: name -> page, for links between pages
PUBLIC = os.environ.get("PUBLIC_MODE") == "1"
MAX_QUESTIONS = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15"))
TAG = {"Real load": "green", "Simulated": "orange", "Your file": "green", "Calculated": "gray", "Case input": "blue"}
TRUST = {"certified": ":green-badge[from the brief's own code]", "governed": ":blue-badge[named metric]",
         "exploratory": ":orange-badge[one-off lookup]", "verified": ":green-badge[verified lookup]"}
STARTERS = ["Walk me through this brief in plain words.",
            "Why are some weather years so much worse than others?",
            "What if summers run hotter than anything in this data?",
            "The utility says the limit is actually 5,600 MW."]


# ---- the current site ---------------------------------------------------------------------------------------------------
def root():
    """Where this visitor's sites live: a private folder per visitor on the public app, sites/ otherwise."""
    if "root" not in ss:
        ss.root = tempfile.mkdtemp(prefix="flex-sites-") if PUBLIC else str(sites.DEFAULT_ROOT)
    return ss.root


def start():
    """Load the site list and the current site once per run."""
    ss.all_sites = sites.list_all(root())
    ids = [s["id"] for s in ss.all_sites]
    if ss.get("site_id") not in ids:
        ss.site_id = ids[0]
    ss.site = next(s for s in ss.all_sites if s["id"] == ss.site_id)


def site():
    return ss.site


def save():
    sites.save(root(), ss.site)


def assumptions():
    return table.assumptions(**sites.changes(ss.site))


# ---- formatters ---------------------------------------------------------------------------------------------------------
def fmt(v):
    if v is None:
        return "the default"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return f"{v:,.6g}" if isinstance(v, (int, float)) else str(v)


def change_line(name, was, now):
    return f"{table.LABELS.get(name, name)}: {fmt(was)} → {fmt(now)}"


def badge(text):
    return f":{TAG.get(text, 'gray')}-badge[{text}]"


def step_line(s):
    """One plain sentence for a step of the analyst's work."""
    inp, tool = s.get("input") or {}, s["tool"]
    changes = "; ".join(change_line(k, v["was"], v["now"]) for k, v in (s.get("changed") or {}).items())
    line = {"metric": f"Looked up: {s.get('purpose') or 'named metrics'}",
            "query": f"Looked up: {s.get('purpose') or 'a one-off lookup in the data'}",
            "show": f"Pinned a chart: {inp.get('title', '')}",
            "rerun": f"What if: {changes or 'no change'}",
            "set_assumptions": f"Proposed: {changes or 'no change'}",
            "one_minute_answer": "Answered the main question for each weather year",
            "value": "Priced it: costs and NPV",
            "describe": "Checked what the data holds",
            "web_search": f"Searched the web: {inp.get('query', '')}",
            "check": "Checked the numbers and sent the answer back once to fix "
                     f"{', '.join(fmt(v) for v in inp.get('not_in_any_tool_result', []))}"}.get(tool, tool)
    trust = TRUST.get(s.get("label") or "", "")
    return line + (f" {trust}" if trust else "") + (f" · error: {s['error'][:200]}" if s.get("error") else "")


# ---- the analyst, docked beside every page ----------------------------------------------------------------------------
def proposal_card():
    """The analyst proposes, the developer commits: nothing changes until Accept."""
    s = site()
    if not s["proposals"]:
        return
    pr = s["proposals"][-1]
    with st.container(border=True):
        st.markdown("**Proposed by the analyst** · nothing changes until you accept")
        for k, v in pr["changed"].items():
            link = (pr.get("sources") or {}).get(k)
            st.markdown(f"- {change_line(k, v['was'], v['now'])}" + (f" · source: {link}" if link else ""))
        imp = pr["impact"]
        st.table(pd.DataFrame({"Cut hours, now": [imp[y]["cut_hours"]["was"] for y in imp],
                               "proposed": [imp[y]["cut_hours"]["now"] for y in imp],
                               "Cost / yr, now": [f"${imp[y]['cost_per_year_usd']['was'] / 1e6:,.1f}M" for y in imp],
                               "proposed ": [f"${imp[y]['cost_per_year_usd']['now'] / 1e6:,.1f}M" for y in imp]},
                              index=[str(y) for y in imp]))
        yes, no = st.columns(2)
        if yes.button("Accept", type="primary", key="accept_proposal", width="stretch"):
            for k in pr["changed"]:
                sites.set_input(s, k, pr["set"].get(k), "analyst", (pr.get("sources") or {}).get(k) or "said in the chat")
            s["chat"].append({"role": "assistant", "content": "Accepted: " + "; ".join(
                f"{table.LABELS.get(k, k)} {fmt(v['now'])}" for k, v in pr["changed"].items()) + ". The brief has a new version."})
            s["proposals"] = []
            save()
            st.rerun()
        if no.button("Reject", key="reject_proposal", width="stretch"):
            s["chat"].append({"role": "assistant", "content": "Kept: " + "; ".join(
                f"{table.LABELS.get(k, k)} {fmt(v['was'])}" for k, v in pr["changed"].items()) + "."})
            s["proposals"] = []
            save()
            st.rerun()


def rate(i, m, key):
    """Thumbs under an answer. Down: say what is wrong and it joins the queue. Up: a one-off lookup can be kept."""
    s = site()
    choice = st.feedback("thumbs", key=f"fb_{key}_{s['id']}_{i}")
    if choice == 0 and not m.get("flagged"):
        note = st.text_input("What is wrong with this answer?", key=f"fbnote_{key}_{s['id']}_{i}", placeholder="The 2024 figure should be 89 hours")
        if st.button("Send to the review queue", key=f"fbsend_{key}_{s['id']}_{i}") and note.strip():
            feedback.add(root(), s, m, note.strip())
            m["flagged"] = True
            save()
            st.rerun()
    elif m.get("flagged"):
        st.caption("In the review queue (Data and checks, Feedback).")
    elif choice == 1:
        for step in m.get("steps") or []:
            if step.get("label") == "exploratory" and step.get("sql") and not step.get("error"):
                if st.button("Keep this one-off lookup as verified", key=f"fbok_{key}_{s['id']}_{i}_{step['ms']}"):
                    feedback.verify_lookup(root(), step.get("purpose") or "a lookup", step["sql"])
                    st.toast("Saved. The analyst will reuse this lookup.")


def chat(key, height=560):
    """The conversation for the current site. Same conversation on every page."""
    s = site()
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY")) and not ss.get("key_problem")
    st.markdown("**Analyst**")
    proposal_card()
    box = st.container(height=height - (230 if s["proposals"] else 0))       # leave room for the proposal card
    with box:
        if not s["chat"]:
            st.caption("Ask about this site in plain words. It answers from the same data as the brief, runs what-ifs, "
                       "and proposes input changes for you to accept.")
            for n, q in enumerate(STARTERS):
                if st.button(q, key=f"start_{key}_{n}", disabled=not has_key):
                    ss.queued = q
                    st.rerun()
        for i, m in enumerate(s["chat"]):
            with st.chat_message(m["role"]):
                st.markdown(m["content"])
                if m.get("steps"):
                    with st.expander(f"How it got there ({len(m['steps'])} steps, {m.get('seconds', 0)}s)"):
                        for step in m["steps"]:
                            st.markdown(f"- {step_line(step)}")
                            sql = step.get("sql") or (step.get("input") or {}).get("sql")
                            if sql:
                                st.caption(f"`{sql[:600]}`")
                if m.get("numbers"):
                    with st.expander(f"Where each number came from ({len(m['numbers'])})"):
                        st.caption("The analyst does not type numbers from the data. It points at a result, and code fills the number in.")
                        for k, step in enumerate(m.get("steps") or []):
                            mine = [n for n in m["numbers"] if n["step"] == k]
                            if mine:
                                st.markdown(f"**{step_line(step)}**")
                                st.markdown("\n".join(f"- **{n['shown']}** · {n['what']}" for n in mine))
                if m["role"] == "assistant" and m.get("steps"):
                    rate(i, m, key)
    if ss.get("key_problem"):
        st.warning("The ANTHROPIC_API_KEY secret is set but doesn't contain an Anthropic key (one starts with sk-ant-).")
    elif not has_key:
        st.info("The analyst needs ANTHROPIC_API_KEY (shell, .env, or the host's secrets). Every page works without it.")
    capped = PUBLIC and ss.get("asked", 0) >= MAX_QUESTIONS
    if capped:
        st.caption(f"This public demo allows {MAX_QUESTIONS} questions per visitor.")
    typed = st.chat_input("Ask, or tell it a number is different", key=f"chat_{key}", disabled=not has_key or capped)
    question = typed or ss.pop("queued", None)
    if question and has_key and not capped:
        history = [{"role": m["role"], "content": m["content"]} for m in s["chat"]][-8:]
        s["chat"].append({"role": "user", "content": question})
        with box:
            with st.chat_message("user"):
                st.markdown(question)
            with st.chat_message("assistant"), st.spinner("Working it out from the data…"):
                try:
                    r = analyst.run(question, history=history, current=sites.changes(s), verified=feedback.verified_lookups(root()))
                except Exception as e:
                    r = {"answer": f"Something went wrong: {type(e).__name__}: {e}", "steps": [], "ui": [], "seconds": 0}
        ss.asked = ss.get("asked", 0) + 1
        s["chat"].append({"role": "assistant", "content": r["answer"] or "(no answer)", "steps": r["steps"], "seconds": r["seconds"],
                          "numbers": r.get("numbers", []), "question": question})
        for act in r.get("ui", []):
            if "propose" in act:
                s["proposals"] = [act["propose"]]                 # a second proposal replaces the first
            if "pin" in act:
                s["pins"] = [p for p in s["pins"] if p["title"] != act["pin"]["title"]] + [act["pin"]]
        save()
        st.rerun()


# ---- one chart several pages use ------------------------------------------------------------------------------------------
def cut_day_chart(a, hy, day):
    """One day: zone load + site against the limit (top), and who covers each hour of the cut (bottom)."""
    d = hy[hy.date == day].sort_values("hour")
    x, with_site = d.hour - 1, d.zone_mw + a["dc_mw"]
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
    fig.update_layout(barmode="stack", bargap=0.15, height=440, margin=dict(l=0, r=0, t=30, b=0), dragmode=False,
                      legend=dict(orientation="h", y=-0.1, font=dict(size=11)), hovermode="x unified")
    fig.update_annotations(font_size=12)
    return fig, d


def pinned_chart(pin, k):
    df, _ = table.sql(pin["sql"], table.assumptions(**{**sites.changes(site()), **(pin.get("changes") or {})}))
    if pin["kind"] == "table" or not pin.get("x") or not pin.get("y"):
        st.dataframe(df.head(200), hide_index=True, width="stretch")
        return
    fig = go.Figure()
    for ycol in pin["y"]:
        (fig.add_bar if pin["kind"] == "bar" else fig.add_scatter)(x=df[pin["x"]], y=df[ycol], name=ycol)
    fig.update_layout(height=260, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=-0.2),
                      colorway=["#4c78a8", "#72b7b2", "#9d755d", "#b279a2", "#bab0ac", "#54a24b"])
    st.plotly_chart(fig, width="stretch", key=f"pin{k}")
