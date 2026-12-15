"""
Ask - the analyst at full width. The same conversation that sits beside every other page.
"""
import streamlit as st

from views import common


def render():
    st.caption("Every step under an answer is tagged: from the brief's own code, a named metric, or a one-off lookup. "
               "Changes it proposes wait for your Accept; charts it pins appear in the brief.")
    if common.sdk_available():                                         # only where the Agent SDK is installed
        pick = st.segmented_control("Runtime", ["Direct loop", "Claude Agent SDK"], key="runtime_pick",
                                    default="Claude Agent SDK" if common.runtime() == "sdk" else "Direct loop")
        st.session_state.runtime = "sdk" if pick == "Claude Agent SDK" else "loop"
        st.caption("Same tools, same rulebook, same number check on both. The Agent SDK adds hooks at the tool boundary, a saved "
                   "session per site, and four researchers that work in parallel (try `/research`). Type `/help` for commands.")
    common.chat("ask", height=640)
