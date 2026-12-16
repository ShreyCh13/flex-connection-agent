# Flexible connection analyst

A data center developer can plug a 200 MW site into a crowded grid **now**, on a flexible connection, instead of
waiting about four years for an upgrade. The catch: in any hour where the zone's load plus the site would go over the
zone's limit, the site must cut. Enrolled homes can take part of the cut for a few hours a day; backup power or
pausing compute covers the rest. **How often is the site cut, what do homes cover, what's left, what does it cost,
and how does that compare with waiting?**

This app answers that for any site in any zone, across 51 years of real weather, with an AI analyst you can talk to.
It never gives a verdict: the developer decides.

**[Live app](https://shreych13-flex-connection-agent-app-sf1pep.streamlit.app/)** ·
[plain-English walkthrough and demo script](docs/WALKTHROUGH.md)

## Find your way around

| Folder | What's in it | Start with |
|---|---|---|
| [`screens/`](screens/) | What you see: one file per page | `project.py` |
| [`agents/`](agents/) | The AI: the chatbot, its tools, the research agent, the learning loop, the checks | `analyst.py` |
| [`engine/`](engine/) | The machinery, no AI: gets public data, stores it, calculates every number | `calculate.py` |
| [`data/`](data/) | Data only: **the database** ([`data/database/`](data/database/)), public datasets, sample files to upload | `database/README.md` |
| [`docs/`](docs/) | A plain-English walkthrough and a 7-minute demo script | `WALKTHROUGH.md` |

`app.py` starts the app. Each folder has its own short README.

```mermaid
flowchart LR
    S["screens/<br/>what you see"] --> A["agents/<br/>the chatbot + its tools"]
    S --> E["engine/<br/>fetch · store · calculate"]
    A --> E
    E --> D[("data/<br/>database · datasets")]
```

## The idea in four parts

```mermaid
flowchart LR
    subgraph IN["1 · Inputs, for each project"]
        F["Fetchers<br/>zone load · weather"]
        U["Uploads<br/>your files · Bijli's home data"]
        R["Research agent<br/>web search, with sources"]
        A["Assumptions<br/>the case's values"]
    end
    subgraph DATA["2 · Data: one hourly table per project"]
        T["zone load · temperature · weather event<br/>home load by device × flexible share<br/>site · limit · cut<br/>grid · room made by homes · backup · paused<br/>costs · grid price"]
        W["× 51 weather years<br/>1975-2025 on today's grid"]
    end
    subgraph AG["3 · The analyst (chatbot)"]
        O["Orchestrator<br/>Claude + 13 tools + skills"]
        C["Number check<br/>every number from a tool"]
    end
    subgraph MEM["Memory + learning"]
        DB[("Database<br/>projects · notes · chats<br/>feedback · logs · lessons")]
        L["Lessons agent<br/>feedback → lessons you approve"]
        E["Recheck + evals<br/>a second calculation · 31 checks"]
    end
    subgraph UI["4 · Screens"]
        P["Projects · Project · New project<br/>Ask (also a pop-up) · Behind the scenes"]
    end
    IN --> T --> W --> O
    O --> C --> P
    P -- "questions, edits, thumbs" --> O
    O <--> DB
    DB --> L --> O
    W --> E --> DB
```

**1 · Inputs.** Every input can arrive four ways, and the app remembers which: **fetched** by plain code from a
fixed public source (EIA-930 zone load for 83 zones, 51 years of hourly weather), **uploaded** (your own load, or home
device data from a partner such as Bijli), **researched** by an agent that searches the web and cites its sources,
or **assumed** (the case's value). Every input shows its source next to it.

**2 · Data.** One table per project, one row per hour, in this order: zone load · temperature · weather event (heat
wave or cold snap) · homes' share of zone load (it moves hour by hour) · home load by device (air conditioning,
electric heating, water heaters, EV chargers, everything else, plus any new device an upload brings) · what homes can
turn down (each device × its flexible share between 0 and 1 × enrolled homes) · site load · zone limit · cut ·
**where the site's load came from** (grid under the limit + grid room made by homes + backup + paused, always adding
up to the site) · grid price · costs. A **semantic layer** defines every column once with its "?" text, and maps other
people's names (`HVAC_Cooling_kW`, `Space_Heat`) to the right device.

**3 · The analyst.** One chatbot, on its own page and as a pop-up on every page. It answers the case's question,
runs what-ifs and stress tests, sets up projects, researches figures and draws charts, through 13 tools. Every number
it writes must appear in a tool's output; if not, the answer goes back once. Around it:
- **Memory:** one database holds projects, notes, chats, thumbs up and down, every log, and lessons.
- **Self-improvement:** a lessons agent reads thumbs-down answers, failed checks and errors and proposes lessons. You
  approve each one, and approved lessons join the analyst's instructions.
- **Evals:** a second, plain calculation rechecks the headline numbers after every change, and 31 checks plus 8 live
  questions run on every code change.

**4 · Screens.** **Projects:** a card per site with hours cut, cost per year and NPV vs waiting, plus the spread over
51 weather years. **Project:** four tabs.
- **Answer:** any day, hour by hour; when cuts happen.
- **Weather and risk:** three plain questions: how much the weather changes the answer (typical, 1-in-10 bad,
  worst), what makes a bad year bad (heat waves), and what if it gets worse than the record (preset scenarios).
- **Data and setup:** one card per column of the table (zone load and limit, temperature, homes by device, site
  load, grid price), each showing its source and its series, with Fetch / Upload / Research, and the analyst pinned
  beside the cards. The case's single numbers stay folded away.

- **Output:** the results for each of 51 weather years, and the full hourly table, as CSV (one year, or all 51 in a
  zip).

Anything slow (a fetch, an upload, research, the analyst) shows what it's doing in a small tab in the bottom-right
corner. **New project** sets up a site in seconds. **Ask** is the analyst full-page. **Behind the scenes** holds the
checks, logs and lessons.

### How the AI is kept in check

The analyst can do almost anything a person can in the app, but it can't change a project on its own.

| Rail | What it means |
|---|---|
| **It proposes, you approve** | Any change from the analyst or the research agent (a new limit, a flexible share, another zone or city, a note) waits as a card with **Apply**, **Edit** and **Discard**. It's never saved by the AI |
| **Values in range** | Each input has an allowed range; the zone limit must sit near the zone's own peak; a flexible share is 0 to 1. Out-of-range values are refused with the reason |
| **Checked after saving** | After a change is applied, the app checks the new value is the one actually in use |
| **Undo** | Every change keeps the project as it was. The History list on Data and setup has **Undo** |
| **Every number traced** | Each number in an answer must appear in a tool's output, or the answer goes back once |
| **Places are checked** | City lookups are US-only and shown before anything is fetched; a project whose load doesn't follow its weather gets a warning |
| **No code, capped effort** | The analyst can't run code; it has at most 14 steps per question and limited web searches |
| **Tested** | 31 offline checks and 8 live questions, including a request to save one value and set an impossible one |

### How weather drives everything

Temperature → zone load (a fit by hour of day) → home load by device → what homes can turn down → cuts → cost.
- **Spread:** replaying each of 51 real weather years on today's grid gives 51 possible years. "Typical" is the
  middle one, shown with the 1-in-10 bad and the worst.
- **Weather events:** heat waves and cold snaps are labelled. About half of Pepco's cut hours fall inside them.
- **Stress tests:** worse than anything on record, such as hotter or longer heat waves, more load growth or a lower
  limit.

## Assumptions

| | Value | Source |
|---|---|---|
| Zone load | Hourly, 2022–2025, 83 zones | Real: EIA-930 |
| Temperature | Hourly, 1975–2025 | Real: ERA5 reanalysis (Open-Meteo) |
| Limit | Latest-year peak − 350 MW (Pepco: 5,763 MW) | The case |
| Site, wait, homes, backup, pausing | 200 MW flat · 4 years · ≤4 h/day at $150/MWh, best hour 70 MW · $250 · $600 | The case |
| $600 pausing cost | Margin **after** paying for power, so also what each MWh run earns. The power bill is context only | Assumed |
| Homes' share of zone energy | Pepco 33.75%; others 35% until researched | EIA-861 2024; assumed |
| Home devices | Homes take 55% of heating and cooling load; water heating 13% and EVs 2% of the rest | Modeled |
| Flexible shares | AC 0.30 · electric heating 0.20 · water heaters 1.0 · EVs 1.0 · everything else 0 | Assumed, editable |
| Homes called | The hours with the most cut each day, as if the day-ahead forecast were right | Simplification |
| Load growth · discount rate | 1%/yr · 8% | Placeholders |

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # add ANTHROPIC_API_KEY; optional DATABASE_URL=postgresql://...
.venv/bin/streamlit run app.py
.venv/bin/python -m agents.evals           # EVALS=offline for no API calls
```

**The database:** on your computer it's one file, `data/database/local.db`. Online, set `DATABASE_URL` to any Postgres
(Neon's free tier works) so projects and chats survive restarts. More in [`data/database/`](data/database/).

## What I'd build next

1. **Real home flexibility:** measured enrollment and turn-down by device from a live program. The upload slot and
   device matching already accept it.
2. **The utility's real terms:** limits by season or hour, notice periods, caps on how often the site can be cut.
3. **Hourly zone prices,** to value each cut hour and to price backup off gas.
4. **Day-ahead forecast error,** so homes are called on a forecast rather than with hindsight.
5. **Scheduled refresh:** fetchers monthly and the lessons agent weekly, with a person approving.
6. **Teams:** shared projects, comments on numbers, an exportable project page.
