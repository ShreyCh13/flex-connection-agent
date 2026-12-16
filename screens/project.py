"""
Project: one project in four tabs.
  Answer             the case's question for one weather year (typical by default), any day hour by hour, when cuts fall
  Weather and risk   three plain questions: how much the weather changes the answer, what makes a bad year bad, and
                     what if it gets worse than anything on record
  Data and setup     one card per data column with Fetch / Upload / Research, the analyst beside them
  Output             the results by weather year and the full hourly table, downloadable
"""
import io

import pandas as pd
import streamlit as st

from screens import data_panel, widgets
from engine import calculate, database, dictionary, projects

ps = database.projects()
if not ps:
    st.switch_page("screens/new_project.py")
ids = [p["id"] for p in ps]
pid = st.session_state.get("pid") if st.session_state.get("pid") in ids else ids[0]
p = database.project(pid)
r, h = calculate.run(pid), calculate.headline(pid)
a, s = r["a"], r["summary"].set_index("weather_year")

widgets.header(p["name"], f"{p['zone_name']} · {p['place']} · {a['dc_mw']:,.0f} MW site · limit {r['limit']:,.0f} MW · "
          f"{a['wait_years']:.0f}-year wait", pid)
other = st.sidebar.selectbox("Project", ids, index=ids.index(pid), format_func=lambda i: database.project(i)["name"])
if other != pid:
    st.session_state.pid = other
    st.rerun()
with st.sidebar:
    widgets.delete_button(pid, "proj")
widgets.weather_warning(r, p["place"])
pending = len(p.get("pending", []))
if pending:
    st.info(f"**{pending} proposed change{'s' if pending > 1 else ''} waiting** for you to apply, edit or discard: "
            "see Data and setup, or the analyst panel.", icon=":material/pending_actions:")

answer, risk, setup, output = st.tabs(["Answer", "Weather and risk", "Data and setup", "Output"])

# ---- Answer ----------------------------------------------------------------------------------------------------------
with answer:
    picks = h["picks"]
    labels = {y: f"{k.capitalize()} ({y})" for k, y in picks.items()}
    labels.setdefault(r["ref"], f"Latest metered ({r['ref']})")
    order = list(labels) + [y for y in r["years"][::-1] if y not in labels]
    y = st.selectbox("Weather year", order, format_func=lambda v: labels.get(v, str(v)),
                     help="Each of 51 years of real weather replayed on today's grid. Typical = the middle year by "
                          "hours cut. The latest year is the real metered load.")
    row = s.loc[y]
    npv = calculate.npv(pid)
    cols = st.columns(6)
    for c, (k, v) in zip(cols, [("cut_hours", row.cut_hours), ("cut_mwh", row.cut_mwh), ("homes_mwh", row.homes_mwh),
                                ("left_mwh", row.left_mwh), ("cost_year", row.cost_year), ("npv", npv.loc[y])]):
        with c:
            widgets.metric(k, v, [float(npv.min()), float(npv.max())] if k == "npv" else h["range"].get(k))

    df = calculate.table(r, [y])
    cut = df[df.cut_mw > 0]
    if len(cut):
        months = cut.time.dt.strftime("%b").unique()
        hrs = cut.time.dt.hour
        share = 100 * row.homes_mwh / row.cut_mwh
        cover = "backup" if a["backup_cost"] < a["pause_cost"] else "pausing"
        st.markdown(f"Cuts fall on **{int(row.cut_days)} days** ({', '.join(months)}), mostly between hour "
                    f"{int(hrs.quantile(.1))} and {int(hrs.quantile(.9))}. Homes take **{share:.0f}%** of the cut "
                    f"energy. The rest goes to **{cover}** (${a['backup_cost']:,.0f} vs ${a['pause_cost']:,.0f}/MWh)"
                    + (f", with {widgets.mwh(row.paused_mwh)} paused beyond the backup capacity." if row.paused_mwh > 0 else "."))
    else:
        st.info(f"No cuts with {y} weather.")

    c1, c2 = st.columns([3, 2])
    with c1:
        days = (df.assign(d=df.time.dt.date).groupby("d").cut_mw.sum().sort_values(ascending=False))
        days = days[days > 0]
        options = list(days.index) or [df.time.dt.date.iloc[df.zone_mw.idxmax()]]
        d = st.selectbox("Day", options, format_func=lambda v: f"{v:%a %d %b} · {days.get(v, 0):,.0f} MWh cut",
                         help="Days with cuts, biggest first.")
        day = df[df.time.dt.date == d]
        if len(day) == 23:                                       # the year's first day starts at 01:00
            day = pd.concat([day.iloc[:1], day])
        st.plotly_chart(widgets.day_chart(day.reset_index(drop=True)), width="stretch", config=widgets.CFG)
    with c2:
        st.markdown("**When cuts happen**")
        st.caption(f"Hours with a cut, by month and hour of day, {y} weather")
        st.plotly_chart(widgets.when_map(df), width="stretch", config=widgets.CFG)

# ---- Weather and risk ------------------------------------------------------------------------------------------------
def three(summary):
    """The typical, 1-in-10 bad and worst years of a set of 51."""
    return {k: summary.set_index("weather_year").loc[y] for k, y in calculate.picks(summary).items()}


with risk:
    today = three(r["summary"])
    TITLES = {"typical": "A typical year", "1-in-10 bad": "A bad year (1 in 10)", "worst": "The worst year on record"}
    NOTES = {"typical": "half the years are milder", "1-in-10 bad": "only 5 of 51 years were worse",
             "worst": "the worst of 51 years"}

    st.markdown("#### 1 · How much does the weather change the answer?")
    st.caption("This site was run on today's grid with the weather of every year from 1975 to 2025: 51 possible years.")
    for col, (k, row) in zip(st.columns(3), today.items()):
        col.metric(TITLES[k], widgets.hours(row.cut_hours) + " cut", help=f"{row.name} weather · {NOTES[k]}")
        col.caption(f"{row.name} weather · {widgets.money(row.cost_year)} a year to cover · {NOTES[k]}")
    st.plotly_chart(widgets.spread_chart(r["summary"], h["picks"]), width="stretch", config=widgets.CFG)

    st.markdown("#### 2 · What makes a bad year bad?")
    t, w = today["typical"], today["worst"]
    st.markdown(f"**Heat waves.** {h['event_share_pct']:.0f}% of all cut hours fall inside heat waves (3 or more days in "
                f"a row reaching {r['hot_f']:.0f}°F). The typical year ({t.name}) had {t.heat_wave_days:.0f} heat-wave "
                f"days; the worst ({w.name}) had {w.heat_wave_days:.0f}.")
    st.plotly_chart(widgets.heat_chart(r["summary"], h["picks"]), width="stretch", config=widgets.CFG)

    st.markdown("#### 3 · What if it gets worse than anything on record?")
    SCENARIOS = {"Heat waves 3°F hotter": dict(hotter_f=3.0), "Heat waves 3 days longer": dict(longer_days=3),
                 "5 more years of load growth": dict(growth_years=5),
                 "Limit 100 MW lower": dict(changes={"limit_mw": r["limit"] - 100}),
                 "All four together": dict(hotter_f=3.0, longer_days=3, growth_years=5, changes={"limit_mw": r["limit"] - 100}),
                 "My own": None}
    pick = st.segmented_control("Pick a scenario", list(SCENARIOS), default="Heat waves 3°F hotter") or "Heat waves 3°F hotter"
    stress = SCENARIOS[pick]
    if stress is None:
        c1, c2, c3, c4 = st.columns(4)
        stress = dict(hotter_f=c1.slider("Heat waves hotter (°F)", 0.0, 8.0, 2.0, 0.5),
                      longer_days=c2.slider("Heat waves longer (days)", 0, 5, 1),
                      growth_years=c3.slider("More years of growth", 0, 10, 0),
                      changes={"limit_mw": r["limit"] - c4.slider("Limit lower by (MW)", 0, 300, 0, 25)})
    run_s = calculate.run(pid, stress.get("changes"), **{k: v for k, v in stress.items() if k != "changes"})
    after = three(run_s["summary"])
    for col, k in zip(st.columns(3), today):
        old, new = today[k], after[k]
        col.metric(TITLES[k], widgets.hours(new.cut_hours) + " cut", delta=f"{new.cut_hours - old.cut_hours:+,.0f} h vs today",
                   delta_color="inverse", help="With the scenario, against the weather on record.")
        col.caption(f"{widgets.money(new.cost_year)} a year to cover (today {widgets.money(old.cost_year)})")
    st.plotly_chart(widgets.spread_chart(r["summary"], h["picks"], stressed=run_s["summary"].set_index("weather_year").cut_hours),
                    width="stretch", config=widgets.CFG)

# ---- Data and setup --------------------------------------------------------------------------------------------------
with setup:
    data_panel.panel(pid, "setup")
    with st.expander("Notes"):
        for n in p["notes"][::-1]:
            st.caption(f"{n['time'][:10]} · {n['text']}")
        note = st.text_input("Add a note", key="note_in")
        if note and st.button("Save note"):
            projects.add_note(pid, note)
            st.rerun()

# ---- Output ----------------------------------------------------------------------------------------------------------
SUMMARY = {"weather_year": "Weather year", "pick": "Typical / bad / worst", "cut_hours": "Hours cut", "cut_days": "Days with cuts", "cut_mwh": "Energy cut (MWh)",
           "peak_cut_mw": "Biggest cut (MW)", "homes_mwh": "Homes cover (MWh)", "backup_mwh": "Backup (MWh)",
           "paused_mwh": "Paused (MWh)", "cost_homes": "Homes cost ($)", "cost_backup": "Backup cost ($)",
           "cost_paused": "Paused cost ($)", "cost_year": "Cost per year ($)", "npv": "NPV vs waiting ($)",
           "grid_bill": "Power bill ($)", "heat_wave_days": "Heat-wave days", "cold_snap_days": "Cold-snap days",
           "event_cut_hours": "Hours cut in weather events"}


def labelled(df):
    """Readable column names for the screen and for downloads."""
    return df.rename(columns=lambda c: SUMMARY.get(c) or dictionary.column_help(c)[0])


with output:
    st.markdown("#### Results by weather year")
    by_year = r["summary"].assign(npv=npv.values)[[c for c in SUMMARY if c != "pick"]]
    by_year.insert(1, "pick", by_year.weather_year.map({v: k for k, v in h["picks"].items()}).fillna(""))
    st.dataframe(labelled(by_year.round(0)), hide_index=True, height=300, width="stretch")
    st.download_button("Download results by weather year (CSV)", labelled(by_year).to_csv(index=False).encode(),
                       f"{p['name']} - results by weather year.csv", icon=":material/download:")

    st.markdown("#### The hourly table")
    yo = st.selectbox("Weather year", order, format_func=lambda v: labels.get(v, str(v)), key="out_year")
    hourly = calculate.table(r, [yo])
    st.dataframe(hourly, height=320, hide_index=True,
                 column_config={c: st.column_config.Column(lab, help=help_) for c in hourly.columns
                                for lab, help_ in [dictionary.column_help(c)]})
    c1, c2 = st.columns(2)
    c1.download_button(f"Download {yo} hourly (CSV, 8,760 rows)", labelled(hourly).to_csv(index=False).encode(),
                       f"{p['name']} - hourly {yo}.csv", icon=":material/download:")
    if c2.button("Prepare all 51 weather years (CSV in a zip, about 450,000 rows)", icon=":material/folder_zip:"):
        with widgets.working("Preparing the full table") as step:
            step("writing every hour of 51 weather years")
            buf = io.BytesIO()
            labelled(calculate.table(r)).to_csv(buf, index=False, compression={"method": "zip", "archive_name": "hourly.csv"})
            st.session_state.full_zip = (pid, buf.getvalue())
    if st.session_state.get("full_zip", (None,))[0] == pid:
        c2.download_button("Download all 51 weather years (zip)", st.session_state.full_zip[1],
                           f"{p['name']} - hourly, all weather years.zip", type="primary", icon=":material/download:")
