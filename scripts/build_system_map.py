"""
build_system_map.py - builds docs/SYSTEM_MAP.md and the six charts in docs/system-map/.

The charts are drawn here, as SVG pictures. The prompts, the tool list, the test results and the counts are read from
the code and the data, so the page quotes the prompts word for word and its numbers match the app.

Run it again after changing a prompt, a tool, a page, a check or a number the map shows:

    .venv/bin/python scripts/build_system_map.py

It needs the Agent SDK installed (requirements-sdk.txt), because the researchers' prompts live in sdk_runtime.py.
"""
import html
import json
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flexconnect import analyst, brief, intake, metrics, table  # noqa: E402
from flexconnect import sdk_runtime as sdk                      # noqa: E402

DOCS, CHARTS = ROOT / "docs", ROOT / "docs" / "system-map"

# ---- facts read from the code and the data ---------------------------------------------------------------------------
B = brief.build({})
N_ROWS = f"{len(table.hours(table.assumptions())):,}"
N_METRICS = len(metrics.dictionary()["metrics"])
CHECKS = B["checks"]
N_CHECKS, N_PASS = len(CHECKS), sum(c["status"] == "pass" for c in CHECKS)
N_REVIEW = N_CHECKS - N_PASS
CUT = {y: B["per_year"][y]["Hours cut"] for y in B["per_year"]}
WORST, MILDEST = max(CUT, key=CUT.get), min(CUT, key=CUT.get)
_gaps = next((c["detail"] for c in CHECKS if "spikes and gaps" in c["name"]), "")
FILLED = (re.search(r"([\d,]+ of [\d,]+) hours were missing", _gaps) or [None, "Some"])[1]
TESTS = json.loads((ROOT / "data" / "evals_last.json").read_text())
ROUNDS, SEARCHES, MODEL = analyst.MAX_TURNS, analyst.WEB_SEARCH["max_uses"], analyst.MODEL

# ---- drawing ---------------------------------------------------------------------------------------------------------
E = lambda s: html.escape(str(s), quote=True)
too_wide, charts = [], {}


def fits(text, per_char, room, where):
    """Text in a picture does not wrap. Estimate each line's width and report any that would run past its box."""
    if len(text) * per_char > room:
        too_wide.append(f"{where!r}: {text!r} needs about {len(text) * per_char:.0f} of {room}")


def H(lines, file=True):
    """Height of a box holding a title, this many body lines and (optionally) a file name."""
    return (53 if file else 39) + 16 * lines


def box(x, y, w, h, kind, title, lines=(), file=None, dashed=False, open_=False):
    """One box. kind is who acts: data, code, ai or person. dashed marks an estimate or an optional part."""
    cls = f"b b-{kind}" + (" b-dash" if dashed else "") + (" b-open" if open_ else "")
    out = [f'<rect class="{cls}" x="{x}" y="{y}" width="{w}" height="{h}" rx="8"/>',
           f'<text class="bt" x="{x + 14}" y="{y + 23}">{E(title)}</text>']
    fits(title, 7.3, w - 28, title)
    for i, ln in enumerate(lines):
        out.append(f'<text class="bl" x="{x + 14}" y="{y + 41 + 16 * i}">{E(ln)}</text>')
        fits(ln, 6.1, w - 28, title)
    if file:
        out.append(f'<text class="bf f-{kind}" x="{x + 14}" y="{y + h - 11}">{E(file)}</text>')
        fits(file, 6.4, w - 28, title)
    return "".join(out)


def arrow(d, start=False):
    return f'<path class="e" d="{d}" marker-end="url(#arrow)"' + (' marker-start="url(#arrow)"' if start else "") + "/>"


def line(d, dashed=False):
    return f'<path class="e{" e-dash" if dashed else ""}" d="{d}"/>'


def lab(x, y, text, anchor="start", cls="el"):
    return f'<text class="{cls}" x="{x}" y="{y}" text-anchor="{anchor}">{E(text)}</text>'


COLOURS = {"bg": "#F5F7FA", "surface": "#FFFFFF", "ink": "#17202B", "ink2": "#3B4654", "muted": "#5F6B7C", "rule": "#D8DEE7",
           "line": "#7E8A9B", "data": "#0B7A84", "data_bg": "#E1F2F3", "code": "#3A4DB5", "code_bg": "#E9ECFA",
           "ai": "#A35708", "ai_bg": "#FAEBD7", "person": "#972C73", "person_bg": "#F7E4EF"}
STYLE = """
text{{font-family:Inter,"Helvetica Neue",Helvetica,Arial,sans-serif}}
.card{{fill:{surface};stroke:{rule}}}
.b{{stroke-width:1.25}} .b-dash{{stroke-dasharray:6 4}}
.b-data{{fill:{data_bg};stroke:{data}}} .b-code{{fill:{code_bg};stroke:{code}}}
.b-ai{{fill:{ai_bg};stroke:{ai}}} .b-person{{fill:{person_bg};stroke:{person}}}
.b-open{{fill:{surface};stroke-width:1.75}}
.bt{{font-weight:600;font-size:13px;fill:{ink}}} .bl{{font-size:11.5px;fill:{ink2}}}
.bf,.lh{{font-family:"IBM Plex Mono",Menlo,Consolas,"Liberation Mono","Courier New",monospace;font-weight:500}}
.bf{{font-size:10.5px}} .lh{{font-size:11px;letter-spacing:.06em}}
.f-data{{fill:{data}}} .f-code{{fill:{code}}} .f-ai{{fill:{ai}}} .f-person{{fill:{person}}} .f-muted{{fill:{muted}}}
.e{{fill:none;stroke:{line};stroke-width:1.5}} .e-dash{{stroke-dasharray:5 4}} .ah{{fill:{line}}}
.el{{font-weight:500;font-size:11px;fill:{muted}}} .lane{{fill:{bg};stroke:{rule}}}
""".format(**COLOURS)


def chart(name, w, h, says, body):
    """Keep one finished chart: a picture file that stands on its own, with a light card behind it so it reads on
    a dark page too."""
    charts[name] = (says, (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{E(says)}">'
        f"<style>{STYLE}</style>"
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        'orient="auto-start-reverse"><path class="ah" d="M0 0L10 5L0 10z"/></marker></defs>'
        f'<rect class="card" x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="12"/>{body}</svg>\n'))


# ---- chart 1: the whole system ---------------------------------------------------------------------------------------
def whole_system():
    b = []
    hA, hB, hC = H(3), H(2), H(2)
    yA = 16; yB = yA + hA + 32; yC = yB + hB + 32; yD = yC + hC + 32          # noqa: E702
    hD = 34 + H(2) + 16
    yE = yD + hD + 32; hE = H(2); yF = yE + hE + 32; hF = H(2); yG = yF + hF + 32; hG = H(2, False)   # noqa: E702
    b.append(box(40, yA, 390, hA, "data", "Public data (real)",
                 ["Zone load, every hour, 2022 to 2025 (EIA-930)", "Temperature, every hour (NOAA, Reagan airport)",
                  "Homes' share of load, and daily prices (EIA)"], "scripts/fetch_*.py"))
    b.append(box(470, yA, 390, hA, "data", "Whatever the developer hands over (optional)",
                 ["The utility's offer, emails, notes, spreadsheets, in any", "shape. Also a home program's own data, by file or",
                  "over a live connection (MCP)"], "intake.py · connectors.py", dashed=True))
    b.append(box(40, yB, 390, hB, "code", "Fetch once, clean, save",
                 ["Missing hours are filled and flagged. Every fix", "is listed on the cleaning record"], "data/*.parquet"))
    b.append(box(470, yB, 390, hB, "person", "Site inputs",
                 ["Case values: 200 MW, the limit, a 4-year wait, costs.", "Each input records where its value came from"],
                 "sites.py · table.py"))
    b.append(box(40, yC, 820, hC, "code", f"The hourly table: one row per hour, {N_ROWS} rows",
                 ["Four real weather years (2022 to 2025), each replayed for each of the 4 years of the wait.",
                  "Each row: temperature → zone load → home load → what homes can turn down → the site's cut → who covers it → cost"],
                 "table.py · engine.py · homes.py · data.py"))
    b.append(box(40, yD, 820, hD, "code", "The trusted layer: every number is computed here", open_=True))
    yd = yD + 34
    b.append(box(56, yd, 252, H(2), "code", f"{N_METRICS} named metrics",
                 ["One written definition per number;", "asked by name, same query each time"], "metrics.yml · metrics.py"))
    b.append(box(324, yd, 252, H(2), "code", "Answer tools",
                 ["The one-minute answer, what-ifs,", "money and free-form lookups"], "answer.py"))
    b.append(box(592, yd, 252, H(2), "code", f"{N_CHECKS} checks",
                 ["Each headline number worked out", "a second way, on every build"], "checks.py"))
    b.append(box(40, yE, 390, hE, "code", "Standard brief",
                 ["Written by code: no AI in these numbers.", "Same sections for any site; a new version per change"], "brief.py"))
    b.append(box(470, yE, 390, hE, "ai", "Analyst agent (Claude)",
                 ["Answers in the developer's words and reads what is", "handed over. Suggests changes; never applies them"],
                 "analyst.py · sdk_runtime.py"))
    b.append(box(40, yF, 560, hF, "code", "The app: Sites · Set up · Brief · Ask",
                 ["The brief opens on the two options; the analyst stays beside every page.",
                  "The working is folded away. Sources and checks are one link away"], "app.py · views/"))
    b.append(box(630, yF, 230, hF, "code", "Learning loop",
                 ["Thumbs-down becomes a test;", "thumbs-up keeps a lookup"], "feedback.py · evals.py"))
    b.append(box(40, yG, 820, hG, "person", "The developer",
                 ["Reads the brief, asks questions, accepts or rejects each proposal, and rates answers.",
                  "No verdict is given: the decision stays here"]))
    mid = (yB + yG) // 2
    a = [arrow(f"M235 {yA + hA}V{yB}"), lab(244, yB - 11, "downloaded once"),
         arrow(f"M665 {yA + hA}V{yB}"), lab(674, yB - 11, "read, suggested, then accepted"),
         arrow(f"M235 {yB + hB}V{yC}"),
         arrow(f"M665 {yB + hB}V{yC}"), lab(674, yC - 11, "any change reruns every row"),
         arrow(f"M450 {yC + hC}V{yD}"),
         arrow(f"M235 {yD + hD}V{yE}"), arrow(f"M665 {yD + hD}V{yE}"), lab(674, yE - 11, "tool results, every number tagged"),
         arrow(f"M235 {yE + hE}V{yF}"),
         arrow(f"M535 {yE + hE}V{yF}"), lab(544, yF - 11, "answers, proposals"),
         arrow(f"M745 {yF}V{yE + hE}"), lab(754, yF - 11, "tests, lookups"),
         arrow(f"M745 {yG}V{yF + hF}"), lab(754, yG - 11, "thumbs up or down"),
         arrow(f"M320 {yF + hF}V{yG}", start=True), lab(329, yG - 11, "reads and asks"),
         arrow(f"M860 {yG + hG // 2}H904V{yB + hB // 2}H860"),
         lab(912, mid - 8, "Accept"), lab(912, mid + 6, "changes"), lab(912, mid + 20, "an input")]
    chart("1-whole-system", 980, yG + hG + 20,
          "Data flows down from public sources through one hourly table and a trusted layer to the brief and the analyst; "
          "an accepted change and a rating flow back up", "".join(a) + "".join(b))


# ---- chart 2: one hour of data ---------------------------------------------------------------------------------------
def one_hour():
    b, w, h = [], 214, H(2)
    xs = [20, 262, 504, 746]; y1 = 16; y2 = y1 + h + 56                      # noqa: E702
    row1 = [("data", False, "1 · Temperature", ["The real reading for that hour", "at Reagan National airport"], "REAL · NOAA"),
            ("data", False, "2 · Zone load", ["What the whole area used", "in that hour, in MW"], "REAL · EIA-930"),
            ("data", True, "3 · Home load by device", ["AC and heating, water heaters,", "EV chargers, everything else"], "MODELED · from the real share"),
            ("data", True, "4 · Homes can turn down", ["Up to about 70 MW at the best", "hours, for 4 hours a day"], "SIMULATED · or a real file")]
    row2 = [("code", False, "5 · Over the limit?", ["Zone load plus the 200 MW", "site, against the zone's limit"], "RULE · engine.py"),
            ("code", False, "6 · The site's cut", ["What is over the limit must", "come off the site's grid draw"], "CALCULATED"),
            ("code", False, "7 · Who covers the cut", ["Homes first, in their best 4", "hours; then backup, then pause"], "CALCULATED"),
            ("code", False, "8 · Cost of that hour", ["Homes $150, backup $250,", "pausing $600, per MWh"], "CASE INPUTS × MWh")]
    a = []
    for row, y in ((row1, y1), (row2, y2)):
        for x, (kind, dashed, title, lines, tag) in zip(xs, row):
            b.append(box(x, y, w, h, kind, title, lines, tag, dashed=dashed))
        for x in xs[:-1]:
            a.append(arrow(f"M{x + w} {y + h // 2}H{x + w + 28}"))
    a.append(arrow(f"M{xs[3] + w // 2} {y1 + h}V{y1 + h + 28}H{xs[0] + w // 2}V{y2}"))
    a.append(lab(490, y1 + h + 22, "then the rules apply to that same hour", "middle"))
    chart("2-one-hour", 980, y2 + h + 20,
          "One hour of the table runs from real temperature and load, through modeled and simulated home flexibility, "
          "to the site's cut and its cost", "".join(a) + "".join(b))


# ---- chart 3: one question -------------------------------------------------------------------------------------------
def one_question():
    b, h = [], H(2)
    r = [64 + 117 * i for i in range(6)]
    bottom = r[5] + h + 14
    lanes = (f'<rect class="lane" x="24" y="44" width="260" height="{bottom - 44}" rx="10"/>'
             f'<rect class="lane" x="312" y="44" width="356" height="{bottom - 44}" rx="10"/>'
             f'<rect class="lane" x="696" y="44" width="260" height="{bottom - 44}" rx="10"/>'
             + lab(154, 30, "THE DEVELOPER", "middle", "lh f-person")
             + lab(490, 30, "CODE: COMPUTES, CHECKS, RECORDS", "middle", "lh f-code")
             + lab(826, 30, "CLAUDE: CHOOSES, EXPLAINS", "middle", "lh f-ai"))
    P, C, A = (36, 236), (324, 332), (708, 236)

    def put(lane, row, kind, title, lines, file=None):
        b.append(box(lane[0], r[row], lane[1], h, kind, title, lines, file))

    put(P, 0, "person", "1 · Asks a question", ["“Why is 2024 worse than 2022?”", "Typed in the chat beside any page"], "views/common.py")
    put(C, 0, "code", "2 · Packs the message", ["Rulebook + approved lookups + current inputs +", "what was handed over + the chat + the question"], "analyst.py · run()")
    put(A, 0, "ai", "3 · Decides the next move", ["Ask a tool for a number, or", "write the answer"], f"model: {MODEL}")
    put(C, 1, "code", "4 · Runs the tool", [f"metric, rerun, value, query and {len(analyst.TOOL_SPECS) - 4} more.", "Code does all the maths; Claude does none"], "metrics.py · answer.py")
    put(C, 2, "code", "5 · Tags every number in the result", ["89 is sent back as 89 {{n12}}. The tag", "remembers which step produced it"], "refs.py · tag()")
    put(A, 3, "ai", "6 · Writes the answer", ["“The site is cut for {{n12}}", "hours.” Tags only, no numbers"], "rule: numbers by reference")
    put(C, 3, "code", "7 · Checks the draft", ["A number typed by hand? A made-up tag?", "If so, it goes back once with the reason"], "refs.py · problems()")
    put(C, 4, "code", "8 · Fills in the numbers", ["{{n12}} becomes 89. Each number keeps a note", "of what it is and which step it came from"], "refs.py · fill()")
    put(P, 4, "person", "9 · Sees the answer", ["In plain words. The working is", "folded underneath, for the curious"], "views/common.py · chat()")
    put(P, 5, "person", "10 · Decides", ["Accepts or rejects a proposal;", "thumbs up or down on the answer"])
    put(C, 5, "code", "11 · Saves the input, rebuilds the brief", ["The input keeps its source. The brief gets", "a new version and says what changed"], "sites.py · brief.py")
    mid = lambda row: r[row] + h // 2                                        # noqa: E731
    a = [arrow(f"M272 {mid(0)}H324"), arrow(f"M656 {mid(0)}H708"),
         arrow(f"M756 {r[0] + h}V{mid(1)}H656"), lab(706, mid(1) - 7, "asks for a tool", "middle"),
         arrow(f"M490 {r[1] + h}V{r[2]}"),
         arrow(f"M656 {mid(2)}H840V{r[0] + h}"), lab(748, mid(2) - 7, "result, with tags", "middle"),
         lab(798, mid(1) + 34, f"up to {ROUNDS}", "middle"), lab(798, mid(1) + 48, "rounds", "middle"),
         arrow(f"M900 {r[0] + h}V{r[3]}"), lab(892, r[3] - 12, "ready to answer", "end"),
         arrow(f"M708 {mid(3) - 14}H656"), lab(682, mid(3) - 21, "draft", "middle"),
         arrow(f"M656 {mid(3) + 14}H708"), lab(682, mid(3) + 29, "redo", "middle"),
         arrow(f"M490 {r[3] + h}V{r[4]}"), lab(499, r[4] - 11, "clean"),
         arrow(f"M324 {mid(4)}H272"),
         arrow(f"M154 {r[4] + h}V{r[5]}"),
         arrow(f"M272 {mid(5)}H324"), lab(298, mid(5) - 7, "Accept", "middle")]
    chart("3-one-question", 980, bottom + 14,
          "A question goes from the developer to code, which packs the message; Claude asks for tools, code runs them and "
          "tags every number, Claude writes with tags, code checks and fills in the numbers", lanes + "".join(a) + "".join(b))


# ---- chart 4: the research team --------------------------------------------------------------------------------------
def research_team():
    b, a = [], []
    h = H(2, False)
    ys = [16 + (h + 16) * i for i in range(4)]
    words = {"offer-terms": ["How the utility cuts large loads:", "notice periods, caps on how often"],
             "load-forecast": ["The grid operator's forecast:", "yearly growth in the zone's peak load"],
             "backup-permits": ["Hours a year backup generators", "may run under air permits"],
             "home-programs": ["Home flexibility programs: who runs", "them, homes or MW enrolled"]}
    assert set(words) == set(sdk.RESEARCHERS), "the researchers in sdk_runtime.py changed: update this chart"
    for y, name in zip(ys, sdk.RESEARCHERS):
        b.append(box(350, y, 300, h, "ai", "Researcher: " + name, words[name]))
    hl = H(3); yl = (ys[0] + ys[3] + h) // 2 - hl // 2; ym = yl + hl // 2     # noqa: E702
    b.append(box(24, yl, 250, hl, "ai", "Lead analyst",
                 ["Gets “/research” from the", "developer and asks all four", "researchers at the same time"], "sdk_runtime.py"))
    b.append(box(726, yl, 230, hl, "ai", "Findings and proposals",
                 ["Facts grouped by researcher,", "with links. A fact that fits an", "input becomes a proposal"], "set_assumptions"))
    for y in ys:
        a.append(arrow(f"M274 {ym}H312V{y + h // 2}H350"))
        a.append(line(f"M650 {y + h // 2}H688V{ym}"))
    a.append(arrow(f"M688 {ym}H726"))
    a.append(lab(500, ys[3] + h + 20, "each: up to six short facts, every one with its link and date", "middle"))
    yg = ys[3] + h + 44; hg = H(1)                                           # noqa: E702
    b.append(box(24, yg, 932, hg, "code", "The guard: a rule in code, checked before every tool call",
                 ["Allowed: this project's own tools, web search and the four researchers. Everything else is refused, "
                  "and an uploaded file is off limits."], "sdk_runtime.py · guard()"))
    a.append(line(f"M312 {ys[3] + h // 2}V{yg}", dashed=True))
    chart("4-research-team", 980, yg + hg + 20,
          "The lead analyst asks four researchers at the same time; their facts come back with links and become proposals; "
          "a guard in code checks every tool call", "".join(a) + "".join(b))


# ---- chart 5: the learning loop --------------------------------------------------------------------------------------
def rows_of_boxes(name, says, top, bottom, gap, w, xs, file_line):
    """Two labelled rows of boxes, each row read left to right."""
    b, h = [], H(2, file_line)
    y1 = 34; y2 = y1 + h + 62                                                # noqa: E702
    a = [lab(20, y1 - 12, top[0], "start", "lh f-muted"), lab(20, y2 - 12, bottom[0], "start", "lh f-muted")]
    for (_, row), y in ((top, y1), (bottom, y2)):
        for x, (kind, title, lines, *rest) in zip(xs, row):
            b.append(box(x, y, w, h, kind, title, lines, rest[0] if rest else None, dashed=bool(rest[1:] and rest[1])))
        for x in xs[:-1]:
            a.append(arrow(f"M{x + w} {y + h // 2}H{x + w + gap}"))
    chart(name, 980, y2 + h + 20, says, "".join(a) + "".join(b))


def learning_loop():
    rows_of_boxes(
        "5-learning-loop", "A thumbs-down becomes a test that runs from then on; a thumbs-up keeps a one-off lookup as "
        "verified and Claude reuses it",
        ("WHEN AN ANSWER IS WRONG", [("person", "Thumbs-down", ["The developer says what is", "wrong with the answer"]),
                                     ("code", "Review queue", ["The answer is saved with its", "full trail of steps"]),
                                     ("person", "A person writes the test", ["What a right answer must", "contain, and must not"]),
                                     ("code", "Learned test", ["Runs with every other test", "from then on"])]),
        ("WHEN A ONE-OFF LOOKUP IS RIGHT", [("person", "Thumbs-up", ["On an answer that used a", "one-off lookup"]),
                                            ("code", "Verified lookup", ["That exact lookup is saved,", "with its purpose"]),
                                            ("code", "Added to the rulebook", ["Claude is shown it before", "the next question"]),
                                            ("ai", "Same lookup next time", ["Reused word for word, and", "tagged “verified lookup”"])]),
        gap=28, w=214, xs=[20, 262, 504, 746], file_line=False)


# ---- chart 6: plugs --------------------------------------------------------------------------------------------------
def plugs():
    rows_of_boxes(
        "6-plugs", "MCP is used in both directions: other AI systems call the analysis tools, and a home program's data "
        "arrives over a connection",
        ("OUT: OTHER AI SYSTEMS USE THE ANALYSIS",
         [("ai", "Another AI system", ["Any AI app that speaks MCP,", "such as Claude on a desktop"], "MCP client"),
          ("code", "The tools, as a standard plug", ["describe, metric, query, rerun, value,", "one-minute answer, events, brief, checks"], "mcp_server.py"),
          ("code", "The trusted layer", ["The same code the app uses,", "so the numbers are identical"], "metrics.py · answer.py · checks.py")]),
        ("IN: A HOME PROGRAM'S DATA ARRIVES WITHOUT A FILE",
         [("data", "A home program's server", ["Lists its programs and serves each", "one's profile. A stand-in today"], "home_program_server.py", True),
          ("code", "Fetch and check", ["Pulls the profile over the connection", "and checks its shape before use"], "connectors.py · homes.py"),
          ("person", "A site input", ["Replaces the simulated home layer;", "its source is marked “connector”"], "sites.py")]),
        gap=35, w=290, xs=[20, 345, 670], file_line=True)


# ---- the prompts, word for word --------------------------------------------------------------------------------------
SYSTEM = analyst.SYSTEM
_rules = [ln[2:] for ln in SYSTEM.split("\n") if ln.startswith("- ")]
rule = lambda start: next(r for r in _rules if r.startswith(start))          # noqa: E731
PLAIN = {"describe": ("What is in the data: every column and its source, the gaps that were filled, the inputs and the metric dictionary", "none"),
         "metric": ("Look up a named metric, broken down or filtered as asked. The normal way to get a number", "a standard figure, defined once"),
         "query": ("A free-form, read-only lookup for what no named metric covers", "a one-off lookup, or a lookup a person approved"),
         "one_minute_answer": ("The developer's main question, answered the same way every time", "the brief's own calculation"),
         "value": ("The money: cost by resource, cost per MWh, and connecting now against waiting", "the brief's own calculation"),
         "rerun": ("What if? The numbers before and after a change. It changes nothing in the app", "the brief's own calculation"),
         "set_assumptions": ("The developer says a number is different. This proposes the change as a card with Accept and Reject", "the brief's own calculation"),
         "show": ("Adds a chart or table to the brief", "a one-off lookup"),
         "checks": ("How the numbers were checked, what was tidied in the raw data and where each source came from. Only when the developer asks", "the brief's own calculation"),
         "new_site": ("Proposes setting up another site with its inputs, as a card with Accept and Reject", "the brief's own calculation"),
         "note_facts": ("Keeps a fact from the developer's material that matters but fits no input, such as a cap on cut hours", "none")}
assert set(PLAIN) == {t["name"] for t in analyst.TOOL_SPECS}, "the tools in analyst.py changed: update PLAIN"


def quoted(text, width=100):
    """A prompt as a block of text. Long lines are folded so the page does not scroll sideways; no word is changed."""
    folded = [textwrap.fill(ln, width, subsequent_indent="  " if ln.startswith("- ") else "",
                            break_long_words=False, break_on_hyphens=False) if ln else "" for ln in text.split("\n")]
    return "```text\n" + "\n".join(folded) + "\n```"


def picture(name):
    return f"![{charts[name][0]}](system-map/{name}.svg)"


def passed(kind):
    return f"{TESTS[kind]['passed']} of {TESTS[kind]['total']}"


def page():
    tools = "\n".join(f"| `{t['name']}` | {PLAIN[t['name']][0]} | {PLAIN[t['name']][1]} |" for t in analyst.TOOL_SPECS)
    tools += f"\n| `web_search` | Outside facts, with links. At most {SEARCHES} searches per answer | none |"
    exact = "\n\n".join(f"**`{t['name']}`**\n\n{quoted(t['description'])}" for t in analyst.TOOL_SPECS)
    researcher = sdk._agents()["backup-permits"].prompt
    tested = max(TESTS[k]["at"] for k in TESTS)[:10]
    return f"""# System map: from raw data to an answer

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

{picture("1-whole-system")}

*Every number is computed in the trusted layer. The brief and the analyst both read from that layer, and only the
developer's Accept changes an input. The dashed box is optional: without it, the app uses a simulated home program.*

**The same chart, in words**

1. **Public data.** Real hourly power use for the Pepco zone, real temperature and real prices, 2022 to 2025. Scripts
   downloaded it once; the app never fetches data live.
2. **Clean and save.** {FILLED} load hours were missing. They were filled from their neighbours and flagged, and the
   fix is on the cleaning record.
3. **The hourly table.** Each real weather year is treated as one possible future and replayed for each year of the
   4-year wait. That is 16 cases of 8,760 hours: {N_ROWS} rows.
4. **The trusted layer.** {N_METRICS} named metrics, a few answer tools and {N_CHECKS} checks. Nothing downstream of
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

{picture("2-one-hour")}

*Solid teal boxes are real measurements. Dashed boxes are estimates: home load by device is modeled, and what homes
can turn down is simulated until a real program's file replaces it. Indigo boxes are rules and arithmetic in code.*

**The three rules for an hour** (`flexconnect/engine.py`)

1. If zone load plus the site is over the limit, the site must cut the excess.
2. Homes are called in the hours where they save the most, for at most 4 hours a day.
3. What is left is covered by backup at $250 per MWh, or by pausing at $600 per MWh if backup runs out.

Nobody knows next summer's weather, so each real year is one possible future. The {WORST} weather year gives
{CUT[WORST]} cut hours and the {MILDEST} year gives {CUT[MILDEST]}. The product never picks a likely year.

---

## Chart 3: one question, start to finish

This is the agent loop. Claude never sees the table. It sees a rulebook, a list of tools, and the tagged results those
tools send back.

{picture("3-one-question")}

*Steps 3 to 5 repeat until Claude has what it needs, for at most {ROUNDS} rounds. Step 7 is the safeguard: a draft
with a hand-typed number or a made-up tag goes back once before anyone sees it.*

**Why the tags matter.** A language model can misremember a number or add wrongly. Here it never writes a number from
the data. It writes a tag such as `{{{{n12}}}}`, and code swaps in the real value and records which step produced it.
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

{quoted(SYSTEM.split(chr(10) + chr(10))[0])}

Who it is talking to, and how:

{quoted(SYSTEM.split(chr(10) + chr(10))[1])}

Numbers by reference:

{quoted(rule("Numbers by reference"))}

Propose, never apply:

{quoted(rule("When the developer tells you"))}

No verdicts:

{quoted(rule("Give numbers per weather year"))}

<details>
<summary>Read the whole rulebook, word for word</summary>

{quoted(SYSTEM)}

</details>

### 2. The tool list

*Sent with every question · `flexconnect/analyst.py`, `TOOL_SPECS`*

Each tool has a name and a description. Claude chooses a tool by reading the descriptions, so they are prompts too.

| Tool | In plain words | Label on the trail |
|---|---|---|
{tools}

<details>
<summary>The exact description Claude reads for each tool</summary>

{exact}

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

{quoted(intake.context({"materials": [{"name": "Pasted notes", "text": "The zone can carry a firm 5,600 MW until the upgrade is built. Curtailment is capped at 100 hours a year, with two hours' notice."}], "notes": [{"fact": "Cuts are capped at 100 hours a year", "quote": "capped at 100 hours a year"}]}))}

### 5. A note on the current inputs

*Put in front of the question only when an input differs from the case · `flexconnect/analyst.py`, `run()`*

So that Claude knows what the developer has already changed. The example shows a limit set to 5,600 MW.

```text
[Current assumptions changed from the case's values: {{"limit_mw": 5600}}]

Why is 2024 worse than 2022?
```

### 6. The correction

*Sent only when the check in step 7 finds a problem, and only once · `flexconnect/analyst.py`, `run()`*

The example is the mistake that ships as a lesson: a lookup that counted all four wait years and said 356 cut hours
when the answer is 89.

{quoted("These numbers were typed instead of referenced: [356]. Every number from the data must be written as its tag "
        "(the {{n...}} right after it in the tool result). A number with no tag needs a tool call first, or drop it. Then "
        "write the full answer again for the developer, as if for the first time: don't mention this check.")}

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

{picture("4-research-team")}

*The four researchers work at the same time. Each runs on a smaller, cheaper Claude model and may only search and read
the web. The lead analyst turns a fact into a proposal only when it fits an input, and passes its link along as the
source.*

The lead analyst's instruction (`sdk_runtime.py`, `RESEARCH_PROMPT`):

{quoted(sdk.RESEARCH_PROMPT)}

One researcher's prompt (backup-permits). The other three differ only in the topic:

{quoted(researcher)}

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

{picture("5-learning-loop")}

*Top row: a wrong answer becomes a test, so the same mistake cannot come back unnoticed. Bottom row: a good one-off
lookup is kept, so the same question gets the same lookup next time.*

**The tests, as last run on {tested}**

| Kind | Passed | What it proves |
|---|---|---|
| Offline tests | {passed("offline")} | No AI involved. Energy adds up in every hour, each named metric matches a direct calculation, a typed number or made-up tag is caught, and the analyst cannot apply a change. |
| Live questions | {passed("live")} | Real questions to the real analyst, traps included, plus every test learned from feedback. |
| Golden questions | {passed("golden")} | Every metric for every weather year has a certified answer, 40 in all. Each run asks 8 of them. |
| Agent SDK questions | {passed("agent sdk")} | A known answer, a follow-up that relies on the saved conversation, and a change that must be proposed, not applied. |

Separately, {N_CHECKS} checks compare a headline number with a second method or source on every build. {N_PASS} pass
and {N_REVIEW} are flagged for review, both about the weather model, which is why the hotter-weather case shows a
spread.

---

## Chart 6: plugs and routines

MCP is a standard plug between AI systems and tools. This project uses it in both directions.

{picture("6-plugs")}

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
- **Tag:** a marker such as `{{{{n12}}}}` that stands for one number in one tool result.
- **Weather year:** one real year of weather and power use, replayed as a possible future.
- **Hook:** a rule in code that runs every time the agent tries to use a tool.
- **Sub-agent:** a helper agent given one narrow job, such as researching permit rules.
- **Session:** a saved conversation the agent can pick up later.
- **MCP:** a standard way to plug tools and data into any AI system.
- **Eval:** an automatic test of whether the system gives the right kind of answer.
"""


if __name__ == "__main__":
    for draw in (whole_system, one_hour, one_question, research_team, learning_loop, plugs):
        draw()
    if too_wide:
        sys.exit("Text would run past its box. Shorten these lines:\n  " + "\n  ".join(too_wide))
    CHARTS.mkdir(parents=True, exist_ok=True)
    for name, (_, picture_text) in charts.items():
        (CHARTS / f"{name}.svg").write_text(picture_text)
    (DOCS / "SYSTEM_MAP.md").write_text(page())
    print(f"wrote docs/SYSTEM_MAP.md and {len(charts)} charts in docs/system-map/")
