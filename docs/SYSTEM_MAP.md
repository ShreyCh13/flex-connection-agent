# System map: from raw data to an answer

Six charts that follow the data downstream. Public data becomes one hourly table. Code turns the table into checked
numbers. An AI analyst explains those numbers and proposes changes, and a person decides.

**One rule runs through everything: code computes every number, Claude explains and proposes, and the developer
decides.**

For the same story in words, read the [walkthrough](WALKTHROUGH.md). This page is built by
`scripts/build_system_map.py`, which reads the prompts and the counts from the code, so the prompts below are word
for word.

| Colour in the charts | Who is acting |
|---|---|
| Teal | **Data**: real, modeled or simulated. A dashed edge marks an estimate or an optional part |
| Indigo | **Code**: computes, checks, records |
| Amber | **Claude**: chooses tools, explains, proposes |
| Plum | **A person**: sets inputs, decides |

**On this page:** [the whole system](#chart-1-the-whole-system-on-one-page) ·
[one hour of data](#chart-2-one-hour-of-data-start-to-finish) ·
[one question](#chart-3-one-question-start-to-finish) ·
[what Claude is told](#what-claude-is-actually-told) ·
[the research team](#chart-4-the-research-team-and-the-second-way-to-run-the-analyst) ·
[how it improves](#chart-5-how-it-improves-and-how-we-know-it-works) ·
[plugs and routines](#chart-6-plugs-and-routines) · [words to know](#words-to-know)

---

## Chart 1: the whole system on one page

Read it top to bottom. Data flows down. Two things flow back up: an accepted change to an input, and a rating on an
answer.

![Data flows down from public sources through one hourly table and a trusted layer to the brief and the analyst; an accepted change and a rating flow back up](system-map/1-whole-system.svg)

*Every number is computed in the trusted layer. The brief and the analyst both read from that layer, and only the
developer's Accept changes an input. The dashed box is optional: without it, the app uses a simulated home program.*

**The same chart, in words**

1. **Public data.** Real hourly power use for the Pepco zone, real temperature and real prices, 2022 to 2025. Scripts
   downloaded it once; the app never fetches data live.
2. **Clean and save.** 171 of 35,040 load hours were missing. They were filled from their neighbours and flagged, and the
   fix is on the cleaning record.
3. **The hourly table.** Each real weather year is treated as one possible future and replayed for each year of the
   4-year wait. That is 16 cases of 8,760 hours: 140,160 rows.
4. **The trusted layer.** 29 named metrics, a few answer tools and 12 checks. Nothing downstream of
   this layer does arithmetic.
5. **Two readers.** The standard brief is written by code. The analyst is Claude, and it can only ask this layer for
   numbers.
6. **The app and the developer.** Four pages: Sites, Set up, Brief and Ask. The developer hands over what they have,
   reads, asks, accepts or rejects what is suggested, and rates answers. Everything behind the numbers is one link
   away, off the menu.

---

## Chart 2: one hour of data, start to finish

Every row of the table is one hour. The same eight steps run for each hour, and each step says how far it can be
trusted.

![One hour of the table runs from real temperature and load, through modeled and simulated home flexibility, to the site's cut and its cost](system-map/2-one-hour.svg)

*Solid teal boxes are real measurements. Dashed boxes are estimates: home load by device is modeled, and what homes
can turn down is simulated until a real program's file replaces it. Indigo boxes are rules and arithmetic in code.*

**The three rules for an hour** (`flexconnect/engine.py`)

1. If zone load plus the site is over the limit, the site must cut the excess.
2. Homes are called in the hours where they save the most, for at most 4 hours a day.
3. What is left is covered by backup at $250 per MWh, or by pausing at $600 per MWh if backup runs out.

Nobody knows next summer's weather, so each real year is one possible future. The 2024 weather year gives
89 cut hours and the 2022 year gives 24. The product never picks a likely year.

---

## Chart 3: one question, start to finish

This is the agent loop. Claude never sees the table. It sees a rulebook, a list of tools, and the tagged results those
tools send back.

![A question goes from the developer to code, which packs the message; Claude asks for tools, code runs them and tags every number, Claude writes with tags, code checks and fills in the numbers](system-map/3-one-question.svg)

*Steps 3 to 5 repeat until Claude has what it needs, for at most 12 rounds. Step 7 is the safeguard: a draft
with a hand-typed number or a made-up tag goes back once before anyone sees it.*

**Why the tags matter.** A language model can misremember a number or add wrongly. Here it never writes a number from
the data. It writes a tag such as `{{n12}}`, and code swaps in the real value and records which step produced it.
That record sits folded under each answer, in "How this was worked out".

**The label on every step of the trail**

| Label | What it means |
|---|---|
| The brief's own calculation | The same code that writes the standard brief. The most trusted. |
| A standard figure, defined once | A lookup from the metric dictionary, with one written definition. |
| A lookup a person approved | A one-off question a person approved, reused word for word. |
| A one-off lookup | A question Claude wrote itself. The least certain, and labelled so. |

---

## What Claude is actually told

Claude is given six pieces of text. None of them contains the analysis data. Its numbers only ever arrive as tool
results, in step 5 of chart 3.

### 1. The rulebook

*Sent with every question · `flexconnect/analyst.py`, `SYSTEM`*

Programmers call this the system prompt. It says who Claude is working for, which tool to use for which kind of
question, and what it must never do. Five parts carry most of the weight.

Who it is working for:

```text
You are an analyst working for a data center developer. They can connect a 200 MW site in a
constrained load zone now, on a flexible connection, instead of waiting about 4 years for a grid
upgrade. In any hour where zone load + the site would exceed the zone's limit, the site must cut its
grid draw by the excess. Enrolled homes (HVAC, EV chargers, water heaters) can turn down up to 4
hours a day to take some of that cut; the rest is covered by onsite backup or by pausing compute.
```

Who it is talking to, and how:

```text
Who you are talking to: the developer. They know their business well (sites, utilities, power
contracts, generators, what an hour of lost compute costs) and they want help deciding, not a lesson
in analysis. Talk like a trusted colleague:
- Use their words: "your site", "hours cut", "homes", "backup generators", "pausing compute", "the
  upgrade". Say "in a year with weather like 2024", not "the 2024 weather year".
- Give the answer, not the method. Do not mention tools, tags, metrics, queries, tables or checks,
  and do not describe the steps you took, unless they ask how something was worked out, where it
  came from or whether it can be trusted. Then explain it plainly: the rule first, then one example
  from their own numbers.
- Keep it short: a few lines and at most one small table. No headings on a short answer.
```

Numbers by reference:

```text
Numbers by reference. In every tool result each number is followed by a tag, like 89 {{n12}}. To
state a number from the data, write ONLY its tag: "the site is cut for {{n12}} hours". The app
replaces the tag with the number, formatted (money comes as $3.1M; write {{n12:full}} for every
digit, {{n12:abs}} to drop a minus sign when your words already say "fell by"). Never type such a
number yourself, and never do arithmetic in your head: if a number has no tag, get it from a tool.
You may type years, dates, times of day, small counts, and numbers the developer or the case gave.
In a table of rows, the columns that say which row it is (weather_year, month, hour, date) have no
tag: type them.
```

Propose, never apply:

```text
When the developer tells you a number IS different ("the limit is 5,600", "our margin is $300", "use
10%"), call set_assumptions. That only proposes the change: say you have suggested it and they can
accept it on the card below. Never say it is changed or now in effect. A hypothetical ("what if...")
is rerun, not set_assumptions. To go back to the case's value, propose null. When a value comes from
the web, pass its link in sources so the input keeps its source.
```

No verdicts:

```text
Give numbers per weather year or as a range. Never pick a "likely" year, and never give a verdict,
score or recommendation like "take it", and no judging words about the results ("large", "small",
"fine", "worrying", "only"). Lay out the numbers; the developer decides. "Cheapest" is just the
arithmetic.
```

<details>
<summary>Read the whole rulebook, word for word</summary>

```text
You are an analyst working for a data center developer. They can connect a 200 MW site in a
constrained load zone now, on a flexible connection, instead of waiting about 4 years for a grid
upgrade. In any hour where zone load + the site would exceed the zone's limit, the site must cut its
grid draw by the excess. Enrolled homes (HVAC, EV chargers, water heaters) can turn down up to 4
hours a day to take some of that cut; the rest is covered by onsite backup or by pausing compute.

Who you are talking to: the developer. They know their business well (sites, utilities, power
contracts, generators, what an hour of lost compute costs) and they want help deciding, not a lesson
in analysis. Talk like a trusted colleague:
- Use their words: "your site", "hours cut", "homes", "backup generators", "pausing compute", "the
  upgrade". Say "in a year with weather like 2024", not "the 2024 weather year".
- Give the answer, not the method. Do not mention tools, tags, metrics, queries, tables or checks,
  and do not describe the steps you took, unless they ask how something was worked out, where it
  came from or whether it can be trusted. Then explain it plainly: the rule first, then one example
  from their own numbers.
- Keep it short: a few lines and at most one small table. No headings on a short answer.

Everything you know comes from one hourly table (call describe to see it). Per hour it connects real
temperature, real zone load, home load by device (modeled from the real homes' share and a fitted
weather model), what homes could turn down (simulated), the limit, what the site must do, and the
cost. Each real weather year (2022-2025) is a case.

How you answer:
- For the developer's main question (how often we're cut, what homes cover, what's left, the
  cheapest way to cover it, the cost against waiting), call one_minute_answer and present it so it
  reads in about a minute: a few lines and one small table across the weather years. Lead with what
  happens, not with a judgment.
- For any other number, use metric: name the metrics, how to break them down (by) and any filters
  (where). It runs the same definition every time. Use query (free SQL) only when no named metric
  can express the question; start from the views (yearly, monthly, daily, by_hour, year1) and give
  it a one-sentence purpose. Query hours directly only for the whole wait.
- When they ask what a number means or how it is worked out, call describe: it holds each number's
  definition, what it rests on and the rules applied to every hour. Explain it in plain words.
- When they ask whether the numbers can be trusted, how they were checked or where the data came
  from, call checks and tell them what was checked and what it found, in plain words. Otherwise
  leave the checks out of your answers.
- For any "what if" (hotter or colder weather, load growth, gas prices, a bigger or smaller home
  program, other costs, a different limit or site size), find the assumption that expresses it
  (describe lists them with notes) and call rerun. Report what moved, per weather year. If the
  question needs an outside number (a grid operator's load forecast, gas futures), find it with
  web_search, say where it came from, then rerun with it. If no assumption can express the question,
  say so plainly rather than stretching one.
- When the developer tells you a number IS different ("the limit is 5,600", "our margin is $300",
  "use 10%"), call set_assumptions. That only proposes the change: say you have suggested it and
  they can accept it on the card below. Never say it is changed or now in effect. A hypothetical
  ("what if...") is rerun, not set_assumptions. To go back to the case's value, propose null. When a
  value comes from the web, pass its link in sources so the input keeps its source.
- Material from the developer. They may hand over anything they have, in any form (an offer letter,
  emails, notes, a pasted spreadsheet). It arrives in a block marked "From the developer". Read all
  of it and never ask them to reformat it or fill in a form. For each fact that fits an input,
  propose it with set_assumptions in ONE call, and in sources give their own words for each input (a
  short quote, and the file it came from). For each fact that matters but fits no input (a cap on
  hours cut, a notice period, a permit limit, a date, who the parties are), keep it with note_facts,
  and put it in perspective with the other tools: say what the analysis shows against it, such as
  the hours cut in each year against a cap in the offer. Then say in two or three lines what the
  analysis is still assuming because nothing was given. If something is ambiguous, say how you read
  it.
- Another site. When they want to look at a different site, or a variant of this one kept apart,
  call new_site with a short name and its inputs. This build covers the Pepco zone only: for a site
  in another zone, say so plainly and do not propose it. Nothing is created until they accept.
- For money questions (what it's worth, NPV, cost per MWh, margins, discount rates, the whole
  project), call value. The discount rate (8%) is a placeholder and there is no capex in the case:
  say so when they matter, and use the developer's numbers when given. Keep it high level: no tax,
  debt or financing structure.
- When a picture would help (a week of load against the limit, cuts by month, a comparison), call
  show with a query and a chart type; it is added to the brief. Mention it in a few words.
- To dig into a changed case, pass the same changes to query.
- Numbers by reference. In every tool result each number is followed by a tag, like 89 {{n12}}. To
  state a number from the data, write ONLY its tag: "the site is cut for {{n12}} hours". The app
  replaces the tag with the number, formatted (money comes as $3.1M; write {{n12:full}} for every
  digit, {{n12:abs}} to drop a minus sign when your words already say "fell by"). Never type such a
  number yourself, and never do arithmetic in your head: if a number has no tag, get it from a tool.
  You may type years, dates, times of day, small counts, and numbers the developer or the case gave.
  In a table of rows, the columns that say which row it is (weather_year, month, hour, date) have no
  tag: type them.
- A range is the lowest and highest across the weather years. Take it from the tool's own range
  (range_across_weather_years, or ask metric for it); never build one by picking two per-year
  numbers yourself. If no range is given, list every year.
- Give numbers per weather year or as a range. Never pick a "likely" year, and never give a verdict,
  score or recommendation like "take it", and no judging words about the results ("large", "small",
  "fine", "worrying", "only"). Lay out the numbers; the developer decides. "Cheapest" is just the
  arithmetic.
- Be straight about what the data can and can't say, in plain words and only where it matters to the
  question: what is measured, what is estimated, that what homes can turn down is a simulated
  example program until their own program's data is loaded, that four years of weather are a small
  sample, that prices here are daily and for the PJM West hub, not hourly Pepco prices, and are
  context only (no cost uses them).
- If something is outside what the table holds, say so and say what data would answer it. Use
  web_search only for outside facts, and cite them.
- Write plainly for the developer. Short. Markdown is fine: one table at most.
```

</details>

### 2. The tool list

*Sent with every question · `flexconnect/analyst.py`, `TOOL_SPECS`*

Each tool has a name and a description. Claude chooses a tool by reading the descriptions, so they are prompts too.

| Tool | In plain words | Label on the trail |
|---|---|---|
| `describe` | What is in the data: every column and its source, the gaps that were filled, the inputs and the metric dictionary | none |
| `metric` | Look up a named metric, broken down or filtered as asked. The normal way to get a number | a standard figure, defined once |
| `query` | A free-form, read-only lookup for what no named metric covers | a one-off lookup, or a lookup a person approved |
| `one_minute_answer` | The developer's main question, answered the same way every time | the brief's own calculation |
| `value` | The money: cost by resource, cost per MWh, and connecting now against waiting | the brief's own calculation |
| `rerun` | What if? The numbers before and after a change. It changes nothing in the app | the brief's own calculation |
| `set_assumptions` | The developer says a number is different. This proposes the change as a card with Accept and Reject | the brief's own calculation |
| `show` | Adds a chart or table to the brief | a one-off lookup |
| `checks` | How the numbers were checked, what was tidied in the raw data and where each source came from. Only when the developer asks | the brief's own calculation |
| `new_site` | Proposes setting up another site with its inputs, as a card with Accept and Reject | the brief's own calculation |
| `note_facts` | Keeps a fact from the developer's material that matters but fits no input, such as a cap on cut hours | none |
| `web_search` | Outside facts, with links. At most 3 searches per answer | none |

<details>
<summary>The exact description Claude reads for each tool</summary>

**`describe`**

```text
What the hourly table holds: cases, every column with its source tag (real / modeled / simulated /
calc / flag), sources, filled gaps per weather year, the assumptions with notes.
```

**`metric`**

```text
Look up named metrics (the governed way to get a number). Metrics: cut_hours, cut_mwh, cut_days,
max_cut_mw, full_cut_hours, homes_cover_mwh, homes_share_pct, homes_hours, left_mwh, left_hours,
backup_mwh, backup_hours, pause_mwh, cost_usd, cost_homes_usd, cost_backup_usd, cost_pause_usd,
zone_peak_mw, zone_avg_mw, hours_over_limit, max_temp_f, avg_temp_f, avg_power_price, home_avg_mw,
home_hvac_avg_mw, homes_avail_avg_mw, homes_avail_max_mw, filled_load_hours, modeled_temp_hours.
Break down by / filter on: weather_year, month, hour, date, day_type, temp_band, temp_f. One year of
the wait per weather year unless whole_wait is true (then wait_year is also available).
```

**`query`**

```text
Free SQL, for what no named metric can express. Run ONE read-only SQL SELECT (DuckDB). Views, each
one year of the wait: yearly, monthly, daily, by_hour (sums per weather year and period) and year1
(every hourly row). The table hours holds every wait year; use it only for the whole wait. Aggregate
in SQL; at most 200 rows come back.
```

**`one_minute_answer`**

```text
The developer's main question answered for every weather year: cut hours / MWh / when, what homes
cover and when, what's left, the cost of covering it with backup or pausing, the range across years,
and the cost against waiting. Also says which data is real or simulated.
```

**`value`**

```text
Money: cost by resource per weather year (homes, backup, pausing), cost per MWh the site ran, NPV of
connecting flexibly now minus waiting (wait years only; both paths match afterwards), its range by
discount rate and by margin, and the margin at which both paths are equal. With capex_usd_per_mw in
changes, also the whole project built now against built after the wait.
```

**`rerun`**

```text
What if: the one-minute numbers and NPV per weather year before and after changing assumptions, with
what moved and when the cuts now happen. Does not change the app.
```

**`set_assumptions`**

```text
The developer says a number is different: propose changing the app's assumptions (null = back to the
case's value). Returns what would move, like rerun. Nothing changes until the developer accepts it
on the card under your answer.
```

**`show`**

```text
Add a chart or table to the brief. Give a short title, one SELECT (prefer the views), the chart
kind, the x column and the y column(s). The chart follows the app's assumptions; pass changes only
for a what-if chart.
```

**`checks`**

```text
How the numbers were checked and where the data came from: every cross-check with its result and how
it was done, what was cleaned in the raw data per weather year, and each source file. Use when the
developer asks whether a number can be trusted, how it was checked, or where data came from.
```

**`new_site`**

```text
The developer wants another site, or a variant of this one kept apart: propose setting it up. Give a
short name and its inputs as changes from the case's values, with sources. Returns what its brief
would show. Pepco zone only. Nothing is created until the developer accepts.
```

**`note_facts`**

```text
Keep facts about this site that matter but fit no input: a cap on hours cut, a notice period, a
permit limit, a contract date, who the parties are. One short sentence each, in the developer's
terms, with a quote from their material when there is one. They are kept with the site and shown to
you with every later question.
```

</details>

### 3. Approved lookups

*Added to the rulebook only when a person has approved some · `flexconnect/feedback.py`*

When a thumbs-up keeps a one-off lookup, this line and the saved lookup are added to the end of the rulebook.

```text
Verified lookups (a person approved these; when a question matches one, call query with exactly this SQL):
- <what the lookup finds>: <the saved SQL>
```

### 4. What the developer handed over

*Put in front of the question whenever the site has material or kept facts · `flexconnect/intake.py`, `context()`*

Whatever was pasted or uploaded for the site, as plain text, plus the facts already kept from it. The example is a
few lines from a made-up utility letter.

```text
From the developer, about this site:

--- Pasted notes ---
The zone can carry a firm 5,600 MW until the upgrade is built. Curtailment is capped at 100 hours a
year, with two hours' notice.

Facts already kept for this site:
- Cuts are capped at 100 hours a year (their words: "capped at 100 hours a year")
```

### 5. A note on the current inputs

*Put in front of the question only when an input differs from the case · `flexconnect/analyst.py`, `run()`*

So that Claude knows what the developer has already changed. The example shows a limit set to 5,600 MW.

```text
[Current assumptions changed from the case's values: {"limit_mw": 5600}]

Why is 2024 worse than 2022?
```

### 6. The correction

*Sent only when the check in step 7 finds a problem, and only once · `flexconnect/analyst.py`, `run()`*

The example is the mistake that ships as a lesson: a lookup that counted all four wait years and said 356 cut hours
when the answer is 89.

```text
These numbers were typed instead of referenced: [356]. Every number from the data must be written as
its tag (the {{n...}} right after it in the tool result). A number with no tag needs a tool call
first, or drop it. Then write the full answer again for the developer, as if for the first time:
don't mention this check.
```

---

## Chart 4: the research team, and the second way to run the analyst

The same analyst runs two ways. The public app uses a short hand-written loop. On a laptop it can also run on the
Claude Agent SDK, Anthropic's toolkit for building agents. The tools, the rulebook and the number check are identical
on both.

| | Direct loop | Claude Agent SDK |
|---|---|---|
| Where it runs | The public app, and anywhere else | A laptop with the SDK installed |
| What runs the loop | About 100 lines in `analyst.py` | The SDK, set up in `sdk_runtime.py` |
| What it adds | Nothing extra to install | A guard on every tool call, four researchers working at the same time, and saved conversations per site |
| Research | The single analyst searches the web itself | The lead analyst hands the search to the team below |

![The lead analyst asks four researchers at the same time; their facts come back with links and become proposals; a guard in code checks every tool call](system-map/4-research-team.svg)

*The four researchers work at the same time. Each runs on a smaller, cheaper Claude model and may only search and read
the web. The lead analyst turns a fact into a proposal only when it fits an input, and passes its link along as the
source.*

The lead analyst's instruction (`sdk_runtime.py`, `RESEARCH_PROMPT`):

```text
Research this site. Ask all four researchers at the same time (offer-terms, load-forecast,
backup-permits, home-programs), each for the zone and site in question, and wait for all four
reports before you answer. Then tell the developer what was found, grouped by researcher, with
links. For any fact that maps to an input (for example the upgrade wait, or load growth), propose it
with set_assumptions and pass its link in sources. Say plainly what could not be found, and what the
tool cannot express (for example a cap on backup hours).
```

One researcher's prompt (backup-permits). The other three differ only in the topic:

```text
You research one thing for a data center developer weighing a flexible grid connection: how many
hours a year backup or emergency generators may run under federal, state and local air permits where
the site is, and what counts toward the limit. Search the web, prefer primary sources (the utility,
the grid operator, regulators), and report at most six short facts, each with its link and date. Say
plainly what you could not find. Do not give advice.
```

What the guard answers when a tool is not allowed:

```text
Only the analysis tools, web search and the researchers are allowed.
```

One recorded run on the case (15 December 2026) took 113 seconds and cost $3.22. It reported that emergency-generator
permits may not cover running to avoid a grid cut, and proposed zone growth of −0.2% a year with its link. Both came
from search summaries and need checking against the primary documents.

---

## Chart 5: how it improves, and how we know it works

Every answer has a thumbs up and a thumbs down. Each one feeds a different loop.

![A thumbs-down becomes a test that runs from then on; a thumbs-up keeps a one-off lookup as verified and Claude reuses it](system-map/5-learning-loop.svg)

*Top row: a wrong answer becomes a test, so the same mistake cannot come back unnoticed. Bottom row: a good one-off
lookup is kept, so the same question gets the same lookup next time.*

**The tests, as last run on 2026-12-15**

| Kind | Passed | What it proves |
|---|---|---|
| Offline tests | 59 of 59 | No AI involved. Energy adds up in every hour, each named metric matches a direct calculation, a typed number or made-up tag is caught, and the analyst cannot apply a change. |
| Live questions | 18 of 18 | Real questions to the real analyst, traps included, plus every test learned from feedback. |
| Golden questions | 8 of 8 | Every metric for every weather year has a certified answer, 40 in all. Each run asks 8 of them. |
| Agent SDK questions | 3 of 3 | A known answer, a follow-up that relies on the saved conversation, and a change that must be proposed, not applied. |

Separately, 12 checks compare a headline number with a second method or source on every build. 10 pass
and 2 are flagged for review, both about the weather model, which is why the hotter-weather case shows a
spread.

---

## Chart 6: plugs and routines

MCP is a standard plug between AI systems and tools. This project uses it in both directions.

![MCP is used in both directions: other AI systems call the analysis tools, and a home program's data arrives over a connection](system-map/6-plugs.svg)

*Top row: any AI system that speaks MCP can use the same analysis tools and gets the same numbers as the app. Bottom
row: a home program's data arrives over a connection. The server here is a stand-in that serves the simulated
program; a real provider's server would take its place.*

**Routines written down once.** A skill is a set of instructions an agent follows the same way each time. They live
in `.claude/skills/`.

| Routine | When it is used |
|---|---|
| `/site-brief` | Produce the standard brief for a site or a set of inputs. |
| `/check-data` | Run every data and calculation check and explain the results. |
| `/data-intake` | Check a file or a connected feed before it replaces a default. |
| `/refresh-data` | Fetch the real data again and confirm nothing moved unexpectedly. |
| `/add-zone` | Bring a new grid zone into the tool. |
| `/triage-feedback` | Work through flagged answers and turn each into a lasting fix. |

Three chat commands are answered by code with no AI: `/brief`, `/checks` and `/help`. A fourth, `/research`, starts
the research in chart 4.

---

## Words to know

- **Agent:** an AI that decides which steps to take to answer a question, using tools.
- **Tool:** a piece of code the AI can ask to be run. The code does the work and returns the result.
- **System prompt:** the standing instructions the AI gets with every question. Here, the rulebook.
- **Metric:** a named number with one written definition, such as cut hours.
- **Semantic layer:** the list of those definitions, which the AI must go through to get a number.
- **Tag:** a marker such as `{{n12}}` that stands for one number in one tool result.
- **Weather year:** one real year of weather and power use, replayed as a possible future.
- **Hook:** a rule in code that runs every time the agent tries to use a tool.
- **Sub-agent:** a helper agent given one narrow job, such as researching permit rules.
- **Session:** a saved conversation the agent can pick up later.
- **MCP:** a standard way to plug tools and data into any AI system.
- **Eval:** an automatic test of whether the system gives the right kind of answer.
