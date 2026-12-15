"""
app.py - one screen. Run:  .venv/bin/streamlit run app.py

Sidebar  the deal card: the site and its terms, simple first, advanced behind an expander, each tagged with its source.
Left     the analyst (chat): its plan, a short memo, metric cards, and any fact it wants to save (you approve).
Right    the canvas: the verdict, the four numbers that decide it, the chart the analyst picked, was -> now after a
         what-if, asks for the utility, and what would flip the verdict.
"""
import os
import re
import shutil
import tempfile

import pandas as pd
import streamlit as st

from flexconnect import agent, charts, data, inputs, sites, tools

st.set_page_config(page_title="Flexible connection deal analyst", layout="wide")

# On Streamlit Cloud the key and settings live in st.secrets; copy them into the environment the agent reads.
try:
    for _k in ("ANTHROPIC_API_KEY", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:                                              # no secrets file locally: use the shell or .env
    pass

# Public mode (PUBLIC_MODE=1 as a host secret): each visitor gets a private copy of the example sites, and questions
# to the analyst are capped per visitor.
PUBLIC = os.environ.get("PUBLIC_MODE") == "1"
MAX_QUESTIONS = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15"))
if PUBLIC:
    if "sandbox" not in st.session_state:
        st.session_state["sandbox"] = tempfile.mkdtemp(prefix="flex-sites-")
        shutil.copytree(sites.SITES_DIR, st.session_state["sandbox"], dirs_exist_ok=True)
    sites.use_dir(st.session_state["sandbox"])

SOURCE_TAG = {"you": "set by you", "default": "default", "zone data": "default from zone data", "what-if": "what-if"}
INTS = {"wait_years", "home_hours_per_day"}
VERDICT_BOX = {"take it": st.success, "take it if": st.warning, "not as offered": st.error}


def money(x):
    return f"${x / 1e9:,.2f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.1f}M"


def show_chart(spec):
    caption, fig = charts.render(spec)
    if fig is None:
        st.warning(caption)
    else:
        st.caption(caption)
        st.plotly_chart(fig, use_container_width=True, key=f"chart-{hash(str(spec))}-{st.session_state.get('chart_n', 0)}")
        st.session_state["chart_n"] = st.session_state.get("chart_n", 0) + 1


def save_input(sid, name, key):
    v = st.session_state[key]
    if name == "permit_hours" and v == 0:
        v = None                                               # 0 in the box = no permit line
    elif name in INTS:
        v = int(v)
    err = inputs.validate(name, v)
    if err:
        st.session_state["input_error"] = err
    else:
        sites.set_input(sid, name, v, "set in the app")


def input_widget(sid, row):
    name, key = row["input"], f"{sid}:{row['input']}"
    label = f"{row['label']} ({row['unit']})" if row["unit"] else row["label"]
    if name == "homes_rule":
        opts = list(inputs.BY_NAME[name].choices)
        st.selectbox(label, opts, index=opts.index(row["value"]), key=key, help=row["why"], on_change=save_input, args=(sid, name, key))
    elif name == "weather_years":
        st.multiselect(label, list(data.YEARS), default=row["value"], key=key, help=row["why"], on_change=save_input, args=(sid, name, key))
    else:
        value = 0 if row["value"] is None else row["value"]
        st.number_input(label, value=int(value) if name in INTS else float(value), key=key, help=row["why"],
                        on_change=save_input, args=(sid, name, key))
    st.caption(SOURCE_TAG[row["source"]] + (f": {row['note']}" if row.get("note") else ""))


# ---- sidebar: the deal card ----------------------------------------------------------------------------------------
all_sites = sites.list_sites()
names = {s["site_id"]: f"{s['name']} ({s['developer']})" for s in all_sites}
with st.sidebar:
    st.header("Deal card")
    if st.session_state.get("site") not in names:
        st.session_state["site"] = "example-pepco-200" if "example-pepco-200" in names else next(iter(names), None)
    sid = st.selectbox("Site", list(names), format_func=names.get, key="site")
    with st.expander("New site"):
        with st.form("new_site", clear_on_submit=True):
            new_name = st.text_input("Site name")
            developer = st.text_input("Developer")
            cat = data.zone_catalog()
            zone = st.selectbox("Grid zone", list(cat.zone), format_func=lambda z: f"{data.ZONE_NAMES.get(z, z)} [{z}]",
                                index=list(cat.zone).index("PJM-DOM"))
            mw = st.number_input("Data center size (MW)", 10.0, 5000.0, 200.0, 10.0)
            if st.form_submit_button("Create") and new_name:
                new_id = re.sub(r"[^a-z0-9]+", "-", new_name.lower()).strip("-")[:40] or "site"
                made = tools.create_site(new_id, new_name, developer or "unnamed", zone, mw)
                if "error" in made:
                    st.error(made["error"])
                else:
                    st.session_state["site"] = new_id
                    st.rerun()
    if sid:
        card = tools.get_site(sid)
        if st.session_state.get("input_error"):
            st.error(st.session_state.pop("input_error"))
        for row in [r for r in card["inputs"] if r["level"] == "simple"]:
            input_widget(sid, row)
        with st.expander("Advanced"):
            for row in [r for r in card["inputs"] if r["level"] == "advanced"]:
                input_widget(sid, row)
            st.caption(f"Home flex profile: {card['home_flex_source']}")
            up = st.file_uploader("Upload home flex CSV (month, hour, hvac_mw, ev_mw, wh_mw)", type="csv")
            if up is not None and st.button("Use this profile"):
                try:
                    sites.attach_home_flex(sid, up.getvalue())
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        if st.button("Reset to defaults"):
            for row in card["inputs"]:
                sites.set_input(sid, row["input"], None)
            for k in [k for k in st.session_state if str(k).startswith(f"{sid}:")]:
                del st.session_state[k]
            st.rerun()
        if PUBLIC:
            st.caption("Demo: your sites and changes stay in this browser session.")

if not sid:
    st.info("Create a site in the deal card to start.")
    st.stop()

a = tools.analyze(sid)
if "error" in a:
    st.error(a["error"])
    st.stop()
chats = st.session_state.setdefault("chats", {})
log = chats.setdefault(sid, [])
last = next((t["memo"] for t in reversed(log) if t.get("memo")), None)

st.markdown(f"#### {a['site_name']}  ·  {a['zone_name']} [{a['zone']}]  ·  {a['dc_mw']:,.0f} MW  ·  limit {a['limit_mw']:,.0f} MW")
chat_col, canvas = st.columns([2, 3], gap="large")

# ---- right: the canvas --------------------------------------------------------------------------------------------
with canvas:
    v, bh, ev, hm, cost = a["verdict"], a["backup_hours"], a["worst_event"], a["homes"], a["cost"]
    VERDICT_BOX[v["call"]](f"**{v['call'].upper()}**: {v['reason']}")
    st.caption(f"Cost doesn't decide this: about {money(cost['flex_per_yr'])} a year to cover the cuts, against "
               f"{money(cost['wait_per_yr'])} a year of margin lost by waiting.")
    t = st.columns(2) + st.columns(2)                          # 2 x 2 tiles stay readable at laptop widths
    t[0].metric("Grid energy kept", f"{a['energy_kept_pct']['typical']}%")
    t[0].caption(f"worst year {a['energy_kept_pct']['worst']}%")
    over = bh["permit_line"] is not None and bh["worst"] > bh["permit_line"]
    t[1].metric("Worst-year backup", f"{bh['worst']} h" + (" ⚠" if over else ""))
    t[1].caption(f"{bh['worst_weather_year']} weather · typical {bh['typical']} h · permit line {bh['permit_line']} h")
    t[2].metric("Longest event", f"{ev['longest_hours']} h")
    t[2].caption(f"up to {ev['cut_days_in_a_row']} cut days in a row")
    t[3].metric("Homes save", f"{hm['backup_hours_saved_worst_year']} h")
    t[3].caption("backup hours in the worst year · " + (f"~{hm['flex_mw_needed_for_permit']:,.0f} MW of home flex keeps it within the permit"
                  if hm["flex_mw_needed_for_permit"] else "today's program; homes alone can't reach the permit line" if over
                  else "today's program") + f" · {hm['source']}")

    if last and last.get("compare"):
        cmp = last["compare"]
        st.markdown(f"**What changed with {cmp['what_if']}**" + ("  ·  verdict flipped" if cmp["verdict_changed"] else ""))
        st.dataframe(pd.DataFrame(cmp["rows"]).astype({"was": str, "now": str}), hide_index=True, use_container_width=True)

    picked = (last or {}).get("charts") or [{"type": "worst_week", "site_id": sid}]
    for spec in picked[:2]:
        show_chart({**spec, "site_id": spec.get("site_id") or sid})

    l, r = st.columns(2)
    with l:
        st.markdown("**Asks for the utility**")
        for ask in a["asks_for_utility"]:
            st.markdown(f"- {ask}")
    with r:
        st.markdown("**What would flip it**")
        flip = tools.what_would_flip(sid)
        st.markdown(flip["summary"])
        st.caption("Confirm first: " + (flip["confirm_first"] or "nothing flips it") +
                   (f" · still defaults: {', '.join(a['defaults_in_use'])}" if a["defaults_in_use"] else ""))
    with st.expander("More charts"):
        other = st.radio("Chart", list(charts.CHART_TYPES), horizontal=True, format_func=lambda k: k.replace("_", " "))
        days = tools.cut_days(sid, bh["worst_weather_year"], top=1)["days"]
        show_chart({"type": other, "site_id": sid, "date": days[0]["date"] if days else "2025-07-15"})

# ---- left: the analyst -------------------------------------------------------------------------------------------
with chat_col:
    st.markdown("**Ask the analyst**")
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    asked = st.session_state.setdefault("asked", 0)
    if not has_key:
        st.info("The analyst needs ANTHROPIC_API_KEY (shell, .env, or host secrets). The canvas works without it.")
    elif PUBLIC:
        st.caption(f"{max(MAX_QUESTIONS - asked, 0)} of {MAX_QUESTIONS} questions left in this session.")
        if asked >= MAX_QUESTIONS:
            has_key = False
            st.info("You've used this session's questions. Reload the page to start again.")
    box = st.container(height=520)
    with box:
        for i, turn in enumerate(log):
            with st.chat_message(turn["role"]):
                if turn["role"] == "user":
                    st.markdown(turn["content"])
                    continue
                m = turn["memo"]
                st.markdown(f"**{m['headline']}**")
                st.markdown(m["answer"])
                if m["metrics"]:                                # compact cards: one line each, readable in a narrow column
                    st.markdown("  \n".join(f"**{c['value']:,} {c['unit']}** · {c['label']}" for c in m["metrics"][:4]))
                for j, p in enumerate(m.get("proposals", [])):
                    done = p.get("approved")
                    if st.button(f"Approve: save {p['name']} = {p['value']}" + (" (saved)" if done else ""), key=f"ok-{sid}-{i}-{j}", disabled=bool(done)):
                        sites.set_input(p["site_id"], p["name"], p["value"], f"approved in chat: {p.get('note', '')}".strip(": "))
                        p["approved"] = True
                        for k in [k for k in st.session_state if str(k).startswith(f"{sid}:")]:
                            del st.session_state[k]
                        st.rerun()
                if m.get("needs_human"):
                    st.warning("Flagged for a person: " + (" ".join(m.get("critic_flags", [])) or "outside what the tools cover, or uncertain"))
                if m.get("follow_up"):
                    st.caption(f"Next: {m['follow_up']}")
                with st.expander(f"How it got there ({m['seconds']}s)"):
                    for s in m["steps"]:
                        st.markdown(f"- {s['said']}" + (f" (error: {s['error']})" if s.get("error") else ""))
    starters = ["Should we take this flexible connection?", "What if the utility's limit is 100 MW lower?",
                "How much home flex keeps the worst year under the permit?"]
    picked_q = None
    if not log and has_key:
        for q in starters:
            if st.button(q, use_container_width=True):
                picked_q = q
    q = st.chat_input("Ask about this deal, change a term, or describe a new site") or picked_q
    if q and has_key:
        st.session_state["asked"] = asked + 1
        with st.spinner("Working through it..."):
            history = []
            for t_ in log[-6:]:
                history.append({"role": t_["role"], "content": t_["content"] if t_["role"] == "user" else f"{t_['memo']['headline']} {t_['memo']['answer']}"})
            memo = agent.run(q, site_id=sid, history=history)
        log += [{"role": "user", "content": q}, {"role": "assistant", "memo": memo}]
        st.rerun()
