"""
app.py - the product page. Run:  .venv/bin/streamlit run app.py

Sidebar: inputs.  Top: the recommendation and five headline numbers (one per client question).
Tabs: when cuts happen | a day up close | cover & cost | 4-year outlook | data & assumptions | ask the agent.
Every number comes from tools.py; the agent tab calls agent.py with the same inputs.
"""
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import agent
import memory
import tools

st.set_page_config(page_title="Flexible connection: 200 MW data center", layout="wide")
COLORS = {"homes": "#2e9e6b", "backup": "#e0a030", "pause": "#d0453a", "zone": "#3b6fb6"}

# ---- sidebar: inputs ----------------------------------------------------------------------------------
D = tools.DEFAULTS
with st.sidebar:
    st.header("Inputs")
    wy = st.selectbox("Weather", ["All 4 years (expected year)", 2025, 2024, 2023, 2022])
    inputs = {
        "dc_mw": st.number_input("Data center size (MW)", 10.0, 2000.0, D["dc_mw"], 10.0),
        "peak_offset_mw": st.slider("Zone limit = 2025 peak minus (MW)", 0, 800, int(D["peak_offset_mw"]), 25),
        "home_cost": st.number_input("Homes ($/MWh)", 0.0, 5000.0, D["home_cost"], 10.0),
        "backup_cost": st.number_input("Onsite backup ($/MWh)", 0.0, 5000.0, D["backup_cost"], 10.0),
        "pause_cost": st.number_input("Pausing compute ($/MWh lost margin)", 0.0, 5000.0, D["pause_cost"], 10.0),
        "backup_mw": st.number_input("Backup capacity (MW)", 0.0, 2000.0, D["backup_mw"], 10.0),
        "wait_years": st.slider("Upgrade wait (years)", 1, 10, D["wait_years"]),
        "growth_pct": st.slider("Zone load growth (%/yr)", -2.0, 5.0, D["growth_pct"], 0.5),
        "home_scale": st.slider("Enrolled homes (x today)", 0.0, 3.0, D["home_scale"], 0.25),
        "fcst_mape_pct": st.slider("Forecast error when calling homes (%)", 0.0, 5.0, D["fcst_mape_pct"], 0.5,
                                   help="0 = perfect foresight. ~3% = a typical day-ahead miss."),
        "homes_rule": st.radio("How home MW count", ["brief", "physical"], help=(
            "brief: every home MW is one MW the DC does not cut. "
            "physical: when the zone alone is over the limit, the DC is off anyway, so homes can't reduce its cut.")),
    }
    cap = st.number_input("Backup run-hour cap (0 = none)", 0, 8760, 0, 10)
    inputs["backup_hour_cap"] = cap or None
    if wy != "All 4 years (expected year)":
        inputs["weather_years"] = [wy]
    overrides = {k: v for k, v in inputs.items() if v != D[k]}            # only what differs from the defaults
    saved = memory.as_overrides()
    if saved:
        st.caption(f"Saved client assumptions (used by the agent): {saved}")

s = tools.scenario_summary(overrides)
if "error" in s:
    st.error(s["error"])
    st.stop()
c, h, left, cov, fw = s["cuts"], s["homes"], s["left_for_dc"], s["cheapest_cover"], s["flex_vs_wait"]
M = lambda x: f"${x / 1e6:,.1f}M" if x < 1e9 else f"${x / 1e9:,.2f}B"

# ---- header: the answer --------------------------------------------------------------------------------
st.title("Flexible grid connection: 200 MW data center, PJM Pepco zone")
st.caption(f"Zone limit {s['zone']['limit_mw']:,.0f} MW, so the site must cut when zone load is above "
           f"{s['zone']['dc_cuts_when_zone_above_mw']:,.0f} MW. Zone load is REAL (EIA-930, 2022-25); home flexibility is SIMULATED.")
banner = (f"**Recommendation: {fw['verdict']}.** Expected cost {M(fw['flex_cost_per_yr'])}/yr "
          f"(bad year {M(fw['flex_cost_p90_per_yr'])}), {M(fw['flex_cost_total'])} over {fw['wait_years']} years, "
          f"versus {M(fw['wait_cost_total'])} of lost margin from waiting.")
(st.success if fw["verdict"].startswith("take") else st.warning)(banner)

k = st.columns(5)
k[0].metric("1. Cuts per year", f"{c['hours_per_yr']} h")
k[0].caption(f"{c['mwh_per_yr']:,} MWh over {c['days_per_yr']} days")
k[1].metric("2. Homes cover", f"{h['mwh_per_yr']:,} MWh")
k[1].caption(f"{h['share_of_cuts_pct']}% of cuts, {h['hours_per_yr']} h")
k[2].metric("3. Left for the DC", f"{left['mwh_per_yr']:,} MWh")
k[2].caption(f"{left['hours_per_yr']} h, up to {left['max_mw']} MW")
k[3].metric("4. Cheapest cover", M(cov["cost_per_yr"]) + "/yr")
k[3].caption(cov["method"])
k[4].metric(f"5. Flex vs waiting ({fw['wait_years']} yrs)", M(fw["flex_cost_total"]))
k[4].caption(f"vs {M(fw['wait_cost_total'])}")
for f in s["flags"]:
    st.info(f)


def stacked_bars(rows, x_title):
    df = pd.DataFrame(rows)
    fig = go.Figure([go.Bar(name="Homes cover", x=df.period, y=df.homes_mwh, marker_color=COLORS["homes"]),
                     go.Bar(name="DC: backup", x=df.period, y=df.backup_mwh, marker_color=COLORS["backup"]),
                     go.Bar(name="DC: pause", x=df.period, y=df.pause_mwh, marker_color=COLORS["pause"])])
    fig.update_layout(barmode="stack", height=330, margin=dict(t=10, b=10), xaxis_title=x_title,
                      yaxis_title="MWh per year", legend=dict(orientation="h", y=1.1, traceorder="normal"))
    return fig


tabs = st.tabs(["When cuts happen", "A day up close", "Cover & cost", "4-year outlook", "Data & assumptions", "Ask the agent"])

# ---- tab 1: when ------------------------------------------------------------------------------------------
with tabs[0]:
    a, b = st.columns(2)
    a.subheader("By month")
    a.plotly_chart(stacked_bars(tools.breakdown(overrides, "month")["rows"], "Month"), use_container_width=True)
    b.subheader("By hour of day (EST, hour ending)")
    b.plotly_chart(stacked_bars(tools.breakdown(overrides, "hour")["rows"], "Hour ending"), use_container_width=True)
    st.subheader("Worst days")
    st.dataframe(pd.DataFrame(c["worst_days"]), hide_index=True)

# ---- tab 2: one day -----------------------------------------------------------------------------------------
with tabs[1]:
    year = wy if isinstance(wy, int) else 2025
    days = tools.cut_days(year, overrides)
    if not days:
        st.write("No cut days with these inputs.")
    else:
        pick = st.selectbox("Day (worst first)", [f"{d['date']}  ({d['hours']} h, {d['mwh']:,} MWh)" for d in days])
        dd = tools.day_detail(pick.split()[0], overrides)
        df = pd.DataFrame(dd["hours"])
        fig = go.Figure()
        for name, col, color in [("Homes", "homes_mw", COLORS["homes"]), ("DC backup", "backup_mw", COLORS["backup"]),
                                 ("DC pause", "pause_mw", COLORS["pause"])]:
            fig.add_bar(name=name, x=df.hour_ending_est, y=df[col], marker_color=color, yaxis="y2")
        fig.add_scatter(name="Zone load", x=df.hour_ending_est, y=df.zone_mw, line=dict(color=COLORS["zone"], width=3))
        if inputs["fcst_mape_pct"] > 0:
            fig.add_scatter(name="Forecast", x=df.hour_ending_est, y=df.forecast_mw, line=dict(color=COLORS["zone"], dash="dot"))
        fig.add_hline(y=df.limit_minus_dc_mw[0], line_dash="dash", annotation_text="DC must cut above this")
        fig.update_layout(barmode="stack", height=420, margin=dict(t=10), xaxis_title="Hour ending (EST)",
                          yaxis=dict(title="Zone load (MW)"), legend=dict(orientation="h", y=1.1, traceorder="normal"),
                          yaxis2=dict(title="MW cut or turned down", overlaying="y", side="right", range=[0, 1000]))
        st.plotly_chart(fig, use_container_width=True)
        st.write(f"Cost of this day: **${dd['day_cost']:,}** across {dd['cut_hours']} cut hours.")

# ---- tab 3: cover & cost --------------------------------------------------------------------------------------
with tabs[2]:
    opts = tools.cover_options(overrides)
    st.subheader("Ways to cover what is left (per year)")
    st.dataframe(pd.DataFrame(opts["options"]).T.rename_axis("option"), use_container_width=True)
    st.write(f"Cheapest: **{opts['cheapest']}**.")
    st.subheader("Flexible connection vs waiting")
    st.dataframe(pd.DataFrame([
        {"": "Flexible connection, expected", "per year": M(fw["flex_cost_per_yr"]), "whole wait": M(fw["flex_cost_total"])},
        {"": "Flexible connection, bad (P90) year", "per year": M(fw["flex_cost_p90_per_yr"]),
         "whole wait": M(fw["flex_cost_p90_per_yr"] * fw["wait_years"])},
        {"": "Wait: lost margin on the full load", "per year": M(fw["wait_cost_total"] / fw["wait_years"]), "whole wait": M(fw["wait_cost_total"])},
    ]), hide_index=True)
    st.caption(f"Flex cost works out to ${fw['flex_cost_per_mwh_of_dc_load']}/MWh of data center load.")

# ---- tab 4: planning view ---------------------------------------------------------------------------------------
with tabs[3]:
    yo = pd.DataFrame(tools.yearly_outlook(overrides)["years"])
    fig = go.Figure([go.Bar(name="Cut hours (P50)", x=yo.wait_year, y=yo.cut_hours_p50, marker_color=COLORS["zone"]),
                     go.Scatter(name="Cut hours (P90)", x=yo.wait_year, y=yo.cut_hours_p90, line=dict(color=COLORS["pause"]))])
    fig.add_hline(y=100, line_dash="dot", annotation_text="typical 100 h diesel permit")
    fig.update_layout(height=320, margin=dict(t=10), xaxis_title="Wait year", yaxis_title="Hours per year")
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(yo, hide_index=True, use_container_width=True)
    st.caption("Use the load-growth slider to see how cuts grow while the upgrade is built.")

# ---- tab 5: data ---------------------------------------------------------------------------------------------------
with tabs[4]:
    st.subheader("What is real and what is simulated")
    st.table(pd.DataFrame([
        ["Hourly zone load 2022-25", "REAL", "EIA-930, PJM sub-region PEP (Pepco)"],
        ["2025 peak 6,113 MW, zone limit", "REAL / from brief", "limit = peak - 350 MW"],
        ["Weather cases", "REAL shape", "each year scaled to 2025 total energy"],
        ["Home flexibility by device x month x hour", "SIMULATED", "data/make_home_flex.py (assumptions in header)"],
        ["Forecast error", "SIMULATED", "daily bias + hourly wiggle, sized to the % slider"],
        ["Costs $150 / $250 / $600", "From the brief", ""],
    ], columns=["Data", "Status", "Source / note"]))
    dc = tools.data_check()
    st.write("Data checks:", dc["data_issue"])
    st.subheader("Enrolled home flexibility (simulated), MW by month and hour")
    f = pd.read_csv(tools.FLEX_FILE).pivot(index="hour", columns="month", values="total_mw") * inputs["home_scale"]
    st.plotly_chart(go.Figure(go.Heatmap(z=f.values, x=[pd.Timestamp(2025, m, 1).strftime("%b") for m in f.columns], y=f.index,
                                         colorscale="Greens", colorbar_title="MW")).update_layout(
        height=380, margin=dict(t=10), yaxis_title="Hour ending (EST)"), use_container_width=True)

# ---- tab 6: the agent --------------------------------------------------------------------------------------------
with tabs[5]:
    st.caption("Ask in plain English. The agent uses the same tools and the inputs set in the sidebar.")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        st.info("Set ANTHROPIC_API_KEY (shell or .env file) to use the agent. Everything else on this page works without it.")
    st.session_state.setdefault("chat", [])
    for turn in st.session_state.chat:
        with st.chat_message(turn["role"]):
            st.markdown(turn["content"])
    q = st.chat_input("e.g. How many hours are we cut, and what does it cost to cover them?")
    if q and os.environ.get("ANTHROPIC_API_KEY"):
        with st.chat_message("user"):
            st.markdown(q)
        with st.chat_message("assistant"), st.spinner("Running tools..."):
            r = agent.run(q, history=st.session_state.chat[-6:], base_overrides=overrides)
            st.markdown(r["answer"])
            if r.get("key_numbers"):
                st.dataframe(pd.DataFrame(r["key_numbers"]), hide_index=True)
            if r.get("needs_human"):
                st.warning("Flagged for a human: " + ("numbers not found in tool results" if r.get("ungrounded_numbers") else "out of scope or uncertain"))
            with st.expander("How the agent got this (tool calls)"):
                st.json(r["steps"])
        st.session_state.chat += [{"role": "user", "content": q}, {"role": "assistant", "content": r["answer"]}]
