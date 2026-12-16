"""
Project: one project in three tabs.
  Answer             the case's question for one weather year (typical by default), any day hour by hour, when cuts fall
  Weather and risk   all 51 weather years, weather events, and stress tests beyond the record
  Data and setup     inputs and their fetchers, home devices, notes, the hourly table
"""
import pandas as pd
import streamlit as st

from agents import recheck
from app import widgets
from data import database, dictionary, engine, projects

ps = database.projects()
if not ps:
    st.switch_page("app/new_project.py")
ids = [p["id"] for p in ps]
pid = st.session_state.get("pid") if st.session_state.get("pid") in ids else ids[0]
p = database.project(pid)
r, h = engine.run(pid), engine.headline(pid)
a, s = r["a"], r["summary"].set_index("weather_year")

widgets.header(p["name"], f"{p['zone_name']} · {p['place']} · {a['dc_mw']:,.0f} MW site · limit {r['limit']:,.0f} MW · "
          f"{a['wait_years']:.0f}-year wait", pid)
other = st.sidebar.selectbox("Project", ids, index=ids.index(pid), format_func=lambda i: database.project(i)["name"])
if other != pid:
    st.session_state.pid = other
    st.rerun()

answer, risk, setup = st.tabs(["Answer", "Weather and risk", "Data and setup"])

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
    npv = engine.npv(pid)
    cols = st.columns(6)
    for c, (k, v) in zip(cols, [("cut_hours", row.cut_hours), ("cut_mwh", row.cut_mwh), ("homes_mwh", row.homes_mwh),
                                ("left_mwh", row.left_mwh), ("cost_year", row.cost_year), ("npv", npv.loc[y])]):
        with c:
            widgets.metric(k, v, [float(npv.min()), float(npv.max())] if k == "npv" else h["range"].get(k))

    df = engine.table(r, [y])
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
with risk:
    st.markdown("Every year of real weather since 1975, replayed on today's grid. The highlighted years are the "
                "typical, the 1-in-10 bad and the worst.")
    c1, c2 = st.columns([3, 2])
    what = c1.segmented_control("Show", ["Hours cut", "Cost per year", "NPV vs waiting"], default="Hours cut") or "Hours cut"
    order = c2.segmented_control("Order", ["By year", "Worst first"], default="Worst first",
                                 help="Worst first reads as a chance: e.g. at 10%, one weather year in ten is at "
                                      "least this bad.") or "Worst first"
    series = {"Hours cut": s.cut_hours, "Cost per year": s.cost_year, "NPV vs waiting": npv}[what]
    st.plotly_chart(widgets.years_chart(series.rename("v").rename_axis("weather_year").reset_index(), "v", h["picks"],
                                   label=what, ranked=order == "Worst first"), width="stretch", config=widgets.CFG)
    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric(dictionary.METRICS["event_share"][0], f"{h['event_share_pct']:.0f}%", help=dictionary.METRICS["event_share"][1])
        st.caption(f"Heat wave: 3+ days reaching {r['hot_f']:.0f}°F; cold snap: 3+ days down to {r['cold_f']:.0f}°F")
    with c2:
        st.metric("Heat-wave days, typical year", f"{s.loc[h['picks']['typical']].heat_wave_days:.0f}",
                  help="Days inside heat waves in the typical weather year.")
        st.caption(f"Worst year {h['picks']['worst']}: {s.loc[h['picks']['worst']].heat_wave_days:.0f} days")
    with c3:
        corr = s.cut_hours.corr(s.heat_wave_days)
        st.metric("Hours cut move with heat-wave days", f"{corr:.2f}",
                  help="Correlation across the 51 weather years: 1 = they rise and fall together, 0 = unrelated.")

    st.markdown("#### Stress test: worse than anything on record")
    c1, c2, c3, c4 = st.columns(4)
    hot = c1.slider("Heat waves hotter by (°F)", 0.0, 8.0, 3.0, 0.5)
    longer = c2.slider("Heat waves longer by (days)", 0, 5, 2)
    grow = c3.slider("Extra years of load growth", 0, 10, 0)
    lower = c4.slider("Limit lower by (MW)", 0, 300, 0, 25)
    ch = {"limit_mw": r["limit"] - lower} if lower else None
    sh = engine.headline(pid, ch, hotter_f=hot, longer_days=longer, growth_years=grow)
    sr = engine.run(pid, ch, hotter_f=hot, longer_days=longer, growth_years=grow)["summary"].set_index("weather_year")
    c = st.columns(4)
    for col, (lab, k, f) in zip(c, [("Hours cut, typical", "cut_hours", widgets.hours), ("Hours cut, worst", None, widgets.hours),
                                    ("Cost per year, typical", "cost_year", widgets.money), ("NPV vs waiting", "npv", widgets.money)]):
        if k == "npv":
            new, old = sh["npv"]["typical"], h["npv"]["typical"]
        elif k is None:
            new, old = sh["range"]["cut_hours"][1], h["range"]["cut_hours"][1]
        else:
            new, old = sh["typical"][k], h["typical"][k]
        col.metric(lab, f(new), delta=f(new - old), delta_color="inverse" if k != "npv" else "normal",
                   help="Stressed, with the change from today's weather record.")
    st.plotly_chart(widgets.years_chart(s.reset_index(), "cut_hours", h["picks"], other=sr.cut_hours, label="Hours cut",
                                   ranked=order == "Worst first"), width="stretch", config=widgets.CFG)

# ---- Data and setup --------------------------------------------------------------------------------------------------
with setup:
    left, right = st.columns([1, 1], gap="large")
    with left:
        st.markdown("#### Inputs")
        st.caption("Where each came from. Change a value and save; the whole project reruns.")
        widgets.inputs_panel(pid)
    with right:
        st.markdown("#### Homes")
        st.caption(f"Home load by device in {y} weather. Enrolled homes: {100 * r['enrolled_share']:.1f}% of homes, "
                   f"sized so the program's best hour is {a['home_cap_mw']:.0f} MW.")
        st.plotly_chart(widgets.devices_chart(df, r["devices"]), width="stretch", config=widgets.CFG)
        shares = {**{k: v[1] for k, v in dictionary.DEVICES.items()}, **p["devices"]}
        dev = pd.DataFrame({"device": r["devices"], "name": [dictionary.device_label(d) for d in r["devices"]],
                            "flexible share": [shares.get(d, 0.0) for d in r["devices"]],
                            "average MW": [round(float(df[f"res_{d}_mw"].mean()), 1) for d in r["devices"]]})
        ed = st.data_editor(dev, hide_index=True, disabled=["device", "name", "average MW"], key="dev_ed",
                            column_config={"flexible share": st.column_config.NumberColumn(
                                min_value=0.0, max_value=1.0, step=0.05,
                                help="Share of this device's load that enrolled homes can turn down (0 to 1).")})
        if st.button("Save flexible shares"):
            projects.set_devices(pid, dict(zip(ed.device, ed["flexible share"])))
            recheck.recheck(pid)
            st.rerun()
        src = database.file_list(pid).get("homes")
        st.caption(f"Home loads: {'uploaded (' + src['note'] + ')' if src else 'modeled from the weather fit'}. "
                   "Bijli's device data plugs in here.")
        with st.expander("Upload home device data"):
            widgets.homes_upload(pid)
        st.markdown("#### Notes")
        for n in p["notes"][::-1]:
            st.caption(f"{n['time'][:10]} · {n['text']}")
        note = st.text_input("Add a note", key="note_in")
        if note and st.button("Save note"):
            projects.add_note(pid, note)
            st.rerun()

    st.markdown(f"#### The hourly table · {y} weather")
    st.dataframe(df.head(8760), height=320, hide_index=True,
                 column_config={c: st.column_config.Column(ui_label, help=help_) for c in df.columns
                                for ui_label, help_ in [dictionary.column_help(c)]})
    st.download_button(f"Download {y} (CSV)", df.to_csv(index=False).encode(), f"{p['name']} {y}.csv")
    with st.expander("Delete this project"):
        if st.button("Delete for good", type="secondary"):
            database.delete_project(pid)
            st.session_state.pop("pid", None)
            st.switch_page("app/projects.py")
