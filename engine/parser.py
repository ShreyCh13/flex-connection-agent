"""
parser.py - files dropped in the chat -> what's in them -> clean hourly series a project can use. No AI: the analyst
decides what a file is (with the skill agents/skills/data_parser.md); this code does the reading and the arithmetic.

  save      keep the file as it came, in the inbox (raw bytes in the database; nothing is changed)
  read      a table -> its columns, types, gaps, time column, clock hints, first rows
            a document (PDF, Word, email, text) -> its text, page by page
  stage     a table + what the analyst decided (time column, columns, unit, clock) -> an hourly series in UTC,
            hour ending, the app's units, with checks (hours, full years, gaps, duplicates, negatives, spikes).
            Staged series wait in the inbox until create_project or an applied proposal uses them.
"""
import email
import email.policy
import io
import re
import uuid
import zipfile

import numpy as np
import pandas as pd

from . import database, dictionary

INBOX = "_inbox"                        # not a project: where chat uploads wait
TABLES = ("csv", "tsv", "xlsx", "xls", "parquet", "json")
DOCUMENTS = ("pdf", "docx", "txt", "md", "eml", "html", "htm")
KINDS = {"zone_load": "zone_mw", "temperature": "temp_f", "site_load": "mw", "grid_price": "usd_mwh", "homes": None}
UNITS = {"MW": 1.0, "kW": 1e-3, "GW": 1e3, "W": 1e-6, "°F": None, "°C": None, "$/MWh": 1.0, "$/kWh": 1e3}
OFFSET = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})\s*$")


def _ext(name):
    return name.lower().rsplit(".", 1)[-1] if "." in name else ""


# ---- the inbox ------------------------------------------------------------------------------------------------------
def save(filename, raw):
    """Keep an upload as it came. Returns a short description for the chat."""
    ext = _ext(filename)
    if ext not in TABLES + DOCUMENTS:
        raise ValueError(f"can't read .{ext} files. Tables: {', '.join(TABLES)}; documents: {', '.join(DOCUMENTS)}")
    database.put_blob(INBOX, f"raw:{filename}", raw, kind="table" if ext in TABLES else "document", size=len(raw))
    database.log("upload", f"{filename} ({len(raw) / 1e3:,.0f} KB) dropped in the chat")
    return {"file": filename, "kind": "table" if ext in TABLES else "document", "kb": round(len(raw) / 1e3)}


def inbox():
    files = database.file_list(INBOX)
    return {"files": {k[4:]: {"kind": v.get("kind"), "kb": round(v.get("size", 0) / 1e3)} for k, v in files.items()
                      if k.startswith("raw:")},
            "staged": {k[7:]: {x: v.get(x) for x in ("kind", "file", "columns", "checks")} for k, v in files.items()
                       if k.startswith("staged:")}}


def _raw(filename):
    raw = database.get_blob(INBOX, f"raw:{filename}")
    if raw is None:
        raise KeyError(f"no upload called '{filename}'. Uploaded: {', '.join(inbox()['files']) or 'none'}")
    return raw


# ---- reading --------------------------------------------------------------------------------------------------------
def _table(filename, sheet=None, skip_rows=0):
    raw, ext = _raw(filename), _ext(filename)
    buf = io.BytesIO(raw)
    if ext in ("xlsx", "xls"):
        sheets = pd.ExcelFile(buf).sheet_names
        df = pd.read_excel(io.BytesIO(raw), sheet_name=sheet or sheets[0], skiprows=skip_rows)
        return df, sheets
    if ext == "parquet":
        return pd.read_parquet(buf), None
    if ext == "json":
        return pd.read_json(buf), None
    return pd.read_csv(buf, sep="\t" if ext == "tsv" else None, engine="python", skiprows=skip_rows), None


def _numeric(s):
    """Numbers stored as text ('1,234', ' 56 ') -> numbers."""
    if pd.api.types.is_numeric_dtype(s):
        return s.astype(float)
    return pd.to_numeric(s.astype(str).str.replace(",", "").str.strip(), errors="coerce")


def _times(s):
    if pd.api.types.is_datetime64_any_dtype(s):
        return s.dt.tz_localize(None) if s.dt.tz is not None else s
    t = pd.to_datetime(s, errors="coerce", format="mixed", utc=True)
    return t.dt.tz_localize(None)


def _document(filename, raw):
    ext = _ext(filename)
    if ext == "pdf":
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(raw)).pages
        return "\n".join(f"--- page {i + 1} ---\n{p.extract_text() or ''}" for i, p in enumerate(pages)), len(pages)
    if ext == "docx":
        xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode("utf8", "replace")
        paras = [re.sub(r"<[^>]+>", "", p) for p in re.split(r"</w:p>", xml.replace("<w:tab/>", "\t"))]
        return "\n".join(p for p in paras if p.strip()), None
    if ext == "eml":
        m = email.message_from_bytes(raw, policy=email.policy.default)
        body = m.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        files = [a.get_filename() for a in m.iter_attachments()]
        head = f"From: {m['from']}\nTo: {m['to']}\nDate: {m['date']}\nSubject: {m['subject']}\n"
        return head + (f"Attachments (not read): {files}\n" if files else "") + "\n" + re.sub(r"<[^>]+>", " ", text), None
    text = raw.decode("utf8", "replace")
    return (re.sub(r"<[^>]+>", " ", text) if ext in ("html", "htm") else text), None


def read(filename, sheet=None, skip_rows=0, start=0, max_chars=12000):
    """What's in an upload. Tables: a profile. Documents: the text (from `start`, at most max_chars)."""
    raw = _raw(filename)
    if _ext(filename) in DOCUMENTS:
        text, pages = _document(filename, raw)
        return {"file": filename, "kind": "document", "pages": pages, "chars": len(text), "from": start,
                "text": text[start:start + max_chars], "more": len(text) > start + max_chars}
    df, sheets = _table(filename, sheet, skip_rows)
    cols, time_col = [], None
    for c in df.columns:
        s = df[c]
        col = {"name": str(c), "nulls": int(s.isna().sum())}
        num = _numeric(s)
        if num.notna().mean() > 0.9 and not pd.api.types.is_datetime64_any_dtype(s):
            col.update(type="number", min=round(float(num.min()), 3), max=round(float(num.max()), 3),
                       mean=round(float(num.mean()), 3))
        else:
            t = _times(s)
            if t.notna().mean() > 0.9:
                col["type"] = "time"
                txt = s.dropna().astype(str).head(50)
                col["clock_in_text"] = (OFFSET.search(txt.iloc[0]).group(0).strip() if len(txt) and txt.str.contains(OFFSET).all()
                                        else None)
                time_col = time_col or str(c)
                d = t.sort_values().diff().dropna()
                col.update(first=str(t.min()), last=str(t.max()),
                           step_minutes=round(d.median().total_seconds() / 60, 1) if len(d) else None,
                           duplicates=int(t.duplicated().sum()))
            else:
                col.update(type="text", examples=[str(x) for x in s.dropna().unique()[:5]])
        cols.append(col)
    hints = [h for c in df.columns for h, words in
             (("kW", ("kw",)), ("MW", ("mw",)), ("°C", ("degc", "°c", "celsius")), ("°F", ("degf", "°f", "fahrenheit")),
              ("hour starting", ("starting", "beginning", "start")), ("hour ending", ("ending", " he", "hour_end")),
              ("local time", ("local", "central", "eastern", "pacific", "mountain", "cst", "est", "cpt", "ept")))
             if any(w in f" {str(c).lower()}" for w in words)]
    return {"file": filename, "kind": "table", "sheets": sheets, "sheet": sheet or (sheets[0] if sheets else None),
            "rows": len(df), "columns": cols, "time_column": time_col, "hints_from_names": sorted(set(hints)),
            "first_rows": df.head(5).astype(str).to_dict("records"),
            "devices_matched": {str(c): dictionary.match_device(str(c)) for c in df.columns}}


# ---- staging --------------------------------------------------------------------------------------------------------
def _hours(t, values, hour_starting):
    """Times + values -> one value per hour ending (UTC). Sub-hourly readings are averaged into their hour."""
    step = t.sort_values().diff().dropna().median()
    if pd.isna(step) or step > pd.Timedelta(hours=1):
        raise ValueError(f"the readings are {step} apart; an hourly (or finer) series is needed")
    if step < pd.Timedelta(hours=1):                          # 15-minute data: readings by interval start
        hour = t.dt.floor("h") + pd.Timedelta(hours=1)
    else:
        hour = t + pd.Timedelta(hours=1 if hour_starting else 0)
    out = values.groupby(hour.values).mean()
    out.index.name = "utc"
    return out.reset_index()


def _checks(df, cols, kind):
    """What a person should know before using a series. Blocking problems come back under 'problems'."""
    t = df.utc
    span = pd.date_range(t.min(), t.max(), freq="h")
    years = {}
    for y in range(t.min().year, t.max().year + 1):
        expect = pd.date_range(f"{y}-01-01 01:00", f"{y + 1}-01-01 00:00", freq="h")
        years[y] = round(float(100 * t.isin(expect).sum() / len(expect)), 1)
    v = df[cols].to_numpy(float)
    med = np.nanmedian(np.abs(v)) or 1.0
    out = {"hours": len(df), "first_utc": str(t.min()), "last_utc": str(t.max()),
           "missing_hours_inside": int(len(span) - len(df)), "pct_of_each_year": years,
           "full_years": [y for y, p in years.items() if p >= 95],
           "min": round(float(np.nanmin(v)), 2), "max": round(float(np.nanmax(v)), 2), "mean": round(float(np.nanmean(v)), 2),
           "negative_values": int((v < 0).sum()), "blank_values": int(np.isnan(v).sum()),
           "spikes_over_5x_median": int((np.abs(v) > 5 * med).sum())}
    problems = []
    if kind in ("zone_load", "temperature") and not out["full_years"]:
        problems.append("no calendar year is at least 95% covered; the engine needs one full year")
    if kind == "temperature" and not -60 <= out["min"] <= out["max"] <= 130:
        problems.append(f"temperatures run {out['min']} to {out['max']} °F; check the unit (°C?)")
    if kind in ("zone_load", "site_load", "homes") and out["negative_values"]:
        problems.append(f"{out['negative_values']} negative values in a load")
    if kind == "zone_load" and out["max"] < 50:
        problems.append(f"the peak is {out['max']} MW; a zone is hundreds or thousands of MW (kW? GW?)")
    out["problems"] = problems
    return out


def stage(filename, kind, value_columns, time_column=None, unit="MW", utc_offset_hours=0, hour_starting=False,
          sheet=None, skip_rows=0, hour_column=None):
    """A table -> a clean hourly series, kept in the inbox. Returns its id and the checks.
    utc_offset_hours: the file's clock vs UTC (US Central standard = -6); ignored when the times carry their own offset.
    hour_column: when the date and the hour are in separate columns (hour 1-24 = hour ending, 0-23 = hour starting)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {list(KINDS)}")
    df, _ = _table(filename, sheet, skip_rows)
    missing = [c for c in [time_column, hour_column, *value_columns] if c and c not in map(str, df.columns)]
    if missing:
        raise KeyError(f"no column {missing}. Columns: {[str(c) for c in df.columns]}")
    df.columns = [str(c) for c in df.columns]
    time_column = time_column or read(filename, sheet, skip_rows)["time_column"]
    if not time_column:
        raise ValueError("no time column found: name one (time_column)")
    raw_txt = df[time_column].dropna().astype(str).head(50)
    own_clock = bool(len(raw_txt)) and raw_txt.str.contains(OFFSET).all()
    t = _times(df[time_column])
    if hour_column:
        h = _numeric(df[hour_column])
        if h.max() == 24:                                          # 1-24: hour ending, so already the end of the hour
            hour_starting = False
        t = t.dt.normalize() + pd.to_timedelta(h, unit="h")
    if not own_clock:
        t = t - pd.Timedelta(hours=float(utc_offset_hours))
    vals = pd.DataFrame({c: _numeric(df[c]) for c in value_columns})
    if unit in ("°C",):
        vals = vals * 9 / 5 + 32
    elif UNITS.get(unit):
        vals = vals * UNITS[unit]
    elif unit != "°F":
        raise ValueError(f"unit must be one of {list(UNITS)}")
    keep = t.notna()
    dropped_times = int((~keep).sum())
    out = _hours(t[keep].reset_index(drop=True), vals[keep].reset_index(drop=True), hour_starting)
    if kind != "homes":
        out = out.rename(columns={value_columns[0]: KINDS[kind]})[["utc", KINDS[kind]]]
    cols = [c for c in out.columns if c != "utc"]
    checks = _checks(out, cols, kind)
    checks["rows_without_a_time"] = dropped_times
    checks["clock"] = "times carried their own offset" if own_clock else f"file clock = UTC{float(utc_offset_hours):+g} h"
    sid = uuid.uuid4().hex[:6]
    if not checks["problems"]:
        database.put_file(INBOX, f"staged:{sid}", out, kind=kind, file=filename, columns=cols, unit=unit,
                          utc_offset_hours=utc_offset_hours, hour_starting=hour_starting, checks=checks)
    database.log("upload", f"{filename} -> {kind}: {checks['hours']:,} hours"
                 + (f" · PROBLEMS {checks['problems']}" if checks["problems"] else f" (staged {sid})"))
    return {"staged": None if checks["problems"] else sid, "kind": kind, "columns": cols, "checks": checks,
            **({"devices_matched": {c: dictionary.match_device(c) for c in cols}} if kind == "homes" else {})}


def staged(sid, kind=None):
    """A staged series, checked against the kind it is used as."""
    files = database.file_list(INBOX)
    meta = files.get(f"staged:{sid}")
    if meta is None:
        raise KeyError(f"no staged series '{sid}'. Staged: {list(inbox()['staged'])}")
    if kind and meta["kind"] != kind:
        raise ValueError(f"staged series {sid} is {meta['kind']}, not {kind}")
    return database.get_file(INBOX, f"staged:{sid}"), meta
