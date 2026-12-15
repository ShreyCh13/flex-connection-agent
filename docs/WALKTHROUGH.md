# Walkthrough: the flexible connection analyst, in plain English

This guide explains the whole project without assuming any coding background: what it does, how the agent works,
what each file is for, and how to demo it. Read it top to bottom once; after that, the section headings work as a
script.

**Links:** [live app](https://shreych13-flex-connection-agent-app-sf1pep.streamlit.app/) ·
[code](https://github.com/ShreyCh13/flex-connection-agent)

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

**What I built:** a chat assistant (an "agent") that answers that question, and any follow-up, from real data. It
never gives a verdict like "take it". It shows the numbers for several weather years, says what the data can and can't
tell you, and leaves the decision to the developer.

---

## 2. What "agentic" means here

Picture a sharp junior analyst sitting next to a spreadsheet and a calculator.

- **You ask a question in plain English.**
- **The analyst decides how to answer it:** which part of the spreadsheet to look at, which calculation to run, whether
  to try a "what if". That decision-making is what makes it an *agent* rather than a fixed report.
- **The calculator does all the maths.** The analyst never works numbers out in their head.
- **A reviewer checks the answer** before you see it: every number in it must come from the calculator. If one
  doesn't, the answer goes back to be fixed.
- **Every step is written down,** so you can see exactly how it got there.

In this project:
- **The analyst** is Claude (Anthropic's AI model, Opus 5.5).
- **The spreadsheet** is one big table: every hour of four real years.
- **The calculator buttons** are eight "tools" (section 5).
- **The reviewer** is a short piece of code that checks the numbers.

**Why build it this way:** AI models are good at understanding questions and explaining results, but they can get
arithmetic wrong, and you can't audit a number they invent. So the AI chooses and explains, and plain code computes.
That makes every number traceable.

---

## 3. The data: what's real, estimated and invented

Think of this as the pantry. The case allowed real or made-up data as long as it was labelled; most of this is real.

| Ingredient | Status | Where it comes from |
|---|---|---|
| How much power the area used, every hour, 2022–2025 | **Real** | U.S. Energy Information Administration (EIA), the government's grid data |
| Temperature every hour | **Real** | NOAA, the U.S. weather service, at Reagan National airport (Washington DC) |
| Daily wholesale power and gas prices | **Real** | EIA. Shown for context only; no cost uses them |
| Share of the area's power used by homes (34%) | **Real** | EIA's annual filing from the local utility, Pepco |
| How much power use rises and falls with temperature | **Estimated** | Worked out from the real load and temperature data; it explains about 91% of the swings |
| Home power use split into AC, water heaters, EV chargers, other | **Estimated** | From the above plus typical shares (water heaters about 13% of home use, EVs about 2%) |
| How much homes could turn down | **Invented, and labelled so** | AC turned down 30%, water heaters and EV charging paused fully, sized so the best hour is about 70 MW as the case says. A real home-flexibility program's data would replace this. |

Two honest gaps the analyst mentions on its own:
- NOAA hasn't published September to December 2025 yet, so those hours use a modeled weather dataset (ERA5).
- A few dozen hours a year of load data are missing and are filled in.

**Where it lives:** the scripts in `scripts/` fetched all of this once and saved it in `data/`. The app never goes to
the internet for data.

---

## 4. The big table: one row per hour

Everything comes down to one table with a row for every hour of four real weather years (2022, 2023, 2024, 2025),
each replayed for each of the 4 years of the wait. That's about 140,000 rows.

Each row tells a little story, left to right:

**temperature → the area's power use → what homes use, by device → what homes could turn down → is the area over
the limit? → how much the site must cut → what homes cover → what's left → backup or pause → cost**

**Why four weather years?** We can't know next summer's weather, so each real year is a possible future. 2024 had a
hot, long July, 2022 a mild one; the gap between them is the uncertainty. We never pick a "likely" year.

**Why it answers so fast:** the table is built in two layers.
- **Prepared once:** the real data, lined up hour by hour.
- **Recalculated on demand:** everything that depends on an assumption (the limit, heat, home program size, costs).
  Change one and all 140,000 hours are recalculated in about a tenth of a second.

That's what makes live changes in an interview feel instant.

**Where it lives:** `flexconnect/table.py`, with help from `data.py` (power use), `homes.py` (homes) and `engine.py`
(the rules).

---

## 5. The rules and the calculator buttons

### The rules (`engine.py`)
For each hour:
1. If the area's use plus the site goes over the limit, the site must cut that much (at most its full 200 MW).
2. **Homes:** each day the code picks the hours where calling homes saves the most money, at most 4 hours a day.
   Homes cost $150 per MWh, which is cheaper than backup.
3. **What's left** is covered by backup ($250 per MWh), or by pausing computing ($600 per MWh of lost margin) if
   backup runs out.

### The eight tools (`answer.py` and `analyst.py`)

| Tool | In plain words |
|---|---|
| **describe** | "What's in the spreadsheet?" The columns, the sources, the gaps, the assumptions. |
| **query** | "Look something up." The analyst writes a database question (SQL) and gets the answer, and it has to say in one sentence what it's looking for. It can only read; it can't change or delete anything. |
| **one-minute answer** | The case's main question, answered the same way every time for every weather year. |
| **rerun** | "What if?" Change an assumption and see before and after. It doesn't change the app. |
| **value** | The money: costs, and how much more connecting now is worth than waiting (the NPV). |
| **set assumptions** | "This number IS different." It **proposes** the change: a card appears in the side panel showing what would move, and nothing changes until you click **Accept**. |
| **show** | Pins a chart to the side panel. The chart follows whatever inputs the app is using. |
| **web search** | Looks up outside facts (today's gas price, the grid operator's forecast) and cites them. |

**Why so few tools:** a tool per question breaks the first time someone asks something new. A general "look it up"
tool plus "what if" on every tool covers questions nobody planned for.

### Ready-made summaries, and the trap they remove
The table holds every year of the wait, and with no load growth those years are identical copies. A lookup that
forgets to pick one year counts everything four times: 356 cut hours instead of 89. The number check can't catch that,
because the wrong number really did come from the data. So the code defines ready-made summaries ("views"), each one
year of the wait:
- **yearly:** one row per weather year;
- **monthly:** the same totals per month;
- **daily:** per day, with that day's high and low temperature;
- **by hour:** per hour of the day;
- **year1:** every hour of one year.

The analyst is told to start from these. If it reads the full table without picking a year, the result comes back
with a warning that the totals are four times one year.

---

## 6. The analyst (`analyst.py`), step by step

1. **The question arrives,** along with any assumptions you've changed in the app.
2. **Claude reads its rulebook** (the "system prompt"). In short it says:
   - use the tools;
   - give numbers for each weather year;
   - never give a verdict or use judging words;
   - say when data is estimated or filled in.
3. **Claude picks a tool.** The code runs it and hands back the result.
4. **Repeat** until Claude has what it needs. There's a cap of 12 rounds so it can't loop forever.
5. **Claude writes the answer.**
6. **The reviewer checks it:** every number must appear in a tool result. If one doesn't, the answer goes back once to
   be fixed.
7. **The app shows the answer.** Pinned charts appear in the side panel. Any proposed input change appears as a card
   with **Accept** and **Reject**; only Accept changes the inputs.
8. **Everything is logged** to a trace file.

### The agent ideas worth naming, with where they show up

| Idea | What it means | Where you see it |
|---|---|---|
| Tool use | The AI chooses; code computes | Every answer's "How it got there" list, one plain sentence per step |
| The agent loop | Think, use a tool, look at the result, repeat | `run()` in `analyst.py` |
| Guardrails | Rules it can't break: no verdicts, read-only data access, a cap on rounds, unknown inputs refused | The rulebook and the code |
| Self-check | Numbers must trace to a tool | The reviewer step |
| What-if vs decision | "What if the limit were lower?" changes nothing; "The limit IS 5,600" proposes a change | `rerun` vs `set assumptions` |
| The agent proposes, the human commits | The AI can suggest new inputs but never apply them; you accept or reject, like approving a change to a document | The proposal card in the side panel |
| Guarded lookups | Ready-made summaries, and a warning when a lookup would count the wait years four times | The views (section 5) |
| Memory | Within a session, your changed assumptions and the conversation carry over | The "Assumptions changed" line in the header |
| Research | It can look things up and cite them | `web search` |
| Evals | An automatic test suite | `evals.py` (section 8) |
| Tracing | Every step recorded | `traces/analyst_trace.jsonl` |
| A standard plug (MCP) | Other AI systems can use the same tools | `mcp_server.py` |

---

## 7. The screen (`app.py`)

- **Left, about two-thirds: the chat.**
  - It starts with four suggested questions.
  - Every answer has a "How it got there" list. Each step reads as one plain sentence ("Looked up: cut hours in each
    weather year", "What if: zone limit 5,763 → 5,600"), with the database question underneath in small grey text.
- **Right: the side panel.** It works even without the AI.
  0. **A proposal card**, when the analyst has proposed new inputs: what would change, cut hours and cost per year
     before and after, and **Accept** / **Reject**.
  1. **The case's question, per weather year:** cut hours, cut MWh, what homes cover, what's left, and cost per year,
     with one column per year.
  2. **One line on waiting:** the margin lost per year, the NPV of connecting now minus waiting, and the margin at
     which the two come out equal ($0.34 to $1.78 per MWh at the case's numbers).
  3. **A cut day, hour by hour.** Pick a year, then one of its worst days.
     - Top chart: the area's power use plus the site, against the dashed limit. The shaded part is what the site
       must cut.
     - Bottom chart: who covers each hour of the cut: homes, backup or pausing.
  4. **Pinned charts** from the analyst.
  5. **Assumptions:** every input, grouped (site, weather, homes, costs, money). Edit any of them and the panel
     updates instantly.

The chat and the panel share the same assumptions. Edits you make in the panel apply at once; changes the analyst
suggests wait for your Accept.

---

## 8. How we know it works (`evals.py`)

There are three layers of automatic tests, and all of them pass.
- **32 checks on the numbers.** Among them:
  - energy balances every hour (what's cut = what homes cover + what's left);
  - homes never run more than 4 hours a day;
  - hotter weather always means more cuts;
  - the NPV matches a hand calculation;
  - the database tool can't read or change files;
  - a change recalculates in under 2 seconds;
  - the analyst can only propose input changes, never apply them;
  - the yearly summary matches the main answer (24, 51, 89 and 56 cut hours);
  - a lookup that forgets to pick a wait year gets the warning;
  - a cold January changes January and leaves June to August exactly as they were.
- **6 checks on the agent loop.** These use a scripted stand-in for Claude to confirm that:
  - a bad database question gets fixed;
  - a made-up number gets caught;
  - long web searches finish;
  - every lookup keeps its plain-English sentence;
  - the round cap holds.
- **12 live questions,** one of each kind a developer asks (what happened, why, compare, what if, what it's worth,
  how sure). On top of those come:
  - a live input change, which has to be proposed (not applied) within 60 seconds and never described as done;
  - a question with a known answer: 89 cut hours in the 2024 weather year, never the 4× mistake of 356;
  - a cold January on its own;
  - an out-of-scope question;
  - a "just tell me yes or no" trap. It gives the numbers, not a verdict.

---

## 9. What the numbers say (case defaults)

| One year of the wait | Range across the four weather years |
|---|---|
| Hours the site is cut | 24 to 89 |
| What homes cover | 712 to 2,981 MWh |
| What's left for the site | 1,929 to 10,655 MWh |
| Cost of covering it | $0.6M to $3.1M a year |
| Margin lost by waiting | $1.05B a year |
| Connecting now minus waiting (NPV, over the wait) | $3.47B to $3.48B, at a placeholder 8% rate |

**What moves it most:**
- **Heat:** 3°F hotter roughly doubles the cut hours or more (2024 goes from 89 to 192).
- **The limit:** 100 MW lower adds 22 to 25 cut hours a year.
- **The margin assumption:** the NPV moves almost one-for-one with it.
- **A cold January on its own** (10°F colder, summers unchanged) adds winter cuts; in the 2025 weather year January
  goes from 7 to 49 cut hours.

Gas prices move the cost of covering cuts, but that cost is small next to the margin lost by waiting.

---

## 10. A 7-minute demo script

| Minute | Do | Say |
|---|---|---|
| 0–1 | Open the app | "The developer can connect now if they cut whenever the area goes over its limit. This analyst answers their questions from real grid, weather and price data." |
| 1–2 | Click the first suggested question | "Here's the case's question, answered the same way for each of four real weather years. No verdict: the range is the honest answer." |
| 2–3 | Open "How it got there" | "The AI chose this tool; code did the maths; a check confirmed every number came from the code." |
| 3–4 | Ask "Why is 2024 so much worse than 2022?" | "Now it's writing its own database questions: a hotter, longer July, and homes can't keep up in a long heat wave." |
| 4–5 | Type "The utility says the limit is actually 5,600 MW", then click **Accept** on the card | "That's a fact, not a what-if, so it proposes a change. The agent proposes, the human commits: nothing moves until I accept. Now the whole panel updates." |
| 5–6 | Ask "What if summers run 3 degrees hotter?" | "A what-if: before and after, without changing anything. Heat is the biggest driver." |
| 6–7 | Ask "How much of this is real data?" | "It's straight about what's real, estimated and invented. A real home-flexibility program's data plugs into the invented layer; nothing else changes." |

---

## 11. Questions you may get, with short answers

- **"Why doesn't the AI just calculate?"** It can get arithmetic wrong, and nobody can audit an invented number. Code
  calculates, the AI explains, and a check enforces it.
- **"Why no recommendation?"** The data has gaps, four years is a small sample, and the developer carries the risk.
  The tool lays out the evidence and its limits.
- **"How is it so fast?"** The real data is prepared once. Only the part that depends on assumptions is recalculated,
  in about a tenth of a second.
- **"What's weakest?"**
  - Home flexibility is invented; real program data replaces it.
  - Four weather years is a small sample; decades of NOAA history would fix that.
  - Prices are daily, not hourly.
- **"Would it scale to other sites?"** Yes. The code works for any of the 83 zones in the data; each new zone needs
  one weather station and one homes' share.
- **"What does it cost to run?"** Each question is a handful of calls to Claude (usually 1 to 5 tool rounds). The
  public app caps each visitor at 15 questions, and the API account has a spend limit.

---

## 12. The files, one line each

| File | What it is |
|---|---|
| `app.py` | The screen: chat on the left, panel on the right |
| `flexconnect/analyst.py` | The agent: rulebook, tool list, the loop, the number check |
| `flexconnect/answer.py` | The tools: describe, look up, one-minute answer, what-if, money |
| `flexconnect/table.py` | Builds the hourly table and keeps the assumptions |
| `flexconnect/homes.py` | Temperature to power use to home devices to what homes can turn down |
| `flexconnect/engine.py` | The rules: over the limit, cut, homes, backup, pause |
| `flexconnect/data.py` | Reads the area's hourly power use |
| `scripts/` | One-off downloads of the real data |
| `data/` | The saved data files |
| `evals.py` | The automatic tests |
| `mcp_server.py` | Lets other AI systems use the same tools |
| `README.md` | The technical overview |

---

## 13. A short glossary

- **MW / MWh:** a megawatt is a rate of power; a megawatt-hour is that rate kept up for an hour. 200 MW for 10 hours
  is 2,000 MWh.
- **Zone / load zone:** an area of the grid; here, Pepco's area of Washington DC and Maryland.
- **Limit:** the most power the area's grid can carry before the upgrade.
- **Flexible connection:** connect now, on the condition that you cut back when the area is over its limit.
- **Weather year:** one real year of weather and power use, replayed as a possible future.
- **Margin:** what the data center earns per MWh it runs ($600 in the case). Pausing loses it.
- **NPV (net present value):** future money converted into today's money, so "now" and "in four years" can be
  compared fairly.
- **Agent:** an AI that decides which steps to take to answer a question, using tools, rather than following a fixed
  script.
- **Tool:** a function the AI can call, such as "look up", "what if" or "money".
- **SQL:** a standard language for asking questions of a table.
- **Eval:** an automatic test of whether the system gives the right kind of answer.
- **MCP:** a standard way to plug tools into any AI system.
