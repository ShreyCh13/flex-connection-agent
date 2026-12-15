"""
Set up - "tell us about this site". The developer hands over whatever they have, in any shape: the utility's offer,
emails, a term sheet, a spreadsheet, their own notes. The analyst reads it, suggests the inputs it finds (each with the
developer's own words as its source) and keeps the facts that fit no input. Nothing is set until the developer accepts.

The field-by-field form is still here, behind a switch, for anyone who would rather type the numbers.
"""
import io

import pandas as pd
import streamlit as st

from flexconnect import connectors, data, homes, intake, sites, table
from views import common

ss = st.session_state
MIN = {"dc_mw": 1.0, "wait_years": 1.0, "life_years": 1.0, "temp_shift_f": -30.0, "growth_pct": -5.0}
MAIN = [name for items in table.INPUT_GROUPS.values() for name, _, _, shown in items if shown]      # the inputs worth showing first


def _edit(name, key):
    s = common.site()
    try:
        sites.set_input(s, name, ss[key], "you", "typed in Set up")
        common.save()
    except Exception as e:
        ss.setup_error = f"{table.LABELS.get(name, name)}: {e}"


def _hand_over(s, text, files):
    """Read what was pasted and uploaded, keep it with the site, and ask the analyst to work through it."""
    took, problems = [], []
    if text.strip():
        intake.add(s, f"Pasted notes, {pd.Timestamp.now():%b %d %H:%M}", text.strip()[:intake.PER_FILE])
        took.append(f"pasted notes ({len(text.strip()):,} characters)")
    for f in files or []:
        content = f.getvalue()
        if f.name.lower().endswith(".csv"):
            try:                                             # a home program's own hourly data is data, not reading matter
                _, summary = homes.read_profile(io.BytesIO(content))
                ss.home_file = {"name": f.name, "content": content, "summary": summary}
                continue
            except ValueError:
                pass
        words, problem = intake.read(f.name, content)
        if problem:
            problems.append(problem)
        else:
            intake.add(s, f.name, words)
            took.append(f.name)
    common.save()
    if took:
        ss.queued, ss.queued_show = intake.INSTRUCTION, "Here is what I have on this site: " + ", ".join(took) + "."
    ss.intake_round = ss.get("intake_round", 0) + 1          # clears the box and the uploader
    ss.intake_problems = problems


def _home_file(s):
    """A home program's own data that arrived with the hand-over: checked, and used only on a click."""
    f = ss.get("home_file")
    if not f:
        return
    with st.container(border=True):
        m = f["summary"]
        st.markdown(f"**{f['name']}** looks like a home program's own data: {m['best_hour_mw']:g} MW at its best hour ({m['best_hour']}), "
                    f"{m['average_mw']:g} MW on average.")
        use, skip = st.columns(2)
        if use.button("Use it in place of the example program", type="primary", width="stretch"):
            path = sites.store_upload(common.root(), s, f["content"])
            sites.set_input(s, "home_profile", path, "you", f"{f['name']}: best hour {m['best_hour_mw']:g} MW")
            common.save()
            ss.pop("home_file")
            st.rerun()
        if skip.button("Leave it", width="stretch"):
            ss.pop("home_file")
            st.rerun()


def _fields(s, a):
    """The form: one box per input, for anyone who would rather type the numbers."""
    more = st.toggle("Show every input", key="more")
    for group, items in table.INPUT_GROUPS.items():
        shown = [i for i in items if i[3] or more or i[0] in s["inputs"]]
        if not shown:
            continue
        st.markdown(f"**{group}**")
        for n, label, step, _ in shown:
            _, words, note = sites.source(s, n)
            c1, c2 = st.columns([3, 2])
            key = f"in_{s['id']}_{n}_{s.get('rev', 0)}"
            c1.number_input(label, value=None if a[n] is None else float(a[n]), step=float(step), min_value=MIN.get(n, 0.0),
                            key=key, on_change=_edit, args=(n, key))
            c2.markdown("<div style='height:1.9rem'></div>", unsafe_allow_html=True)
            c2.caption(words + (f" · {note}" if note else ""))


def _home_program(s, a):
    st.markdown("If a home flexibility program has shared what its devices can turn down, load it here and it replaces the example "
                "program. One row per month and hour: `month, hour, hvac_mw, wh_mw, ev_mw`.")
    if a.get("home_profile"):
        _, _, note = sites.source(s, "home_profile")
        st.success(f"In use: {note}")
        if st.button("Go back to the example program"):
            sites.set_input(s, "home_profile", None)
            common.save()
            st.rerun()
    up = st.file_uploader("A home program's file (CSV)", type="csv", key=f"up_{s['id']}_{s.get('rev', 0)}")
    if up is not None:
        content = up.getvalue()
        try:
            _, summary = homes.read_profile(io.BytesIO(content))
            st.markdown(f":material/check_circle: The file reads cleanly. Best hour {summary['best_hour_mw']:g} MW ({summary['best_hour']}); "
                        f"average {summary['average_mw']:g} MW; by device: heating and cooling {summary['share_by_device_pct']['hvac']}%, "
                        f"water heaters {summary['share_by_device_pct']['wh']}%, EV charging {summary['share_by_device_pct']['ev']}%.")
            if st.button("Use this file", type="primary"):
                path = sites.store_upload(common.root(), s, content)
                sites.set_input(s, "home_profile", path, "you", f"{up.name}: best hour {summary['best_hour_mw']:g} MW")
                common.save()
                st.rerun()
        except ValueError as e:
            st.error(f"This file can't be used yet: {e}")
    st.markdown("**Or connect to a home program.** A program's own system can share its data directly, with no file to pass around. "
                "The one connected here is a stand-in that serves the example program.")
    if st.button("Look for connected programs"):
        try:
            ss.programs = connectors.home_programs()
        except Exception as e:
            st.error(f"Could not reach the home-program connection: {e}")
    for prog in ss.get("programs", []):
        c1, c2 = st.columns([4, 1])
        c1.markdown(f"**{prog['name']}** · {prog['zone']} · best hour {prog['best_hour_mw']:g} MW")
        c1.caption(prog["basis"])
        if c2.button("Use", key=f"prog_{prog['id']}", width="stretch"):
            try:
                text, meta = connectors.home_profile_csv(prog["id"])
                _, summary = homes.read_profile(io.StringIO(text))               # checked exactly like an upload
                path = sites.store_upload(common.root(), s, text.encode())
                sites.set_input(s, "home_profile", path, "connector", f"{meta['name']}: best hour {summary['best_hour_mw']:g} MW")
                common.save()
                st.rerun()
            except Exception as e:
                st.error(f"That program's data can't be used yet: {e}")
    template = data.ROOT / "data" / "home_program_template.csv"
    if template.exists():
        st.download_button("Download a template (the example program, by month and hour)", template.read_bytes(),
                           file_name="home_program_template.csv", mime="text/csv")


def render():
    s, a = common.site(), common.assumptions()
    has_key = bool(common.os.environ.get("ANTHROPIC_API_KEY")) and not ss.get("key_problem")
    main, side = st.columns([2, 1], gap="large")
    with main:
        if ss.get("setup_error"):
            st.error(ss.pop("setup_error"))
        name = st.text_input("Site name", s["name"], key=f"name_{s['id']}")
        if name and name != s["name"]:
            s["name"] = name
            common.save()

        # ---- hand over whatever you have ------------------------------------------------------------------------------
        st.markdown("##### Tell us about this site")
        st.caption("Paste or drop in whatever you have, in any shape: the utility's offer, emails, a term sheet, a spreadsheet, your own "
                   "notes. The analyst reads it, suggests what to set, and tells you what it means for the site. Nothing changes until you accept.")
        n = ss.get("intake_round", 0)
        text = st.text_area("What you have", key=f"intake_text_{s['id']}_{n}", height=170, label_visibility="collapsed",
                            placeholder="For example: the utility's letter says the zone can carry 5,600 MW and the upgrade should take three "
                                        "years. Cuts are capped at 100 hours a year with two hours' notice. Our generator contract is $310 per MWh.")
        files = st.file_uploader("Files", type=intake.KINDS, accept_multiple_files=True, key=f"intake_files_{s['id']}_{n}", label_visibility="collapsed")
        if st.button("Read it", type="primary", disabled=not has_key):   # always live, so one click after typing is enough
            if text.strip() or files:
                _hand_over(s, text, files)
                st.rerun()
            ss.intake_problems = ["Paste something or add a file first."]
        for problem in ss.pop("intake_problems", []):
            st.warning(problem)
        _home_file(s)

        if s["materials"] or s["notes"]:
            with st.container(border=True):
                if s["notes"]:
                    st.markdown("**Kept for this site**")
                    for k, note in enumerate(s["notes"]):
                        c1, c2 = st.columns([12, 1])
                        c1.markdown(f"- {note['fact']}" + (f"  \n  <span style='opacity:.7;font-size:.85rem'>“{note['quote']}”</span>" if note.get("quote") else ""),
                                    unsafe_allow_html=True)
                        if c2.button(":material/close:", key=f"drop_note_{k}", help="Remove this"):
                            s["notes"].pop(k)
                            common.save()
                            st.rerun()
                if s["materials"]:
                    st.markdown("**On file**")
                    for k, m in enumerate(s["materials"]):
                        c1, c2 = st.columns([12, 1])
                        c1.markdown(f"- {m['name']} · {len(m['text']):,} characters")
                        if c2.button(":material/close:", key=f"drop_material_{k}", help="Remove this"):
                            s["materials"].pop(k)
                            common.save()
                            st.rerun()

        # ---- what the analysis is using ---------------------------------------------------------------------------------
        st.markdown("##### What the analysis is using")
        names = MAIN + [k for k in s["inputs"] if k not in MAIN and k in table.LABELS]
        rows = sites.inputs_table(s, names)
        st.dataframe(pd.DataFrame([{"Input": r["input"], "Value": common.fmt(r["value"]),
                                    "Where it came from": r["source"] + (f" · {r['note']}" if r["note"] else "")} for r in rows]),
                     hide_index=True, width="stretch")
        st.caption(f"Zone: {data.ZONE_NAMES.get(s['zone'], s['zone'])}. Anything you have not given starts from the case's values.")
        if st.toggle("Change the details myself", key="fields"):
            _fields(s, a)

        with st.expander("A home program's own data"):
            _home_program(s, a)

        st.markdown("##### Look it up")
        st.caption("The analyst searches the web for this site's terms: the utility's offer rules, the load forecast, generator permits and "
                   "home programs. What it finds comes back with its link, for you to accept.")
        if st.button("Research this site", disabled=not has_key):
            ss.queued = "/research"
            st.rerun()

        if s["inputs"] and st.button("Go back to the case's values"):
            for name_ in list(s["inputs"]):
                sites.set_input(s, name_, None)
            common.save()
            st.rerun()
    with side:
        common.chat("setup")
