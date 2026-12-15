"""
charts.py - the charts the agent can attach to an answer, drawn from the same tool outputs.
The agent picks a chart by type (and site, date or what-if); the app renders it. Same picture every time.
"""
import pandas as pd
import plotly.graph_objects as go

from . import tools

CHART_TYPES = {
    "cuts_by_month": "Cut MWh by month, split into homes / backup / pause",
    "cuts_by_hour": "Cut MWh by hour of day (EST), split into homes / backup / pause",
    "day": "One day hour by hour: zone load vs the cut line, with homes / backup / pause MW (needs date)",
    "outlook": "Cut hours per year of the wait, P50 and P90, against a 100 h permit line",
    "sensitivity": "Which input moves total flex cost most (tornado)",
    "cover_options": "Annual cost of each way to cover what is left",
    "compare": "Flex cost per year and cut hours across sites",
}
COLORS = {"homes": "#2e9e6b", "backup": "#e0a030", "pause": "#d0453a", "zone": "#3b6fb6", "neutral": "#8a8f98"}
LAYOUT = dict(height=320, margin=dict(t=30, b=10, l=10, r=10), legend=dict(orientation="h", y=1.12, traceorder="normal"))


def _stack(rows, x_title):
    df = pd.DataFrame(rows)
    fig = go.Figure([go.Bar(name="Homes", x=df.period, y=df.homes_mwh, marker_color=COLORS["homes"]),
                     go.Bar(name="Site: backup", x=df.period, y=df.backup_mwh, marker_color=COLORS["backup"]),
                     go.Bar(name="Site: pause", x=df.period, y=df.pause_mwh, marker_color=COLORS["pause"])])
    return fig.update_layout(barmode="stack", xaxis_title=x_title, yaxis_title="MWh per year", **LAYOUT)


def render(spec):
    """spec = {"type": one of CHART_TYPES, "site_id", optional "date", "what_if", "site_ids"}. Returns (title, figure) or (error, None)."""
    kind, sid, wi = spec.get("type"), spec.get("site_id"), spec.get("what_if")
    if kind not in CHART_TYPES:
        return f"unknown chart type '{kind}'", None
    if kind in ("cuts_by_month", "cuts_by_hour"):
        by = "month" if kind == "cuts_by_month" else "hour"
        b = tools.breakdown(sid, by, wi)
        return (b["error"], None) if "error" in b else (CHART_TYPES[kind], _stack(b["rows"], "Month" if by == "month" else "Hour ending (EST)"))
    if kind == "day":
        d = tools.day_detail(sid, spec.get("date", ""), wi)
        if "error" in d:
            return d["error"], None
        df = pd.DataFrame(d["hours"])
        fig = go.Figure()
        for name, col, c in [("Homes", "homes_mw", "homes"), ("Site: backup", "backup_mw", "backup"), ("Site: pause", "pause_mw", "pause")]:
            fig.add_bar(name=name, x=df.hour_ending_est, y=df[col], marker_color=COLORS[c], yaxis="y2")
        fig.add_scatter(name="Zone load", x=df.hour_ending_est, y=df.zone_mw, line=dict(color=COLORS["zone"], width=3))
        fig.add_hline(y=d["cut_line_mw"], line_dash="dash", annotation_text="site cuts above this")
        fig.update_layout(barmode="stack", xaxis_title="Hour ending (EST)", yaxis=dict(title="Zone load (MW)"),
                          yaxis2=dict(title="MW", overlaying="y", side="right", rangemode="tozero"), **LAYOUT)
        return f"{d['date']}: {d['cut_hours']} cut hours, day cost ${d['day_cost']:,}", fig
    if kind == "outlook":
        y = tools.yearly_outlook(sid, wi)
        if "error" in y:
            return y["error"], None
        df = pd.DataFrame(y["years"])
        fig = go.Figure([go.Bar(name="Cut hours (P50)", x=df.wait_year, y=df.cut_hours_p50, marker_color=COLORS["zone"]),
                         go.Scatter(name="Cut hours (P90)", x=df.wait_year, y=df.cut_hours_p90, line=dict(color=COLORS["pause"]))])
        fig.add_hline(y=100, line_dash="dot", annotation_text="typical 100 h diesel permit")
        return f"Cut hours by year of the wait ({y['growth_pct']}%/yr load growth)", fig.update_layout(xaxis_title="Wait year", yaxis_title="Hours", **LAYOUT)
    if kind == "sensitivity":
        s = tools.sensitivity(sid)
        if "error" in s:
            return s["error"], None
        df = pd.DataFrame(s["ranked"]).iloc[::-1]
        base = s["base_flex_cost_total"] / 1e6
        fig = go.Figure([go.Bar(name="Low", y=df.label, x=df.flex_cost_total_low / 1e6 - base, base=base, orientation="h", marker_color=COLORS["homes"]),
                         go.Bar(name="High", y=df.label, x=df.flex_cost_total_high / 1e6 - base, base=base, orientation="h", marker_color=COLORS["pause"])])
        fig.add_vline(x=base, line_dash="dot")
        return f"What moves the answer most: {s['metric']}, $M", fig.update_layout(barmode="overlay", xaxis_title="$M", **LAYOUT)
    if kind == "cover_options":
        c = tools.cover_options(sid, wi)
        if "error" in c:
            return c["error"], None
        names = list(c["options"])
        fig = go.Figure(go.Bar(x=[c["options"][n]["cost_per_yr"] / 1e6 for n in names], y=names, orientation="h",
                               marker_color=[COLORS["homes"] if n == c["cheapest"] else COLORS["neutral"] for n in names]))
        return "Annual cost of each way to cover what is left, $M", fig.update_layout(xaxis_title="$M per year", **LAYOUT)
    c = tools.compare_sites(spec.get("site_ids"))
    if "error" in c:
        return c["error"], None
    df = pd.DataFrame(c["sites"])
    fig = go.Figure([go.Bar(name="Flex cost per year ($M)", x=df.site, y=df.flex_cost_per_yr / 1e6, marker_color=COLORS["zone"]),
                     go.Scatter(name="Cut hours per year", x=df.site, y=df.cut_hours_per_yr, yaxis="y2", mode="markers",
                                marker=dict(size=12, color=COLORS["pause"]))])
    return "Sites side by side", fig.update_layout(yaxis=dict(title="$M per year"), yaxis2=dict(title="hours", overlaying="y", side="right"), **LAYOUT)
