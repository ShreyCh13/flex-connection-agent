"""
Brief - the standard output for the site: built by code, the same shape every time, before anyone asks anything.

Written for a developer, not an analyst. The page opens on the two options side by side, uses the developer's words
throughout, and keeps the working out of sight: sources, definitions and checks sit behind one link at the bottom.
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from flexconnect import brief, sites, table
from views import common

MONTHS = brief.MONTHS
COVER = {"Homes turn down": "#72b7b2", "Backup generators": "#9d755d", "Paused computing": "#b279a2"}


def _changed_since(prev, now):
    names = sorted(set(prev) | set(now))
    a_prev, a_now = table.assumptions(**prev), table.assumptions(**now)
    return "; ".join(common.change_line(n, a_prev[n], a_now[n]) for n in names if prev.get(n) != now.get(n))


def _fact(where, what, much):
    """One labelled figure: a quiet label over the number, so it reads without a legend."""
    where.markdown(f"<span style='opacity:.7;font-size:.85rem'>{what}</span><br><span style='font-size:1.15rem;font-weight:600'>{much}</span>",
                   unsafe_allow_html=True)


def _cover_chart(cover, years):
    fig = go.Figure()
    for kind, colour in COVER.items():
        values = [cover[str(y)][kind] for y in years]
        if any(values):
            fig.add_bar(y=[str(y) for y in years], x=values, name=kind, orientation="h", marker_color=colour, marker_line_width=0,
                        text=[f"{v:,}" if v else "" for v in values], textposition="inside", insidetextanchor="middle",
                        hovertemplate="%{y} weather: %{x:,.0f} MWh<extra>" + kind + "</extra>")
    fig.update_layout(barmode="stack", height=84 + 40 * len(years), margin=dict(l=0, r=0, t=30, b=0), dragmode=False,
                      legend=dict(orientation="h", y=1.25, x=0, traceorder="normal"), yaxis=dict(autorange="reversed", title="Weather of"),
                      xaxis=dict(title="Energy cut in the year (MWh)"))
    return fig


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
                               hovertemplate="%{y}, from %{x}: cut in %{z} hours<extra></extra>"))
    fig.update_layout(height=96 + 34 * len(months), margin=dict(l=0, r=0, t=6, b=0), dragmode=False,
                      yaxis=dict(autorange="reversed"), xaxis=dict(side="top", title="Time of day (Eastern)"))
    return fig


def render():
    s, a = common.site(), common.assumptions()
    main, side = st.columns([2, 1], gap="large")
    with main:
        with st.spinner("Building the brief…"):
            b = brief.build(sites.changes(s))
        if sites.record_version(s, b["headline"]):
            common.save()
        v, wait = s["versions"], f"{a['wait_years']:g}"
        broken = [c for c in b["checks"] if c["status"] == "fail"]
        if broken:                                           # the cross-checks stay out of sight unless one disagrees
            st.warning("A built-in cross-check does not agree with these figures: " + "; ".join(c["name"] for c in broken) + ".")
            st.page_link(common.PAGES["data"], label="See what was checked", icon=":material/arrow_forward:")
        if len(v) > 1:
            st.info(f"**Updated (brief {len(v)}).** {_changed_since(v[-2]['inputs'], v[-1]['inputs'])}. Hours cut a year were "
                    f"{v[-2]['headline']['cut_hours']}, now {v[-1]['headline']['cut_hours']}. The cost to cover them was "
                    f"{v[-2]['headline']['cost']} a year, now {v[-1]['headline']['cost']}.")

        # 1. the two options, side by side
        st.markdown(f"#### Connect now, or wait {wait} years?")
        now, later = st.columns(2)
        for col, key in ((now, "now"), (later, "wait")):
            with col.container(border=True):
                st.markdown(f"**{b['choice'][key]['title']}**")
                for what, much in b["choice"][key]["lines"]:
                    _fact(st, what, much)
        st.caption(f"Ranges run from the mildest to the hottest of four real years of weather, {b['years'][0]} to {b['years'][-1]}. "
                   f"{b['choice']['level']} {b['choice']['worth']}")

        # 2. a year on the flexible connection
        st.markdown("##### A year on the flexible connection")
        st.caption("The same year, replayed in the weather of four real years.")
        st.table(pd.DataFrame({str(y): [f"{x:,}" if isinstance(x, (int, float)) else x for x in b["per_year"][y].values()] for y in b["years"]},
                              index=list(next(iter(b["per_year"].values())))))

        # 3. who covers the cut
        st.markdown("##### Who covers the cut")
        st.plotly_chart(_cover_chart(b["cover"], b["years"]), width="stretch", config={"displayModeBar": False})
        st.caption(f"Homes are called first, for up to {b['homes_hours']:g} hours a day. Longer cuts fall to the site: backup "
                   f"generators at ${a['backup_cost']:g} per MWh, then pausing compute at ${a['pause_cost']:g}.")

        # 4. when it happens
        st.markdown("##### When it happens")
        pick = st.segmented_control("Weather of", ["All four years"] + [str(y) for y in b["years"]], default="All four years", key="when_year",
                                    label_visibility="collapsed") or "All four years"
        fig = _when_chart(b["when"]["all" if pick == "All four years" else pick])
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
            st.caption("Each square is a month and a time of day. The number is how many hours the site was cut then"
                       + (", the four years added together." if pick == "All four years" else f", in {pick}'s weather."))
        else:
            st.caption("No cuts with these inputs.")

        # 5. how long it lasts
        st.markdown("##### How long it lasts")
        for col, (what, much) in zip(st.columns(3), b["events_range"].items()):
            _fact(col, what, much)
        with st.expander("See one day, hour by hour"):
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
                st.caption(f"No cuts in {year}'s weather with these inputs.")

        # 6. what could change this
        st.markdown("##### What could change this")
        st.table(pd.DataFrame([{"If": r["case"], "Hours cut a year": r["cut_hours"], "Cost to cover them": r["cost"]} for r in b["stress"]]).set_index("If"))
        st.caption((b["stress_note"] + " " if b["stress_note"] else "") + "Ask the analyst about any other case.")

        if s["pins"]:
            st.markdown("##### Added from the chat")
            for k, pin in enumerate(s["pins"]):
                st.markdown(f"**{pin['title']}**")
                try:
                    common.pinned_chart(pin, k)
                    if pin.get("changes"):
                        st.caption("What if: " + "; ".join(f"{table.LABELS.get(n, n)} = {common.fmt(x)}" for n, x in pin["changes"].items()))
                except Exception as e:
                    st.caption(f"Could not draw this one: {e}")
            if st.button("Clear these charts"):
                s["pins"] = []
                common.save()
                st.rerun()

        with st.expander("Behind these numbers"):
            for line in b["basis"]:
                st.markdown(f"- {line}")
            rows = sites.inputs_table(s)
            st.dataframe(pd.DataFrame([{"Input": r["input"], "Value": common.fmt(r["value"]), "Where it came from": r["source"], "Note": r["note"]} for r in rows]),
                         hide_index=True, width="stretch")
            left, right = st.columns(2)
            left.page_link(common.PAGES["setup"], label="Change what goes in", icon=":material/tune:")
            right.page_link(common.PAGES["data"], label="Sources, definitions and checks", icon=":material/fact_check:")
        st.download_button("Download this brief", brief.to_markdown(b, s["name"], len(v), sites.inputs_table(s)),
                           file_name=f"{s['id']}-brief-{len(v)}.md", mime="text/markdown")
    with side:
        common.chat("brief")
