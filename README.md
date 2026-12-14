# Flexible grid connection agent: 200 MW data center

A data center developer can connect a 200 MW site **now** on a flexible connection: in any hour where zone load
plus the data center goes over the zone limit, the site must cut its grid draw by the excess. Enrolled homes can
turn down HVAC, EV chargers and water heaters for up to 4 hours a day to share the cut. The alternative is
waiting about **4 years** for a network upgrade.

This repo answers the developer's question three ways, all from the same calculation engine:

- **An app** (`app.py`) with charts for each part of the answer, and sliders to change any input.
- **An agent** (`agent.py`) that answers plain-English questions ("what if homes cost $300?").
- **MCP tools** (`mcp_server.py`), so any MCP client can call the engine directly.

![app](docs/app.jpg)

## The answer (base case, from `tools.scenario_summary()`)

Zone: **PJM Pepco (DC/Maryland)**. Its 2025 peak was 6,113 MW, so the limit is 5,763 MW, and the site cuts whenever
zone load is above **5,563 MW**. Results are an expected year across 4 real weather years (2022–2025).

| Question | Answer |
|---|---|
| **1. How often are we cut, and when?** | **55 h and 7,905 MWh a year**, on about 13 days. Ranges from 24 h (2022) to 89 h (2024); a bad (P90) year is 13,636 MWh. Nearly all on **Jun–Sep afternoons, 1–7 pm EST**, peaking in July. Cold snaps can add a few winter-morning hours (Jan 2025). The worst day was Jun 24, 2025 (heat dome): 8 h, 1,393 MWh. |
| **2. How much can homes cover, and when?** | **1,667 MWh a year (21% of cuts)** over about 40 hours, mostly AC (1,360 MWh) on summer evenings, when home flex is largest. Midday cut hours get little help. |
| **3. What is left for us?** | **6,238 MWh a year over about 48 h**, at up to the full 200 MW. So you need backup or pausable load equal to the whole site. |
| **4. Cheapest way to cover it?** | **Homes first, then onsite backup: $1.81M a year.** Backup runs about 48 h a year, inside a typical 100 h diesel permit. Pausing compute instead costs $3.99M a year. |
| **5. Flex vs waiting** | **Flexible connection: $7.2M over 4 years** (bad-year pace $12.5M), about $1/MWh of data center load. **Waiting: $4.2B** of lost margin (200 MW × 8,760 h × $600 × 4 yrs). **Take the flexible connection.** |

**Things that change the answer** (all available as sliders or questions to the agent):
- **Load growth.** At 1.5%/yr, cut hours double by year 4 (54 → 109 h), and a bad year's backup runs past 100 h from year 3.
- **How home MW count.** In about 28 h a year, the zone *alone* is over the limit. The brief says every home MW is one MW the DC doesn't cut (default, 21% covered). If instead homes only count when they actually keep the zone under the limit (`homes_rule="physical"`), they cover 11%.
- **Forecast error.** Homes are called ahead of time. With a typical 3% day-ahead miss they cover 16.5%, and some calls land in hours that didn't need them.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python evals.py                      # regression set (tool + loop evals offline)
.venv/bin/streamlit run app.py                 # the app, http://localhost:8501
cp .env.example .env                           # add ANTHROPIC_API_KEY for the agent
.venv/bin/python agent.py "How many hours would we be cut, and what does it cost to cover them?"
```

The processed load file is in the repo. To rebuild it from EIA: `.venv/bin/python data/fetch_eia.py`.

## Architecture

```
                 question (app chat or CLI)
                            │
                ┌───────────▼───────────┐   system prompt: role + rules
   memory.json ─►   agent.py  (Claude)  │   guardrails: turn limit, input checks,
   chat history ─►  tool-use loop       │   every number must come from a tool
                └───┬───────────────▲───┘
            tool call│               │tool result (small dict)
                ┌────▼───────────────┴────┐
                │        tools.py         │  ◄── app.py calls the same functions
                │  limit → cuts → homes → │  ◄── mcp_server.py exposes them over MCP
                │  left → cover → cost    │
                └────▲───────────────▲────┘
       REAL zone load │               │ SIMULATED home flex + forecast error
   data/pep_load_2022_2025.parquet    data/home_flex.csv
                            │
             submit_answer (fixed schema) → traces/agent_trace.jsonl
```

**The split:** the model decides *which* tool to call and writes the explanation. The code does every calculation.
The agent can't invent a number: a guardrail checks each number in the answer against the tool results, and flags
the answer for a human if one doesn't match.

### The agent's parts

| Part | Here | What it does |
|---|---|---|
| Model | `claude-opus-5-5` (`agent.py`) | Reads the question, picks tools, writes the answer. Server-side refusal fallback is on. |
| Instructions | `SYSTEM` in `agent.py` | Role, which tool for which question, how to map input changes, scope limits. |
| Tools | `tools.py`, schemas in `TOOL_SPECS` | Plain Python functions returning small dicts (table below). |
| Memory | short-term: chat history. Long-term: `memory.py` → `memory.json` | Saves client-confirmed facts (e.g. "permit allows 100 backup hours"), which are applied to every later answer. |
| Guardrails | `tools.validate`, `ungrounded_numbers`, `MAX_TURNS` | Rejects unknown or out-of-range inputs, catches numbers the tools never produced, stops runaway loops, sets `needs_human` when out of scope. |
| Output schema | `submit_answer` | `answer`, `key_numbers` (each with the tool it came from), `inputs_changed`, `confidence`, `needs_human`. |
| Tracing | `traces/agent_trace.jsonl` | Every question, tool call (input, time, error) and answer. |
| Evals | `evals.py` | Tool evals and loop evals offline; live agent evals when an API key is set. |
| Interfaces | `app.py`, `agent.py` CLI, `mcp_server.py` | Same engine behind all three. |

### Tools

| Tool | Returns | Answers |
|---|---|---|
| `scenario_summary(overrides)` | The full answer above, plus flags and the inputs used | Most questions |
| `breakdown(overrides, by)` | MWh split homes / backup / pause, by month or hour of day | "When?" |
| `cut_days(weather_year)` | Every cut day, worst first | "Which days?" |
| `day_detail(date)` | One day hour by hour: load, forecast, homes, DC cut, cost | Daily operations view |
| `cover_options(overrides)` | Cost of backup-first, capped backup, pause-only; the cheapest | "Cheapest way to cover?" |
| `yearly_outlook(overrides)` | Each wait year with growth: cut hours P50/P90, backup hours, cost | Planning view |
| `data_check()` | Hours, nulls, duplicates, peaks of the real data | "Can I trust the data?" |
| `remember_assumption` / `forget_assumption` | Saved inputs | Long-term memory |

Every input can be changed through `overrides`, for example `{"home_cost": 300}`, `{"peak_offset_mw": 450}`,
`{"growth_pct": 1.5}` or `{"backup_hour_cap": 100}`. See `tools.DEFAULTS` for the full list.

### How the engine works (`tools.py`)

For each real weather year and each year of the wait:
1. **Over the limit**: `zone + 200 − limit`. The DC cuts up to its own 200 MW.
2. **Homes**: on each day, pick up to 4 hours where calling homes saves the most money, using the forecast
   (perfect foresight by default). Call them only if $150/MWh beats the alternative.
3. **Settle on actual load**: what's left for the DC = cut − homes.
4. **Cover**: the cheaper of backup ($250, up to backup MW and any hour cap) first, then pausing ($600).
5. **Average** across 4 weather years × 4 wait years (× forecast draws) for the expected year; P90 for a bad year.

There are **two time horizons**:
- **Planning** (`yearly_outlook`): how much the grid can serve each year as load grows.
- **Operations** (`day_detail`, forecast-error slider): homes are scheduled on a forecast, then settled on what actually happened.

## Data: real vs simulated

| Data | Status | Source / method |
|---|---|---|
| Hourly zone load 2022–2025 | **REAL** | EIA-930 six-month files, PJM sub-region PEP (Pepco), `data/fetch_eia.py` |
| 2025 peak (6,113 MW, Jun 24 5 pm EST) | **REAL** | Same file. Zone limit = peak − 350 MW (brief) |
| Weather cases | **REAL shapes** | Each year rescaled to 2025 total energy, so cases differ by weather, not zone size |
| Home flexibility by device × month × hour | **SIMULATED** | `data/make_home_flex.py` (assumptions below) |
| Forecast error | **SIMULATED** | Daily bias + hourly AR(1) wiggle, sized to the chosen mean error |
| Costs ($150 / $250 / $600), 200 MW, 4 years | Brief | |

**Data issues** (flagged by `data_check`, never hidden): 26–49 null hours a year, filled by linear interpolation.
Timestamps are converted to hour-ending EST, so there's no DST gap or duplicate, and Feb 29 is dropped.

### Assumptions

- **Home flexibility (simulated; at most ~66 MW, July 7 pm):**
  - **HVAC** is the largest share. Summer AC (Jun–Sep) peaks in the late afternoon and evening, about 47 MW at most. Winter heat pumps peak on mornings (Dec–Feb), about 22 MW.
  - **EV chargers**: evening and overnight charging, about 12 MW, roughly flat across seasons.
  - **Water heaters**: morning and evening draw, about 10 MW, 20% higher in winter.
  - No public hourly source exists for enrolled home flex. Rebound after a turn-down (homes catching up afterwards) is **not** modelled.
- **Cost of waiting** = lost margin on the full 200 MW for the whole wait, at the $600/MWh pause cost.
- **Backup** can carry the full 200 MW with no run-hour limit unless one is set. The app flags years above 100 h.
- **Compute** can be paused in any amount. It's only used once backup runs out, because it costs more.
- **Zone load** replays the 2022–25 weather with 0% growth by default (a slider changes this).
- **Homes are called only when that is cheaper than the alternative.** If homes cost more than backup, they aren't used.

## Evals (`evals.py`)

```
tool   (12) known answers: huge limit → 0 cuts; homes + left = cuts; homes dearer than backup → unused;
            ≤ 4 home hours per cut day; backup cap respected; tighter limit → more cuts; growth → later years
            worse; real 2025 peak = 6,113 MW; data flags present; bad inputs refused; Jun 24 2025 = 8 cut hours
loop   (6)  scripted stand-in for Claude: tool → submit; grounded number passes; made-up number → needs_human;
            bad input → tool error back to model; memory saved and reused; turn limit stops a stuck loop
agent  (5)  live Claude (needs a key): cut hours match the tool; "when" uses breakdown; "$300 homes" passes
            home_cost=300; Jun 24 cost matches day_detail; site-selection question → needs_human
```

The tool and loop evals pass (18/18). Run the whole set after every change.

## What I would build next

1. **Real home flexibility.** Replace the generated profile with device-level load from smart-meter disaggregation
   of enrolled homes, plus measured turn-down from past events, by device, month and hour. This is the biggest
   uncertainty in the homes answer.
2. **Weather-driven home flex.** `extras/residential.py` already ties home load to real hourly temperature, so heat-wave
   days get more AC flex. Wiring it into the engine is the next step.
3. **Hourly prices.** PJM Pepco zone prices for the cut hours. That shows what grid power was worth in those hours, and lets the site
   sell its flexibility rather than only pay for it.
4. **Two-stage forecast.** Day-ahead to schedule homes and arrange backup, then hour-ahead to adjust. Also model HVAC rebound.
5. **More weather.** Synthetic years from the temperature-load fit, for better P90/P99 tails than 4 real years give.
6. **More ways to cover.** A battery, or shifting flexible jobs (e.g. training) to other hours rather than pausing them.
7. **Production.** Run the engine beside the utility and meter data as a scheduled job, with one config per site.
   Send traces to an observability tool, run evals on every change, and send low-confidence or `needs_human` answers to an analyst.

## Files

```
tools.py          calculation engine + agent tools (all maths)
agent.py          Claude tool-use loop: system prompt, tool schemas, guardrails, tracing
memory.py         long-term memory (client-confirmed assumptions)
app.py            Streamlit app
evals.py          regression set
mcp_server.py     the same tools over MCP
data/             real load (parquet), simulated home flex (csv + generator), EIA fetch script
extras/           experimental weather-driven residential model (not wired in yet);
                  hourly temperature from Open-Meteo (ERA5 reanalysis), CC BY 4.0
```
