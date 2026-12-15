# Flexible connection deal analyst

An agent that turns a utility's **flexible-connection offer** into a verdict for a data center developer:
**take it**, **take it if**, or **not as offered**. It says what it takes to stay whole, and re-runs
live when a term changes. The chat drives the whole app: it changes settings, previews scenarios, switches sites,
saves cases, and looks things up on the web for a new site.

Under a flexible connection, the site connects now instead of waiting years for a grid upgrade. In any hour where
zone load plus the site would exceed the zone limit, it must cut its grid draw. Enrolled homes (HVAC, EV chargers,
water heaters) can turn down for a few hours a day to share the cut.

![app](docs/app.jpg)

## The idea

**Cost almost never decides these deals.** For a 200 MW site, covering the cuts costs about $2M a year. Waiting
costs the whole site's margin, about $1.05B a year. Pausing is always an option, so covering some hours can never
cost more than waiting.

What decides the deal is whether the site can **live with** the cuts. So the product leads with four numbers:

| Number | Why it decides |
|---|---|
| **Backup hours in the worst year**, against the air-permit line | The binding constraint: diesel can legally run only so many hours a year (EPA caps emergency engines at about 100 h in total). |
| **Grid energy kept** (worst year) | Speed-to-power in one figure. Research frames flexible load as up to about 1% curtailment. |
| **Longest event / cut days in a row** | Sizes fuel on site, staffing and the tenant's service terms. |
| **What homes buy** | Backup hours saved, and the home flex (MW) that would keep the worst year within the permit. That number is a spec for a residential flexibility program. |

**The verdict is a rule in code, not the model's opinion:**
- Worst-year grid energy below the floor (default 99%) → **not as offered**.
- Worst-year backup hours within the permit line → **take it**.
- Otherwise → **take it if** the gap is closed.

## The three example deals

All are computed from real 2022–2025 zone load. Developer A is the brief's case on all defaults. B's headroom and
C's 2%/yr growth and 100 h permit are illustrative, and are marked so in their deal cards.

| Deal | Verdict | Backup hours, typical / worst (permit) | Grid energy kept, worst year | Longest event | Homes save | Confirm first |
|---|---|---|---|---|---|---|
| A: Pepco, 200 MW | **take it if** | 48 / 79 h (50) | 99.39% | 10 h, 5 days in a row | 10 h; ~250 MW keeps the worst year within the permit | Zone limit: 180 MW lower makes it "not as offered" |
| B: Dominion, 500 MW | **take it** | 36 / 48 h (50) | 99.68% | 18 h, 5 days in a row | 13 h | Zone limit: 32 MW lower makes it "take it if" |
| C: ERCOT Dallas–Fort Worth, 300 MW | **not as offered** | 150 / 393 h (100) | 97.74% | 21 h, 22 days in a row | 5 h | Zone limit: about 1,570 MW higher makes it "take it if" |

## What a session looks like

1. **Deal card.** Pick a developer and a site, or describe a new one in the chat. Inputs are grouped (Site, Grid offer,
   Backup and permit, Home program, Costs, Decision, Modelling); Basic ones show first and Advanced ones sit behind a
   toggle. Every value has a source tag: *set by you*, *found by analyst*, *default*, or *default from zone data*.
2. **Plan.** The analyst writes a short plan first (shown in "How it got there").
3. **Run.** Tools do all the maths, and the rule sets the verdict.
4. **Design.** Goal-seek: "how much home flex keeps the worst year under the permit?" "What limit makes this a clean yes?"
5. **Change.** When a term changes, the analyst re-runs and shows **was → now**, and whether the verdict flipped.
6. **Memo and approval.** A short memo, metric cards and the charts it picks. "Set the permit to 80" changes the deal
   card at once (undoable). "What if the limit were 100 MW lower?" previews it on the whole page, and you keep it, save it
   as a case, or discard it. Values the analyst finds on the web are proposed with their link and saved only on Approve.
7. **Saved work.** Each site keeps its change history (with undo), saved cases and the chat, so the next session picks
   up where the last one stopped.

## How it works

```
 developer ─► app.py: deal card (sidebar) · analyst chat (left) · canvas (right)          any MCP client
                 │                                                                          │
                 ▼                                                                          ▼
         flexconnect/agent.py   plan → tools → memo → critic (one retry) → canvas      mcp_server.py
                 │
                 ▼
         flexconnect/tools.py   analyze · compare · what_would_flip · solve_for · day_detail
                 │              find_zone · create_site · propose_input   (+ worst_week, homes_curve, …)
     ┌───────────┼──────────────┬───────────────────┐
     ▼           ▼              ▼                   ▼
 inputs.py   engine.py       sites.py            data.py
 defaults,   hourly model:   deal cards          real zone load (EIA-930, 83 zones);
 sources,    limit → cuts →  (long-term memory)  home flex: sample or uploaded
 ranges      homes → backup
             (permit) → pause
```

### The agent, by pattern

| Pattern | Where | What it does here |
|---|---|---|
| Planner / executor | `note_plan` tool | The analyst states 2–4 steps before acting; the app shows them. |
| Tool use | `TOOL_SPECS` → `tools.py` | Claude (Opus 5.5) picks tools; deterministic code computes everything. |
| Goal-seeking | `solve_for`, `what_would_flip` | Bisection over the engine: turns "what would it take?" into a number. |
| Critic / reflection | `agent.critique` | Every number in the memo must appear in a tool result, and the verdict must equal the rule's. One retry, then flagged for a person. |
| Structured output | `submit_memo` | verdict, headline, answer (≤150 words), metric cards, charts, asks, confirm first, needs_human |
| Generative UI | `charts.py` | The memo picks charts from a fixed library (worst week, homes curve, cuts by month, one day). |
| Human in the loop | `propose_input`, preview Keep/Discard | Inferred or web-found values are saved only on Approve; previews only on Keep. |
| App control | `set_input`, `undo_last_change`, `preview_scenario`, `switch_site`, `save_case` | Tools return page actions (`ui`) the app applies: the chat drives the page. |
| Research | `web_search` (Anthropic server tool) | For a new site, the analyst looks up the utility's large-load terms, permit hours and home programs, and proposes values with links. |
| Memory | `sites.py`, `agent._context` | Deal card (inputs with who set them), change history with undo, saved cases, saved chats; each question carries the site's recent changes. |
| Guardrails | `inputs.validate`, critic, turn cap | Out-of-range inputs refused; out-of-scope questions (site choice, legal) → needs_human. |
| Tracing | `traces/agent_trace.jsonl` | Every question, plan, tool call and memo. |

### Inputs and defaults (the deal card)

| Group | Basic | Advanced |
|---|---|---|
| Site | Data center size (200 MW, flat) | |
| Grid offer | Zone limit (zone's 2025 peak − 350 MW, from zone data), Upgrade wait (4 yr) | Headroom for the default limit |
| Backup and permit | Backup permit line (50 h/yr, a placeholder) | Backup capacity (full site) |
| Home program | Home flex at its best hour (sample program scaled to the zone) | Home hours per day (4), How home MW count |
| Costs | Pausing compute ($600/MWh), Onsite backup ($250/MWh) | Home turn-down ($150/MWh) |
| Decision | | Least grid energy the site accepts (99%) |
| Modelling | | Zone load growth, Forecast error, Weather years |

## Memory, users and saved work

| What | How it works here | In production |
|---|---|---|
| Users | Sites are grouped by developer (a picker in the sidebar). No login. | Accounts and roles; each customer sees only its deals. |
| Deal card | One JSON file per site: inputs with who set them (you / via chat / found by analyst) and a note or link. | A table per customer. |
| History | Every change with time, old → new and who; **Undo last change**. | An audit log. |
| Cases | Named scenarios ("tighter limit") saved from a preview or by asking; reload them as a preview. | Shared scenario library per deal. |
| Chats | Kept per site and reloaded next session; the analyst also sees the site's recent changes. | Conversation store with retention rules. |
| Public demo | Each visitor gets a private copy of the example deals; Streamlit Cloud's disk resets on restart. | A database. |

### Data

| Data | Status |
|---|---|
| Hourly zone load, 83 zones, 2022–2025 | **REAL**: EIA-930 by sub-region (`scripts/fetch_eia.py`). Null hours are interpolated and flagged. |
| Home flexibility by device × month × hour | **SIMULATED** sample program (`scripts/make_sample_home_flex.py`), or the developer's own CSV |

Each real year is one weather case, rescaled to 2025 energy. "Worst year" means the worst of the real weather years
across the wait, not a statistical P90.

## Evals

`.venv/bin/python evals.py`. Use `EVALS=offline` for no API calls, or `EVALS=agent` for the live cases only.
- **28 tool evals:** energy balance, the permit never exceeded, the verdict rule, flip values that really flip, solve_for
  hitting its goal, the leap-year date check, any zone, source tags, charts, grouped inputs, undo, cases, page actions.
- **10 loop evals:** with a scripted stand-in for Claude. They check that the plan is recorded, the critic catches a made-up
  number and a wrong verdict, proposals are not saved, the new-site flow works, page actions reach the app, server-side web
  searches are traced, and the turn cap holds.
- **13 live agent evals:** "the interviewer changes an input", plus "set the permit to 80", "preview a lower limit",
  "switch sites", "save a case", and "I'm new: set up my site and find what you can". A failing case prints the tool path. Last full run: 11/13, then both fixes rerun 4/4 (see the commit log).

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python evals.py
.venv/bin/streamlit run app.py                  # http://localhost:8501
cp .env.example .env                            # add ANTHROPIC_API_KEY for the analyst
.venv/bin/python -m flexconnect.agent "Should we take this flexible connection?"
```

**Public demo:** Streamlit Community Cloud from this repo, with host secrets `ANTHROPIC_API_KEY` and `PUBLIC_MODE = "1"`.
In public mode every visitor gets a private copy of the deal cards and a cap of 15 questions (`MAX_QUESTIONS_PER_VISITOR`).

## Repository layout

```
app.py                  the product: one screen
flexconnect/            agent.py · tools.py · engine.py · inputs.py · sites.py · data.py · charts.py
mcp_server.py           the same tools over MCP
evals.py                regression set
sites/                  three example deal cards
data/                   real zone load (parquet), sample home flex (csv)
scripts/                offline data prep
```

## What comes next

1. **Real home flexibility.** Device-level load from smart-meter data for enrolled homes, plus measured turn-down from
   past events. "About 250 MW keeps the worst year within the permit" then becomes a program a utility can recruit for.
2. **Read the offer.** Parse the limit, curtailment caps and notice terms from the utility's term sheet into the deal card.
3. **Hourly prices and more weather.** Value of the energy kept, and more weather years for a better worst case.
4. **More ways to stay whole.** Batteries, and shifting training jobs to other hours rather than pausing them.
5. **Production.** Deal cards in a database per customer, traces in an observability tool, evals on every change,
   and `needs_human` answers routed to an analyst.

## Sources

- [Utility Dive: Duke "Rethinking Load Growth" (headroom from flexible load)](https://www.utilitydive.com/news/us-grid-headroom-flexible-load-data-center-ai-ev-duke-report/739767/)
- [Utility Dive: flexibility and speed to power](https://www.utilitydive.com/news/data-centers-flexibility-utilities-speed-to-power/822588/)
- [EPA: stationary engine hour limits](https://www.epa.gov/node/87319)
- [PJM: large-load framework](https://insidelines.pjm.com/pjm-proposes-framework-to-connect-data-centers-without-compromising-reliability-affordability/)
- [Utility Dive: Texas SB 6](https://www.utilitydive.com/news/texas-law-gives-grid-operator-power-to-disconnect-data-centers-during-crisis/751587/)
