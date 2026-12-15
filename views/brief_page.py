"""
Brief - the standard output for the site: built by code, the same shape every time, before anyone asks anything.
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from flexconnect import brief, sites, table
from views import common

MONTHS = brief.MONTHS


def _changed_since(prev, now):
    names = sorted(set(prev) | set(now))
    a_prev, a_now = table.assumptions(**prev), table.assumptions(**now)
    return "; ".join(common.change_line(n, a_prev[n], a_now[n]) for n in names if prev.get(n) != now.get(n))


def _when_chart(grid):
    months = [m for m in range(12) if sum(grid[m])]
    if not months:
        return None
    hours = [h for h in range(24) if any(grid[m][h] for m in months)]
    hours = list(range(min(hours), max(hours) + 1))
    z = [[grid[m][h] for h in hours] for m in months]
    try:
        dark = st.context.theme.type == "dark"
    except Exception:
        dark = False
    fig = go.Figure(go.Heatmap(z=z, x=[f"{h}:00" for h in hours], y=[MONTHS[m] for m in months], showscale=False, xgap=2, ygap=2,
                               colorscale=[[0, "rgba(76,120,168,0.08)"], [0.02, "rgba(76,120,168,0.30)"], [1, "rgba(76,120,168,0.95)"]],
                               text=[[v or "" for v in row] for row in z], texttemplate="%{text}",
                               textfont=dict(color="#f2f2f2" if dark else "#1b1b1b", size=12),
                               hovertemplate="%{y}, hour starting %{x}: %{z} cut hours<extra></extra>"))
    fig.update_layout(height=70 + 34 * len(months), margin=dict(l=0, r=0, t=6, b=0), dragmode=False,
                      yaxis=dict(autorange="reversed"), xaxis=dict(side="top"))
    return fig


def render():
    s, a = common.site(), common.assumptions()
    main, side = st.columns([2, 1], gap="large")
    with main:
        with st.spinner("Building the brief…"):
            b = brief.build(sites.changes(s))
        if sites.record_version(s, b["headline"]):
            common.save()
        v = s["versions"]
        st.caption(f"Brief {len(v)} · built by code from the inputs in Set up, no AI in these numbers · {b['data_line']}")
        if len(v) > 1:
            st.info(f"**Since brief {len(v) - 1}:** {_changed_since(v[-2]['inputs'], v[-1]['inputs'])}. Cut hours a year "
                    f"{v[-2]['headline']['cut_hours']} → {v[-1]['headline']['cut_hours']}; cost a year "
                    f"{v[-2]['headline']['cost']} → {v[-1]['headline']['cost']}.")

        st.markdown("##### The answer in one minute")
        for label, text, tag in b["one_minute"]:
            c1, c2 = st.columns([1, 4])
            c1.markdown(f"**{label}**")
            c2.markdown(f"{text} {common.badge(tag)}")
        st.table(pd.DataFrame({str(y): [f"{x:,}" if isinstance(x, (int, float)) else x for x in b["per_year"][y].values()] for y in b["years"]},
                              index=list(next(iter(b["per_year"].values())))))
        m = b["money"]
        st.caption(f"Each column is one real weather year replayed as a year of the wait. Waiting instead: {m['waiting_per_year']} of margin "
                   f"a year ({m['waiting_how']}). Connecting now minus waiting has an NPV of {m['npv']} over the wait at "
                   f"{m['discount_rate']:g}%. The two come out equal at a margin of {m['break_even']}.")

        st.markdown("##### When the cuts happen")
        pick = st.segmented_control("Weather year", ["All years"] + [str(y) for y in b["years"]], default="All years", key="when_year",
                                    label_visibility="collapsed") or "All years"
        fig = _when_chart(b["when"]["all" if pick == "All years" else pick])
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
            st.caption("Hours cut, by month and hour of the day (hour starting, EST)" + (", the four weather years added together." if pick == "All years" else f", {pick} weather."))
        else:
            st.caption("No cuts with these inputs.")

        st.markdown("##### How long events last")
        cols = st.columns(4)
        for c, (label, value) in zip(cols, b["events_range"].items()):
            c.metric(label, value)
        with st.expander("See one cut day, hour by hour"):
            h = table.hours(a)
            y1 = h[h.wait_year == 1]
            year = st.segmented_control("Year", [str(y) for y in b["years"]], default=str(b["years"][-1]), key="day_year", label_visibility="collapsed") or str(b["years"][-1])
            hy = y1[y1.weather_year == int(year)]
            by_day = hy.groupby("date").cut_mw.sum().sort_values(ascending=False)
            days = list(by_day[by_day > 0].index[:15])
            if days:
                day = st.selectbox("Day", days, format_func=lambda d: f"{pd.Timestamp(d):%a %b %d} · {by_day[d]:,.0f} MWh cut", key=f"day_{year}", label_visibility="collapsed")
                fig, d = common.cut_day_chart(a, hy, day)
                st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
                st.caption(f"Of the {d.cut_mw.sum():,.0f} MWh cut that day, homes covered {d.homes_cover_mw.sum():,.0f}, backup "
                           f"{d.backup_mw.sum():,.0f} and pausing {d.pause_mw.sum():,.0f}. It reached {d.temp_f.max():.0f}°F.")
            else:
                st.caption(f"No cuts in the {year} weather year with these inputs.")

        st.markdown("##### What changes it")
        st.table(pd.DataFrame([{"Case": r["case"], "Cut hours a year": r["cut_hours"], "Cost of covering": r["cost"], "Spread": r["band"]} for r in b["stress"]]).set_index("Case"))
        st.caption("The same six cases for every site, each on top of this site's inputs. Ask the analyst for any other.")

        st.markdown("##### How far to trust it")
        ok = [c for c in b["checks"] if c["status"] == "pass"]
        st.markdown(f":material/check_circle: **{len(ok)} of {len(b['checks'])} checks agree** by a second method or a second source.")
        for c in b["checks"]:
            if c["status"] != "pass":
                st.markdown(f":material/{'warning' if c['status'] == 'review' else 'error'}: **{c['name']}:** {c['detail']}")
        st.page_link(common.PAGES["data"], label="See every check, the sources and the metric dictionary", icon=":material/arrow_forward:")

        with st.expander("Inputs and where each came from"):
            rows = sites.inputs_table(s)
            st.dataframe(pd.DataFrame([{"Input": r["input"], "Value": common.fmt(r["value"]), "Source": r["source"], "Note": r["note"]} for r in rows]),
                         hide_index=True, width="stretch")
            st.page_link(common.PAGES["setup"], label="Change inputs in Set up", icon=":material/arrow_forward:")

        if s["pins"]:
            st.markdown("##### Pinned from the chat")
            for k, pin in enumerate(s["pins"]):
                st.markdown(f"**{pin['title']}**")
                try:
                    common.pinned_chart(pin, k)
                    if pin.get("changes"):
                        st.caption("What-if: " + "; ".join(f"{table.LABELS.get(n, n)} = {common.fmt(x)}" for n, x in pin["changes"].items()))
                except Exception as e:
                    st.caption(f"Could not draw this one: {e}")
            if st.button("Clear pinned charts"):
                s["pins"] = []
                common.save()
                st.rerun()

        st.download_button("Download this brief", brief.to_markdown(b, s["name"], len(v), sites.inputs_table(s)),
                           file_name=f"{s['id']}-brief-{len(v)}.md", mime="text/markdown")
    with side:
        common.chat("brief")
