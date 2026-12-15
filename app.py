"""
app.py - the shell. Run:  .venv/bin/streamlit run app.py

Pages follow the developer's workflow, and the analyst is docked beside every one:
  Sites            every offer being looked at
  Set up           the intake: inputs with their sources, your own files, proposals waiting for you
  Brief            the standard output, built by code: the answer before anyone asks
  Ask              the analyst at full width
  Data and checks  sources, the cleaning record, the metric dictionary, every check, the tests
No verdicts anywhere: numbers per weather year and as ranges; the developer decides.
"""
import importlib
import os
import sys
import time
from pathlib import Path

import streamlit as st

# Streamlit Cloud reruns app.py after a git pull but keeps old copies of our modules in memory: reload changed ones.
for _name in ("flexconnect.data", "flexconnect.engine", "flexconnect.homes", "flexconnect.table", "flexconnect.metrics",
              "flexconnect.answer", "flexconnect.checks", "flexconnect.brief", "flexconnect.sites", "flexconnect.analyst",
              "views.common", "views.sites_page", "views.setup_page", "views.brief_page", "views.ask_page", "views.data_page"):
    _mod = sys.modules.get(_name)
    if _mod and getattr(_mod, "_loaded_at", 0) < Path(_mod.__file__).stat().st_mtime:
        importlib.reload(_mod)
        _mod._loaded_at = time.time()

st.set_page_config(page_title="Flexible connection analyst", layout="wide")

try:                                                   # Streamlit Cloud keeps the key in st.secrets
    for _k in ("ANTHROPIC_API_KEY", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:
    pass

from flexconnect import analyst, data  # noqa: E402
from views import ask_page, brief_page, common, data_page, setup_page, sites_page  # noqa: E402

ss = st.session_state
_raw_key = os.environ.get("ANTHROPIC_API_KEY")
ss.key_problem = bool(_raw_key) and analyst.clean_key(_raw_key) is None      # something is set, but it isn't a key
if _raw_key and not ss.key_problem:
    os.environ["ANTHROPIC_API_KEY"] = analyst.clean_key(_raw_key)             # drop stray quotes or a pasted "NAME = " part

common.start()
common.PAGES.update(
    sites=st.Page(sites_page.render, title="Sites", url_path="sites", icon=":material/apartment:"),
    setup=st.Page(setup_page.render, title="Set up", url_path="setup", icon=":material/tune:"),
    brief=st.Page(brief_page.render, title="Brief", url_path="brief", icon=":material/description:", default=True),
    ask=st.Page(ask_page.render, title="Ask", url_path="ask", icon=":material/chat:"),
    data=st.Page(data_page.render, title="Data and checks", url_path="data", icon=":material/fact_check:"))
page = st.navigation(list(common.PAGES.values()), position="top")

s, a = common.site(), common.assumptions()
head, pick = st.columns([3, 1])
head.markdown(f"#### {s['name']} · {data.ZONE_NAMES.get(s['zone'], s['zone'])} · {a['dc_mw']:g} MW · limit {a['limit_mw']:,.0f} MW")
names = {x["id"]: x["name"] for x in ss.all_sites}
chosen = pick.selectbox("Site", list(names), index=list(names).index(ss.site_id), format_func=names.get, label_visibility="collapsed")
if chosen != ss.site_id:
    ss.site_id = chosen
    st.rerun()

page.run()
