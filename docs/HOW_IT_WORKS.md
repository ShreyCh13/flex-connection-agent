# How it works

The detailed view: the architecture, the data, how every number is made, what happens step by step when you use
the app, and a walkthrough of the code, file by file. The [README](../README.md) is the one-page version; the
[walkthrough](WALKTHROUGH.md) is the demo script.

---

## 1. The big picture

Four layers, each in its own folder. Screens never calculate; the AI never calculates or saves; the engine does all
the maths and all the saving; the database remembers.

```mermaid
flowchart LR
    U(["You"])
    subgraph S["screens/ · what you see"]
        direction TB
        P["Pages<br/>Projects · Project · New · Ask"]
        PAN["Analyst panel<br/>(right side)"]
        CARD["Proposal cards<br/>Apply · Edit · Discard"]
    end
    subgraph A["agents/ · the AI"]
        direction TB
        AN["Analyst<br/>(the chatbot loop)"]
        T["15 tools"]
        R["Research agent"]
        L["Lessons agent"]
    end
    subgraph E["engine/ · no AI"]
        direction TB
        PR["projects<br/>change · propose · undo"]
        CA["calculate<br/>51 weather years"]
        FE["fetchers"]
        DBC["database code"]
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
    R <-- web search --> CL
    CARD -- Apply --> PR
    P -- reads --> CA
    P -- edits by hand --> PR
    PR -- fetches --> FE
    FE --> PUB
    PR -- saves --> DBC
    CA -- reads --> DBC
    DBC <--> DB
    DB -- feedback and logs --> L
    L -- approved lessons --> AN
```

**The three rules behind this shape**
1. **Code computes every number.** Claude decides what to look at; the engine does the arithmetic. Every number in
   an answer must appear in a tool's output, or the answer is sent back once.
2. **The AI proposes, a person applies.** The analyst and the research agent can suggest any change, but it waits
   as a card until you click Apply (after editing it, if you like).
3. **Everything is kept in one database.** Projects, their files, every chat, thumbs up and down, every log and every
   lesson. Every change keeps the project as it was, so it can be undone. On your computer the database lasts; the
   public app isn't connected to a lasting one yet, so it starts fresh after a restart.

---

## 2. The data

### The hourly table: one per project

Every project is one table with a row for every hour of a year, repeated for each of 51 years of weather
(1975–2025): about 450,000 rows. The columns, in order, tell the story of each hour:

| Group | Columns | Where it comes from |
|---|---|---|
| **The zone** | zone load (MW) · temperature (°F) · weather event (heat wave / cold snap) | EIA-930 load (a file saved in the repo); ERA5 weather (pulled live); events worked out from temperature |
| **Homes** | homes' share of zone load (%) · home load by device: air conditioning, electric heating, water heaters, EV chargers, everything else (MW) · what enrolled homes can turn down (MW) | Modeled from the weather, or uploaded (where a program like Bidgely's plugs in; no live feed yet) |
| **The site** | site load · zone limit · cut (MW) | The case, or entered / researched / uploaded |
| **Where the site's load came from** | grid under the limit · grid room made by homes · backup · paused (MW; always adds up to the site load) | The rules (section 3) |
| **Money** | grid price ($/MWh) · cost of homes · cost of backup · cost of paused · power bill ($) | The case's prices; grid price modeled or uploaded |

Every column, input, device and headline number is defined once in `engine/dictionary.py`, with the plain-English
text you see behind each "?".

### The database: six tables

```mermaid
erDiagram
    PROJECTS ||--o{ FILES : "has"
    PROJECTS ||--o{ MESSAGES : "chats about"
    MESSAGES ||--o| FEEDBACK : "rated by"
    PROJECTS ||--o{ LOGS : "recorded in"
    PROJECTS {
        text id
        json inputs "values, and where each came from"
        json devices "flexible share per device"
        json notes
        json pending "proposals waiting for Apply"
        json history "what it was before each change"
    }
    FILES {
        text name "zone_load, temperature, homes, site_load, grid_price"
        bytes data "the hourly series"
        json meta "fetched or uploaded, from where"
    }
    MESSAGES {
        text role "you or the analyst"
        text content
        json extra "steps taken, charts"
    }
    FEEDBACK {
        int rating "thumbs up 1, down 0"
        text comment
    }
    LOGS {
        text kind "agent, fetch, research, proposal, recheck, eval, lessons"
        text summary
        json detail
    }
    LESSONS {
        text text
        text why "the evidence"
        text status "proposed, approved, rejected"
    }
```

On your computer the database is one file, `data/database/local.db`. The code (`engine/database.py`) also works with
Postgres, set by the `DATABASE_URL` secret, but the public app has none yet: it keeps its own `local.db`, which is
wiped when the app restarts. A free Neon database would fix that with no code change.

---

## 3. How the numbers are made

`engine/calculate.py` turns a project into its hourly table and its headline numbers. All 51 weather years run at
once as arrays (weather years × 365 days × 24 hours), in about a fifth of a second.

```mermaid
flowchart LR
    A["Zone load<br/>2022-2025"] --> FIT
    T["Temperature<br/>1975-2025"] --> FIT
    FIT["1 · Weather fit<br/>load vs temperature,<br/>hour by hour"] --> Y51
    Y51["2 · 51 weather years<br/>on today's grid"] --> HOMES
    HOMES["3 · Homes by device<br/>× flexible share<br/>× enrolled homes"] --> RULES
    IN["Inputs<br/>site size · limit · costs"] --> RULES
    RULES["4 · The rules,<br/>every hour"] --> SUM
    SUM["5 · Per weather year<br/>hours, MWh, cost"] --> PICK
    PICK["6 · Typical · 1-in-10 · worst<br/>NPV over the wait"]
    STRESS["7 · Stress<br/>hotter or longer heat waves,<br/>growth, lower limit"] -.-> Y51
```

1. **Weather fit.** A least-squares fit of zone load against temperature for each hour of the day: cooling above
   65°F, heating below 55°F, plus daily averages, weekends and a level per year. For Pepco it explains 87–89% of how
   load moves. If it explains less than 70%, the app warns that the weather may be from the wrong place.
2. **51 weather years.** Each year of weather since 1975 is replayed on today's grid: zone load = the fit applied to
   that year's temperatures + the latest year's hour-to-hour noise. The latest year therefore equals the real
   metered load exactly.
3. **Homes.** Home load by device comes from the fit (homes take 55% of heating and cooling load; water heating 13%
   and EVs 2% of the rest), or from an uploaded file. Each device's load × its flexible share (0–1) × the share of
   homes enrolled = what homes can turn down. Enrollment is sized so the program's best hour is 70 MW.
4. **The rules, every hour.**
    - cut = zone load + site load − limit, never below 0 or above the site
    - homes take up to 4 hours a day: the hours with the most cut, as much as they can turn down
    - what's left goes to backup if backup is cheaper than pausing, up to its capacity; pausing covers the rest
    - so the site's load splits four ways: grid under the limit + grid room made by homes + backup + paused
5. **Per weather year:** hours cut, MWh cut, homes' MWh, backup, paused, each cost, the power bill, heat-wave days.
6. **Picks and money.** Typical = the middle of the 51 years by hours cut; 1-in-10 bad = the 90th percentile;
   worst = the most. NPV vs waiting = the margin on every MWh the site runs during the wait, minus homes and backup,
   each wait year at that year's load growth, discounted. Waiting earns nothing.
7. **Stress tests** change the weather or the inputs before step 2 and run everything again.

Results are cached by the project's last change, so a page only recalculates when something changed.

---

## 4. What happens, step by step

### Opening a project

```mermaid
sequenceDiagram
    actor You
    participant Page as screens/project.py
    participant Calc as engine/calculate.py
    participant DB as database
    You->>Page: open a project
    Page->>Calc: run(project)
    Calc->>DB: project, zone load, temperature
    Note over Calc: cached? return it.<br/>Otherwise: fit, 51 years, homes,<br/>rules, sums (about 0.2 s)
    Calc-->>Page: hourly table + summary per weather year
    Page->>Calc: headline(project)
    Calc-->>Page: typical, 1-in-10, worst, NPV
    Page-->>You: Answer · Weather and risk · Data and setup · Output
```

### Setting up a new project

```mermaid
sequenceDiagram
    actor You
    participant New as screens/new_project.py
    participant Fetch as engine/fetchers.py
    participant Proj as engine/projects.py
    participant Check as agents/recheck.py
    You->>New: name, city, size, zone
    New->>Fetch: geocode(city), US only
    Fetch-->>New: "Ashburn, Virginia (39.04, -77.49)"
    You->>New: Create project
    New->>Proj: create()
    Proj->>Fetch: zone load (saved EIA-930 file), 51 years of weather (live)
    Proj-->>New: project saved, the case's values for the rest
    New->>Check: recheck()
    New-->>You: step 2: the data cards
```

### Asking the analyst

```mermaid
sequenceDiagram
    actor You
    participant Chat as panel / Ask page
    participant AN as agents/analyst.py
    participant C as Claude
    participant T as agents/tools.py
    participant E as engine
    You->>Chat: a question
    Chat->>AN: run(question, project)
    AN->>AN: instructions = prompts.ANALYST + approved lessons
    loop up to 14 steps
        AN->>C: question + tool list + results so far
        C-->>AN: "call answer / query / compare / ..."
        AN->>T: run the tool
        T->>E: read numbers (or propose a change)
        E-->>T: results
        T-->>AN: results (the "working" tab shows each step)
    end
    C-->>AN: the written answer
    AN->>AN: number check: every number in a tool result?
    alt a number isn't
        AN->>C: "get these from a tool or drop them" (once)
        C-->>AN: rewritten answer
    end
    AN-->>Chat: answer, steps, charts (saved to the database, logged)
```

### A change: proposed, applied, checked, undone

```mermaid
stateDiagram-v2
    [*] --> Proposed: the analyst or research agent<br/>calls propose_change
    Proposed --> Refused: out of range<br/>(e.g. a 150% share)
    Proposed --> Waiting: shown as a card
    Waiting --> Waiting: you edit the values
    Waiting --> Discarded: Discard
    Waiting --> Applied: Apply
    Applied --> Checked: the app confirms the new value<br/>is the one in use
    Checked --> InHistory: the old version is kept
    InHistory --> Undone: Undo
    Refused --> [*]
    Discarded --> [*]
    Undone --> [*]
```

Changes you make by hand on the Data and setup cards skip the "proposed" step (you are the person) but are still
range-checked and kept in the history.

### Researching a figure

```mermaid
sequenceDiagram
    actor You
    participant Card as a data card
    participant R as agents/research.py
    participant C as Claude + web search
    participant P as engine/projects.py
    You->>Card: Research (e.g. the utility's limit)
    Card->>R: research(question, project)
    R->>C: search, prefer primary sources, reply as JSON
    C-->>R: findings, a suggested value or none, caveats
    alt a source supports a value
        R-->>Card: suggested value
        Card->>P: propose(value, source, evidence)
        Card-->>You: a card: Apply · Edit · Discard, with the evidence
    else nothing supports a value
        Card-->>You: "No published figure. Nothing changes." + the evidence + "enter your own"
    end
```

### Learning and checking

```mermaid
flowchart LR
    TH["Thumbs down<br/>+ a comment"] --> LOGS[("feedback + logs")]
    FAIL["Failed rechecks<br/>tool errors<br/>eval results"] --> LOGS
    LOGS --> LA["Lessons agent<br/>proposes up to 5 lessons"]
    LA --> YOU{"You approve<br/>or reject"}
    YOU -- approved --> PROMPT["Added to the analyst's<br/>instructions on every run"]
    CHANGE["Any change to a project"] --> RC["Recheck: a second,<br/>plain calculation"]
    RC -- agrees or not --> LOGS
    CODE["Run by hand<br/>before a push"] --> EV["Evals: 37 checks<br/>+ 9 live questions"]
    EV --> LOGS
```

---

## 5. The analyst's 15 tools

| Group | Tool | What it does | Changes anything? |
|---|---|---|---|
| projects | `list_projects` | Every project with its headline numbers | No |
| | `project_info` | One project's inputs and their sources, devices, notes, columns, fit quality | No |
| | `create_project` | Finds a US place, fetches 51 years of weather, takes zone load from EIA-930 or a file dropped in the chat, sets the case's values | Creates a project |
| | `propose_change` | Suggests a change: inputs, back to the case, flexible shares, zone, city, note, back to the model, an uploaded series, uploaded home devices | **Proposes only** |
| data | `fetch` | Lists zones, finds a place, summarises a zone's load | No |
| | `research` | The research agent: web search with sources | No |
| | `map_columns` | Matches uploaded device names to known devices | No |
| | `query` | Read-only SQL on one project, or across all projects | No |
| files | `read_file` | Reads a file dropped in the chat: a table's columns, time column, clock and unit hints; a document's text, page by page | No |
| | `stage_series` | Turns a table into a clean hourly series (UTC, hour ending, MW) with checks; it waits in the inbox until used | No |
| engine | `answer` | The case's question: cuts, homes, what's left, cost, NPV | No |
| | `compare` | A what-if, before and after | No |
| | `stress_test` | Hotter or longer heat waves, more growth, a lower limit | No |
| show | `chart` | Draws a chart in the chat | No |
| know-how | `read_skill` | Reads a guide: how the numbers are built, setting up, researching | No |

---

## 6. The code, file by file

### Starting point
| File | What it does |
|---|---|
| `app.py` | Reads keys and secrets, opens the database, makes the first two projects, lists the pages, and puts the analyst panel on the right when it's open. Also reloads changed code on a host that keeps old code in memory |

### `screens/` — what you see
| File | What it does | Key parts |
|---|---|---|
| `projects.py` | The Projects page: a card per project | headline numbers, the 51-year strip, weather warning, Open, Delete |
| `project.py` | One project in four tabs | Answer (day chart, when cuts happen) · Weather and risk (three questions, scenarios) · Data and setup · Output (CSV downloads) |
| `new_project.py` | New project in two steps | the place found is shown before creating; then the data cards |
| `data_panel.py` | The data cards on Data and setup | `cards` (one per column) · `upload` (preview, then use) · `research_button` · `homes_upload` (device matching) · `panel` (proposed changes and history beside the cards) |
| `ask.py` | The analyst on a full page | |
| `behind_the_scenes.py` | Checks, feedback, activity logs, lessons | Propose lessons, Approve, Reject |
| `widgets.py` | Pieces every page shares | `metric` (number + "?") · the charts · `working` (the bottom-right tab) · `proposals` (Apply / Edit / Discard cards) · `history` (Undo) · `delete_button` · `chat` · `header` and `side_panel` (the right-side analyst) |

### `agents/` — the AI
| File | What it does | Key parts |
|---|---|---|
| `analyst.py` | The chatbot loop | `run` (the loop, up to 14 steps) · `check` (the number check) |
| `tools.py` | The 15 tools, each defined once; the list Claude sees is built from them | the `tool` decorator, one function per tool |
| `prompts.py` | The three agents' instructions, side by side | `ANALYST`, `RESEARCH`, `LESSONS` |
| `calls.py` | The one place that talks to Claude | `ask_claude` (model, effort, fallback) · `load_key` |
| `research.py` | The research agent | `research` → findings, a suggested value, caveats |
| `lessons.py` | The learning loop | `propose` (from the evidence) · `as_instructions` (approved lessons → the prompt) |
| `recheck.py` | A second, deliberately plain calculation | `recheck` → agrees within 0.5%, logged |
| `evals.py` | The regression set | engine, semantic, memory and loop checks (no API), live questions |
| `skills/` | Guides the analyst reads when needed | `case.md`, `setup.md`, `research.md` |

### `engine/` — the machinery
| File | What it does | Key parts |
|---|---|---|
| `dictionary.py` | The semantic layer | `INPUTS` (with defaults and "?" text) · `RANGES` · `DEVICES` (with other names) · `COLUMNS` · `METRICS` · `match_device` |
| `fetchers.py` | Public data and uploads | `zone_load` · `geocode` (US only) · `temperature` (51 years, cached) · `read_upload` · `to_series` |
| `projects.py` | Making and changing projects | `create` · `delete` · `set_inputs` (range-checked) · `fetch_zone` · `fetch_weather` · `put_series` · `put_homes` · `propose` / `apply` / `discard` · `undo` · `seed` |
| `calculate.py` | The calculator (section 3) | `run` (cached) · `headline` · `npv` · `picks` · `table` · `stress_weather` |
| `database.py` | Reads and writes the six tables | `save_project` · `put_file` / `get_file` · `add_message` · `log` · `add_lesson` |

### `data/` — data only
| Folder | What's in it |
|---|---|
| `database/` | `local.db` on a computer (not on GitHub); the latest test results |
| `reference/` | Hourly load for 83 zones (EIA-930, 2022–2025), daily power prices, cached weather for the sample sites, and the two scripts that built them |
| `samples/` | Files to try uploading |

---

## 7. Words used here

| Word | Meaning |
|---|---|
| **Zone** | An area of the grid with its own load data (EIA-930 sub-region), e.g. Pepco or ERCOT North Central |
| **Limit** | The most the zone's grid can carry; the case sets it at the latest year's peak minus 350 MW |
| **Cut** | How far zone load plus the site would go over the limit in an hour |
| **Weather year** | A year of real weather (1975–2025) replayed on today's grid |
| **Flexible share** | The part of a device's load enrolled homes can turn down, from 0 to 1 |
| **Proposal** | A change the AI suggests; it waits for a person to apply, edit or discard it |
| **Recheck** | A second calculation of the headline numbers, done a different way, after every change |
| **Evals** | Tests, run by hand before a push (not automatic yet), so a fixed mistake stays fixed |
| **Lesson** | An instruction for the analyst, proposed from feedback and failures, approved by a person |
