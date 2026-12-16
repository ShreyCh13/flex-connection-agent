# Flexible connection analyst

A data center developer can plug a 200 MW site into a crowded grid **now**, on a flexible connection, instead of
waiting about four years for an upgrade. The catch: in any hour when the zone's load plus the site would go over the
zone's limit, the site must cut back. Homes can take part of the cut for a few hours a day; backup power or pausing
covers the rest.

**How often is the site cut, how much do homes cover, what's left, what does it cost, and how does that compare with
waiting?** This app answers that for any site in any US grid zone, across 51 years of real weather, with an AI analyst
you can talk to. It shows the numbers and their sources; the developer decides.

**[Open the live app](https://shreych13-flex-connection-agent-app-sf1pep.streamlit.app/)** ·
[How it works, in detail](docs/HOW_IT_WORKS.md) · [Walkthrough and demo script](docs/WALKTHROUGH.md)

---

## What a developer gets

| | |
|---|---|
| **The answer** | Hours and MWh cut and when, what homes cover, what's left for backup or pausing, the cost per year, and the value of connecting now against waiting (NPV). Every number has a "?" that explains it |
| **Weather risk in plain words** | A typical year, a bad year (1 in 10) and the worst year on record, from 51 years of real weather; what makes bad years bad (heat waves); and what if it gets worse than anything on record |
| **Data with its sources** | One card per data series (zone load, weather, homes by device, site load, grid price), each saying where it came from, with Fetch, Upload and Research |
| **An analyst to talk to** | A chat panel on the right of every page. It answers, runs what-ifs and stress tests, sets up projects and researches figures. Drop files in it (a zone's load, home devices, a site plan, prices, a utility letter as PDF, Word, email or text) and it reads them, cleans the tables into hourly series with checks, and sets up a project or proposes the changes. Anything it wants to change waits for you to **Apply**, **Edit** or **Discard** |
| **Everything downloadable** | Results for each weather year and the full hourly table, as CSV |

---

## What's built today

Three parts: the data, the agents that work on it, and the screens you use. Dashed boxes aren't built or connected yet.

```mermaid
flowchart TB
    subgraph D["1 · Data"]
        direction LR
        EIA["Zone load<br/>EIA-930 file in the repo, 2022–2025"]
        WX["Weather<br/>pulled live, 1975–2025"]
        HOME["Home devices<br/>modeled"]
        BID["Bidgely feed<br/>not connected"]
        TAB["Hourly table<br/>2025 metered + 50 years fitted"]
        PRICE["Grid price<br/>modeled from load"]
        UP["Your uploads<br/>screens or the chat"]
    end
    subgraph A["2 · Agents"]
        direction LR
        ORCH["Analyst<br/>Claude + 15 tools"]
        RES["Research agent<br/>live web search"]
        FET["Fetchers<br/>plain code"]
        GR["Guardrails<br/>propose · apply · undo"]
        NUM["Number check<br/>every answer"]
        RC["Recheck<br/>after every change"]
        EV["Evals<br/>run by hand"]
        MEM["Memory<br/>SQLite, resets online"]
        LES["Lessons agent<br/>on a button"]
        PG["Lasting database<br/>not connected"]
    end
    subgraph U["3 · Screens, live on Streamlit"]
        direction LR
        PJ["Projects"]
        PV["A project<br/>four tabs"]
        PAN["Analyst panel"]
        CHK["Behind the scenes<br/>logs, lessons"]
    end
    D <-->|"tools read it · fetch, upload, apply"| A
    A <-->|"answers, proposals · questions, Apply"| U
    classDef notyet stroke-dasharray: 5 5
    class BID,PG notyet
```

| | Real and working | Real, but narrower than it sounds | Modeled or not connected |
|---|---|---|---|
| **Data** | Weather, pulled live from Open-Meteo (1975–2025) | Zone load is real EIA-930, read from a file saved in the repo (83 zones, 2022–2025), not pulled live. Only 2025 is metered load; the other 50 years are rebuilt from weather | Home devices and flexible shares (modeled); grid price (modeled unless uploaded); site load (flat 200 MW unless uploaded); Bidgely (an upload slot, tested only with a simulated sample file) |
| **Agents** | The analyst and its 15 tools (files dropped in the chat included); the research agent; propose → apply → undo; the number check; the recheck after every change | Fetchers are plain code, not AI. The lessons agent runs when you click its button. The evals run when I run them, not on every push | A lasting online database: the code supports Postgres, but none is connected, so the public app forgets projects and chats when it restarts |
| **Screens** | Projects, a project (four tabs), the analyst panel, Behind the scenes, CSV downloads | | |

---

## How the pieces talk

```mermaid
flowchart LR
    U(["You"])
    subgraph S["screens/ · what you see"]
        direction TB
        P["Pages"]
        PAN["Analyst panel"]
        CARD["Proposal cards<br/>Apply · Edit · Discard"]
    end
    subgraph A["agents/ · the AI"]
        direction TB
        AN["Analyst"]
        T["15 tools"]
        R["Research agent"]
        L["Lessons agent"]
    end
    subgraph E["engine/ · no AI"]
        direction TB
        PR["projects"]
        CA["calculate"]
        FE["fetchers"]
    end
    DB[("data/database")]
    CL{{"Claude"}}
    PUB{{"EIA · Open-Meteo"}}
    U --> P & PAN & CARD
    PAN -- question --> AN
    AN <-- every step --> CL
    AN -- uses --> T
    T -- reads numbers --> CA
    T -- proposes --> CARD
    T --> R
    CARD -- Apply --> PR
    P -- reads --> CA
    PR -- fetches --> FE
    FE --> PUB
    PR -- saves --> DB
    CA -- reads --> DB
    DB -- feedback and logs --> L
    L -- approved lessons --> AN
```

Three rules hold it together:
1. **Code computes every number.** Claude chooses what to look at; the engine does the arithmetic. Every number in an
   answer must appear in a tool's output, or the answer is sent back once.
2. **The AI proposes, a person applies.** The analyst and the research agent can suggest any change; nothing is saved
   until you click Apply.
3. **Everything is kept in one database.** Projects, files, chats, feedback, logs and lessons, and every change can
   be undone. On your computer that database lasts. The public app isn't connected to a lasting database yet, so it
   starts fresh after a restart.

The [detailed guide](docs/HOW_IT_WORKS.md) has the step-by-step flows (opening a project, asking a question, a change
from proposal to undo, research, learning), the database, and a file-by-file walkthrough of the code.

---

## Where things are

| Folder | What's in it | Start with |
|---|---|---|
| [`screens/`](screens/) | What you see: one file per page, plus the shared pieces | `project.py` |
| [`agents/`](agents/) | The AI: the analyst, its 15 tools and skills, the research agent, the lessons loop, the checks | `analyst.py` |
| [`engine/`](engine/) | The machinery, no AI: fetches public data, saves changes, calculates every number | `calculate.py` |
| [`data/`](data/) | Data only: **the database** ([`data/database/`](data/database/)), public datasets, sample files to upload | `database/README.md` |
| [`docs/`](docs/) | How it works in detail, and the walkthrough | `HOW_IT_WORKS.md` |

`app.py` starts the app. Each folder has a short README with one line per file.

---

## How the AI is kept in check

| Rail | What it means |
|---|---|
| **It proposes, you approve** | Any change from the analyst or the research agent (a limit, a flexible share, another zone or city, a note) waits as a card. It's never saved by the AI |
| **Values in range** | Every input has an allowed range; the limit must sit near the zone's own peak; a flexible share is 0 to 1. Out-of-range values are refused with the reason |
| **Checked after saving** | After a change is applied, the app checks the new value is the one actually in use |
| **Undo** | Every change keeps the project as it was; History on Data and setup has **Undo** |
| **Every number traced** | Each number in an answer must come from a tool, or the answer goes back once |
| **Places checked** | City lookups are US-only and shown before anything is fetched; a project whose load doesn't follow its weather gets a warning |
| **Bounded** | No running code; at most 14 steps per question; limited web searches; a question cap per visitor online |
| **Rechecked** | A second calculation rechecks the numbers after every change, automatically |
| **Tested** | 37 offline checks and 9 live questions in `agents/evals.py`. They run when started by hand (`python -m agents.evals`), not automatically on each push |

---

## How the numbers are made

Temperature → zone load → home load by device → what homes can turn down → cuts → cost.

1. **A weather fit** learns how the zone's load follows temperature, hour by hour (87–89% of the movement for Pepco).
2. **51 weather years:** every year of weather since 1975 is replayed on today's grid. The latest year is the real
   metered load.
3. **Homes:** each device's load × its flexible share × the share of homes enrolled = what homes can turn down.
4. **The rules, every hour:** cut = zone + site − limit; homes take up to 4 hours a day; backup covers the rest if
   cheaper than pausing; pausing covers what's left.
5. **Typical, 1-in-10 bad and worst** years, and the NPV of connecting now against waiting.

All 51 years run at once in about a fifth of a second, so every change reruns everything.
[More detail](docs/HOW_IT_WORKS.md#3-how-the-numbers-are-made).

---

## Assumptions

| | Value | Source |
|---|---|---|
| Zone load | Hourly, 2022–2025, 83 zones | Real: EIA-930, saved in the repo (not pulled live) |
| Temperature | Hourly, 1975–2025 | Real: ERA5 reanalysis, pulled live from Open-Meteo and cached |
| Grid price · site load | Modeled from zone load · flat 200 MW | Modeled, unless you upload your own |
| Limit | Latest-year peak − 350 MW (Pepco: 5,763 MW) | The case |
| Site, wait, homes, backup, pausing | 200 MW flat · 4 years · ≤ 4 h/day at $150/MWh, best hour 70 MW · $250/MWh · $600/MWh | The case |
| $600 pausing cost | Margin **after** paying for power, so also what each MWh run earns; the power bill is context only | Assumed |
| Homes' share of zone energy | Pepco 33.75%; other zones 35% until researched | EIA-861 2024; assumed |
| Home devices | Homes take 55% of heating and cooling load; water heating 13% and EVs 2% of the rest | Modeled |
| Flexible shares | AC 0.30 · electric heating 0.20 · water heaters 1.0 · EVs 1.0 · everything else 0 | Assumed, editable |
| Homes called | The hours with the most cut each day, as if the day-ahead forecast were right | Simplification |
| Load growth · discount rate | 1%/yr · 8% | Placeholders |

---

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # add ANTHROPIC_API_KEY; optional DATABASE_URL=postgresql://...
.venv/bin/streamlit run app.py
.venv/bin/python -m agents.evals           # EVALS=offline for no API calls
```

**The database:** on your computer it's one file, `data/database/local.db`, and it lasts. The public app has no
lasting database yet, so it starts fresh after a restart. Setting `DATABASE_URL` to any Postgres (Neon's free tier
works) fixes that with no code change. More in [`data/database/`](data/database/).

---

## What I'd build next

1. **Real home flexibility:** measured enrollment and turn-down by device from a live program such as Bidgely's. The
   upload slot and device matching already accept it; there's no feed yet.
2. **The basics that aren't connected yet:** a lasting online database (Neon), a live zone-load pull instead of the
   saved file, and the evals running on every push.
3. **The utility's real terms:** limits by season or hour, notice periods, caps on how often the site can be cut.
4. **Hourly zone prices,** to value each cut hour and to price backup off gas.
5. **Day-ahead forecast error,** so homes are called on a forecast rather than with hindsight.
6. **Scheduled refresh:** fetchers monthly and the lessons agent weekly, with a person approving.
7. **Teams:** shared projects, comments on numbers, an exportable project page.
