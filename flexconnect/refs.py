"""
refs.py - numbers by reference.

The analyst does not type numbers from the data. Before a tool result reaches the model, every number in it gets a
tag ("89 {{n12}}"). The model writes the tag; code swaps the tag for the number and remembers which step it came
from. So a number in an answer is either a tag (it came from a tool, and we know which one) or one of the few things
a person may type: a year, a date, a time of day, a small count, or a number the developer or the case gave.

  tag(result, ledger, step)       a copy of a tool result with a tag after every number
  problems(text, ledger, allowed) typed numbers that should have been tags, and tags that do not exist
  fill(text, ledger)              the text with every tag replaced, and the list of numbers used with their sources
"""
import math
import re

from . import metrics

TAG = re.compile(r"\{\{n(\d+)(?::([a-z,]+))?\}\}")
NUM = re.compile(r"\$?(\d[\d,]*\.?\d*)\s*(%|[kKmMbB]\b|billion|million|thousand)?")
SCALE = {"k": 1e3, "K": 1e3, "thousand": 1e3, "m": 1e6, "M": 1e6, "million": 1e6, "b": 1e9, "B": 1e9, "billion": 1e9}
NAMES = re.compile(r"\b[A-Za-z]+-?\d[\d,]*\b")                # EIA-930, ERA5, HE18: names, not quantities
# In a table of rows these columns say WHICH row it is; they are context for the other numbers, not facts to cite.
CONTEXT = ("weather_year", "wait_year", "month", "hour", "date", "day_type", "temp_band")
MONEY = ("usd", "cost", "npv", "all_backup", "all_pause", "homes_plus_cheaper_cover", "with_backup_capacity_limit")


def numbers_in(text):
    """Every quantity written in a piece of text, as positive floats ('$3.1M' -> 3,100,000)."""
    out = []
    for raw, unit in NUM.findall(NAMES.sub(" ", str(text))):
        try:
            out.append(abs(float(raw.replace(",", ""))) * SCALE.get(unit, 1))
        except ValueError:
            pass
    return out


def _what(path):
    """A tag's source in plain words: 'hours the site must cut its grid draw · weather year 2024, month 7'."""
    known = metrics.dictionary()["metrics"]
    names, context = [], []
    for p in path:
        if isinstance(p, dict):
            context += [f"{k.replace('_', ' ')} {v}" for k, v in p.items()]
        elif isinstance(p, int) and 1990 <= p <= 2100 or (isinstance(p, str) and p.isdigit() and 1990 <= int(p) <= 2100):
            context.append(f"weather year {p}")
        elif p not in ("rows", "per_weather_year", "now", "was"):
            names.append(known[p]["meaning"] if p in known else str(p).replace("_", " "))
        elif p in ("now", "was"):
            context.append("after the change" if p == "now" else "before the change")
    return " › ".join(names) + (" · " + ", ".join(context) if context else "")


def tag(obj, ledger, step, path=()):
    """A copy of a tool result with every number followed by its tag. The ledger remembers each one."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, (int, float)):
        if isinstance(obj, float) and not math.isfinite(obj):
            return obj
        n = len(ledger) + 1
        ledger[n] = {"value": obj, "what": _what(path), "step": step, "key": " ".join(str(p) for p in path if isinstance(p, str)).lower()}
        return f"{round(obj, 2) if isinstance(obj, float) else obj} {{{{n{n}}}}}"
    if isinstance(obj, dict):
        return {k: tag(v, ledger, step, path + (k,)) for k, v in obj.items() if k not in ("ui", "sql")}
    if isinstance(obj, (list, tuple)):
        out = []
        for row in obj:
            if isinstance(row, dict):                         # a table row: its context columns stay plain
                ctx = {k: row[k] for k in CONTEXT if k in row}
                out.append({k: (v if k in ctx else tag(v, ledger, step, path + (ctx, k))) for k, v in row.items()})
            else:
                out.append(tag(row, ledger, step, path))
        return out
    return obj


def _strings(obj, found):
    """Every piece of text inside a tool result (notes, labels, cited web text)."""
    if isinstance(obj, str):
        found.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            found.append(str(k))
            _strings(v, found)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _strings(v, found)
    return found


def allowed_numbers(texts, outputs):
    """Numbers a person may type: those in the question, the chat so far, the case, tool inputs, and tool notes."""
    out = []
    for t in list(texts) + _strings(outputs, []):
        out += numbers_in(t)
    return out


def problems(text, ledger, allowed):
    """(typed numbers that should have been tags, tags that do not exist)."""
    unknown = sorted({f"n{m.group(1)}" for m in TAG.finditer(text) if int(m.group(1)) not in ledger})
    ok = lambda v: v <= 31 or 1990 <= v <= 2100 or any(abs(v - a) <= max(0.005 * a, 1e-9) for a in allowed)
    typed = sorted({v for v in numbers_in(TAG.sub(" ", text)) if not ok(v)})
    return typed, unknown


def show(value, key="", options=""):
    """A number as it should read: money with $ and M or B, counts with commas, sensible decimals."""
    opts = set(filter(None, options.split(",")))
    v = abs(value) if "abs" in opts else value
    sign, a = ("-" if v < 0 else ""), abs(v)
    if any(m in key for m in MONEY):
        if "full" in opts or a < 1e5:
            return f"{sign}${a:,.0f}" if a >= 100 else f"{sign}${a:,.2f}"
        return f"{sign}${a / 1e9:,.2f}B" if a >= 1e9 else f"{sign}${a / 1e6:,.1f}M"
    if float(a).is_integer() or a >= 100:
        return f"{sign}{a:,.0f}"
    return f"{sign}{a:,.1f}" if a >= 10 else f"{sign}{a:,.2f}".rstrip("0").rstrip(".")


def fill(text, ledger):
    """Replace every tag with its number. Returns (text, the numbers used: what was shown, what it is, which step)."""
    used, seen = [], set()

    def swap(m):
        n = int(m.group(1))
        if n not in ledger:
            return m.group(0)
        item = ledger[n]
        shown = show(item["value"], item["key"], m.group(2) or "")
        if n not in seen:
            seen.add(n)
            used.append({"shown": shown, "what": item["what"], "step": item["step"]})
        return shown

    return TAG.sub(swap, text).replace("$$", "$").replace("$-$", "-$"), used        # "${{n5}}" must not print two $ signs
