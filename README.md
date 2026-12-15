# Flexible connection analyst

A chat agent for a data center developer offered a **flexible connection**: connect a 200 MW site now instead of
waiting about four years for a grid upgrade, but cut grid draw in any hour where zone load plus the site would exceed
the zone's limit. Enrolled homes can turn down up to 4 hours a day to take part of the cut; backup or pausing covers
the rest. Ask it anything in plain English ("how many hours are we cut?", "what does covering them cost?", "what if
summers run hotter?"), or drop in your own load data. It answers from data, shows its steps, and never gives a verdict.

**[Live app](https://shreych13-flex-connection-agent-app-sf1pep.streamlit.app/)** · plain-English
[walkthrough](docs/WALKTHROUGH.md) with a demo script

## Architecture

```
app.py          chat (files can be attached) · sidebar: tables, the case at a glance, assumptions
   │
agent.py        Claude Opus 5.5 in a tool loop → answer → number check (every number must come from a tool) → trace
   │
tools.py        11 tools, each defined once (group, description, inputs, code)
   │
   ├── workspace.py   tables: `hours` + uploads + saved + sim_*; profile; read-only SQL (DuckDB, no file access)
   ├── analysis.py    summary per weather year · what-if · NPV          (works on any result table)
   └── model.py       assumptions → weather → home load by device → what homes can turn down → cut rules
                         │
                      data.py   real inputs lined up hour by hour
```

The design rule: **Claude decides what to look at; code computes every number.** One standard hourly result table
comes out of `model.py`, whether the load is the case's or an upload, so every summary, chart and NPV works on both.

## Tools the agent calls

| Group | Tool | What it does |
|---|---|---|
| data | `list_tables` | Every table in the session |
| | `profile_table` | Columns, types, missing values, ranges; time span, step, gaps, time-zone conversion |
| | `run_sql` | One read-only SELECT across all tables, joins allowed |
| | `save_table` | Keep a query's result as a new table (uploads are never changed) |
| model | `case_info` | Sources, what's real / modeled / simulated, columns, the weather fit, assumptions |
| | `case_answer` | The case's question per weather year: cuts and when, homes, what's left, cost, waiting |
| | `what_if` | Before and after a change to the assumptions, per weather year, with NPV |
| | `money` | NPV of connecting now minus waiting, by discount rate and margin; whole project with capex |
| | `simulate_load` | The cut rules on any uploaded hourly load (units, time convention, limit, home program) |
| app | `set_assumptions` | "The limit IS 5,600": changes the app's inputs; the sidebar follows |
| | `chart` | Draws a chart in the chat from a query |
| | `web_search` | Outside facts, cited (Anthropic server tool) |

## Data and assumptions

| Data | Status | Source |
|---|---|---|
| Hourly zone load, Pepco (DC / MD), 2022–2025 | Real | EIA-930 |
| Hourly temperature | Real | NOAA, Reagan National; ERA5 reanalysis fills Sep–Dec 2025 (flagged) |
| Daily power and gas prices | Real | EIA (PJM West, Henry Hub); context only |
| Homes' share of zone load, 33.75% | Real | EIA-861 2024 |
| Load vs temperature | Modeled | Least-squares fit, R² 0.91 (cooling above 68°F, heating below 55°F, by hour) |
| Home load by device | Modeled | AC = homes' share of weather-driven load; water heaters 13%, EVs 2% of home energy |
| What homes can turn down | Simulated | AC 30%, water heaters and EVs 100%, enrollment sized so the best hour is 70 MW |

Case inputs: 200 MW flat site; limit = 2025 peak − 350 MW (5,763 MW); 4-year wait; homes up to 4 h/day at $150/MWh,
chosen day-ahead; backup $250/MWh; pausing $600/MWh (also the margin lost by waiting); 8% discount rate (placeholder).
Each real weather year is a case, rescaled to 2025 energy; none is called "likely". All are editable in the app or by
telling the agent. `samples/` has a real, deliberately messy upload to try: ERCOT Dallas–Fort Worth 2024 in kW, Central
time with UTC offsets, 30 hours missing.

## Evals

`.venv/bin/python evals.py` (`EVALS=offline` for no API calls):
- **15 model checks:** energy balances every hour, homes ≤ 4 h/day, levers move the right way, NPV matches a hand
  calculation, reruns in under 2 seconds.
- **9 workspace checks:** the messy upload is read, converted and profiled correctly, SQL can't touch files, uploads
  can't be overwritten, the number check works.
- **5 loop checks:** a scripted stand-in for Claude covers bad SQL, made-up numbers, long searches, setting
  assumptions mid-run and the turn cap.
- **11 live questions:** one per kind (what happened, why, what if, a fact, money, how sure, a chart, an upload), plus
  out of scope and a request for a verdict.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # add ANTHROPIC_API_KEY
.venv/bin/streamlit run app.py
.venv/bin/python -m flexconnect.agent "Why is 2024 so much worse than 2022?"
```

## What I'd build next

1. **Real home flexibility:** enrollment and measured turn-down from a live program replace the simulated layer;
   nothing downstream changes.
2. **More weather:** decades of NOAA history per station, so "four weather years" becomes a distribution.
3. **The utility's real terms:** limits by season or hour, notice periods, caps on how often the site can be cut.
4. **Hourly zonal prices** (PJM Data Miner), to value each cut hour.
5. **Any zone in one step:** the load data covers 83 zones; add a weather station and a homes' share per zone.
6. **Saved sessions:** keep a developer's uploads, assumptions and chats between visits.
