# Flexible connection analyst

**New here? Start with the plain-English [walkthrough](docs/WALKTHROUGH.md):** how it works, what every file does,
and a demo script. For the whole system in six charts, with the agent's prompts quoted from the code, see the
[system map](docs/SYSTEM_MAP.md).

A tool for a data center developer weighing a **flexible grid connection**. The site connects now instead of waiting
about four years for a network upgrade. In any hour where zone load plus the site would exceed the zone's limit, the
site must cut its grid draw by the excess. Enrolled homes (air conditioning and heating, water heaters, EV chargers)
can turn down for up to four hours a day to take part of that cut. Onsite backup or pausing compute covers the rest.

**Who it is for.** A data center developer: someone who knows sites, utilities, power contracts and generators, is
not an analyst, and wants help deciding. So the pages use their words, open on the two options side by side, and keep
the working out of sight. Sources, definitions and checks are one link away for anyone who wants them.

It has three layers:

1. **A trusted data layer.** Real data, cleaned with a record of every fix; named metrics defined once; every
   important number checked a second way on every build.
2. **A standard brief**, built from that layer by code with no AI. It is the answer before anyone asks anything.
3. **An analyst agent**, docked beside every page. It answers anything about the site (what a number means, how it
   was worked out, where the data came from), runs what-ifs, and reads whatever the developer hands over, in any
   shape. What it suggests (an input change, a new site) waits for the developer's Accept. It never types a number
   from the data: it points at a computed result and code fills the number in. Wrong answers become tests.

**It gives no verdicts.** Numbers come per weather year and as ranges, with what the data can and can't say. The
developer decides.

## The pages follow the developer's workflow

| Page | Its job |
|---|---|
| **Sites** | Every offer being looked at. Each keeps its inputs, what was handed over, its brief and its conversation. A new site can also be set up by describing it to the analyst. |
| **Set up** | "Tell us about this site": paste or upload whatever you have, in any shape (the utility's offer, emails, a term sheet, a spreadsheet, notes). The analyst reads it, suggests the inputs it finds with your own words as the source, keeps the facts that fit no input, and says what the analysis shows against them. The field-by-field form is behind a switch. A home program's own data replaces the example program, by file or over an MCP connection. |
| **Brief** | The standard output (below). Each accepted change makes a new version, with a line saying what changed. Downloads as a document. |
| **Ask** | The analyst at full width. The same conversation sits beside every other page and stays in view as the page scrolls. Chat commands answered by code with no AI: `/brief`, `/checks`, `/help`; `/research` starts the research. |
| **Behind the numbers** | Off the menu, one link away at the foot of each page: what each number means, where the data comes from, how it is checked, the last test runs, and flagged answers. |

## The standard brief

The same sections, in the same order, for any site, in the developer's words:

1. **Connect now, or wait:** the two options side by side. How often the site is cut and what covering that costs,
   against the margin not earned while waiting.
2. **A year on the flexible connection:** hours and days cut, energy cut, what homes cover, what is left and the
   cost, in the weather of four real years.
3. **Who covers the cut:** homes, backup generators and paused computing, year by year.
4. **When it happens:** hours cut by month and time of day.
5. **How long it lasts:** the longest single cut, days in a row, hours with the whole site off the grid.
6. **What could change this:** the same six cases for every site.
7. **Behind these numbers** (folded): what is measured and what is an example, and every input with where it came
   from.

The checks still run on every build and travel with the brief. The page shows one only if it fails.

On the case's values (Pepco zone, a 200 MW site, limit = 2025 peak − 350 MW):

| Weather year | Cut hours | Cut MWh | Homes cover | Left for the site | Cost per year |
|---|---|---|---|---|---|
| 2022 | 24 | 2,641 | 712 MWh | 1,929 MWh | $0.6M |
| 2023 | 51 | 7,502 | 1,563 MWh | 5,939 MWh | $1.7M |
| 2024 | 89 | 13,636 | 2,981 MWh | 10,655 MWh | $3.1M |
| 2025 | 56 | 7,840 | 2,146 MWh | 5,694 MWh | $1.7M |

Waiting gives up $1.05B of margin a year (200 MW × 8,760 h × $600/MWh). Events last up to 7–10 hours and run 3–5
days in a row, while homes can be called 4 hours a day. That is why homes cover 21–27% of the cut.

| If | Hours cut a year | Cost to cover them |
|---|---|---|
| As things stand | 24 to 89 | $0.6M to $3.1M a year |
| Every day is 3°F hotter | 120 to 192 (103 to 203 across the likely range of how demand follows heat) | $4.3M to $7.4M a year |
| The zone's limit is 100 MW lower | 46 to 114 | $1.1M to $4.1M a year |
| January is 10°F colder | 28 to 98 (25 to 104 across the same range) | $0.6M to $3.4M a year |
| Demand in the zone grows 2% a year | 109 to 185 by year 4 | $7.9M to $19.7M over 4 years |
| The home program is twice the size | 24 to 89 | $0.5M to $2.9M a year |
| Gas prices double | 24 to 89 | $0.7M to $3.5M a year |

## How it works

Every hour of every case lines up the same date and hour, from weather to cost:

```
 temperature ─► zone load ─► home load by device ─► what homes can turn down ─► what the site must do ─► $
 (NOAA, real)   (EIA-930,    (homes' share real,     (simulated, or a home       (limit, cuts, homes,     (costs,
                 real)        weather model fitted)   program's own file)         backup, pausing)          NPV)
```

```
 app.py + views/        Sites · Set up · Brief · Ask (Behind the numbers is off the menu), the analyst docked on every page
      │
      ├─► flexconnect/brief.py     the standard brief, built by code (no AI)
      ├─► flexconnect/analyst.py   Claude: picks tools, writes the answer; a number check; proposes, never applies
      │        │
      │        ▼
      │   flexconnect/metrics.py + metrics.yml   named metrics, compiled to the same SQL every time
      │   flexconnect/answer.py                  one-minute answer · what-if · money · free SQL (labelled)
      ├─► flexconnect/checks.py    every important number a second way
      ├─► flexconnect/sites.py     sites, inputs with their sources, brief versions
      ▼
 flexconnect/table.py   the hourly table: base (real data, cached) + run (per set of inputs, about 0.1 s)
      │        │        │
      ▼        ▼        ▼
  data.py   homes.py   engine.py
```

- **Cases.** Each real weather year (2022–2025) is replayed as a year of the 4-year wait. Each keeps its own hourly
  shape and is rescaled to 2025's total energy, so the cases differ by weather rather than by zone size.
- **Two layers.** The base (real data and the fitted weather model) is built once. Everything that depends on an
  input reruns across all 140,160 hours in about a tenth of a second.

## The data layer

### What's real, modeled and simulated

| Data | Status | Source |
|---|---|---|
| Hourly zone load, 2022–2025 | **Real** | EIA-930 by sub-region (`scripts/fetch_eia.py`). 26–49 missing hours a year are interpolated and flagged. |
| Hourly temperature | **Real** | NOAA Integrated Surface Database, Washington Reagan National (`scripts/fetch_weather.py`). NOAA hasn't published Sep–Dec 2025 yet; ERA5 reanalysis (modeled) fills those hours, flagged. |
| Daily power and gas prices | **Real, daily** | EIA: PJM West hub on-peak and Henry Hub (`scripts/fetch_prices.py`). Context only; no cost uses them. |
| Homes' share of zone load | **Real** | EIA-861 2024. PJM's PEPCO zone is Pepco plus SMECO, so the share uses both: 37.6% of sales. |
| PJM's peak-hour figures | **Real, for checking** | PJM, Summer 2025 Coincident Peaks (`data/reference.json`). |
| Weather-driven load | **Modeled** | A least-squares fit of zone load on temperature (cooling above 68°F, heating below 55°F, by hour of day). |
| Home load by device | **Modeled** | HVAC is the homes' share of weather-driven load. Water heaters are about 13% and EV charging about 2% of home energy. |
| What homes can turn down | **Simulated, or your file** | Device load × turn-down depth × enrollment, sized so the best hour is about 70 MW. A home program's own month-by-hour file (uploaded in Set up) replaces it. |

### Named metrics (the semantic layer)

`flexconnect/metrics.yml` defines 29 metrics and 7 ways to break them down, once each: the name, the plain meaning,
the formula, the unit, and what data it rests on. A request names metrics, a breakdown and filters, and
`metrics.py` compiles it to the same SQL every time:

```python
metrics.run(["cut_hours", "cut_mwh"], by=["month"], where={"weather_year": 2024})
```

Every name is checked against the dictionary, so nothing else reaches the SQL. This removes the main way a lookup
goes wrong: the hourly table holds every wait year, and a hand-written query that forgets to pick one counts
everything four times. Free SQL still exists for what the dictionary can't express. It is labelled as a one-off
lookup, and it carries a warning when it reads every wait year.

Every step in the analyst's trail is tagged with how far it can be trusted:

| Tag | Meaning |
|---|---|
| From the brief's own code | The one-minute answer, money, what-ifs. |
| Named metric | A lookup compiled from the dictionary. |
| One-off lookup | Free SQL the model wrote for this question. |
| Verified lookup | A one-off lookup a person approved; the analyst reuses the same SQL. |

### Numbers by reference

The analyst does not type numbers from the data. Before a tool result reaches the model, `flexconnect/refs.py` puts a
tag after every number (`89 {{n12}}`). The model writes the tag, and code swaps it for the number and records which
step it came from.

- A number in an answer is either a tag or one of the few things a person may type: a year, a date, a time of day,
  a small count, or a number the developer or the case gave.
- Anything else typed, and any tag that doesn't exist, is sent back once to be fixed.
- Under each answer, "How this was worked out" stays folded. Opened, it lists each step with the figures that came
  from it.
- Ranges come from the tool. The model doesn't build one by picking two per-year numbers.

### The learning loop

`flexconnect/feedback.py`, with a Flagged answers tab under Behind the numbers:

1. Every answer has a thumbs up and down. A thumbs-down, with a note on what's wrong, joins a review queue with the
   answer's full trail.
2. A person turns a queued item into a test: what a right answer must contain, and what it must not.
3. Learned tests run with the live tests, so the same mistake can't come back unnoticed. One ships with the repo: the
   count-every-wait-year mistake (89 cut hours in 2024, never 356).
4. A thumbs-up on an answer that used a one-off lookup can keep that lookup as verified. The analyst is shown it and
   reuses the same SQL the next time.

### Checks: every important number a second way

`flexconnect/checks.py` runs 12 checks on every build (0.6 seconds). They stay out of the reader's way: the brief
shows one only if it fails, Behind the numbers lists each with how it was done, and the analyst explains them when asked.

| Check | Result on the case |
|---|---|
| Cut hours and MWh by two separate methods | Agree: 24, 51, 89, 56 |
| Energy adds up in every hour | Agrees in all 35,040 hours |
| Homes stay within the program's limits | At most 4 hours a day, never above what's available |
| Named metrics against the brief | Agree |
| NPV against the formula written out | Agree to the dollar |
| Home program size against homes in the zone | 70 MW is about 70,000 homes, 7% of 1.03 million (at a rule-of-thumb 1 kW per home) |
| Zone load against the utilities' reported sales | Load is 5.3% above Pepco + SMECO sales, in line with line losses |
| Peak hours against PJM's published figures | Within +1.0% to +1.8% at PJM's five 2025 peak hours |
| Station temperature against the modeled dataset | 3.2°F apart on average |
| Load data: spikes and gaps | No lone spikes; 171 filled hours, all flagged |
| Weather model on a year it has not seen | **Review:** explains 87–92% of load swings but runs 58–487 MW low at each year's top 100 hours |
| Response to heat, measured three ways | **Review:** 104, 126 and 137 MW per °F, so heat cases carry a band |

The two flagged items are honest limits. The base numbers use real load, not the weather model. Temperature what-ifs
do use it, so the brief shows them with a band (82% to 109% of the model's response).

### What the checks found while building this

- **The homes' share was wrong.** Zone load was 21% above Pepco's sales. PJM's own peak report lists the PEPCO zone
  as PEP plus SMECO. With SMECO added the gap is 5.3%, and the share is 37.6%, not 33.75%.
- **The heat what-ifs were shown with false precision.** Three ways of measuring the response to heat disagree by
  about 30%, so the brief now shows the spread.

## The agent

| Tool | What it does |
|---|---|
| `describe` | What the data holds: columns with source tags, gaps, inputs with notes, the metric dictionary. |
| `metric` | Named metrics from the dictionary, by any breakdown and filter. The governed way to get a number. |
| `query` | Free read-only SQL for what no metric can express. Labelled as a one-off lookup. No file or network access. |
| `one_minute_answer` | The case's main question for every weather year. |
| `rerun` | Any what-if: before and after, per weather year, including NPV. Changes nothing. |
| `value` | Costs by resource, NPV of connecting now minus waiting, and the whole project once capex is given. |
| `set_assumptions` | Proposes that an input really is different, with its source. Nothing changes until the developer clicks **Accept**. |
| `show` | Adds a chart to the brief. It follows the site's current inputs. |
| `checks` | How the numbers were checked, what was cleaned and where each source came from. Used only when the developer asks. |
| `new_site` | Proposes setting up another site with its inputs. Nothing is created until the developer clicks **Accept**. |
| `note_facts` | Keeps facts from the developer's material that matter but fit no input (a cap on cut hours, a notice period, a permit limit). |
| `web_search` | Outside facts only, cited. |

What the agent always does:
- **Speaks the developer's language.** "Your site", "hours cut", "backup generators"; "in a year with weather like
  2024". It gives the answer, not the method, and explains the working only when asked.
- **Takes anything.** Material in any shape (`flexconnect/intake.py` reads PDF, Word, Excel, CSV, text and email) is
  kept with the site and rides with every question. The agent proposes the inputs it finds, each with the
  developer's own words as its source, and sets the other facts against the analysis.
- **No verdicts.** No "take it", no scores, no judging words.
- **It proposes; the developer commits.** It can't apply an input change, and it can't set an uploaded file.
- **Numbers by reference.** It points at computed results; code fills the numbers in and records their source.
- **Every run is traced** to `traces/analyst_trace.jsonl`.

### Two runtimes, one analyst

The tools, the rulebook and the number check are the same on both.

| Runtime | What runs the loop | What it adds |
|---|---|---|
| Direct loop (`analyst.py`) | About 100 lines calling the Claude API | Nothing to install beyond the Anthropic client. The public app uses this. |
| Claude Agent SDK (`sdk_runtime.py`) | The SDK, with the tools as an in-process MCP server | **Hooks:** a rule in code at the tool boundary (only this project's tools, web search and the researchers may run; the analyst can't touch an uploaded file). **Sub-agents:** four researchers (offer terms, load forecast, backup permits, home programs) that search the web in parallel. **Sessions:** the SDK keeps each site's conversation and resumes it by id. |

Pick the runtime on the Ask page where the SDK is installed (`pip install -r requirements-sdk.txt`), or set
`AGENT_RUNTIME=sdk`.

### Skills, and MCP in both directions

- **Skills** (`.claude/skills/`): the repeatable routines, written down once so an agent follows them and doesn't
  improvise. `/site-brief`, `/check-data`, `/add-zone`, `/refresh-data`, `/data-intake`, `/triage-feedback`. They
  load in Claude Code or any Agent SDK session opened on this repo. `CLAUDE.md` holds the rules every agent follows.
- **MCP out** (`mcp_server.py`): the analysis tools (`metric`, `brief`, `checks`, `rerun`, `value` and the rest) for
  any MCP client. `.mcp.json` registers it.
- **MCP in** (`home_program_server.py`, `flexconnect/connectors.py`): a home program's data arrives over MCP, with no
  file to pass around. The server here is a stand-in that serves the simulated program. Pointing the app at a real
  provider is one setting (`HOME_PROGRAM_MCP`). The data is checked exactly like an upload and the input is tagged
  "from a connected source".

## Inputs and where they come from

Every input carries a source, shown in Set up and in the brief:

| Source | Meaning |
|---|---|
| Given in the case | 200 MW site · limit = 2025 peak − 350 MW · 4-year wait · home program up to about 70 MW · 4 home hours a day · $150 / $250 / $600 per MWh |
| From measured data | Homes' share of zone load (EIA-861) |
| A starting assumption | 8% discount rate (a placeholder) · turn-down depths (HVAC 30%, water heaters and EVs 100%) · water heaters 13% and EVs 2% of home energy · perfect day-ahead forecast · backup sized to the whole site |
| Set by you | Typed in Set up, or an uploaded file |
| From a connected home program | Fetched over MCP from a program's server |
| Suggested by the analyst, accepted by you | With the developer's own words, the file they came from, or a web link as the note |

## Evals

Run `.venv/bin/python evals.py`. `EVALS=offline` makes no API calls; `EVALS=agent` runs the live questions;
`EVALS=golden` runs generated known-answer questions. Results are saved to `data/evals_last.json` and shown under
Behind the numbers.

- **59 offline tests** (50 on the data and tools, 9 on the agent's loop with a scripted stand-in for Claude). Among them:
  - energy balances every hour, and homes stay within their limits;
  - every metric compiles, and the core ones match a direct calculation for every weather year;
  - all 12 checks run and none fails;
  - numbers by reference: tags fill in with their source, and typed numbers and made-up tags are caught;
  - the learning loop: a flagged answer becomes a test, and an approved lookup is kept once;
  - home-program data over MCP is listed, fetched and validated like an upload;
  - the Agent SDK hook lets project tools run, strips an uploaded file, and denies every other tool;
  - the brief contains no verdict, no tags and no checks on show, and what covers the cut adds up to the cut;
  - the hand-over: Word, Excel and text are read, kept with the site and sent with every question, and a number
    quoted from that material is not mistaken for a made-up one;
  - the analyst can only propose: an input change, or a new site.
- **Live analyst tests** (`EVALS=agent`): 17 questions, one of each kind a developer asks (including how a number is
  worked out and whether it can be trusted), a new site, a hand-over of unstructured material, traps, and every test
  learned from feedback. Two of them also check that none of the machinery shows in the answer.
- **Golden tests** (`EVALS=golden`): every metric × weather year is a question with a certified answer (40 in all).
  Each run asks an even spread of 8.
- **Agent SDK tests** (`EVALS=sdk`): a known answer through the SDK, a follow-up that relies on the saved session,
  and an input change that must be proposed, not applied.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python evals.py
cp .env.example .env                            # add ANTHROPIC_API_KEY for the analyst
.venv/bin/streamlit run app.py                  # http://localhost:8501
.venv/bin/python -m flexconnect.analyst "Why is 2024 so much worse than 2022?"

.venv/bin/pip install -r requirements-sdk.txt   # optional: the Claude Agent SDK runtime
.venv/bin/python -m flexconnect.sdk_runtime "Why is 2024 so much worse than 2022?"
AGENT_RUNTIME=sdk .venv/bin/streamlit run app.py
```

**Public demo:** Streamlit Community Cloud from this repo, with the host secrets `ANTHROPIC_API_KEY` and
`PUBLIC_MODE = "1"`. In public mode each visitor gets a private set of sites and a cap of 15 questions. The public
app runs the direct loop; the Agent SDK runtime is for where the SDK is installed.

## Repository layout

```
app.py                  the shell: pages and the site picker
views/                  one file per page, plus common.py (the docked analyst, chat commands, the runtime switch)
flexconnect/
  table.py              the hourly table, the inputs and their defaults
  metrics.yml, metrics.py   the metric dictionary and its compiler
  checks.py             every important number a second way
  brief.py              the standard brief
  sites.py              sites, input sources, brief versions, what was handed over
  intake.py             "give me everything you have": reads files in any shape and hands them to the analyst
  answer.py             one-minute answer, what-if, money, free SQL
  refs.py               numbers by reference: tag, check, fill
  feedback.py           the learning loop: review queue, learned tests, verified lookups
  analyst.py            the agent on the direct loop
  sdk_runtime.py        the same agent on the Claude Agent SDK: hooks, researchers, sessions
  connectors.py         data that arrives over MCP (the home-program connector)
  homes.py, engine.py, data.py   homes and weather, the rules, zone load
mcp_server.py           the analysis tools over MCP
home_program_server.py  a stand-in home program provider, over MCP
.claude/skills/         the repeatable routines (/site-brief, /check-data, /add-zone, ...)
.mcp.json, CLAUDE.md    MCP servers and rules for any agent working in this repo
evals.py                the tests
data/                   zone load, temperature, prices, homes' share, PJM's peak figures, learned tests, last test runs
scripts/                fetch_eia.py · fetch_weather.py · fetch_prices.py · build_system_map.py
docs/                   WALKTHROUGH.md (plain English) · SYSTEM_MAP.md and its charts (built by build_system_map.py)
```

## What comes next

1. **The Agent SDK on the hosted app.** The SDK ships a large bundled runtime; it runs locally today, and the public
   app stays on the direct loop until it's tested on the host with a shared session store.
2. **A real home program.** Point `HOME_PROGRAM_MCP` at a provider's server, and add what a file can't say: events
   per season, override rates, the rebound after an event.
3. **More zones and more weather.** `/add-zone` is written down as a skill; the code still carries one zone at a
   time. Decades of NOAA history would turn four weather years into a distribution.
4. **A better weather model at the peaks.** Humidity and lagged heat, tested on held-out years, to narrow the band on
   heat cases.
5. **The utility's real terms.** A limit that varies by season or hour, notice periods, a cap on cut hours or backup
   hours. Today the analyst keeps such terms as facts and sets the results against them; the engine does not yet
   apply them hour by hour.

## Sources

- [EIA-930 hourly electric grid monitor](https://www.eia.gov/electricity/gridmonitor/)
- [NOAA Integrated Surface Database](https://www.ncei.noaa.gov/products/land-based-station/integrated-surface-database)
- [Open-Meteo historical weather (ERA5)](https://open-meteo.com/en/docs/historical-weather-api)
- [EIA wholesale electricity market data](https://www.eia.gov/electricity/wholesale/) · [EIA Henry Hub spot price](https://www.eia.gov/dnav/ng/hist/rngwhhdd.htm)
- [EIA-861 annual electric power industry report](https://www.eia.gov/electricity/data/eia861/)
- [PJM, Summer 2025 Coincident Peaks, By Zone](https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/summer-2025-peaks-and-5cps.pdf)
