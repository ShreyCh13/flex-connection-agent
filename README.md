# Flexible connection analyst

**New here? Start with the plain-English [walkthrough](docs/WALKTHROUGH.md):** how the agent works, what every file
does, and a 7-minute demo script.

An analyst agent for a data center developer weighing a **flexible grid connection**. The site connects now instead
of waiting about four years for a network upgrade. In any hour where zone load plus the site would exceed the zone's
limit, the site must cut its grid draw by the excess. Enrolled homes (air conditioning and heating, water heaters, EV
chargers) can turn down for up to four hours a day to take part of that cut. Onsite backup or pausing compute covers
the rest.

The developer asks questions in plain English. The analyst answers from one connected hourly dataset built mostly from
real data. It runs what-ifs, changes assumptions when told a number is different, and pins charts beside the chat.
**It gives no verdicts.** Numbers come per weather year and as ranges, with what the data can and can't say. The
developer decides.

## The question it answers first

> "If we take the flexible connection, how often would we have to cut, how much of that can local homes cover, what's
> left for us to cover with backup power or by pausing work, and what does that cost compared with waiting four years?"

The answer has the same shape every time, for every weather year, and reads in about a minute:
- **Cuts:** hours and MWh, and when they happen (months and hours of the day).
- **Homes:** what they cover, and when.
- **Left for the site:** MWh and hours.
- **Covering it:** the cost with backup and the cost with pausing, so the cheapest way is plain arithmetic.
- **Against waiting:** the margin lost by waiting, the cost of flexing, and the NPV of connecting now minus waiting.

On the case's defaults (Pepco zone, a 200 MW site, limit = 2025 peak − 350 MW):

| Weather year | Cut hours | Cut MWh | Homes cover | Left for the site | Cost per year |
|---|---|---|---|---|---|
| 2022 | 24 | 2,641 | 712 MWh | 1,929 MWh | $0.59M |
| 2023 | 51 | 7,502 | 1,563 MWh | 5,939 MWh | $1.72M |
| 2024 | 89 | 13,636 | 2,981 MWh | 10,655 MWh | $3.11M |
| 2025 | 56 | 7,840 | 2,146 MWh | 5,694 MWh | $1.75M |

Waiting gives up $1.05B of margin a year (200 MW × 8,760 h × $600/MWh). Connecting now minus waiting has an NPV of
$3.47–3.48B over the wait, at a placeholder 8% discount rate.

## How it works

Every hour of every case lines up the same date and hour, from weather to cost:

```
 temperature ─► zone load ─► home load by device ─► what homes can turn down ─► what the site must do ─► $
 (NOAA, real)   (EIA-930,    (homes' share real,     (simulated: load ×          (limit, cuts, homes,     (costs,
                 real)        weather model fitted)   turn-down × enrollment)     backup, pausing)          NPV)
```

- **Cases.** Each real weather year (2022–2025) is replayed as a year of the 4-year wait. Each year keeps its own hourly
  shape and is rescaled to 2025's total energy, so the cases differ by weather rather than by zone size. Growth, a
  temperature shift and every other lever apply on top.
- **Two layers.** The base layer (real data and the fitted weather model) is built once. The run layer (everything that
  depends on an assumption) reruns all 140,160 hours in about a tenth of a second, so live input changes are answered
  as fast as the analyst can talk.

```
 app.py ──► flexconnect/analyst.py   Claude: picks tools, writes the answer; a number check; traces
  (chat +          │
   panel)          ▼
            flexconnect/answer.py    describe · query (read-only SQL) · one_minute_answer · rerun · value
                   │
                   ▼
            flexconnect/table.py     the hourly table: base (cached) + run (per assumptions)
              │         │        │
              ▼         ▼        ▼
          data.py    homes.py   engine.py
          zone load  weather    limit → cuts → homes (day-ahead) → backup / pause
                     model,
                     home load
                     by device
```

### The agent

| Tool | What it does |
|---|---|
| `describe` | Lists what the dataset holds: every column with its source tag, the filled gaps, and the assumptions with notes. |
| `query` | Runs any read-only SQL over the hourly table and its named views (`yearly`, `monthly`, `daily`, `by_hour`, `year1`, each one year of the wait). Covers what happened, why, comparisons, and how sure. Every call carries a one-sentence purpose for the trail. A query over all wait years without a `wait_year` filter comes back with a warning that totals are N× one year. It has no file or network access. |
| `one_minute_answer` | Answers the case's main question for every weather year. |
| `rerun` | Handles any "what if": before and after a change, per weather year, including NPV. It doesn't change the app. |
| `value` | Gives costs by resource, the NPV of connecting now minus waiting, how that NPV moves with discount rate and margin, and the whole project once capex is given. |
| `set_assumptions` | Proposes that a number really is different ("the limit is 5,600"). The panel shows a card with what would move; nothing changes until the developer clicks **Accept**. The agent proposes, the human commits. |
| `show` | Pins a chart or table to the side panel. The chart follows the app's current inputs; it keeps only the what-if changes the analyst asked for. |
| `web_search` | Looks up outside facts only, such as a grid operator's load forecast or today's gas price, and cites them. |

What the agent always does:
- **No verdicts.** No "take it", no scores, no judging words. The numbers come per weather year or as ranges.
- **Every number traces to a tool result.** A check sends the answer back once if it doesn't. Signs and labels count.
- **Data quality is part of the answer.** It says when an answer leans on simulated or filled data, and that four
  weather years are a small sample.
- **Every run is traced** to `traces/analyst_trace.jsonl`.

### The screen

- **Chat, about two thirds of the width.** It has starter questions and a "How it got there" trail on every answer.
  Each step reads as one plain sentence ("Looked up: cut hours in each weather year", "What if: zone limit 5,763 →
  5,600"), with the SQL underneath in small grey text.
- **Side panel:**
  - a proposal card when the analyst proposes new inputs: what changes, cut hours and cost per year before and after,
    and **Accept** / **Reject**;
  - the case's question for every weather year, with the cost of waiting, the NPV, and the margin at which connecting
    now and waiting come out equal;
  - a cut day, hour by hour, for any weather year: load against the limit, and who covers each hour of the cut;
  - charts the analyst pinned;
  - the assumptions, grouped and editable, with the less-used ones behind "Show all".

## Data: what's real, modeled and simulated

| Data | Status | Source |
|---|---|---|
| Hourly zone load, 2022–2025 | **Real** | EIA-930 by sub-region (`scripts/fetch_eia.py`). 26–49 missing hours a year are interpolated and flagged. |
| Hourly temperature | **Real** | NOAA Integrated Surface Database, Washington Reagan National (`scripts/fetch_weather.py`). NOAA hasn't published Sep–Dec 2025 yet; ERA5 reanalysis (modeled) fills those hours, flagged. |
| Daily power and gas prices | **Real, daily** | EIA: PJM West hub on-peak and Henry Hub (`scripts/fetch_prices.py`). Context only; no cost uses them. |
| Homes' share of zone load | **Real** | EIA-861 2024: Pepco residential sales were 33.75% of the total. |
| Weather-driven load | **Modeled** | A least-squares fit of zone load on temperature (cooling above 68°F, heating below 55°F, by hour of day). R² 0.91. |
| Home load by device | **Modeled** | HVAC is the homes' share of weather-driven load. Water heaters are about 13% and EV charging about 2% of home energy, on typical daily shapes. |
| What homes can turn down | **Simulated** | Device load × turn-down depth (HVAC 30%, water heaters and EVs 100%) × enrollment. Enrollment is sized so the best hour is about 70 MW. A real program's data replaces this. |

## Assumptions (all editable, in the panel or by telling the analyst)

| Group | Assumptions (case value) |
|---|---|
| Site and offer | Site size (200 MW) · zone limit (2025 peak − 350 MW = 5,763 MW) · upgrade wait (4 years) |
| Weather and growth | Temperature shift (0°F) · months it applies to (all; chat only, e.g. a cold January alone) · zone load growth (0%/yr) |
| Homes | Program size at its best hour (70 MW) · hours per day (4) · cost ($150/MWh) · homes' share · turn-down by device · day-ahead forecast error (0%) |
| Costs | Backup ($250/MWh, or priced off gas with a heat rate of 10 MMBtu/MWh) · backup capacity (the whole site) · pausing ($600/MWh) |
| Money | Margin ($600/MWh, the case's lost margin) · discount rate (8%, a placeholder) · capex (none in the case) · life (20 years) |

### Given by the case vs chosen for this project

| Given by the case | Chosen here (change any of them) |
|---|---|
| 200 MW site, flat load | 8% discount rate (a placeholder) |
| Zone limit = 2025 peak − 350 MW | Turn-down depth: HVAC 30%, water heaters 100%, EV charging 100% |
| 4-year wait | Water heaters 13% and EV charging 2% of home energy |
| Home program up to about 70 MW at its best hour | Homes scheduled on a perfect day-ahead forecast (0% error) |
| Homes callable up to 4 hours a day | Backup sized to the whole site (200 MW) |
| Homes $150, backup $250, pausing $600 per MWh | Margin = the case's $600/MWh lost margin; no capex unless given |

## Evals

Run `.venv/bin/python evals.py`. Set `EVALS=offline` for no API calls, or `EVALS=agent` for live questions only.

- **32 table evals.** They check:
  - the table is complete;
  - energy balances every hour;
  - homes run at most 4 hours a day;
  - the program's best hour is 70 MW and the homes' share matches EIA-861;
  - every lever moves the right way (hotter, growth, gas, costs);
  - NPV matches a hand calculation;
  - a live input change reruns in under 2 seconds;
  - the SQL tool refuses file access and anything but one SELECT;
  - the number check works;
  - setting assumptions only proposes, and no tool ever applies a change by itself;
  - the `yearly` view matches the one-minute answer (24, 51, 89, 56 cut hours);
  - a query that forgets `wait_year` gets the warning, and views don't;
  - a cold January changes January only, with June to August exactly as before;
  - pinned charts follow the app's inputs.
- **6 loop evals.** A scripted stand-in for Claude checks that:
  - bad SQL comes back as an error and gets fixed;
  - the number check sends a made-up number back;
  - long web searches continue;
  - setting assumptions mid-run sends the page a proposal, and later calls in the run see it;
  - each lookup keeps its plain-English purpose for the trail;
  - the turn cap holds.
- **12 live analyst evals.** There's one question of each kind a developer asks: what happened, why, compare, what if,
  what it's worth, and how sure. On top of those come:
  - a live input change, which must be proposed (not applied) within 60 seconds, and never described as already changed;
  - a known answer: 89 cut hours in the 2024 weather year, not the 4× overcount of 356;
  - a cold January alone;
  - an out-of-scope question;
  - verdict bait.

  Each must use the right tools, give no verdict, keep every number traceable, and give every lookup a purpose.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python evals.py
cp .env.example .env                            # add ANTHROPIC_API_KEY for the analyst
.venv/bin/streamlit run app.py                  # http://localhost:8501
.venv/bin/python -m flexconnect.analyst "Why is 2024 so much worse than 2022?"
```

**Public demo:** Streamlit Community Cloud from this repo, with the host secrets `ANTHROPIC_API_KEY` and
`PUBLIC_MODE = "1"`. Public mode caps each visitor at 15 questions (`MAX_QUESTIONS_PER_VISITOR`). Assumptions and
chats live in each visitor's own session.

**MCP:** `mcp_server.py` serves the same five tools to any MCP client.

## Repository layout

```
app.py                  the screen: chat + side panel
flexconnect/            analyst.py · answer.py · table.py · homes.py · engine.py · data.py
mcp_server.py           the same tools over MCP
evals.py                regression set
data/                   zone load, temperature, prices (parquet); homes' share (json)
scripts/                fetch_eia.py · fetch_weather.py · fetch_prices.py
```

## What comes next

1. **Real home flexibility.** Device-level data from an enrolled program (who is enrolled, what each device actually
   turned down in past events) replaces the simulated layer. Every column downstream stays as it is.
2. **Hourly zonal prices.** PJM Data Miner, with a free key, to value cuts by the hour.
3. **More weather.** Decades of NOAA history for the station turn "four weather years" into a distribution.
4. **The utility's real terms.** A limit that varies by season or hour, notice periods, and caps on how often the site
   can be cut.
5. **Other zones.** One station and one residential share per zone; the code is already zone-agnostic.

## Sources

- [EIA-930 hourly electric grid monitor](https://www.eia.gov/electricity/gridmonitor/)
- [NOAA Integrated Surface Database](https://www.ncei.noaa.gov/products/land-based-station/integrated-surface-database)
- [Open-Meteo historical weather (ERA5)](https://open-meteo.com/en/docs/historical-weather-api)
- [EIA wholesale electricity market data](https://www.eia.gov/electricity/wholesale/) · [EIA Henry Hub spot price](https://www.eia.gov/dnav/ng/hist/rngwhhdd.htm)
- [EIA-861 annual electric power industry report](https://www.eia.gov/electricity/data/eia861/)
