"""
metrics.py - named metrics, looked up the same way every time.

The dictionary (metrics.yml) defines each metric and each way to break it down once. A request names metrics, the
breakdown and the filters; compile() turns that into SQL deterministically, so the same question always runs the same
query. Free-form SQL (answer.query) stays as a labelled escape hatch for what the dictionary cannot express.

    run(["cut_hours", "cut_mwh"], by=["month"], where={"weather_year": 2024})
"""
from functools import lru_cache
from pathlib import Path

import yaml

from . import table

FILE = Path(__file__).with_name("metrics.yml")


@lru_cache(maxsize=1)
def dictionary():
    return yaml.safe_load(FILE.read_text())


def _value(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"filter values must be numbers or text, not {v!r}")
    return str(v) if isinstance(v, (int, float)) else "'" + v.replace("'", "''") + "'"


def compile(metrics, by=None, where=None, cut_hours_only=False, order_by=None, descending=False, limit=None, whole_wait=False):
    """Names in, one SELECT out. Every name is checked against the dictionary; nothing else reaches the SQL."""
    d = dictionary()
    dims = dict(d["dimensions"])
    if whole_wait:
        dims["wait_year"] = {"sql": "wait_year", "kind": "number", "meaning": "year of the wait"}
    metrics, by = list(metrics or []), list(by or [])
    if not metrics:
        raise ValueError(f"name at least one metric: {sorted(d['metrics'])}")
    for m in metrics:
        if m not in d["metrics"]:
            raise ValueError(f"unknown metric '{m}'. Metrics: {sorted(d['metrics'])}")
    for x in by + list(where or {}):
        if x not in dims:
            raise ValueError(f"unknown breakdown or filter '{x}'. Use one of: {sorted(dims)}")
    select = [f"{dims[x]['sql']} AS {x}" for x in by] + [f"{d['metrics'][m]['sql']} AS {m}" for m in metrics]
    conds = ["cut_mw > 0"] if cut_hours_only else []
    for x, v in (where or {}).items():
        col = f"({dims[x]['sql']})"
        if isinstance(v, dict):                                    # {"min": 95} / {"max": 9} / both
            if not set(v) <= {"min", "max"} or not v:
                raise ValueError("a range filter looks like {'min': 95}, {'max': 9} or both")
            conds += [f"{col} {op} {_value(v[k])}" for k, op in (("min", ">="), ("max", "<=")) if k in v]
        elif isinstance(v, (list, tuple)):
            conds.append(f"{col} IN ({', '.join(_value(i) for i in v)})")
        else:
            conds.append(f"{col} = {_value(v)}")
    sql = f"SELECT {', '.join(select)} FROM {d['whole_wait_table'] if whole_wait else d['table']}"
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    if by:
        sql += " GROUP BY " + ", ".join(str(i + 1) for i in range(len(by)))
    if order_by is not None and order_by not in by + metrics:
        raise ValueError(f"order_by must be one of {by + metrics}")
    order = [f"{order_by}{' DESC' if descending else ''}"] if order_by else [str(i + 1) for i in range(len(by))]
    if order:
        sql += " ORDER BY " + ", ".join(order)
    if limit is not None:
        sql += f" LIMIT {max(1, min(int(limit), 200))}"
    return sql


def in_words(metrics, by=None, where=None, cut_hours_only=False, whole_wait=False, **_):
    """The request as one plain sentence, written by code (for the trail under each answer)."""
    d = dictionary()
    text = ", ".join(d["metrics"][m]["meaning"] for m in metrics if m in d["metrics"]) or ", ".join(metrics)
    if by:
        text += " · by " + ", ".join(x.replace("_", " ") for x in by)
    parts = []
    for x, v in (where or {}).items():
        name = x.replace("_", " ")
        if isinstance(v, dict):
            parts.append(" and ".join(f"{name} {'at least' if k == 'min' else 'at most'} {v[k]}" for k in ("min", "max") if k in v))
        else:
            parts.append(f"{name} {', '.join(map(str, v)) if isinstance(v, (list, tuple)) else v}")
    if cut_hours_only:
        parts.append("cut hours only")
    if parts:
        text += " · " + "; ".join(parts)
    return text + (" · over the whole wait" if whole_wait else " · one year of the wait")


def run(metrics, by=None, where=None, cut_hours_only=False, order_by=None, descending=False, limit=None, whole_wait=False,
        changes=None):
    """Look up named metrics. Returns the rows, what each metric means and rests on, and the SQL that ran."""
    sql = compile(metrics, by, where, cut_hours_only, order_by, descending, limit, whole_wait)
    df, cut = table.sql(sql, table.assumptions(**(changes or {})))
    num = df.select_dtypes("number").columns
    df[num] = df[num].round(2)
    d = dictionary()["metrics"]
    out = {"label": "governed: named metrics from the dictionary",
           "asked": in_words(metrics, by, where, cut_hours_only, whole_wait),
           "rows": df.head(200).astype({c: str for c in df.columns if c not in num}).to_dict("records"), "row_count": len(df),
           "metrics": {m: {"meaning": d[m]["meaning"], "unit": d[m]["unit"], "rests_on": d[m]["rests_on"]} for m in metrics},
           "sql": sql}
    if cut:
        out["note"] = f"showing 200 of {len(df)} rows; add a limit or a coarser breakdown"
    return out


def catalog():
    """The dictionary in short form, for describe() and the Data page."""
    d = dictionary()
    return {"metrics": {k: f"{v['meaning']} ({v['unit']})" for k, v in d["metrics"].items()},
            "breakdowns_and_filters": {k: v["meaning"] for k, v in d["dimensions"].items()},
            "note": "metric(metrics, by, where) covers one year of the wait per weather year; pass whole_wait=true for "
                    "every wait year (adds wait_year)."}
