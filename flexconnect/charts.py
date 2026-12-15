"""
charts.py - the four charts the agent can put on the canvas. Each is drawn from a tool result, so the picture
and the numbers always agree. The agent picks by type (generative UI from a fixed block library).
"""
import pandas as pd
import plotly.graph_objects as go

from . import tools

CHART_TYPES = {
    "worst_week": "The hardest week: zone load against the cut line, and how each cut hour is covered",
    "homes_curve": "What homes buy: backup hours (typical and worst year) as enrolled home flex grows, against the permit line",
    "cuts_by_month": "When cuts happen: MWh by month, split into homes / backup / pause",
    "day": "One day hour by hour: zone load against the cut line, with homes / backup / pause MW (needs date)",
}
COLORS = {"homes": "#2e9e6b", "backup": "#e0a030", "pause": "#d0453a", "zone": "#3b6fb6", "line": "#8a8f98"}
LAYOUT = dict(height=300, margin=dict(t=30, b=10, l=10, r=10), legend=dict(orientation="h", y=1.15, traceorder="normal"))


def _cover_bars(fig, x, df, yaxis="y2"):
    for name, col, c in [("Homes", "homes_mw", "homes"), ("Backup", "backup_mw", "backup"), ("Pause", "pause_mw", "pause")]:
        fig.add_bar(name=name, x=x, y=df[col], marker_color=COLORS[c], yaxis=yaxis)


def render(spec):
    """spec = {"type", "site_id", optional "date", "what_if"}. Returns (caption, figure) or (error, None)."""
    kind, sid, wi = spec.get("type"), spec.get("site_id"), spec.get("what_if")
    if kind not in CHART_TYPES:
        return f"unknown chart type '{kind}'", None
    if kind == "worst_week":
        w = tools.worst_week(sid, wi)
        if "error" in w:
            return w["error"], None
        df = pd.DataFrame(w["hours"])
        fig = go.Figure()
        _cover_bars(fig, df.time, df)
        fig.add_scatter(name="Zone load", x=df.time, y=df.zone_mw, line=dict(color=COLORS["zone"], width=2))
        fig.add_hline(y=w["cut_line_mw"], line_dash="dash", annotation_text="site cuts above this")
        fig.update_layout(barmode="stack", yaxis=dict(title="Zone load (MW)"), xaxis=dict(nticks=8),
                          yaxis2=dict(title="MW covered", overlaying="y", side="right", rangemode="tozero"), **LAYOUT)
        return f"Hardest week: {w['week_of']} ({w['weather_year']} weather)", fig
    if kind == "homes_curve":
        h = tools.homes_curve(sid)
        if "error" in h:
            return h["error"], None
        df = pd.DataFrame(h["rows"])
        fig = go.Figure([go.Scatter(name="Worst year", x=df.home_flex_mw, y=df.backup_hours_worst, mode="lines+markers", line=dict(color=COLORS["pause"])),
                         go.Scatter(name="Typical year", x=df.home_flex_mw, y=df.backup_hours_typical, mode="lines+markers", line=dict(color=COLORS["backup"]))])
        if h["permit_line"] is not None:
            fig.add_hline(y=h["permit_line"], line_dash="dot", annotation_text="permit line")
        fig.add_vline(x=h["today_mw"], line_dash="dot", line_color=COLORS["homes"], annotation_text="today")
        return "What homes buy: backup hours vs enrolled home flex", fig.update_layout(
            xaxis_title="Home flex at its best hour (MW)", yaxis_title="Backup hours a year", **LAYOUT)
    if kind == "cuts_by_month":
        b = tools.breakdown(sid, "month", wi)
        if "error" in b:
            return b["error"], None
        df = pd.DataFrame(b["rows"])
        fig = go.Figure([go.Bar(name="Homes", x=df.period, y=df.homes_mwh, marker_color=COLORS["homes"]),
                         go.Bar(name="Backup", x=df.period, y=df.backup_mwh, marker_color=COLORS["backup"]),
                         go.Bar(name="Pause", x=df.period, y=df.pause_mwh, marker_color=COLORS["pause"])])
        return "When cuts happen (typical year, MWh)", fig.update_layout(barmode="stack", yaxis_title="MWh", **LAYOUT)
    d = tools.day_detail(sid, spec.get("date", ""), wi)
    if "error" in d:
        return d["error"], None
    df = pd.DataFrame(d["hours"]).rename(columns={"site_cut_mw": "_"})
    fig = go.Figure()
    _cover_bars(fig, df.hour_ending_est, df)
    fig.add_scatter(name="Zone load", x=df.hour_ending_est, y=df.zone_mw, line=dict(color=COLORS["zone"], width=3))
    fig.add_hline(y=d["cut_line_mw"], line_dash="dash", annotation_text="site cuts above this")
    fig.update_layout(barmode="stack", xaxis_title="Hour ending (EST)", yaxis=dict(title="Zone load (MW)"),
                      yaxis2=dict(title="MW covered", overlaying="y", side="right", rangemode="tozero"), **LAYOUT)
    return f"{d['date']}: {d['cut_hours']} cut hours, day cost ${d['day_cost']:,}", fig
