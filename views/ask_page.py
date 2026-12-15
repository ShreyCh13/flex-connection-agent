"""
Ask - the analyst at full width. The same conversation that sits beside every other page.
"""
import streamlit as st

from views import common


def render():
    st.caption("Ask anything about this site: what a number means, how it was worked out, where the data came from, what happens if "
               "something changes. Anything it suggests waits for your Accept, and charts it draws are added to the brief.")
    if common.sdk_available():                                         # only where the Agent SDK is installed
        with st.expander("How the analyst runs (for the technically minded)"):
            pick = st.segmented_control("Runtime", ["Direct loop", "Claude Agent SDK"], key="runtime_pick",
                                        default="Claude Agent SDK" if common.runtime() == "sdk" else "Direct loop")
            st.session_state.runtime = "sdk" if pick == "Claude Agent SDK" else "loop"
            st.caption("Same tools, same rulebook, same number check on both. The Agent SDK adds a rule checked before every tool call, a "
                       "saved conversation per site, and four researchers that work at the same time (try `/research`). `/help` lists commands.")
    common.chat("ask", height=640)
