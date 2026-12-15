"""
app.py - the product page. Run:  .venv/bin/streamlit run app.py

Left:  pick or create a site; simple inputs first, advanced behind an expander. Each input shows where its value
       comes from (you / default / zone data); a change is saved to the site profile.
Main:  the recommendation and five numbers, then the analyst chat (answers come with metric cards and charts),
       and tabs for when cuts happen, what matters most, assumptions, and all sites.
"""
import os
import re
import shutil
import tempfile

import pandas as pd
import streamlit as st

from flexconnect import agent, charts, data, inputs, sites, tools

st.set_page_config(page_title="Flexible connection analyst", layout="wide")

# Public mode (PUBLIC_MODE=1, set as a secret on the host): every visitor gets a private copy of the example
# sites, so nobody's edits reach anyone else, and questions to the agent are capped per visitor.
PUBLIC = os.environ.get("PUBLIC_MODE") == "1"
MAX_QUESTIONS = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15"))
if PUBLIC:
    if "sandbox" not in st.session_state:
        st.session_state["sandbox"] = tempfile.mkdtemp(prefix="flex-sites-")
        shutil.copytree(sites.SITES_DIR, st.session_state["sandbox"], dirs_exist_ok=True)
    sites.use_dir(st.session_state["sandbox"])
SOURCE_TAG = {"you": "set by you", "default": "default", "zone data": "default from zone data", "what-if": "what-if"}
INTS = {"wait_years", "home_hours_per_day"}


def chart(spec):
    title, fig = charts.render(spec)
    if fig is None:
        st.warning(title)
    else:
        st.caption(title)
        st.plotly_chart(fig, use_container_width=True)


def money(x):
    return f"${x / 1e9:,.2f}B" if x >= 1e9 else f"${x / 1e6:,.1f}M"


def save_input(sid, name, key):
    v = st.session_state[key]
    if name == "backup_hour_cap" and v == 0:
        v = None                                           # 0 in the box = no cap
    elif name in INTS:
        v = int(v)
    err = inputs.validate(name, v)
    if err:
        st.session_state["input_error"] = err
    else:
        sites.set_input(sid, name, v, "set in the app")


def input_widget(sid, row):
    name, key = row["input"], f"{sid}:{row['input']}"
    tag = SOURCE_TAG[row["source"]] + (f": {row['note']}" if row.get("note") else "")
    label = f"{row['label']} ({row['unit']})" if row["unit"] else row["label"]
    if name == "homes_rule":
        st.selectbox(label, list(inputs.BY_NAME[name].choices), index=list(inputs.BY_NAME[name].choices).index(row["value"]),
                     key=key, help=row["why"], on_change=save_input, args=(sid, name, key))
    elif name == "weather_years":
        st.multiselect(label, list(data.YEARS), default=row["value"], key=key, help=row["why"], on_change=save_input, args=(sid, name, key))
    else:
        value = 0 if row["value"] is None else row["value"]
        st.number_input(label, value=int(value) if name in INTS else float(value), key=key, help=row["why"],
                        on_change=save_input, args=(sid, name, key))
    st.caption(tag)


# ---- sidebar: site + inputs -----------------------------------------------------------------------------
all_sites = sites.list_sites()
names = {s["site_id"]: f"{s['name']} ({s['developer']})" for s in all_sites}
with st.sidebar:
    st.header("Site")
    if st.session_state.get("site") not in names:
        st.session_state["site"] = next(iter(names), None)
    sid = st.selectbox("Site", list(names), format_func=names.get, key="site")
    with st.expander("New site"):
        with st.form("new_site", clear_on_submit=True):
            new_name = st.text_input("Site name")
            developer = st.text_input("Developer")
            cat = data.zone_catalog()
            zone = st.selectbox("Grid zone", list(cat.zone), format_func=lambda z: f"{data.ZONE_NAMES.get(z, z)} [{z}]",
                                index=list(cat.zone).index("PJM-DOM"))
            mw = st.number_input("Data center size (MW)", 10.0, 5000.0, 200.0, 10.0)
            if st.form_submit_button("Create site") and new_name:
                new_id = re.sub(r"[^a-z0-9]+", "-", new_name.lower()).strip("-")[:40] or "site"
                made = tools.create_site(new_id, new_name, developer or "unnamed", zone, mw)
                if "error" in made:
                    st.error(made["error"])
                else:
                    st.session_state["site"] = new_id
                    st.rerun()
    if sid:
        info = tools.get_site(sid)
        st.header("Inputs")
        if st.session_state.get("input_error"):
            st.error(st.session_state.pop("input_error"))
        for row in [r for r in info["inputs"] if r["level"] == "simple"]:
            input_widget(sid, row)
        with st.expander("Advanced inputs"):
            for row in [r for r in info["inputs"] if r["level"] == "advanced"]:
                input_widget(sid, row)
            st.caption(f"Home flex profile: {info['home_flex_source']}")
            up = st.file_uploader("Upload home flex CSV (month, hour, hvac_mw, ev_mw, wh_mw)", type="csv")
            if up is not None and st.button("Use this profile"):
                try:
                    sites.attach_home_flex(sid, up.getvalue())
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        if st.button("Reset all inputs to defaults"):
            for row in info["inputs"]:
                sites.set_input(sid, row["input"], None)
            for k in [k for k in st.session_state if k.startswith(f"{sid}:")]:
                del st.session_state[k]
            st.rerun()

if not sid:
    st.info("Create a site in the sidebar to start.")
    st.stop()

# ---- headline -----------------------------------------------------------------------------------------------
a = tools.analyze(sid)
if "error" in a:
    st.error(a["error"])
    st.stop()
fw, c, h, left, cov = a["flex_vs_wait"], a["cuts"], a["homes"], a["left_for_site"], a["cheapest_cover"]
site = info["site"]
st.title(site["name"])
st.caption(f"{site['developer']} · {a['zone_name']} [{a['zone']}] · limit {a['limit_mw']:,.0f} MW, so the site cuts when zone load is above "
           f"{a['site_cuts_when_zone_above_mw']:,.0f} MW · zone load is real (EIA-930); home flex: {info['home_flex_source']}")
(st.success if fw["verdict"].startswith("take") else st.warning)(
    f"**Recommendation: {fw['verdict']}.** Expected cost {money(fw['flex_cost_per_yr'])} a year (bad year {money(fw['flex_cost_p90_per_yr'])}), "
    f"{money(fw['flex_cost_total'])} over {fw['wait_years']} years, against {money(fw['wait_cost_total'])} of margin lost by waiting.")
k = st.columns(5)
k[0].metric("Cuts per year", f"{c['hours_per_yr']} h")
k[0].caption(f"{c['mwh_per_yr']:,} MWh over {c['days_per_yr']} days")
k[1].metric("Homes cover", f"{h['share_of_cuts_pct']}%")
k[1].caption(f"{h['mwh_per_yr']:,} MWh, {h['hours_per_yr']} h")
k[2].metric("Left for the site", f"{left['mwh_per_yr']:,} MWh")
k[2].caption(f"{left['hours_per_yr']} h, up to {left['max_mw']} MW")
k[3].metric("Cheapest cover", money(cov["cost_per_yr"]) + "/yr")
k[3].caption(cov["option"])
k[4].metric(f"Flex vs waiting ({fw['wait_years']} yrs)", money(fw["flex_cost_total"]))
k[4].caption(f"vs {money(fw['wait_cost_total'])}")
for f in a["flags"] + ([f"Still defaults: {', '.join(a['defaults_in_use'])}. Confirm them in the sidebar."] if a["defaults_in_use"] else []):
    st.info(f)

tabs = st.tabs(["Ask the analyst", "When cuts happen", "What matters most", "Assumptions", "All sites"])

# ---- tab 1: the agent ------------------------------------------------------------------------------------------
with tabs[0]:
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if not has_key:
        st.info("Set ANTHROPIC_API_KEY (shell or .env) to talk to the analyst. The rest of the page works without it.")
    asked = st.session_state.setdefault("asked", 0)
    if PUBLIC:
        st.caption(f"Demo: your sites and changes stay in your browser session. {max(MAX_QUESTIONS - asked, 0)} of {MAX_QUESTIONS} questions left.")
        if asked >= MAX_QUESTIONS:
            has_key = False
            st.info("You've used this session's questions. Reload the page to start a new session.")
    chats = st.session_state.setdefault("chats", {})
    log = chats.setdefault(sid, [])
    for turn in log:
        with st.chat_message(turn["role"]):
            st.markdown(turn["content"])
            r = turn.get("result")
            if r:
                if r["metrics"]:
                    cols = st.columns(len(r["metrics"]))
                    for col, m in zip(cols, r["metrics"]):
                        col.metric(m["label"], f"{m['value']:,} {m['unit']}")
                for spec in r["charts"][:2]:
                    chart(spec)
                if r.get("needs_human"):
                    st.warning("Flagged for a person: " + ("a number was not found in any tool result" if r.get("ungrounded_numbers") else "outside what the tools cover, or uncertain"))
                if r.get("follow_up"):
                    st.caption(f"Next you could ask: {r['follow_up']}")
                with st.expander("How the analyst got this"):
                    st.json(r["steps"])
    starters = ["How often would we be cut, and what does it cost compared with waiting?",
                "Which of our assumptions matters most?", "What if the utility's limit is 100 MW lower?"]
    picked = None
    if not log and has_key:
        cols = st.columns(3)
        for col, q in zip(cols, starters):
            if col.button(q):
                picked = q
    q = st.chat_input("Ask about this site, or describe a new one") or picked
    if q and has_key:
        st.session_state["asked"] = asked + 1
        with st.spinner("Working through it..."):
            history = [{"role": t["role"], "content": t["content"]} for t in log[-6:]]
            r = agent.run(q, site_id=sid, history=history)
        log += [{"role": "user", "content": q}, {"role": "assistant", "content": r["answer"], "result": r}]
        st.rerun()

# ---- tab 2: when ---------------------------------------------------------------------------------------------
with tabs[1]:
    l, r = st.columns(2)
    with l:
        chart({"type": "cuts_by_month", "site_id": sid})
    with r:
        chart({"type": "cuts_by_hour", "site_id": sid})
    days = tools.cut_days(sid, 2025, top=30)
    if days.get("days"):
        pick = st.selectbox("A day up close (2025 weather, worst first)", [f"{d['date']}  ({d['hours']} h, {d['mwh']:,} MWh)" for d in days["days"]])
        chart({"type": "day", "site_id": sid, "date": pick.split()[0]})

# ---- tab 3: what matters --------------------------------------------------------------------------------------
with tabs[2]:
    s = tools.sensitivity(sid)
    st.write(f"**Confirm first: {s['most_important']}.** " + ("The recommendation holds under every test below." if s["verdict_robust"]
                                                              else "Some tests change the recommendation; see the table."))
    chart({"type": "sensitivity", "site_id": sid})
    st.dataframe(pd.DataFrame(s["ranked"]).astype({"low": str, "high": str})[["label", "source", "low", "high", "flex_cost_total_low", "flex_cost_total_high", "verdict_changes"]],
                 hide_index=True, use_container_width=True)
    chart({"type": "outlook", "site_id": sid})

# ---- tab 4: assumptions -------------------------------------------------------------------------------------------
with tabs[3]:
    st.dataframe(pd.DataFrame(info["inputs"]).astype({"value": str})[["label", "value", "unit", "source", "level", "why"]], hide_index=True, use_container_width=True)
    st.write("Data checks on the zone's real load:", a["data_issues"] or "none")

# ---- tab 5: all sites ----------------------------------------------------------------------------------------------
with tabs[4]:
    chart({"type": "compare"})
    st.dataframe(pd.DataFrame(tools.compare_sites()["sites"]), hide_index=True, use_container_width=True)
