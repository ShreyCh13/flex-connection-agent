# Flexible connection analyst

An agent that tells a data center developer what a **flexible grid connection** means for their site, and whether
it beats waiting for a full upgrade.

Under a flexible connection, the site connects now, but in any hour where zone load plus the site would exceed the
zone limit, it must cut its grid draw. Enrolled homes (HVAC, EV chargers, water heaters) can turn down for a few hours
a day to share the cut. For any site, the agent answers five questions:
1. How often would we be cut, and when?
2. How much of that can local homes cover?
3. What is left for us?
4. What is the cheapest way to cover what is left?
5. What does that cost compared with waiting?

![app](docs/app.jpg)

## What makes it a product, not a one-off model

- **Any developer, any site.** Each developer keeps site profiles. The product covers 83 US grid zones out of the
  box (PJM, ERCOT, CAISO, NYISO, ISO-NE, MISO, SPP), using real hourly load. A new site takes a name, a zone and a size.
- **Good defaults, every input overridable.** Five simple inputs come first; everything else is advanced and pre-filled.
  Every value shows where it came from: *set by you*, *default*, *default from zone data*, or *what-if*. The product
  lists which defaults are still in use.
- **It tells you what to confirm first.** A sensitivity test pushes each assumption low and high, and ranks them by how
  much they move the answer. Example: for the Pepco site it is backup cost; for the Dominion site, zone load growth.
- **The agent does the analyst's work.** It sets up a site from a plain description, pulls the zone's data, runs the
  analysis, tests what matters, picks the charts, and remembers confirmed facts ("our permit allows 100 backup hours").
- **Every number is traceable.** The model never does arithmetic. Every number comes from a tool, and a guardrail
  flags any answer with a number no tool produced.

The data shipped here shows what the product can do. It is not the end state: data sources plug in behind
one adapter (see [Data](#data)).

## How it works

```
   developer ──► app.py (chat + metric cards + charts + inputs)        any MCP client
                    │                                                        │
                    ▼                                                        ▼
            flexconnect/agent.py  ── Claude picks tools, writes the answer ── mcp_server.py
                    │   system prompt · guardrails · tracing · submit_answer schema
                    ▼
            flexconnect/tools.py   find_zone · create_site · set_input · analyze · breakdown · cut_days
                    │              day_detail · cover_options · yearly_outlook · sensitivity · compare_sites
        ┌───────────┼──────────────────┬──────────────────────┐
        ▼           ▼                  ▼                      ▼
   inputs.py    engine.py          sites.py               data.py
   defaults,    hourly model:      site profiles          adapters: zone load (EIA-930),
   sources,     limit → cuts →     (long-term memory)     home flex (sample or uploaded)
   validation   homes → left →
                cover → cost
```

### The agent

| Part | Where | What it does |
|---|---|---|
| Model | `agent.py` | Claude Opus 5.5 in a tool-use loop, with server-side refusal fallback |
| Workflow | `SYSTEM` in `agent.py` | Know the site (set it up if new, asking only what is missing) → answer with tools → say which defaults matter → save lasting facts, keep what-ifs separate → answer with metric cards, charts and a next question |
| Tools | `tools.py` | 14 tools: site setup, analysis, sensitivity, comparison, data checks |
| Memory | `sites.py` | Short term: the chat. Long term: one profile per site, holding each confirmed input with a note on its source |
| Guardrails | `inputs.validate`, `agent.ungrounded` | Inputs checked against allowed ranges. Metric cards must match a tool result. Turn limit. `needs_human` when out of scope |
| Output | `submit_answer` | answer, up to 4 metric cards, up to 2 charts (chosen from 7 types), inputs changed, follow-up, confidence, needs_human |
| Tracing | `traces/agent_trace.jsonl` | Every question, tool call (input, time, error) and answer |
| Evals | `evals.py` | 17 tool evals and 6 loop evals offline (23/23 pass); 6 live agent evals with an API key (6/6 on the last run; a failing case prints the tools the agent called). `EVALS=agent` runs only the live cases |

### Inputs and defaults

| Input | Level | Default | Source of the default |
|---|---|---|---|
| Data center size | simple | 200 MW, flat | typical AI or cloud site |
| Zone limit | simple | zone's 2025 peak − 350 MW | zone data (replace with the utility's offer) |
| Upgrade wait | simple | 4 years | default |
| Pausing compute | simple | $600/MWh lost margin | default |
| Onsite backup | simple | $250/MWh | default |
| Home turn-down | advanced | $150/MWh, up to 4 h a day | default |
| Home flex at its best hour | advanced | sample program scaled to the zone (1.07% of peak) | zone data (replace with enrolled MW or upload a profile) |
| How home MW count | advanced | every home MW = one site MW not cut | default (alternative: physical) |
| Backup capacity / run-hour cap | advanced | full site / none | default (permits often cap at about 100 h) |
| Load growth, forecast error, weather years | advanced | 0%/yr, 0%, 2022–2025 | default |

### Data

| Data | Status | Adapter |
|---|---|---|
| Hourly zone load, 83 zones, 2022–2025 | **REAL**, EIA-930 by sub-region (`scripts/fetch_eia.py`) | `data.weather_case`, `data.zone_quality` |
| Home flexibility by device × month × hour | **SIMULATED** sample program (`scripts/make_sample_home_flex.py`), or the developer's own CSV | `data.home_flex` |

Each real year is one weather case, rescaled to 2025 energy, so cases differ by weather, not zone size. Data
problems (null or missing hours) are reported by `data_check`, never hidden. New sources plug in behind `data.py`:
a utility's hourly limits, measured device-level home flexibility, prices.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python evals.py                                # regression set
.venv/bin/streamlit run app.py                           # the product, http://localhost:8501
cp .env.example .env                                     # add ANTHROPIC_API_KEY to talk to the analyst
.venv/bin/python -m flexconnect.agent "Which of our assumptions matters most?"
```

### Public demo

Hosted on Streamlit Community Cloud from this repo. Host secrets: `ANTHROPIC_API_KEY` and `PUBLIC_MODE = "1"`.
In public mode each visitor gets a private copy of the example sites (nobody's edits reach anyone else), and
questions to the agent are capped per visitor (`MAX_QUESTIONS_PER_VISITOR`, default 15).

## Repository layout

```
app.py                    the product page
flexconnect/              the product (runtime)
  agent.py tools.py         the agent and what it can call
  engine.py inputs.py       the hourly model; inputs, defaults and their sources
  sites.py data.py          site profiles (memory); data adapters
  charts.py                 the charts the agent can attach
mcp_server.py             the same tools over MCP
evals.py                  regression set
sites/                    example site profiles (three developers, three zones; illustrative inputs noted)
data/                     shipped data: real zone load (parquet), sample home flex (csv)
scripts/                  offline data prep: fetch EIA-930, generate the sample home flex
```

## Example: the brief's case

Pepco zone, 200 MW, all defaults (`sites/example-pepco-200.json`):

| | Expected year |
|---|---|
| Cuts | 55 h, 7,905 MWh, mostly summer afternoons |
| Homes cover | 21% (mostly AC, evenings) |
| Left for the site | 6,238 MWh, up to 200 MW |
| Cheapest cover | homes, then backup: $1.81M a year |
| Flex vs waiting | $7.2M over 4 years vs $4.2B of lost margin |
| Confirm first | onsite backup cost; the recommendation holds under every test |

## What comes next

1. **Real home flexibility.** Device-level load from smart-meter data for enrolled homes, plus measured turn-down from past
   events, replaces the sample program. This is the input the answer leans on most for homes.
2. **Utility inputs.** Read the limit, and any hourly limit profile, straight from an offer letter or interconnection study the developer uploads.
3. **More sources behind `data.py`.** Hourly prices, more weather years, and the site's own load shape when it isn't flat.
4. **More ways to cover the shortfall.** Batteries, and shifting flexible jobs to other hours rather than pausing them.
5. **Production.** Site profiles in a database keyed by customer. The engine runs next to the data. Traces go to an observability tool,
   evals run on every change, and `needs_human` answers go to an analyst.
