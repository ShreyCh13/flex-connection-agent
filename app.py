"""
app.py - the front door. Run:  .venv/bin/streamlit run app.py

Sets up the keys and the database, makes the first two projects, and lists the pages (in app/).
"""
import importlib
import os
import sys
import time
from pathlib import Path

import streamlit as st

# A host that keeps old code in memory after a git pull (Streamlit Cloud) gets the new code here, in dependency order.
for name in ("data", "data.dictionary", "data.database", "data.fetchers", "data.engine", "data.projects",
             "agents.calls", "agents.prompts", "agents.lessons", "agents.research", "agents.recheck", "agents.tools",
             "agents.analyst", "app.widgets", "app.data_panel"):
    mod = sys.modules.get(name)
    if mod and getattr(mod, "_loaded_at", 0) < Path(mod.__file__).stat().st_mtime:
        importlib.reload(mod)
        mod._loaded_at = time.time()

from agents import calls  # noqa: E402
from data import database, projects  # noqa: E402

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
            "[data-testid='stLayoutWrapper']:has(> .st-key-dock){position:sticky;top:3.5rem}"
            "</style>", unsafe_allow_html=True)

page = st.navigation([
    st.Page("app/projects.py", title="Projects", icon=":material/dashboard:", default=True),
    st.Page("app/project.py", title="Project", icon=":material/insights:", url_path="project"),
    st.Page("app/new_project.py", title="New project", icon=":material/add_circle:", url_path="new"),
    st.Page("app/ask.py", title="Ask", icon=":material/forum:", url_path="ask"),
    st.Page("app/behind_the_scenes.py", title="Behind the scenes", icon=":material/fact_check:", url_path="behind"),
])
st.sidebar.caption(f"Memory: {database.kind()}" + ("" if st.session_state.has_key else
                                                    " · the analyst is off (no API key, or this visit's questions are used up)"))
page.run()
