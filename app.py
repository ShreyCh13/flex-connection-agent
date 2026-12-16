"""
app.py - the app's front door. Run:  .venv/bin/streamlit run app.py

  Projects            every project as a card: cut hours, cost per year, NPV vs waiting, cuts by month
  New project         where and how big; then each input fetched, uploaded, researched or assumed
  Project             Answer · Weather and risk · Data and setup            (opened from a card)
  Ask                 the analyst on a full page; it also pops up from every page
  Behind the scenes   rechecks, evals, feedback, agent runs, fetch and research logs, lessons
"""
import importlib
import os
import sys
import time
from pathlib import Path

import streamlit as st

for _m in ("", ".schema", ".store", ".sources", ".engine", ".projects", ".recheck", ".tools", ".agent", ".ui"):
    _mod = sys.modules.get(f"flexconnect{_m}")             # a host that keeps old code in memory after a pull
    if _mod and getattr(_mod, "_loaded_at", 0) < Path(_mod.__file__).stat().st_mtime:
        importlib.reload(_mod)
        _mod._loaded_at = time.time()

from flexconnect import ROOT, agent, projects  # noqa: E402

st.set_page_config(page_title="Flexible connection analyst", page_icon=":material/bolt:", layout="wide")
try:
    for _k in ("ANTHROPIC_API_KEY", "DATABASE_URL", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:                                  # no secrets file locally: the shell or .env
    pass
if not os.environ.get("ANTHROPIC_API_KEY") and (ROOT / ".env").exists():
    os.environ["ANTHROPIC_API_KEY"] = (ROOT / ".env").read_text().split("ANTHROPIC_API_KEY=", 1)[-1].split()[0]
st.session_state.setdefault("asked", 0)                # a public demo runs on one key: cap each visitor
cap = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15")) if os.environ.get("PUBLIC_MODE") == "1" else 10**9
st.session_state.has_key = bool(agent.clean_key(os.environ.get("ANTHROPIC_API_KEY"))) and st.session_state.asked < cap


@st.cache_resource(show_spinner="Setting up the first projects (fetching 51 years of weather)…")
def _seed():
    projects.seed()
    return True


_seed()
st.markdown("""<style>
  [data-testid="stMetricValue"] {font-size: 1.6rem;}
  [data-testid="stCaptionContainer"] {color: #64748B;}
  h2 {padding-top: 0.2rem;}
</style>""", unsafe_allow_html=True)

pages = {
    "": [st.Page("views/projects.py", title="Projects", icon=":material/dashboard:", default=True),
         st.Page("views/project.py", title="Project", icon=":material/insights:", url_path="project"),
         st.Page("views/new_project.py", title="New project", icon=":material/add_circle:", url_path="new"),
         st.Page("views/ask.py", title="Ask", icon=":material/forum:", url_path="ask"),
         st.Page("views/behind.py", title="Behind the scenes", icon=":material/fact_check:", url_path="behind")],
}
nav = st.navigation(pages, position="sidebar")
with st.sidebar:
    from flexconnect import store
    st.caption(f"Memory: {store.kind()}" + ("" if st.session_state.has_key else
                                            " · the analyst is off (no API key, or this visit's questions are used up)"))
nav.run()
