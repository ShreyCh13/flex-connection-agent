"""
fetchers.py - where a project's data comes from. Every input can be fetched, uploaded, researched or assumed.

  fetchers   zone load (EIA-930, 83 zones, 2022-2025, kept in data/reference/) · temperature (ERA5 via Open-Meteo, 1975-2025)
             · place -> coordinates and time zone (Open-Meteo geocoding). Plain code: fixed public sources.
  uploads    CSV / Excel / Parquet / JSON -> a table; finds the time column and the number columns
  research   the agent with web search (agents/research.py): for what no fixed source has, like a utility's limit

Every fetch is logged (database.logs) with its source and what came back.
"""
import io
import json
import urllib.parse
import urllib.request

import pandas as pd

from . import REFERENCE, database

ZONE_FILE = REFERENCE / "zones_load_2022_2025.parquet"
ZONE_NAMES = {"PJM-PEP": "Pepco (DC / Maryland)", "PJM-DOM": "Dominion (Virginia)", "PJM-BC": "BGE (Baltimore)",
              "PJM-AEP": "AEP (Ohio Valley)", "PJM-CE": "ComEd (Chicago)", "ERCO-NCEN": "ERCOT North Central (Dallas)",
              "ERCO-COAS": "ERCOT Coast (Houston)", "ERCO-SCEN": "ERCOT South Central (Austin)",
              "NYIS-ZONJ": "New York City", "CISO-PGAE": "PG&E (Northern California)", "CISO-SCE": "SCE (Los Angeles)",
              "ISNE-4008": "Boston (NE Mass)"}
HISTORY = (1975, 2025)


def zones():
    return sorted(pd.read_parquet(ZONE_FILE, columns=["zone"]).zone.unique())


def zone_name(z):
    return ZONE_NAMES.get(z, z)


def zone_load(zone, project_id=""):
    df = pd.read_parquet(ZONE_FILE, filters=[("zone", "==", zone)])[["utc", "mw"]]
    if df.empty:
        raise ValueError(f"no load data for zone {zone}")
    database.log("fetch", f"Zone load for {zone}: {len(df):,} hours, {df.utc.min():%Y-%m-%d} to {df.utc.max():%Y-%m-%d}",
              project_id, source="EIA-930 hourly demand by balancing-authority subregion", zone=zone)
    return df.rename(columns={"mw": "zone_mw"})


def _get(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return json.load(r)


def geocode(place):
    """A US place -> name, coordinates, time zone. US only: every EIA-930 zone is in the US, and a worldwide search
    once turned an unclear name into a district of Kyiv. 'Ashburn, Virginia' -> searches 'Ashburn', prefers Virginia."""
    name, _, state = place.partition(",")
    res = _get("https://geocoding-api.open-meteo.com/v1/search?count=10&countryCode=US&name="
               + urllib.parse.quote(name.strip())).get("results") or []
    res = [r for r in res if state.strip().lower() in r.get("admin1", "").lower()] or res
    if not res:
        raise ValueError(f"couldn't find '{place}' in the US. Try 'City, State'")
    r = res[0]
    return {"place": f"{r['name']}, {r.get('admin1', r.get('country', ''))}", "lat": r["latitude"],
            "lon": r["longitude"], "tz": r.get("timezone", "UTC")}


def temperature(lat, lon, project_id=""):
    """Hourly temperature, 1975-2025, hour ending, UTC."""
    cache = REFERENCE / "temperature" / f"temp_{lat:.2f}_{lon:.2f}.parquet"
    if cache.exists():
        df = pd.read_parquet(cache)
    else:
        h = _get(f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}&start_date="
                 f"{HISTORY[0]}-01-01&end_date={HISTORY[1]}-12-31&hourly=temperature_2m&timezone=GMT"
                 "&temperature_unit=fahrenheit")["hourly"]
        df = pd.DataFrame({"utc": pd.to_datetime(h["time"]) + pd.Timedelta(hours=1),
                           "temp_f": pd.Series(h["temperature_2m"], dtype="float32")}).dropna()
        df.to_parquet(cache, index=False)                  # kept beside the data, so the next project here is instant
    database.log("fetch", f"Temperature at {lat:.2f}, {lon:.2f}: {len(df):,} hours, {HISTORY[0]}-{HISTORY[1]}", project_id,
              source="ERA5 reanalysis via Open-Meteo archive API")
    return df


# ---- uploads ----------------------------------------------------------------------------------------------------------
def read_upload(filename, raw):
    """A file -> (table, time column, number columns). One table: the first sheet of a workbook."""
    ext, buf = filename.lower().rsplit(".", 1)[-1], io.BytesIO(raw)
    df = (pd.read_excel(buf) if ext in ("xlsx", "xls") else pd.read_parquet(buf) if ext == "parquet" else
          pd.read_json(buf) if ext == "json" else pd.read_csv(buf, sep=None, engine="python"))
    time_col = None
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            time_col = c
        elif time_col is None and not pd.api.types.is_numeric_dtype(df[c]):
            t = pd.to_datetime(df[c], errors="coerce", format="mixed", utc=True)
            if t.notna().mean() > 0.9:
                df[c], time_col = t.dt.tz_localize(None), c
    nums = [c for c in df.columns if c != time_col and pd.api.types.is_numeric_dtype(df[c])]
    return df, time_col, nums


def to_series(df, time_col, value_cols, unit="MW", utc_offset=0):
    """Upload columns -> hour-ending UTC, MW. utc_offset: hours the file's clock is ahead of UTC (e.g. -6)."""
    out = df[[time_col, *value_cols]].copy()
    out["utc"] = pd.to_datetime(out.pop(time_col)) - pd.Timedelta(hours=utc_offset)
    scale = 1e-3 if unit == "kW" else 1.0
    out[value_cols] = out[value_cols].astype(float) * scale
    return out.groupby(out.utc.dt.floor("h"))[value_cols].mean().reset_index()
