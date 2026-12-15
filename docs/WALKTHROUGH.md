# Walkthrough: the flexible connection analyst, in plain English

This guide explains the whole project without assuming any coding background: what it does, how it is built, what
each file is for, and how to demo it. Read it top to bottom once; after that, the section headings work as a script.

**Links:** [live app](https://shreych13-flex-connection-agent-app-sf1pep.streamlit.app/) ·
[code](https://github.com/ShreyCh13/flex-connection-agent) · [system map: the whole thing in six charts](SYSTEM_MAP.md)

---

## 1. The story in one minute

A data center developer wants to plug a 200 MW site into the grid in a crowded area. The full grid upgrade takes about
four years. The utility offers a shortcut: **connect now, on one condition**. In any hour when the area's total power
use plus the data center would go over the area's limit, the data center has to cut back by the difference.

There's help available. Homes in the area have signed up to let their air conditioning, water heaters and EV chargers
be turned down for a few hours a day, and every MW the homes turn down is one the data center doesn't have to cut.
Whatever is left, the data center covers with its own backup generators or by pausing some of its computing.

The developer's question: *how often would we be cut, how much would homes cover, what's left for us, and what does
it cost compared with waiting four years?*

**What I built** has three layers:

1. **A trusted data layer.** Real grid, weather and price data, cleaned with a record of every fix. Every number has
   a name and a definition, and the important ones are checked a second way every time.
2. **A standard brief.** A one-page answer built by code, with no AI involved, in the same shape for any site.
3. **An analyst agent** you can talk to on every page. It answers questions, tries what-ifs, reads whatever you hand
   it, and suggests changes that wait for your approval. It never types a number from the data, and its mistakes
   become tests.

It never gives a verdict like "take it". It shows the numbers for several weather years, says what the data can and
can't tell you, and leaves the decision to the developer.

---

## 2. Who it's for, and how they'd use it

**The person:** a data center developer deciding whether to accept the utility's offer. They know their business
well: sites, utilities, power contracts, generators, what an hour of lost computing costs. They are not an analyst
and don't want to become one. They want something that helps them decide and that they can defend to an investment
committee, a lender and the utility.

Three things follow from that, and they shape every page:

- **Their words, not ours.** "Hours cut", "backup generators", "in a year with weather like 2024". No analyst terms.
- **The answer first, the working out of sight.** Nothing on the page explains a method. The sources, the definitions
  and the checks are one link away, for anyone who wants them.
- **Take whatever they have.** Nobody should have to fill in a form to get started.

The pages follow their work, left to right:

| Page | What they do there |
|---|---|
| **Sites** | See every offer they're looking at, or start a new one. They can also just tell the analyst about a new site. |
| **Set up** | Hand over whatever they have, in any shape: the utility's offer, emails, a term sheet, a spreadsheet, notes. The analyst reads it and suggests what to set. A switch opens the field-by-field form for anyone who prefers it. |
| **Brief** | Read the standard answer. It's there before they ask anything. |
| **Ask** | Talk to the analyst at full width. The same conversation also sits beside every other page, and stays in view as the page scrolls. |

A fifth page, **Behind the numbers**, is kept off the menu. A link at the foot of every page opens it: what each
number means, where the data comes from, how it was checked, and the answers people flagged as wrong.

---

## 3. The brief: the answer before anyone asks

The brief has the same sections, in the same order, for any site:

1. **Connect now, or wait?** The two options side by side. Connect now: the site runs from day one, is cut 24 to 89
   hours a year, and covering those hours costs $0.6M to $3.1M a year. Wait: the site doesn't run until the upgrade
   is built, and $1.05B of margin a year is not earned.
2. **A year on the flexible connection.** Hours and days cut, energy cut, what homes cover, what's left and the cost,
   replayed in the weather of four real years.
3. **Who covers the cut.** One bar per year: homes, backup generators, paused computing.
4. **When it happens.** A grid of months against times of day. For this site it's June to September afternoons, with
   a few January mornings.
5. **How long it lasts.** The longest single cut (7 to 10 hours), the most days in a row with a cut (3 to 5), and
   the hours with the whole site off the grid (9 to 51 a year).
6. **What could change this.** The same six cases for every site: hotter, a lower limit, a cold January, growing
   demand, a bigger home program, pricier gas.
7. **Behind these numbers**, folded shut: what is measured and what is an example, and every input with where it came
   from.

Each time an input changes, the brief gets a new version number and a line saying what changed and what it did to the
numbers. It downloads as a document to hand on.

**What is deliberately not on the page:** the checks. They still run every time (section 6), and the page will say so
if one ever fails. Otherwise the reader gets the answer, and the proof is one click away.

**Why this matters:** most readers won't chat. They'll open the page and read. The brief gives them a complete,
checked answer with no AI in its numbers.

---

## 4. The data: what's real, estimated and invented

| Ingredient | Status | Where it comes from |
|---|---|---|
| How much power the area used, every hour, 2022–2025 | **Real** | U.S. Energy Information Administration (EIA) |
| Temperature every hour | **Real** | NOAA, the U.S. weather service, at Reagan National airport |
| Daily wholesale power and gas prices | **Real** | EIA. Shown for context only; no cost uses them |
| Share of the area's power used by homes (37.6%) | **Real** | EIA's annual filings from the area's two utilities, Pepco and SMECO |
| The grid operator's own peak figures | **Real, used for checking** | PJM's summer 2025 peak report |
| How much power use rises and falls with temperature | **Estimated** | Worked out from the real load and temperature data |
| Home power use split into AC, water heaters, EV chargers, other | **Estimated** | From the above plus typical shares |
| How much homes could turn down | **Invented, and labelled so** | Sized to about 70 MW at its best hour, as the case says. A real home program's file replaces it (upload it in Set up). |

**Where it lives:** scripts in `scripts/` fetched the real data once and saved it in `data/`. The app never goes to
the internet for data.

---

## 5. Named metrics: every number has one definition

Think of a company where "revenue" means one thing because finance wrote the definition down once. This is the same
idea, and data people call it a **semantic layer**.

The file `flexconnect/metrics.yml` lists 29 metrics, such as "cut hours", "energy homes cover" and "cost of covering
the cuts". Each has a plain meaning, a formula, a unit, and the data it rests on. It also lists 7 ways to break a
metric down: by weather year, month, hour, date, weekday or weekend, and temperature band.

When the analyst needs a number, it asks by name: *cut hours, by month, for the 2024 weather year*. Code turns that
into the same database question every time. The AI doesn't write the question itself.

**Why it matters:** the table holds every year of the wait, and those years are identical copies when load doesn't
grow. A hand-written lookup that forgets to pick one year counts everything four times: 356 cut hours instead of 89.
Named metrics always look at one year unless asked for the whole wait, so that mistake can't happen.

The analyst can still write a free-form lookup for something the dictionary doesn't cover. That answer is tagged
"one-off lookup" so you know it's less certain.

---

## 6. Checks: every important number, a second way

On every build, 12 checks compare a number with a second method or a second source. The developer never has to look
at them: they sit under Behind the numbers, and the analyst explains them in plain words if asked "how do I know this
is right?". A few of them:

- **Cut hours, two ways.** The engine and a plain count both give 24, 51, 89 and 56.
- **Our load data against the utilities' sales.** The area's load is 5.3% above what Pepco and SMECO sold, which is
  what line losses look like.
- **Our peak hours against the grid operator's.** Within 1.0% to 1.8% of PJM's published figures.
- **The money against the formula.** The NPV matches the textbook calculation to the dollar.

Two checks are flagged "review". Both concern the weather model, and both are honest limits:

- Tested on a year it hasn't seen, the model runs low at the very hottest hours.
- Three ways of measuring how load responds to heat give 104, 126 and 137 MW per degree.

So the "3°F hotter" case shows a spread (103 to 203 cut hours), not one confident number. The base numbers aren't
affected; they use real load, not the model.

**What the checks found while I was building this:**

- **The homes' share was wrong.** The area's load was 21% higher than Pepco's sales, which made no sense. The grid
  operator's own report showed the zone includes a second utility, SMECO. With SMECO included, the gap is 5.3% and
  the homes' share is 37.6%, not 33.75%.
- **The heat cases looked more certain than they were.** The band was added because of this.

---

## 7. The big table and the rules

Underneath everything is one table with a row for every hour of four real weather years (2022 to 2025), each replayed
for each of the 4 years of the wait. That's about 140,000 rows. Each row runs left to right:

**temperature → the area's power use → what homes use, by device → what homes could turn down → is the area over
the limit? → how much the site must cut → what homes cover → what's left → backup or pause → cost**

**Why four weather years?** We can't know next summer's weather, so each real year is a possible future. 2024 had a
hot, long July and 2022 a mild one. We never pick a "likely" year.

**The rules for each hour** (`engine.py`):
1. If the area's use plus the site goes over the limit, the site must cut that much.
2. Homes are called in the hours where they save the most money, at most 4 hours a day.
3. What's left is covered by backup ($250 per MWh), or by pausing ($600 per MWh) if backup runs out.

**Why it's fast:** the real data is prepared once. Only the part that depends on an input is recalculated, in about
a tenth of a second for all 140,000 hours.

---

## 8. The analyst

Picture a sharp junior analyst sitting next to a spreadsheet and a calculator. You ask in plain English. The analyst
decides what to look up or try, the calculator does all the maths, and a reviewer checks that every number in the
answer came from the calculator.

Its tools:

| Tool | In plain words |
|---|---|
| **describe** | "What's in the data?" The columns, sources, gaps, inputs and the metric dictionary. |
| **metric** | Look up named metrics. The normal way to get a number. |
| **query** | A free-form lookup for what no named metric covers. Tagged "one-off lookup". Read-only. |
| **one-minute answer** | The case's main question, the same way every time. |
| **rerun** | "What if?" Before and after. It changes nothing. |
| **value** | The money: costs and NPV. |
| **set assumptions** | "This number IS different." It **proposes** the change; a card appears under the answer with Accept and Reject. |
| **show** | Adds a chart to the brief. |
| **checks** | "How do I know this is right?" The checks, what was cleaned and where each source came from. Only when asked. |
| **new site** | "Set up another site." It proposes the site and its inputs; Accept creates it. |
| **note facts** | Keeps a fact that matters but fits no input, such as a cap on cut hours or a notice period. |
| **web search** | Outside facts, with links. |

**How it talks.** Its rulebook starts with who it is talking to: a developer who knows the business and wants help
deciding, not a lesson in analysis. So it says "your site" and "in a year with weather like 2024", gives the answer
and not the method, and never mentions tools or checks unless asked how something was worked out.

**Handing it anything.** Paste a letter, drop in a PDF, a Word file or a spreadsheet, in Set up or straight into the
chat. The analyst:

- suggests the inputs it can find, each with your own words as the source, on a card you accept or reject;
- keeps the facts that fit no input (a cap of 100 cut hours a year, two hours' notice, a permit limit);
- sets those facts against the analysis: "in weather like 2024 the hours cut go over the cap; in the other three
  years they stay under it";
- says what it is still assuming because nothing was given.

What was handed over stays with the site and rides along with every later question.

Under every answer, "How this was worked out" stays folded shut. Opened, it lists each step as a plain sentence with a
label:

- **the brief's own calculation**: the most trusted;
- **a standard figure, defined once**: a lookup from the dictionary;
- **a lookup a person approved**: a one-off question someone approved, reused word for word;
- **a one-off lookup**: a question the AI wrote itself.

### Numbers by reference

The analyst doesn't type numbers from the data. Before it sees a result, code puts a tag after every number, like
`89 {{n12}}`. The analyst writes the tag, and code swaps in the number and remembers which step it came from.

- If it types a number that should have been a tag, or invents a tag, the answer goes back once to be fixed.
- Opened, "How this was worked out" shows each figure in the answer beside the step it came from.
- It may still type the few things a person would: a year, a date, a small count, a number you gave it.

### The learning loop

Every answer has a thumbs up and down.

1. Thumbs-down, say what's wrong, and the answer joins a review queue with its full trail.
2. Under Behind the numbers, in Flagged answers, a person turns it into a test: what a right answer must contain, and
   what it must not.
3. That test runs with all the others from then on, so the mistake can't come back unnoticed.
4. Thumbs-up on an answer that used a one-off lookup can keep that lookup as verified, so the same question gets the
   same lookup next time.

One lesson ships with the project: a lookup that counted every wait year and said 356 cut hours when the answer is 89.

### Two ways to run the same analyst

| | What it is | What it adds |
|---|---|---|
| **Direct loop** | About 100 lines of code that call Claude and run its tool requests. | Nothing extra to install. The public app uses this. |
| **Claude Agent SDK** | Anthropic's toolkit for building agents runs the loop. | **Hooks:** a rule in code that only this project's tools, web search and the researchers may run. **Sub-agents:** four researchers that search the web at the same time. **Sessions:** it keeps each site's conversation and picks it up later. |

The tools, the rulebook and the number check are identical on both. Where the SDK is installed, the Ask page has a
switch.

### Routines, and live connections

- **Skills** are routines written down once, so an agent follows them the same way each time: `/site-brief`,
  `/check-data`, `/add-zone`, `/refresh-data`, `/data-intake`, `/triage-feedback`.
- **Chat commands** are answered by code with no AI: `/brief`, `/checks`, `/help`. `/research` starts the research.
- **MCP** is a standard plug between AI systems and tools. This project uses it both ways:
  - **Out:** other AI systems can use the analysis tools.
  - **In:** a home program's data can arrive over a live connection, with no file. The one here is a stand-in that
    serves the invented program; a real provider's server would take its place.

The agent ideas worth naming:

| Idea | What it means here |
|---|---|
| Tool use | The AI chooses; code computes. |
| Numbers by reference | The AI points at a result; code fills in the number and records its source. |
| A learning loop | A flagged answer becomes a test; an approved lookup becomes a verified one. |
| Hooks | Rules enforced in code at the point where a tool is called (Agent SDK). |
| Sub-agents | Four researchers working in parallel, each returning facts with links (Agent SDK). |
| Sessions | The conversation for each site is saved and resumed (Agent SDK). |
| Skills | Routines written down once and followed the same way each time. |
| A semantic layer | Numbers are looked up by name, with one definition each. |
| The agent proposes, the human commits | It can suggest an input change or a new site but never make one. Only Accept does. |
| Unstructured intake | It reads whatever the developer hands over and turns it into suggested inputs and kept facts. |
| A persona in the rulebook | It is told who it is talking to, so it answers in the developer's words and hides the working. |
| Provenance | Every input and every answer step shows where it came from. |
| Guardrails | No verdicts; read-only data; a cap on rounds; unknown names refused; it can't touch uploaded files. |
| Research | It searches the web for a site's terms and proposes what it finds, with links. |
| Memory | Each site keeps its inputs, their sources, its brief versions and its conversation. |
| Evals | Tests with known answers (section 9). |
| A standard plug (MCP) | Out: other AI systems use these tools. In: a home program's data arrives over a connection. |

---

## 9. How we know it works

- **59 offline tests** that don't call the AI. Among them:
  - energy adds up in every hour;
  - every named metric matches a direct calculation;
  - none of the 12 checks fails;
  - a typed number or a made-up tag is caught;
  - a flagged answer becomes a test;
  - the Agent SDK's hook refuses any tool that isn't this project's;
  - the analyst can't apply a change, create a site or touch an uploaded file on its own;
  - Word, Excel and text files are read and kept with the site, and a number quoted from them isn't mistaken for a
    made-up one;
  - the brief shows no tags and no checks, and what covers the cut adds up to the cut.
- **Live questions** to the real analyst: one of each kind a developer asks, a new site, a hand-over of a made-up
  utility letter, traps, and every test learned from feedback.
- **Golden questions.** Every metric for every weather year is a question with a certified answer, 40 in all. Each
  run asks 8 of them.
- **Agent SDK questions.** A known answer, a follow-up that relies on the saved session, and a change that must be
  proposed, not applied.

The latest results show under Behind the numbers, in How it is checked.

---

## 10. What the numbers say (the case's values)

| One year of the wait | Range across the four weather years |
|---|---|
| Hours the site is cut | 24 to 89 |
| What homes cover | 712 to 2,981 MWh, 21% to 27% of the cut |
| What's left for the site | 1,929 to 10,655 MWh |
| Cost of covering it | $0.6M to $3.1M a year |
| Margin lost by waiting | $1.05B a year |
| Connecting now minus waiting (NPV, over the wait) | $3.47B to $3.48B, at a placeholder 8% rate |

**Why homes cover only about a quarter:** events last 7 to 10 hours and come 3 to 5 days in a row, while homes can
be called 4 hours a day.

**What moves it most:**
- **Heat:** 3°F hotter gives 120 to 192 cut hours (103 to 203 with the spread).
- **Load growth:** at 2% a year, 109 to 185 cut hours by year 4.
- **The limit:** 100 MW lower gives 46 to 114 cut hours.

---

## 11. A 7-minute demo script

| Minute | Do | Say |
|---|---|---|
| 0–1 | Open the app on the Brief | "This is built for a developer, not an analyst. It opens on the decision: connect now, or wait. No AI in these numbers." |
| 1–2 | Scroll: the year, who covers the cut, when, how long | "Cuts come on summer afternoons, last up to 10 hours, several days running. That's why homes at 4 hours a day cover about a quarter." |
| 2–3 | Set up: paste a few lines from a made-up utility letter, click Read it | "No form. I hand over whatever I have. It finds the inputs, quotes my own words as the source, and keeps the terms that fit no field." |
| 3–4 | Read the answer, then Accept the card | "It set the 100-hour cap against the numbers: over the cap in weather like 2024, under it in the other years. It suggests; I commit. The brief is now version 2." |
| 4–5 | Ask "How do I know these numbers are right?" | "The checks run every time but stay out of the way. Ask, and it explains them in plain words." |
| 5–6 | Open "How this was worked out" under an answer | "Every step, and every figure beside the step it came from. The AI didn't type these numbers; code filled them in." |
| 6–7 | Click Behind the numbers at the foot of the page | "Sources, definitions, checks, and the answers people flagged. A thumbs-down becomes a test." |

---

## 12. Questions you may get, with short answers

- **"Why doesn't the AI just calculate?"** It can get arithmetic wrong, and nobody can audit an invented number. Code
  calculates, the AI explains, and a check enforces it.
- **"How do you stop it asking the wrong question of the data?"** Named metrics: it asks by name and code writes the
  query the same way every time. Free-form lookups are allowed but tagged.
- **"Why no recommendation?"** The data has gaps, four years is a small sample, and the developer carries the risk.
- **"Why hide the checks?"** The reader is a developer who wants the answer. The checks still run every time, the
  page speaks up if one fails, and they are one click or one question away.
- **"What if my information isn't in a neat table?"** It doesn't need to be. Paste or upload it and the analyst
  proposes what to set, with your own words as the source.
- **"What's weakest?"**
  - Home flexibility is invented until a real program's file is uploaded.
  - The weather model runs low at the hottest hours, so heat cases carry a spread.
  - Four weather years is a small sample.
  - Prices are daily, not hourly.
- **"Would it scale to other sites?"** Sites in this zone work today. Another zone needs one weather station and its
  utilities' sales figures.
- **"Can it still get a number wrong?"** Not by inventing one: every number is filled in by code from a result. It
  can still point at the wrong result or describe a right number badly. That's what the learning loop is for.
- **"Why two runtimes?"** The direct loop is small enough to read in one sitting and runs anywhere. The Agent SDK
  adds hooks, parallel researchers and saved sessions without changing the analysis.
- **"What's next?"**
  - The Agent SDK on the hosted app.
  - A real home program's connection in place of the stand-in.
  - More zones, and decades of weather history.
  - A weather model that holds at the hottest hours.

---

## 13. The files, one line each

| File | What it is |
|---|---|
| `app.py` | The shell: the pages and the site picker |
| `views/` | One file per page, plus `common.py` (the analyst docked beside each page) |
| `flexconnect/table.py` | Builds the hourly table and holds the inputs and their defaults |
| `flexconnect/metrics.yml`, `metrics.py` | The metric dictionary and the code that turns a request into a query |
| `flexconnect/checks.py` | Every important number, a second way |
| `flexconnect/brief.py` | The standard brief |
| `flexconnect/sites.py` | Sites, where each input came from, brief versions, what was handed over |
| `flexconnect/intake.py` | "Give me everything you have": reads files of any kind and hands them to the analyst |
| `flexconnect/answer.py` | The one-minute answer, what-ifs, money, free-form lookups |
| `flexconnect/refs.py` | Numbers by reference: tag every number, check the answer, fill the numbers in |
| `flexconnect/feedback.py` | The learning loop: the review queue, learned tests, verified lookups |
| `flexconnect/analyst.py` | The agent on the direct loop: rulebook, tool list, the loop |
| `flexconnect/sdk_runtime.py` | The same agent on the Claude Agent SDK: hooks, researchers, sessions |
| `flexconnect/connectors.py`, `home_program_server.py` | A home program's data over a live connection, and a stand-in provider |
| `.claude/skills/`, `CLAUDE.md`, `.mcp.json` | The written-down routines, the rules for any agent, the registered connections |
| `flexconnect/homes.py`, `engine.py`, `data.py` | Homes and weather, the hourly rules, the area's power use |
| `scripts/`, `data/` | One-off downloads of the real data, and the saved files |
| `scripts/build_system_map.py`, `docs/SYSTEM_MAP.md` | The system map: six charts and the agent's prompts, rebuilt from the code |
| `evals.py` | The tests |
| `mcp_server.py` | Lets other AI systems use the analysis tools |

---

## 14. A short glossary

- **MW / MWh:** a megawatt is a rate of power; a megawatt-hour is that rate kept up for an hour.
- **Zone:** an area of the grid; here, PJM's Pepco zone (Washington DC and parts of Maryland).
- **Limit:** the most power the area's grid can carry before the upgrade.
- **Weather year:** one real year of weather and power use, replayed as a possible future.
- **Margin:** what the data center earns per MWh it runs ($600 in the case).
- **NPV:** future money converted into today's money, so "now" and "in four years" can be compared fairly.
- **Agent:** an AI that decides which steps to take to answer a question, using tools.
- **Metric:** a named number with one written definition.
- **Semantic layer:** the list of those definitions, which the AI must go through to get a number.
- **Provenance:** where a number or an input came from.
- **Eval:** an automatic test of whether the system gives the right kind of answer.
- **Hook:** a rule that runs in code every time the agent tries to use a tool.
- **Sub-agent:** a helper agent given one narrow job, such as researching permit rules.
- **Session:** a saved conversation the agent can pick up later.
- **Skill:** a routine written down once for an agent to follow.
- **MCP:** a standard way to plug tools into any AI system.
