"""
app.py - one screen. Run:  .venv/bin/streamlit run app.py

Sidebar  developer and site; the deal card's inputs by group (Basic first, Advanced on a toggle), each tagged with its
         source; saved cases; change history with undo.
Left     the analyst. It answers, and it drives the page: changes settings (undoable), previews scenarios, switches
         sites, saves cases, and proposes facts it found (saved only when you approve). Chats are kept per site.
Right    the canvas: the verdict, four numbers, the charts the analyst picked, was -> now, asks, what would flip it.
"""
import importlib
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import streamlit as st

# Streamlit Cloud reruns app.py after a git pull but keeps the old copies of our own modules in memory, so new code in
# app.py can call functions the old modules don't have. Reload any of them whose file changed since it was loaded
# (dependencies first).
for _name in ("data", "inputs", "engine", "sites", "tools", "charts", "agent"):
    _mod = sys.modules.get(f"flexconnect.{_name}")
    if _mod and getattr(_mod, "_loaded_at", 0) < Path(_mod.__file__).stat().st_mtime:
        importlib.reload(_mod)
        _mod._loaded_at = time.time()

from flexconnect import agent, charts, data, inputs, sites, tools  # noqa: E402

for _mod in (agent, charts, data, inputs, sites, tools):
    _mod.__dict__.setdefault("_loaded_at", time.time())

st.set_page_config(page_title="Flexible connection deal analyst", layout="wide")

# On Streamlit Cloud the key and settings live in st.secrets; copy them into the environment the agent reads.
try:
    for _k in ("ANTHROPIC_API_KEY", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:                                              # no secrets file locally: use the shell or .env
    pass

# Public mode (PUBLIC_MODE=1 as a host secret): each visitor gets a private copy of the deal cards, and questions to
# the analyst are capped per visitor.
PUBLIC = os.environ.get("PUBLIC_MODE") == "1"
MAX_QUESTIONS = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15"))
if PUBLIC:
    if "sandbox" not in st.session_state:
        st.session_state["sandbox"] = tempfile.mkdtemp(prefix="flex-sites-")
        shutil.copytree(sites.SITES_DIR, st.session_state["sandbox"], dirs_exist_ok=True)
    sites.use_dir(st.session_state["sandbox"])

SOURCE_TAG = {"you": "set by you", "found by analyst": "found by analyst", "default": "default",
              "zone data": "default from zone data", "what-if": "what-if"}
INTS = {"wait_years", "home_hours_per_day"}
VERDICT_BOX = {"take it": st.success, "take it if": st.warning, "not as offered": st.error}
ALL = "All developers"
ss = st.session_state


def money(x):
    return f"${x / 1e9:,.2f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.1f}M"


def show_chart(spec):
    caption, fig = charts.render(spec)
    if fig is None:
        st.warning(caption)
    else:
        st.caption(caption)
        ss["chart_n"] = ss.get("chart_n", 0) + 1
        st.plotly_chart(fig, use_container_width=True, key=f"chart-{ss['chart_n']}")


def refresh_inputs(sid):
    """Forget the sidebar widgets' remembered values so they show the deal card as it now is."""
    for k in [k for k in ss if str(k).startswith(f"{sid}:")]:
        del ss[k]


def save_input(sid, name, key):
    v = ss[key]
    if name == "permit_hours" and v == 0:
        v = None                                               # 0 in the box = no permit line
    elif name in INTS:
        v = int(v)
    err = inputs.validate(name, v)
    if err:
        ss["input_error"] = err
    else:
        sites.set_input(sid, name, v, "set in the app", by="user")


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


# ---- apply what the analyst asked the page to do (before any widget is drawn) --------------------------------------
if ss.get("pending_site"):
    target = ss.pop("pending_site")
    target_dev = next((s["developer"] for s in sites.list_sites() if s["site_id"] == target), None)
    if ss.get("developer") not in (ALL, target_dev):
        ss["developer"] = ALL
    ss["site"] = target

# ---- sidebar: developer, site, deal card -----------------------------------------------------------------------------
with st.sidebar:
    st.header("Deal card")
    devs = [ALL] + sites.developers()
    if ss.get("developer") not in devs:
        ss["developer"] = ALL
    dev = st.selectbox("Developer", devs, key="developer")
    shown = sites.list_sites(None if dev == ALL else dev)
    names = {s["site_id"]: f"{s['name']} ({s['developer']})" for s in shown}
    if ss.get("site") not in names:
        ss["site"] = "example-pepco-200" if "example-pepco-200" in names else next(iter(names), None)
    sid = st.selectbox("Site", list(names), format_func=names.get, key="site")
    with st.expander("New site"):
        with st.form("new_site", clear_on_submit=True):
            new_name = st.text_input("Site name")
            developer = st.text_input("Developer", value="" if dev == ALL else dev)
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
                    ss["pending_site"] = new_id
                    st.rerun()
    if sid:
        card = tools.get_site(sid)
        if ss.get("input_error"):
            st.error(ss.pop("input_error"))
        advanced = st.toggle("Show advanced inputs", key="show_advanced")
        for group in inputs.GROUPS:
            rows = [r for r in card["inputs"] if r["group"] == group and (advanced or r["level"] == "basic")]
            if rows:
                st.markdown(f"**{group}**")
                for row in rows:
                    input_widget(sid, row)
        if advanced:
            st.caption(f"Home flex profile: {card['home_flex_source']}")
            up = st.file_uploader("Upload home flex CSV (month, hour, hvac_mw, ev_mw, wh_mw)", type="csv")
            if up is not None and st.button("Use this profile"):
                try:
                    sites.attach_home_flex(sid, up.getvalue())
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        with st.expander(f"Saved cases ({len(card['cases'])})"):
            for i, c in enumerate(card["cases"]):
                st.markdown(f"**{c['name']}**: {c['what_if']}" + (f"  \n{c['note']}" if c.get("note") else ""))
                b1, b2 = st.columns(2)
                if b1.button("Preview", key=f"case-p-{i}"):
                    ss["preview"] = {"site_id": sid, "what_if": c["what_if"], "label": c["name"]}
                    st.rerun()
                if b2.button("Delete", key=f"case-d-{i}"):
                    sites.delete_case(sid, c["name"])
                    st.rerun()
            if not card["cases"]:
                st.caption("Ask the analyst to save a scenario, or save a preview.")
        with st.expander("Change history"):
            for h in reversed(card["recent_changes"]):
                what = h.get("input") or ""
                new = (h.get("new") or {}).get("value", "default") if h["event"] == "set" else ""
                st.caption(f"{h['at'][5:16]} · {h['event']} {what} {('→ ' + str(new)) if h['event'] == 'set' else ''} · by {h['by']}"
                           + (" · undone" if h.get("undone") else ""))
            if st.button("Undo last change"):
                sites.undo(sid)
                refresh_inputs(sid)
                st.rerun()
        if PUBLIC:
            st.caption("Demo: your sites, changes and chats stay in this browser session.")

if not sid:
    st.info("Create a site in the deal card to start.")
    st.stop()

# ---- the answer: saved deal, or a preview the analyst (or a saved case) opened -----------------------------------------
preview = ss.get("preview") if (ss.get("preview") or {}).get("site_id") == sid else None
a = tools.analyze(sid, preview["what_if"] if preview else None)
if "error" in a:
    st.error(a["error"])
    st.stop()
chats = ss.setdefault("chats", {})
if sid not in chats:
    chats[sid] = sites.load_chat(sid)                          # the conversation is kept with the site
log = chats[sid]
last = next((t["memo"] for t in reversed(log) if t.get("memo")), None)

st.markdown(f"#### {a['site_name']}  ·  {a['zone_name']} [{a['zone']}]  ·  {a['dc_mw']:,.0f} MW  ·  limit {a['limit_mw']:,.0f} MW")
chat_col, canvas = st.columns([2, 3], gap="large")

# ---- right: the canvas --------------------------------------------------------------------------------------------
with canvas:
    if preview:
        st.info(f"**Previewing: {preview['label']}** {preview['what_if']} · not saved")
        p1, p2, p3 = st.columns(3)
        if p1.button("Keep these settings"):
            for k, v in preview["what_if"].items():
                sites.set_input(sid, k, v, f"kept from preview: {preview['label']}", by="user")
            ss.pop("preview")
            refresh_inputs(sid)
            st.rerun()
        if p2.button("Save as a case"):
            sites.save_case(sid, preview["label"], preview["what_if"])
            ss.pop("preview")
            st.rerun()
        if p3.button("Discard"):
            ss.pop("preview")
            st.rerun()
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
                  if hm["flex_mw_needed_for_permit"] else "homes alone can't reach the permit line" if over
                  else "today's program") + f" · {hm['source']}")

    if last and last.get("compare"):
        cmp = last["compare"]
        st.markdown(f"**What changed with {cmp['what_if']}**" + ("  ·  verdict flipped" if cmp["verdict_changed"] else ""))
        st.dataframe(pd.DataFrame(cmp["rows"]).astype({"was": str, "now": str}), hide_index=True, use_container_width=True)

    picked = (last or {}).get("charts") or [{"type": "worst_week"}]
    for spec in picked[:2]:
        show_chart({**spec, "site_id": sid, "what_if": spec.get("what_if") or (preview or {}).get("what_if")})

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

# ---- left: the analyst -------------------------------------------------------------------------------------------
with chat_col:
    st.markdown("**Ask the analyst**: it can also change settings, preview scenarios, switch sites, save cases and look things up.")
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    asked = ss.setdefault("asked", 0)
    if not has_key:
        st.info("The analyst needs ANTHROPIC_API_KEY (shell, .env, or host secrets). The canvas works without it.")
    elif PUBLIC:
        st.caption(f"{max(MAX_QUESTIONS - asked, 0)} of {MAX_QUESTIONS} questions left in this session.")
        if asked >= MAX_QUESTIONS:
            has_key = False
            st.info("You've used this session's questions. Reload the page to start again.")
    with st.container(height=520):
        for i, turn in enumerate(log):
            with st.chat_message(turn["role"]):
                if turn["role"] == "user":
                    st.markdown(turn["content"])
                    continue
                m = turn["memo"]
                st.markdown(f"**{m['headline']}**")
                st.markdown(m["answer"])
                if m.get("metrics"):                            # compact cards: one line each, readable in a narrow column
                    st.markdown("  \n".join(f"**{c['value']:,} {c['unit']}** · {c['label']}" for c in m["metrics"][:4]))
                for j, p in enumerate(m.get("proposals", [])):
                    done = p.get("approved")
                    st.caption(p.get("note", ""))
                    if st.button(f"Approve: save {p['name']} = {p['value']}" + (" (saved)" if done else ""), key=f"ok-{sid}-{i}-{j}", disabled=bool(done)):
                        sites.set_input(p["site_id"], p["name"], p["value"], p.get("note", ""), by=p.get("by", "chat"))
                        p["approved"] = True
                        sites.save_chat(sid, log)
                        refresh_inputs(p["site_id"])
                        st.rerun()
                if m.get("needs_human"):
                    st.warning("Flagged for a person: " + (" ".join(m.get("critic_flags", [])) or "outside what the tools cover, or uncertain"))
                if m.get("follow_up"):
                    st.caption(f"Next: {m['follow_up']}")
                with st.expander(f"How it got there ({m.get('seconds', '?')}s)"):
                    for s in m.get("steps", []):
                        st.markdown(f"- {s['said']}" + (f" (error: {s['error']})" if s.get("error") else ""))
    starters = ["Should we take this flexible connection?", "What if the utility's limit is 100 MW lower?",
                "I'm new: 300 MW near Richmond, Virginia. Set it up and find what you can."]
    picked_q = None
    if not log and has_key:
        for q in starters:
            if st.button(q, use_container_width=True):
                picked_q = q
    q = st.chat_input("Ask, change a setting, preview a scenario, or describe a new site") or picked_q
    if q and has_key:
        ss["asked"] = asked + 1
        with st.spinner("Working through it..."):
            history = [{"role": t_["role"], "content": t_["content"] if t_["role"] == "user" else f"{t_['memo']['headline']} {t_['memo']['answer']}"}
                       for t_ in log[-6:]]
            memo = agent.run(q, site_id=sid, history=history)
        log += [{"role": "user", "content": q}, {"role": "assistant", "memo": memo}]
        sites.save_chat(sid, log)
        refresh_inputs(sid)                                    # the analyst may have changed settings
        for action in memo.get("ui_actions", []):              # the analyst drives the page
            if action.get("switch_site"):
                ss["pending_site"] = action["switch_site"]
                new_log = chats.setdefault(action["switch_site"], sites.load_chat(action["switch_site"]))
                if not new_log:                                # carry the exchange into the new site's chat
                    new_log += log[-2:]
                    sites.save_chat(action["switch_site"], new_log)
            if action.get("preview"):
                ss["preview"] = action["preview"]
        st.rerun()
