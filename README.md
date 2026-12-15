# Flexible connection analyst

**New here? Start with the plain-English [walkthrough](docs/WALKTHROUGH.md):** how it works, what every file does,
and a demo script.

A tool for a data center developer weighing a **flexible grid connection**. The site connects now instead of waiting
about four years for a network upgrade. In any hour where zone load plus the site would exceed the zone's limit, the
site must cut its grid draw by the excess. Enrolled homes (air conditioning and heating, water heaters, EV chargers)
can turn down for up to four hours a day to take part of that cut. Onsite backup or pausing compute covers the rest.

It has three layers:

1. **A trusted data layer.** Real data, cleaned with a record of every fix; named metrics defined once; every
   important number checked a second way on every build.
2. **A standard brief**, built from that layer by code with no AI. It is the answer before anyone asks anything.
3. **An analyst agent**, docked beside every page. It answers questions, runs what-ifs, pins charts, and proposes
   input changes that wait for the developer's Accept.

**It gives no verdicts.** Numbers come per weather year and as ranges, with what the data can and can't say. The
developer decides.

## The pages follow the developer's workflow

| Page | Its job |
|---|---|
| **Sites** | Every offer being looked at. Each site keeps its inputs and their sources, the versions of its brief, and its conversation. |
| **Set up** | The intake. Every input shows where its value came from. A home program's own file can replace the simulated layer. "Research this site" has the analyst search the web and propose what it finds, with links. |
| **Brief** | The standard output (below). Each input change makes a new version, with a line saying what changed since the last one. Downloads as a document. |
| **Ask** | The analyst at full width. The same conversation sits beside every other page. |
| **Data and checks** | The sources, the cleaning record, the metric dictionary, every check, and the last test runs. |

## The standard brief

The same sections, in the same order, for any site:

1. **The answer in one minute:** the cut, what homes cover, what's left for the site, the cheapest way to cover it,
   and the cost of waiting. Each line is tagged real, simulated, calculated or case input.
2. **When the cuts happen:** hours cut by month and hour of day.
3. **How long events last:** the longest event, cut days in a row, hours the whole site is off the grid.
4. **What changes it:** the same six stress cases for every site.
5. **How far to trust it:** every check, run on this build.
6. **Inputs and where each came from.**

On the case's values (Pepco zone, a 200 MW site, limit = 2025 peak − 350 MW):

| Weather year | Cut hours | Cut MWh | Homes cover | Left for the site | Cost per year |
|---|---|---|---|---|---|
| 2022 | 24 | 2,641 | 712 MWh | 1,929 MWh | $0.6M |
| 2023 | 51 | 7,502 | 1,563 MWh | 5,939 MWh | $1.7M |
| 2024 | 89 | 13,636 | 2,981 MWh | 10,655 MWh | $3.1M |
| 2025 | 56 | 7,840 | 2,146 MWh | 5,694 MWh | $1.7M |

Waiting gives up $1.05B of margin a year (200 MW × 8,760 h × $600/MWh). Events last up to 7–10 hours and run 3–5
days in a row, while homes can be called 4 hours a day. That is why homes cover 21–27% of the cut.

| Stress case | Cut hours a year | Cost of covering |
|---|---|---|
| As it stands | 24 to 89 | $0.6M to $3.1M a year |
| 3°F hotter all year | 120 to 192 (103 to 203 across three ways of measuring the heat response) | $4.3M to $7.4M a year |
| Limit 100 MW lower | 46 to 114 | $1.1M to $4.1M a year |
| January 10°F colder | 28 to 98 | $0.6M to $3.4M a year |
| Load grows 2% a year | 109 to 185 by year 4 | $7.9M to $19.7M over 4 years |
| Home program twice the size | 24 to 89 | $0.5M to $2.9M a year |
| Gas price doubles | 24 to 89 | $0.7M to $3.5M a year |

## How it works

Every hour of every case lines up the same date and hour, from weather to cost:

```
 temperature ─► zone load ─► home load by device ─► what homes can turn down ─► what the site must do ─► $
 (NOAA, real)   (EIA-930,    (homes' share real,     (simulated, or a home       (limit, cuts, homes,     (costs,
                 real)        weather model fitted)   program's own file)         backup, pausing)          NPV)
```

```
 app.py + views/        Sites · Set up · Brief · Ask · Data and checks, with the analyst docked on every page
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

### Checks: every important number a second way

`flexconnect/checks.py` runs 12 checks on every build (0.6 seconds). The brief shows the result; Data and checks
shows each one with how it was done.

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
| `show` | Pins a chart to the brief. It follows the site's current inputs. |
| `web_search` | Outside facts only, cited. |

What the agent always does:
- **No verdicts.** No "take it", no scores, no judging words.
- **It proposes; the developer commits.** It can't apply an input change, and it can't set an uploaded file.
- **Every number traces to a tool result.** A check sends the answer back once if one doesn't.
- **Every run is traced** to `traces/analyst_trace.jsonl`.

## Inputs and where they come from

Every input carries one of five sources, shown in Set up and in the brief:

| Source | Meaning |
|---|---|
| Given by the case | 200 MW site · limit = 2025 peak − 350 MW · 4-year wait · home program up to about 70 MW · 4 home hours a day · $150 / $250 / $600 per MWh |
| From real data | Homes' share of zone load (EIA-861) |
| Chosen for this project | 8% discount rate (a placeholder) · turn-down depths (HVAC 30%, water heaters and EVs 100%) · water heaters 13% and EVs 2% of home energy · perfect day-ahead forecast · backup sized to the whole site |
| From you | Typed in Set up, or an uploaded file |
| Proposed by the analyst, accepted by you | With the developer's words or a web link as the note |

## Evals

Run `.venv/bin/python evals.py`. `EVALS=offline` makes no API calls; `EVALS=agent` runs the live questions;
`EVALS=golden` runs generated known-answer questions. Results are saved to `data/evals_last.json` and shown on the
Data and checks page.

- **51 offline tests** (44 on the data and tools, 7 on the agent's loop with a scripted stand-in for Claude). Among them:
  - energy balances every hour, and homes stay within their limits;
  - every metric compiles, and the core ones match a direct calculation for every weather year;
  - names outside the dictionary are refused, and odd filter text can't break out;
  - all 12 checks run and none fails;
  - the brief matches the one-minute answer and contains no verdict;
  - the analyst can only propose input changes, and can't set an uploaded file;
  - a cold January changes January only.
- **13 live analyst tests:** one question of each kind a developer asks, a live input change that must be proposed
  and not applied, a known answer (89 cut hours in 2024, never 356), a cold January, out of scope, verdict bait, and
  a lookup that must use a named metric.
- **Golden tests:** every metric × weather year is a question with a certified answer (40 in all). Each run asks an
  even spread of 8 and checks the number in the answer.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python evals.py
cp .env.example .env                            # add ANTHROPIC_API_KEY for the analyst
.venv/bin/streamlit run app.py                  # http://localhost:8501
.venv/bin/python -m flexconnect.analyst "Why is 2024 so much worse than 2022?"
```

**Public demo:** Streamlit Community Cloud from this repo, with the host secrets `ANTHROPIC_API_KEY` and
`PUBLIC_MODE = "1"`. In public mode each visitor gets a private set of sites and a cap of 15 questions.

**MCP:** `mcp_server.py` serves the same tools (`metric`, `brief`, `checks`, `rerun`, `value` and the rest) to any
MCP client.

## Repository layout

```
app.py                  the shell: pages and the site picker
views/                  one file per page, plus common.py (the docked analyst)
flexconnect/
  table.py              the hourly table, the inputs and their defaults
  metrics.yml, metrics.py   the metric dictionary and its compiler
  checks.py             every important number a second way
  brief.py              the standard brief
  sites.py              sites, input sources, brief versions
  answer.py             one-minute answer, what-if, money, free SQL
  analyst.py            the agent
  homes.py, engine.py, data.py   homes and weather, the rules, zone load
mcp_server.py           the same tools over MCP
evals.py                the tests
data/                   zone load, temperature, prices, homes' share, PJM's peak figures, last test runs
scripts/                fetch_eia.py · fetch_weather.py · fetch_prices.py
```

## What comes next

1. **Numbers by reference.** The model inserts a reference to a computed result and the app fills in the value with
   its source, so a made-up number becomes impossible rather than detectable.
2. **The learning loop.** Thumbs up or down on every answer; a flagged answer becomes a new test; an approved
   one-off lookup becomes a verified query in the dictionary.
3. **The Claude Agent SDK as the runtime.** Skills and commands for the repeatable routines (`/new-site`,
   `/add-zone`, `/refresh-data`, `/check-data`, `/brief`), research sub-agents running in parallel, and hooks that
   enforce propose-only and log sources in code.
4. **Home-program data over MCP.** The simulated layer becomes a connector, so a real program's device data plugs in
   without a file.
5. **More zones and more weather.** One station and one homes' share per zone; decades of NOAA history to turn four
   weather years into a distribution.

## Sources

- [EIA-930 hourly electric grid monitor](https://www.eia.gov/electricity/gridmonitor/)
- [NOAA Integrated Surface Database](https://www.ncei.noaa.gov/products/land-based-station/integrated-surface-database)
- [Open-Meteo historical weather (ERA5)](https://open-meteo.com/en/docs/historical-weather-api)
- [EIA wholesale electricity market data](https://www.eia.gov/electricity/wholesale/) · [EIA Henry Hub spot price](https://www.eia.gov/dnav/ng/hist/rngwhhdd.htm)
- [EIA-861 annual electric power industry report](https://www.eia.gov/electricity/data/eia861/)
- [PJM, Summer 2025 Coincident Peaks, By Zone](https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/summer-2025-peaks-and-5cps.pdf)
