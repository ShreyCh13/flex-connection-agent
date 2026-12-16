# Flexible connection analyst

A data center developer can connect a site **now** on a flexible connection instead of waiting about four years for a
grid upgrade. The catch: in any hour where zone load plus the site would go over the zone's limit, the site must cut.
Enrolled homes can take part of the cut for a few hours a day; backup power or pausing compute covers the rest.

This app sets up projects (a site in a zone), runs each one against **51 years of real weather**, and has an
**analyst agent** that answers plain-English questions, sets up new projects, researches missing figures and runs
stress tests. It never gives a verdict: the developer decides.

**[Live app](https://shreych13-flex-connection-agent-app-sf1pep.streamlit.app/)** ·
[plain-English walkthrough](docs/WALKTHROUGH.md)

## How it fits together

```
 DATA (one table per project, one row per hour)      AGENTS                         MEMORY (database)
 ─────────────────────────────────────────────       ──────                         ─────────────────
 zone load · temperature · weather event        ◄── fetchers (EIA-930, Open-Meteo)  projects + notes
 homes' share · home load by device (0-1 flex)  ◄── uploads (Bijli's slot)          files (series)
 site load · limit · what homes can turn down   ◄── research agent (web search)     chats
 grid / homes' room / backup / paused           ──► analyst agent (16 tools)        feedback
 costs · grid price                             ──► lessons agent (learning loop)   logs · lessons
                                                    independent recheck + evals
```

| Layer | Files | What it does |
|---|---|---|
| Semantic layer | `flexconnect/schema.py` | Every input, column, home device and headline number defined once, with its "?" text. Device names from uploads (e.g. `HVAC_Cooling_kW`) map to known devices |
| Data | `sources.py`, `projects.py` | Fetchers, upload reader, project setup. Every input records where it came from: the case, fetched, uploaded, researched, entered, assumed |
| Engine | `engine.py` | Inputs → the hourly table for all 51 weather years at once (under a second) → typical / 1-in-10 bad / worst, NPV, stress tests |
| Checks | `recheck.py`, `evals.py` | A second, plain calculation after every change; 26 offline checks + 7 live questions |
| Agents | `agent.py`, `tools.py`, `skills/` | Analyst (tool loop + number check), research, lessons |
| Memory | `store.py` | Postgres online (`DATABASE_URL`), SQLite locally |
| Screens | `app.py`, `views/`, `ui.py` | Projects · Project (Answer / Weather and risk / Data and setup) · New project · Ask · Behind the scenes. The analyst also pops up on every page |

## The hourly table

One row per hour, per weather year, in this order:
time · weather year · **zone load** · temperature · **weather event** · homes' share of zone load (varies by hour) ·
**home load by device** (air conditioning, electric heating, water heaters, EV chargers, everything else, plus any
uploaded device) · **what homes can turn down** (each device × its flexible share 0–1 × enrolled homes) · site load ·
zone limit · cut · **where the site's load came from** (grid under the limit + grid room made by homes + backup +
paused, always adding up to the site) · grid price · costs (homes, backup, paused) · power bill.

## How weather, events, stress and spread connect

1. **One chain** turns temperature into every number: temperature → zone load (a fit by hour of day, R² 0.87 Pepco,
   0.93 Dallas) → home load by device → what homes can turn down → cuts → cost.
2. **Spread:** each of 51 years of real weather (1975–2025) is replayed on today's grid: zone load = fit(that year's
   temperature) + the latest year's hour-to-hour noise. The latest year reproduces the metered load exactly. The
   result is 51 possible years: "typical" is the middle one, with the 1-in-10 bad and worst, and a worst-first view
   that reads as a chance.
3. **Weather events:** heat wave / cold snap = 3+ days in a row past the hottest (coldest) 2.5% of days. Each hour is
   labelled; the app shows the share of cut hours that fall inside events.
4. **Stress tests:** worse than the record: every heat wave hotter and longer, more years of load growth, a lower
   limit, run over all 51 years.

## Tools the analyst calls

| Group | Tool | What it does |
|---|---|---|
| projects | `list_projects` · `project_info` | Every project with headline numbers; one project's inputs and their sources, devices, notes, columns |
| | `create_project` | Place → coordinates, zone load (EIA-930), 51 years of temperature; the case's inputs |
| | `set_inputs` · `reset_inputs` · `set_devices` · `add_note` | Save a fact the user states or a researched value they accept; back to defaults; flexible shares; notes |
| data | `fetch` | The fetchers: zones, places, zone load (plain code, no AI) |
| | `research` | The research agent: web search for figures no fixed source has, returned with sources; nothing saved until the user agrees |
| | `map_columns` | The semantic layer for home device names |
| | `query` | Read-only SQL over a project's hourly table and its per-weather-year table |
| engine | `answer` · `compare` · `stress_test` | The case's question; a what-if (nothing saved); worse than the record |
| show | `chart` | Draws in the chat |
| know-how | `read_skill` | Skills: how the numbers are built, setting up a project, researching a figure |

Every number in an answer must appear in a tool result, or the answer goes back once. Every run is logged.

## Assumptions

| | Value | Source |
|---|---|---|
| Zone load | Hourly, 2022–2025 | Real: EIA-930 (83 zones) |
| Temperature | Hourly, 1975–2025 | Real: ERA5 reanalysis via Open-Meteo |
| Limit | Latest-year peak − 350 MW (Pepco 5,763 MW) | The case |
| Site, wait, homes, backup, pausing | 200 MW flat; 4 years; ≤4 h/day at $150/MWh, best hour 70 MW; $250; $600 | The case |
| $600 pausing cost | Margin **after** paying for power, so also what each MWh run earns; the power bill is shown for context only | Assumed |
| Homes' share of zone energy | Pepco 33.75%; others 35% until researched | EIA-861 2024; assumed |
| Home devices | Homes take 55% of heating/cooling load; water heating 13%, EVs 2% of the rest | Modeled (EIA RECS shares) |
| Flexible shares | AC 0.30, electric heating 0.20, water heaters 1.0, EVs 1.0, everything else 0 | Assumed; editable; replaced by uploads |
| Grid price | Average × (load / average load)² | Pepco: PJM West 2025 average (EIA); others $45 assumed |
| Load growth, discount rate | 1%/yr; 8% | Placeholders |

`samples/` has a real messy zone-load upload (ERCOT Dallas–Fort Worth 2024, kW, Central time) and a **simulated**
home-device file with odd column names (`HVAC_Cooling_kW`, `Space_Heat_kW`, `Pool_Pump_kW`…) to try the device matching.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
echo "ANTHROPIC_API_KEY=sk-ant-..." > .env        # optional DATABASE_URL=postgresql://... for shared memory
.venv/bin/streamlit run app.py
.venv/bin/python evals.py                          # EVALS=offline for no API calls
```

## What I'd build next

1. **Real home flexibility:** a live program's enrollment and measured turn-down by device (Bijli's data) replaces the
   modeled layer; the device matching and flexible shares already take it.
2. **The utility's real terms:** limits by season or hour, notice periods, caps on how often the site can be cut.
3. **Hourly zonal prices** (PJM Data Miner, ERCOT), to value each cut hour and price backup off gas.
4. **Forecast error:** homes are called day-ahead; today the engine picks the right hours with hindsight.
5. **Scheduled refresh:** the fetchers re-run monthly and the lessons agent runs weekly, with a person approving.
6. **Accounts and sharing:** projects per team, comments on numbers, an export of the project page.
