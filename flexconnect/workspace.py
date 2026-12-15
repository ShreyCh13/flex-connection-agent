"""
workspace.py - the tables the analyst works with, one Workspace per chat session.

  `hours`    the case: every hour of the four weather years x the wait, at the current assumptions (model.case)
  uploads    any CSV / Excel / Parquet / JSON the user drops in; kept as uploaded, never changed afterwards
  saved      results of the analyst's own queries, with the query recorded
  sim_*      the rules run on an uploaded load series; same result columns as `hours`, so every summary works on it

SQL runs in DuckDB with file and network access switched off: the analyst can read and join tables, nothing else.
"""
import io
import re

import duckdb
import pandas as pd

from . import analysis, data, model

MAX_MB, MAX_ROWS = 50, 2_000_000


def _name(raw):
    s = re.sub(r"[^a-z0-9]+", "_", str(raw).lower()).strip("_")[:40] or "data"
    return s if s[0].isalpha() else f"t_{s}"


def _times(col):
    """Parse a time column; timestamps with a time zone (or mixed offsets) are converted to EST, like the case data."""
    try:
        t = pd.to_datetime(col, errors="coerce", format="mixed")
    except ValueError:                                         # mixed offsets, e.g. across daylight saving
        t = pd.to_datetime(col, errors="coerce", format="mixed", utc=True)
    return t.dt.tz_convert("Etc/GMT+5").dt.tz_localize(None) if t.dt.tz is not None else t


class Workspace:
    def __init__(self):
        self.frames, self.notes = {}, {}            # table -> DataFrame; table -> {"source", "note"}

    def add_file(self, filename, raw):
        """An upload becomes one table per sheet. Returns each table's profile."""
        if len(raw) > MAX_MB * 1e6:
            raise ValueError(f"{filename} is over {MAX_MB} MB")
        ext, buf = filename.lower().rsplit(".", 1)[-1], io.BytesIO(raw)
        sheets = (pd.read_excel(buf, sheet_name=None) if ext in ("xlsx", "xls") else
                  {"": pd.read_parquet(buf)} if ext == "parquet" else {"": pd.read_json(buf)} if ext == "json" else
                  {"": pd.read_csv(buf, sep=None, engine="python")})
        added = []
        for sheet, df in sheets.items():
            if df.empty or len(df) > MAX_ROWS:
                raise ValueError(f"{filename} {sheet}: {len(df):,} rows (allowed 1 to {MAX_ROWS:,})")
            cols = [_name(c) for c in df.columns]
            df = df.set_axis([c if cols.count(c) == 1 else f"{c}_{i}" for i, c in enumerate(cols)], axis=1)
            moved = []
            for c in df.columns:                              # text that is clearly a date/time becomes one
                if pd.api.types.is_string_dtype(df[c]) and df[c].astype(str).str.match(r"\s*\d{1,4}[-/]\d{1,2}[-/]\d{1,4}").mean() > 0.9:
                    first = str(df[c].dropna().iloc[0])
                    df[c] = _times(df[c])
                    if str(df[c].dropna().iloc[0])[:16] != first.replace("T", " ")[:16]:
                        moved.append(f"'{c}' had UTC offsets and was converted to EST (UTC-5): '{first}' is now "
                                     f"'{df[c].dropna().iloc[0]}'. Judge start/end of hour from the original")
            added.append(self._put(filename.rsplit(".", 1)[0] + (f"_{sheet}" if sheet else ""), df, "uploaded",
                                   f"from {filename}" + (f", sheet {sheet}" if sheet else ""), times=moved))
        return [self.profile(n) for n in added]

    def _put(self, name, df, source, note, replace=False, times=()):
        name = _name(name)
        if name == "hours" or (name in self.frames and (not replace or self.notes[name]["source"] == "uploaded")):
            if replace or name == "hours":
                raise ValueError(f"'{name}' is the case table or an upload and can't be replaced; pick another name")
            name = next(f"{name}_{i}" for i in range(2, 999) if f"{name}_{i}" not in self.frames)
        self.frames[name], self.notes[name] = df, {"source": source, "note": note, "times": list(times)}
        return name

    def frame(self, name, a):
        if name == "hours":
            return model.case(a)
        if name not in self.frames:
            raise KeyError(f"no table '{name}'; tables: {['hours', *self.frames]}")
        return self.frames[name]

    def tables(self, a):
        return [{"table": "hours", "source": "the case", "rows": len(model.case(a)),
                 "note": "every hour of 4 real weather years x the wait, at the current assumptions"}] + \
               [{"table": n, "rows": len(df), "source": self.notes[n]["source"], "note": self.notes[n]["note"]}
                for n, df in self.frames.items()]

    def sql(self, query, a):
        q = query.strip().rstrip(";")
        if not q.lower().startswith(("select", "with")) or ";" in q:
            raise ValueError("one SELECT (or WITH ... SELECT) statement")
        con = duckdb.connect(config={"enable_external_access": False})
        try:
            for n, df in {"hours": model.case(a), **self.frames}.items():
                con.register(n, df)
            con.execute("SET lock_configuration=true")
            return con.sql(q).df()
        finally:
            con.close()

    def save(self, name, query, a, note="", replace=False):
        return self.profile(self._put(name, self.sql(query, a), "saved", f"{note} [{query}]".strip(), replace), a)

    def profile(self, name, a=None):
        """Columns with type, missing values and range; for a time column, its span, step, gaps and time zone."""
        df, notes, cols = self.frame(name, a or model.assumptions()), [], []
        for c in df.columns[:60]:
            s, info = df[c], {"column": c, "type": str(df[c].dtype), "missing": int(df[c].isna().sum())}
            if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s) and s.notna().any():
                info |= {"min": round(float(s.min()), 3), "median": round(float(s.median()), 3), "max": round(float(s.max()), 3)}
            elif pd.api.types.is_datetime64_any_dtype(s) and s.notna().any():
                t = s.dropna().sort_values()
                step = t.diff().median()
                n_exp = int((t.iloc[-1] - t.iloc[0]) / step) + 1 if step and step > pd.Timedelta(0) else len(t)
                info |= {"first": str(t.iloc[0]), "last": str(t.iloc[-1]), "step": str(step),
                         "missing_steps": max(n_exp - t.nunique(), 0), "duplicates": int(t.duplicated().sum())}
            else:
                info |= {"distinct": int(s.nunique()), "examples": [str(v) for v in s.dropna().unique()[:3]]}
            cols.append(info)
            notes += [f"{c}: {info['missing']:,} missing"] if info["missing"] else []
        return {"table": name, "rows": len(df), "columns": cols, "notes": self.notes.get(name, {}).get("times", []) + notes,
                "first_rows": df.head(3).astype(str).to_dict("records")}

    def simulate(self, table, time_column, load_column, a, year=None, scale=1.0, time_is="start", limit_mw=None,
                 flex_column=None):
        """The rules on any hourly load series. time_is: 'start' or 'end' of the hour each timestamp marks. scale turns
        units into MW (0.001 for kW). limit_mw defaults to the series' peak - headroom_mw. flex_column: MW homes could
        turn down each hour; default = the case's simulated home program shape, scaled to home_cap_mw."""
        df = self.frame(table, a)
        missing_cols = [c for c in (time_column, load_column, flex_column) if c and c not in df.columns]
        if missing_cols:
            raise KeyError(f"no column {missing_cols} in {table}; columns: {list(df.columns)}")
        end = _times(df[time_column]).dt.floor("h") + pd.Timedelta(hours=1 if time_is == "start" else 0)
        hourly = lambda col, k=1.0: pd.Series(pd.to_numeric(df[col], errors="coerce").values * k, index=end).dropna().groupby(level=0).mean()
        load = hourly(load_column, float(scale))
        if load.empty:
            raise ValueError(f"no numbers in '{load_column}'")
        year = int(year or (load.index - pd.Timedelta(hours=1)).year.value_counts().idxmax())
        idx = data.hour_index(year)
        s = load.reindex(idx)
        if s.isna().mean() > 0.2:
            raise ValueError(f"{year} has only {s.notna().sum():,} of 8,760 hours; pick another year")
        load_y = s.interpolate(limit_direction="both").values.reshape(365, 24)
        limit = float(limit_mw) if limit_mw is not None else round(float(load_y.max()) - a["headroom_mw"])
        if flex_column:
            flex = hourly(flex_column).reindex(idx).interpolate(limit_direction="both").fillna(0).clip(lower=0).values.reshape(365, 24)
        else:
            h = model.case(a)
            shape = h[h.wait_year == 1].groupby(["month", "hour"]).homes_avail_mw.mean().unstack().values
            flex = (shape * a["home_cap_mw"] / shape.max())[idx.shift(-1, "h").month.values.reshape(365, 24)[:, 0] - 1]
        start = idx - pd.Timedelta(hours=1)
        out = pd.DataFrame({"weather_year": year, "time": idx, "date": start.date, "month": start.month, "hour": start.hour + 1,
                            "load_mw": load_y.ravel(), "load_filled": s.isna().values,
                            **model.run(load_y, flex, a, limit=limit, seed=year)})
        name = self._put(f"sim_{table}", out, "simulated", f"rules on {table}.{load_column}, {year}", replace=False)
        return {"result_table": name, "year": year,
                "inputs": {"hours_filled": int(s.isna().sum()), "scale": scale, "time_is": time_is, "limit_mw": limit,
                           "limit_basis": "given" if limit_mw is not None else f"peak {round(float(load_y.max()))} MW - {a['headroom_mw']} MW",
                           "homes": f"'{flex_column}'" if flex_column else f"case program (simulated), best hour {a['home_cap_mw']} MW"},
                **analysis.summarize(out, a), "value": analysis.value(out, a)["per_weather_year"]}
