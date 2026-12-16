"""Ask: the analyst on a full page, about one project or all of them. Conversations are kept per project."""
import streamlit as st

from screens import widgets
from engine import database

ps = database.projects()
opts = [""] + [p["id"] for p in ps]
names = {"": "All projects", **{p["id"]: p["name"] for p in ps}}
c1, c2, c3 = st.columns([3, 2, 1], vertical_alignment="bottom")
c1.markdown("## Ask the analyst")
cur = st.session_state.get("pid", "")
pid = c2.selectbox("About", opts, index=opts.index(cur) if cur in opts else 0, format_func=names.get)
if c3.button("Clear this chat"):
    database.clear_messages(pid)
    st.rerun()
if not database.messages(pid):
    st.markdown("Try: _How often is the Pepco site cut, and what does covering it cost against waiting?_ · "
                "_What if heat waves run 5°F hotter?_ · _Set up a 300 MW site near Houston._ · "
                "_Our utility says the limit is 5,600 MW — save that._ · _How is the homes' flexibility worked out?_")
widgets.chat(pid, "page")
