"""
app.py - the front door. Run:  .venv/bin/streamlit run app.py

Sets up the keys and the database, makes the first two projects, and lists the pages (in screens/).
"""
import importlib
import os
import sys
import time
from pathlib import Path

import streamlit as st

# A host that keeps old code in memory after a git pull (Streamlit Cloud) gets the new code here, in dependency order.
for name in ("engine", "engine.dictionary", "engine.database", "engine.fetchers", "engine.calculate", "engine.parser", "engine.projects",
             "agents.calls", "agents.prompts", "agents.lessons", "agents.research", "agents.recheck", "agents.tools",
             "agents.analyst", "screens.widgets", "screens.data_panel"):
    mod = sys.modules.get(name)
    if mod and getattr(mod, "_loaded_at", 0) < Path(mod.__file__).stat().st_mtime:
        importlib.reload(mod)
        mod._loaded_at = time.time()

from agents import calls  # noqa: E402
from engine import database, projects  # noqa: E402
from screens import widgets  # noqa: E402

st.set_page_config(page_title="Flexible connection analyst", page_icon=":material/bolt:", layout="wide")

# Keys: the host's secrets, else the shell or .env. DATABASE_URL (Postgres) makes memory last; without it, SQLite.
try:
    for k in ("ANTHROPIC_API_KEY", "DATABASE_URL", "PUBLIC_MODE", "MAX_QUESTIONS_PER_VISITOR"):
        if k in st.secrets and not os.environ.get(k):
            os.environ[k] = str(st.secrets[k])
except Exception:                                       # no secrets file locally
    pass
st.session_state.setdefault("asked", 0)                # a public demo runs on one key: cap each visitor
cap = int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "15")) if os.environ.get("PUBLIC_MODE") == "1" else 10**9
st.session_state.has_key = bool(calls.load_key()) and st.session_state.asked < cap


@st.cache_resource(show_spinner="Setting up the first projects (fetching 51 years of weather)…")
def first_projects():
    projects.seed()                                     # Pepco (the case) and Dallas, if the database is empty
    return True


first_projects()
st.markdown("<style>[data-testid='stMetricValue']{font-size:1.6rem} [data-testid='stCaptionContainer']{color:#64748B}"
            "[data-testid='stLayoutWrapper']:has(> .st-key-dock),[data-testid='stLayoutWrapper']:has(> .st-key-side)"
            "{position:sticky;top:3.5rem}"
            ".working{position:fixed;right:1.5rem;bottom:4.5rem;z-index:10000;background:#0F172A;color:#F8FAFC;"
            "padding:.6rem .9rem;border-radius:10px;font-size:.85rem;max-width:340px;box-shadow:0 6px 20px #0003}"
            ".working .dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#2DD4BF;margin-right:6px;"
            "animation:pulse 1s infinite} @keyframes pulse{50%{opacity:.25}}"
            "</style>", unsafe_allow_html=True)
done, when = st.session_state.pop("done", (None, 0))   # an action finished just before the page redrew
if done and time.time() - when < 3:
    st.toast(done, icon=":material/check_circle:")

page = st.navigation([
    st.Page("screens/projects.py", title="Projects", icon=":material/dashboard:", default=True),
    st.Page("screens/project.py", title="Project", icon=":material/insights:", url_path="project"),
    st.Page("screens/new_project.py", title="New project", icon=":material/add_circle:", url_path="new"),
    st.Page("screens/ask.py", title="Ask", icon=":material/forum:", url_path="ask"),
    st.Page("screens/behind_the_scenes.py", title="Behind the scenes", icon=":material/fact_check:", url_path="behind"),
])
st.sidebar.caption(f"Memory: {database.kind()}" + ("" if st.session_state.has_key else
                                                    " · the analyst is off (no API key, or this visit's questions are used up)"))
if st.session_state.get("panel") and page.title != "Ask":     # the analyst, docked on the right while open
    main, side = st.columns([2.3, 1], gap="medium")
    with main:
        page.run()
    with side, st.container(key="side", border=True):
        widgets.side_panel()
else:
    page.run()
