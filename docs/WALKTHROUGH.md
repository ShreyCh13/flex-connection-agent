# Walkthrough

A plain-English guide to what this app does, how it is built, and how to demo it. No coding knowledge needed.

## 1. The story in one minute

A company wants to plug a 200 MW data center into a crowded part of the grid. A full connection means waiting about
four years for an upgrade. The utility offers a deal: connect now, but in any hour when the zone's total load plus the
data center would go over the zone's limit, the data center must cut back by the excess.

Homes nearby can help. Air conditioners, electric heating, water heaters and EV chargers in enrolled homes can be
turned down for up to four hours a day. Every MW the homes turn down is a MW the data center keeps. Whatever is left,
the data center covers with its own generators (backup) or by pausing work.

The developer's question: how often are we cut, how much can homes cover, what's left for us, what's the cheapest way
to cover it, and what does it all cost compared with waiting?

## 2. The four parts, in the order you'd explain them

### Part 1 · The data: one table per project, one row per hour

Think of a giant spreadsheet. Each row is one hour. The columns, left to right, tell the whole story of that hour:

| Columns | What they say | Where it comes from |
|---|---|---|
| Zone load, temperature | How much power the zone used, how hot or cold it was | Real: EIA-930 and weather reanalysis |
| Weather event | Was this hour inside a heat wave or a cold snap? | Worked out from temperature |
| Homes' share of zone load | What % of the zone's power homes used this hour (higher on hot afternoons) | Modeled from the weather |
| Home load by device | Air conditioning, electric heating, water heaters, EV chargers, everything else | Modeled, or uploaded (Bijli's slot) |
| What homes can turn down | Each device's load × its flexible share (0 to 1) × enrolled homes | The flexible shares are editable |
| Site load, zone limit, cut | What the data center wants; the ceiling; how far over the ceiling | The case |
| Where the site's load came from | Grid under the limit + grid room made by homes + backup + paused, always adding up to the site | The rules |
| Costs, grid price | Homes $150, backup $250, pausing $600 per MWh; the power bill for context | The case |

The **semantic layer** (`data/dictionary.py`) is the dictionary for all of this: every column, input, device and headline
number is defined once with its plain-English meaning. That text is what you see behind every "?" in the app.
It also translates other people's names: if a home-energy partner sends a column called `HVAC_Cooling_kW`, it is
matched to "air conditioning". If a name is new, such as `Pool_Pump_kW`, it is added as a new device, and you set
how flexible it is.

### Part 2 · Getting the data: fetchers, uploads, research

Each input can arrive four ways, and the app remembers which one, shown as a small coloured label next to it:
- **Fetched** by plain code from a fixed public source: zone load (EIA-930, 83 zones), 51 years of hourly temperature.
  No AI here, because a fixed source doesn't need judgment.
- **Uploaded**: your own zone load, or home device data (this is where a partner like Bijli plugs in).
- **Researched**: the research agent searches the web for figures no fixed source has, like a utility's limit or a
  zone's residential share. It returns findings with links, and suggests a value only when a source supports it.
  Nothing is saved until you click.
- **Entered or assumed**: your own number, or the case's default.

### Part 3 · The engine: from weather to money

1. **The weather fit.** For each project, the engine learns how the zone's load responds to temperature, hour by hour
   (cooling above 65°F, heating below 55°F). For Pepco this explains 87% of the movement in load.
2. **51 weather years.** It replays every year of real weather since 1975 on today's grid: what would load look like
   this year if the weather were 1988's? The latest year is the real metered load, untouched.
3. **The rules, every hour.** Cut = zone + site − limit. Homes take up to 4 hours a day: the hours with the most cut.
   Backup covers the rest if cheaper than pausing, up to its capacity. Pausing covers what's left.
4. **The numbers.** Per weather year: hours cut, MWh, what homes cover, what's left, cost. **Typical** = the middle
   year. Also the **1-in-10 bad** year and the **worst**.
5. **NPV vs waiting.** Connecting now earns margin on every MWh the site runs during the wait, minus what covering the
   cuts costs. Waiting earns nothing until the upgrade. Each wait year has more load growth, so more cuts.
6. **Stress tests.** Worse than anything on record: every heat wave hotter or longer, more growth, a lower limit.

All 51 years run at once in about a fifth of a second, so every change reruns everything.

**How the weather pieces connect:** temperature drives the load → the 51 years give the *spread* (how much the answer
depends on the weather) → *weather events* show that about half the cut hours fall inside heat waves → *stress tests*
push past the record. On screen these are three plain questions: how much does the weather change the answer, what
makes a bad year bad, and what if it gets worse than anything on record.

### Part 4 · The agents

| Agent | Its job | How it's kept honest |
|---|---|---|
| **Analyst** | Answers questions, sets up projects, runs what-ifs and stress tests, draws charts. 17 tools | Every number it writes must appear in a tool's output; if not, the answer goes back once. No verdicts |
| **Research** | Finds figures with sources | Suggests a value only with a source; you approve |
| **Lessons** | Reads thumbs-down answers, comments, failed checks and errors; proposes lessons | You approve each lesson; approved ones join the analyst's instructions |

**Tools vs skills:** a tool is something the analyst *does* (run the engine, query, fetch, draw). A skill is something
it *knows how to do*: a short written procedure it reads when relevant (`agents/skills/`: case, setup, research).

**Memory** is one database: projects and their notes, data files, every chat, every thumbs up or down, every log
(fetches, research, analyst runs, checks, evals), and the lessons.

**Evals:**
- An **independent recheck** recalculates the headline numbers a second, plain way after every change. It runs
  out of sight.
- `agents/evals.py` holds 28 offline checks and 7 live questions. The offline checks cover: the rules hold every hour; levers
  move the right way; NPV matches a hand calculation; device names map correctly; memory survives a round trip; and the
  agent loop recovers from errors. The live questions cover: the right tool for each kind of question, no verdicts, and
  every number traced.

## 3. The screens

| Page | What's on it |
|---|---|
| **Projects** | A card per project: hours cut, cost per year, NPV vs waiting (typical, with the range under each), and a strip of hours cut for each of the 51 weather years |
| **Project · Answer** | Pick a weather year. Six numbers with "?". One sentence on when cuts fall and how they're covered. Any day, hour by hour: the zone against the limit, and where the site's 200 MW came from. A month × hour map of when cuts happen |
| **Project · Weather and risk** | Three questions. 1: a typical year, a bad year (1 in 10) and the worst on record, with one chart of 51 years from mildest to worst. 2: what makes a bad year bad (heat waves; each year a dot). 3: what if it gets worse, with preset scenarios as buttons and custom sliders under "My own" |
| **Project · Data and setup** | One card per column of the hourly table: zone load and limit, temperature and weather events, homes by device (with flexible shares), site load, grid price. Each shows where its data came from and the series itself, with Fetch (another zone or place), Upload (what the file needs, a preview, then use it) and Research. The analyst is pinned beside the cards. The case's single numbers are folded away |
| **Project · Output** | Results for each of 51 weather years, and the full hourly table, as CSV: one year, or all 51 in a zip |
| **New project** | Name, city, size, zone (or upload your own load) → created in seconds; then the same data cards to check or swap |
| **Ask** | The analyst full-page; it also pops up from every page with the "Ask the analyst" button |
| **Behind the scenes** | Recheck results, evals, feedback, every agent run with its tool calls, fetch and research logs, lessons to approve |

## 4. A 7-minute demo

1. **Projects (30 s).** Two projects on the same pipeline: the case (Pepco) and Dallas. Point at the strip of 51 bars:
   "the answer depends on the weather, so we never show one number."
2. **Project → Answer (90 s).** Typical year: 39 hours cut, homes cover about a quarter, backup the rest, $1.16M a
   year. Pick the worst day: show the zone crossing the limit and the four colours of where the 200 MW came from.
3. **Weather and risk (90 s).** "A typical year 39 hours, a bad year 89, the worst on record 132." Heat waves: about
   half the cut hours fall inside them. Click "Heat waves 3°F hotter" and watch all three move.
4. **Ask the analyst (90 s).** From the pop-up: "What if the home program were twice as big?" Open "How it got there"
   to show the tool calls. Then "Our utility says the limit is 5,600 MW, save that" and watch the page update.
5. **New project (60 s).** Ashburn, Dominion zone: created in seconds. Research the residential share and show that it
   cites sources and refuses to guess.
6. **Behind the scenes (30 s).** The recheck agrees; 28 checks pass; a thumbs-down becomes a proposed lesson.

## 5. Likely questions

- **Why 51 weather years and not 4?** Four years can't show a 1-in-10 year. Fifty-one years of real weather, run
  through one fit on today's grid, gives a spread without inventing weather.
- **Isn't the fitted load less real than metered load?** Yes, which is why the latest year stays metered and the fit's
  accuracy is shown. The fit changes with weather only; growth is a separate, explicit input.
- **Why are homes picked with hindsight?** A simplification: a real program calls homes a day ahead. It's first on the
  build-next list.
- **Why isn't the power bill in the comparison?** The $600 pausing cost is taken as margin after paying for power, so
  each MWh run earns $600 net. The bill is shown for context.
- **Where does Bijli fit?** The home device data and the flexible shares. Upload it and the device matching maps the
  names; the modeled homes are replaced.

## 6. Files

```
app.py                  the front door: keys, database, the first two projects, the page list
app/                    the screens: projects · project · new_project · ask · behind_the_scenes, and widgets
agents/analyst.py       the chatbot: its loop and the number check
agents/tools.py         its 17 tools
agents/skills/          its know-how
agents/research.py      the scraper agent (web search)
agents/lessons.py       the self-improvement loop
agents/recheck.py       the independent second calculation
agents/evals.py         the regression set
agents/prompts.py       the three system prompts;  agents/calls.py  the one place that talks to Claude
data/dictionary.py      the semantic layer
data/database.py        the memory
data/fetchers.py        fixed public sources and the upload reader
data/projects.py        making and changing projects
data/engine.py          weather fit, 51 weather years, the rules, numbers, NPV, stress
data/reference/         supporting datasets;  data/samples/  files to try uploading
```
