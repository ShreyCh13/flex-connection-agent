"""
Ask - the analyst at full width. The same conversation that sits beside every other page.
"""
import streamlit as st

from views import common


def render():
    st.caption("Every step under an answer is tagged: from the brief's own code, a named metric, or a one-off lookup. "
               "Changes it proposes wait for your Accept; charts it pins appear in the brief.")
    common.chat("ask", height=640)
