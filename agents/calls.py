"""
calls.py - the one place that talks to Claude. Every agent goes through `ask_claude`.
"""
import json
import os
import re

import anthropic

from engine import ROOT

MODEL = "claude-opus-5-5"
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 4}    # Anthropic's server-side search


def clean_key(value):
    """Pull the API key out of whatever was pasted (quotes, the variable's name, spaces)."""
    m = re.search(r"sk-ant-[A-Za-z0-9_\-]+", value or "")
    return m.group(0) if m else None


def load_key():
    """The key from the shell, or from .env when running locally."""
    if not os.environ.get("ANTHROPIC_API_KEY") and (ROOT / ".env").exists():
        os.environ["ANTHROPIC_API_KEY"] = (ROOT / ".env").read_text().split("ANTHROPIC_API_KEY=", 1)[-1].split()[0]
    return clean_key(os.environ.get("ANTHROPIC_API_KEY"))


def client():
    """The app's own key, straight to Anthropic (a shell may carry a proxy or token meant for another tool)."""
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        os.environ.pop(name, None)
    return anthropic.Anthropic(api_key=load_key())


def ask_claude(llm, **kw):
    """One request. Medium effort; falls back to another server if one is busy."""
    return llm.beta.messages.create(model=MODEL, output_config={"effort": "medium"},
                                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)


def text_of(resp):
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def json_in(text):
    """The first JSON object or list in a reply, or None."""
    m = re.search(r"[\[{].*[\]}]", text, re.S)
    return json.loads(m.group(0)) if m else None
