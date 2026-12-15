"""
app.py - the screen. Run:  .venv/bin/streamlit run app.py

Main    the chat: ask anything, drop in files (CSV, Excel, Parquet, JSON); answers carry their charts and the steps
        behind them.
Sidebar the tables in this session, the case at a glance, and the assumptions (editable; the chat can change them too).
"""
import importlib
import json
import os
import sys
import time
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

for _m in ("data", "model", "analysis", "workspace", "tools", "agent"):    # Streamlit Cloud keeps old modules after a pull
    _mod = sys.modules.get(f"flexconnect.{_m}")
    if _mod and getattr(_mod, "_loaded_at", 0) < Path(_mod.__file__).stat().st_mtime:
        importlib.reload(_mod)
        _mod._loaded_at = time.time()

from flexconnect import agent, analysis, data, model, tools  # noqa: E402

st.set_page_config(page_title="Flexible connection analyst", layout="wide")
try:
    for _k in ("ANTHROPIC_API_KEY", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:                                    # no secrets file locally: use the shell or .env
    pass
if not os.environ.get("ANTHROPIC_API_KEY") and (data.ROOT / ".env").exists():
    os.environ["ANTHROPIC_API_KEY"] = (data.ROOT / ".env").read_text().split("ANTHROPIC_API_KEY=", 1)[-1].split()[0]
KEY = agent.clean_key(os.environ.get("ANTHROPIC_API_KEY"))
PUBLIC, CAP = os.environ.get("PUBLIC_MODE") == "1", int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15"))
SAMPLE = data.ROOT / "samples" / "ercot_dfw_2024_load_kw_central.csv"
FILE_TYPES = ["csv", "txt", "xlsx", "xls", "parquet", "json"]

ss = st.session_state
ss.setdefault("session", tools.Session())
ss.setdefault("chat", [])                            # {"role", "content", "charts", "steps", "seconds"}
ss.setdefault("asked", 0)
S = ss.session

INPUTS = {   # name: (label, step, shown without "all")
    "Site and offer": {"dc_mw": ("Site size (MW)", 10, 1), "limit_mw": ("Zone limit (MW)", 10, 1), "wait_years": ("Upgrade wait (years)", 1, 1)},
    "Weather and growth": {"temp_shift_f": ("Every hour hotter by (°F)", 0.5, 1), "growth_pct": ("Zone load growth (%/yr)", 0.5, 1)},
    "Homes": {"home_cap_mw": ("Program at its best hour (MW)", 5, 1), "home_hours_per_day": ("Hours per day", 1, 1),
              "home_cost": ("Cost ($/MWh)", 10, 1), "forecast_error_pct": ("Day-ahead forecast error (%)", 0.5, 0),
              "res_share_pct": ("Homes' share of zone load (%)", 1, 0), "hvac_turn_down_pct": ("AC turn-down (%)", 5, 0)},
    "Costs": {"backup_cost": ("Onsite backup ($/MWh)", 10, 1), "pause_cost": ("Pausing compute ($/MWh)", 10, 1),
              "gas_usd_mmbtu": ("Price backup off gas ($/MMBtu)", 0.5, 0), "backup_mw": ("Backup capacity (MW)", 10, 0)},
    "Money": {"margin_usd_mwh": ("Margin ($/MWh run)", 10, 1), "discount_rate_pct": ("Discount rate (%)", 0.5, 1),
              "capex_usd_per_mw": ("Capex ($/MW)", 500_000, 0), "life_years": ("Project life (years)", 1, 0)},
}


def sync_inputs():
    a = S.a()
    for group in INPUTS.values():
        for name in group:
            ss[f"in_{name}"] = None if a[name] is None else float(a[name])


if "pending_set" in ss:                              # the chat changed assumptions: apply before widgets are drawn
    S.current = ss.pop("pending_set")
    sync_inputs()
if "in_dc_mw" not in ss:
    sync_inputs()


def on_edit(name):
    value, case = ss[f"in_{name}"], model.assumptions(**{k: v for k, v in S.current.items() if k != name})[name]
    S.current = {k: v for k, v in S.current.items() if k != name}
    if value is not None and (case is None or float(value) != float(case)):
        S.current[name] = value


def money(x):
    return f"${x / 1e9:,.2f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.2f}M" if abs(x) >= 1e6 else f"${x:,.0f}"


def draw(c, key):
    fig = go.Figure()
    for y in c["y"]:
        (fig.add_bar if c["kind"] == "bar" else fig.add_scatter)(x=c["data"][c["x"]], y=c["data"][y], name=y)
    fig.update_layout(title=dict(text=c["title"], font_size=14), height=320, margin=dict(l=0, r=0, t=40, b=0),
                      legend=dict(orientation="h", y=-0.2), dragmode=False,
                      colorway=["#4c78a8", "#72b7b2", "#9d755d", "#b279a2", "#bab0ac", "#54a24b"])
    st.plotly_chart(fig, width="stretch", key=key, config={"displayModeBar": False})


# ---- sidebar -------------------------------------------------------------------------------------------------------------
a = S.a()
with st.sidebar:
    st.markdown("### The case at a glance")
    st.caption(f"{data.ZONE_NAME} · {a['dc_mw']:g} MW site · limit {a['limit_mw']:,.0f} MW · one year of the wait")
    summ = analysis.summarize(model.case(a), a)
    for y, v in summ["per_weather_year"].items():
        st.markdown(f"**{y}** · cut {v['cuts']['hours']} h · homes {v['homes']['mwh_covered']:,} MWh · left "
                    f"{v['left_for_site']['mwh']:,} MWh · {money(v['cost_usd']['total'])}/yr")
    st.caption(f"Waiting gives up {money(summ['waiting']['margin_lost_per_year_usd'])} of margin a year.")

    st.markdown("### Tables")
    for t in S.ws.tables(a):
        st.caption(f"`{t['table']}` · {t['source']} · {t['rows']:,} rows")
    if st.button("Load a sample upload (ERCOT Dallas–Fort Worth, 2024)", disabled=not SAMPLE.exists()):
        S.ws.add_file(SAMPLE.name, SAMPLE.read_bytes())
        ss.queued = f"I uploaded {SAMPLE.name}. What's in it, and how would a 200 MW site fare on that load?"
        st.rerun()

    with st.expander("Assumptions" + (f" · {len(S.current)} changed" if S.current else "")):
        every = st.toggle("Show all", key="all_inputs")
        for group, items in INPUTS.items():
            st.markdown(f"**{group}**")
            for name, (label, step, basic) in items.items():
                if basic or every or name in S.current:
                    st.number_input(label + (" · changed" if name in S.current else ""), step=float(step),
                                    key=f"in_{name}", on_change=on_edit, args=(name,))
        if S.current and st.button("Back to the case's values"):
            ss.pending_set = {}
            st.rerun()
    if ss.chat and st.button("New chat"):
        ss.chat = []
        st.rerun()

# ---- the chat ------------------------------------------------------------------------------------------------------------
st.markdown("#### Flexible connection analyst")
st.caption("Connect a data center now on a flexible connection, or wait for the grid upgrade? Ask anything, or drop "
           "in your own data. Real: zone load (EIA-930), temperature (NOAA), prices and the homes' share (EIA) · "
           "Modeled: home load by device · Simulated: what homes can turn down.")

if not ss.chat:
    st.markdown("**Start with a question**, or drop a file into the chat box below.")
    for i, q in enumerate(["If we take the flexible connection, how often would we be cut, how much can homes cover, "
                           "what's left for us, and what does it cost compared with waiting four years?",
                           "Why are some weather years so much worse than others?",
                           "What if summers run 3°F hotter than anything in this data?",
                           "Show me the worst day hour by hour as a chart.",
                           "What's it worth to connect now rather than wait?"]):
        if st.button(q, key=f"start{i}", disabled=not KEY):
            ss.queued = q
            st.rerun()

for i, m in enumerate(ss.chat):
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        for j, c in enumerate(m.get("charts", [])):
            draw(c, f"c{i}_{j}")
        if m.get("steps"):
            with st.expander(f"How it got there · {len(m['steps'])} steps · {m['seconds']}s"):
                for s in m["steps"]:
                    inp = s.get("input") or {}
                    detail = inp.get("sql") or json.dumps({k: v for k, v in inp.items() if k != "sql"}, default=str)
                    st.markdown(f"- `{s['tool']}` {detail[:300]}" + (f"  \n  error: {s['error'][:200]}" if s.get("error") else ""))

if not KEY:
    st.info("The analyst needs an Anthropic API key (ANTHROPIC_API_KEY in the shell, .env, or the host's secrets). "
            "The sidebar works without it.")
if PUBLIC and ss.asked >= CAP:
    st.caption(f"This public demo allows {CAP} questions per visitor.")
prompt = st.chat_input("Ask anything, or attach a file", accept_file="multiple", file_type=FILE_TYPES,
                       disabled=not KEY or (PUBLIC and ss.asked >= CAP))
question = ss.pop("queued", None)
if prompt:
    added = []
    for f in prompt.files:
        try:
            added += [p["table"] for p in S.ws.add_file(f.name, f.getvalue())]
        except Exception as e:
            st.error(f"Couldn't read {f.name}: {e}")
    question = prompt.text or (f"I uploaded {', '.join(f.name for f in prompt.files)}. What's in it and what can you "
                               "do with it?" if added else None)
    if added:
        question = f"[New tables from the upload: {', '.join(added)}]\n\n{question}"
if question:
    shown = question.split("\n\n", 1)[-1] if question.startswith("[New tables") else question
    ss.chat.append({"role": "user", "content": shown})
    with st.chat_message("user"):
        st.markdown(shown)
    with st.chat_message("assistant"), st.spinner("Working it out from the data…"):
        S.ui = []
        try:
            r = agent.run(question, S, history=[{"role": m["role"], "content": m["content"]} for m in ss.chat[:-1]][-8:])
        except Exception as e:
            r = {"answer": f"Something went wrong: {type(e).__name__}: {e}", "steps": [], "seconds": 0}
    ss.asked += 1
    ss.chat.append({"role": "assistant", "content": r["answer"] or "(no answer)", "steps": r["steps"], "seconds": r["seconds"],
                    "charts": [u["chart"] for u in S.ui if "chart" in u]})
    if any("set" in u for u in S.ui):
        ss.pending_set = S.current
    st.rerun()
