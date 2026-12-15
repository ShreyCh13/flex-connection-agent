"""
data.py - data adapters. The rest of the product asks for data only through these functions,
so a new source (a utility's own hourly data, a developer's upload, a live feed) plugs in here.

  Zone load       REAL: EIA-930 hourly demand for 83 US grid zones, 2022-2025 (scripts/fetch_eia.py)
  Home flex       SAMPLE (simulated) program by device x month x hour, or a developer's uploaded CSV

Time convention: hour-ending EST (UTC-5), so every day has 24 hours. Feb 29 is dropped.
"""
from functools import lru_cache
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd


def _query(sql):
    """Each read gets its own DuckDB connection: the shared default one refuses concurrent use (many app visitors)."""
    con = duckdb.connect()
    try:
        return con.sql(sql).df()
    finally:
        con.close()

ROOT = Path(__file__).resolve().parent.parent
ZONE_FILE = ROOT / "data" / "zones_load_2022_2025.parquet"
SAMPLE_FLEX_FILE = ROOT / "data" / "sample_home_flex.csv"
YEARS = (2022, 2023, 2024, 2025)
BASE_YEAR = 2025
DEVICES = ("hvac_mw", "ev_mw", "wh_mw")
MONTH_OF_DAY = pd.date_range("2025-01-01", periods=365).month.values - 1   # month index (0-11) of each day

# Friendly names for zones developers ask about most; every other zone is listed by its EIA code.
ZONE_NAMES = {
    "PJM-DOM": "Dominion (Virginia, incl. Northern Virginia data center cluster)", "PJM-PEP": "Pepco (DC / Maryland)",
    "PJM-BC": "BGE (Baltimore)", "PJM-AEP": "AEP (Ohio, Indiana, West Virginia, Virginia)", "PJM-CE": "ComEd (Chicago)",
    "PJM-PE": "PECO (Philadelphia)", "PJM-PS": "PSEG (New Jersey)", "PJM-PL": "PPL (Pennsylvania)",
    "PJM-ATSI": "ATSI / FirstEnergy (Ohio)", "PJM-AP": "Allegheny Power", "PJM-DPL": "Delmarva", "PJM-JC": "JCP&L (New Jersey)",
    "PJM-DEOK": "Duke Energy Ohio / Kentucky", "PJM-DUQ": "Duquesne (Pittsburgh)", "PJM-DAY": "Dayton", "PJM-AE": "Atlantic City Electric",
    "PJM-ME": "Met-Ed (Pennsylvania)", "PJM-PN": "Penelec (Pennsylvania)", "PJM-EKPC": "East Kentucky Power", "PJM-RECO": "Rockland Electric",
    "ERCO-NCEN": "ERCOT North Central (Dallas-Fort Worth)", "ERCO-COAS": "ERCOT Coast (Houston)",
    "ERCO-SCEN": "ERCOT South Central (Austin, San Antonio)", "ERCO-FWES": "ERCOT Far West (Permian Basin)",
    "ERCO-WEST": "ERCOT West (Abilene)", "ERCO-NRTH": "ERCOT North", "ERCO-EAST": "ERCOT East", "ERCO-SOUT": "ERCOT Southern",
    "CISO-PGAE": "PG&E (Northern California)", "CISO-SCE": "Southern California Edison", "CISO-SDGE": "SDG&E (San Diego)",
    "NYIS-ZONJ": "NYISO Zone J (New York City)", "NYIS-ZONK": "NYISO Zone K (Long Island)", "NYIS-ZONA": "NYISO Zone A (West)",
}


@lru_cache(maxsize=1)
def zone_catalog():
    """Every zone with its name and base-year peak. Small table, cached."""
    df = _query(f"""select zone, max(mw) filter (where year(utc - interval 5 hour - interval 1 hour) = {BASE_YEAR}) peak_mw,
                               count(*) as n_hours from '{ZONE_FILE}' group by zone order by zone""")
    df["name"] = df.zone.map(ZONE_NAMES).fillna(df.zone)
    return df


def find_zones(query, limit=8):
    """Zones whose code or name contains every word of the query (case-insensitive)."""
    cat = zone_catalog()
    words = [w.lower() for w in str(query).replace(",", " ").split()]
    hay = (cat.zone + " " + cat.name).str.lower()
    hits = cat[hay.apply(lambda h: all(w in h for w in words))]
    return [{"zone": r.zone, "name": r.name, "peak_mw_2025": round(float(r.peak_mw))} for r in hits.head(limit).itertuples()]


def zone_exists(zone):
    return zone in set(zone_catalog().zone)


@lru_cache(maxsize=16)
def _zone_hours(zone):
    df = _query(f"select utc, mw from '{ZONE_FILE}' where zone = '{zone.replace(chr(39), '')}' order by utc")
    df["est"] = df.utc - pd.Timedelta(hours=5)
    return df


def _year_matrix(df, year):
    """One year as a 365 x 24 array, missing hours interpolated (and reported by zone_quality)."""
    idx = pd.date_range(f"{year}-01-01 01:00", f"{year + 1}-01-01 00:00", freq="h")
    s = df.drop_duplicates("est").set_index("est").mw.reindex(idx).interpolate(limit_direction="both")
    s = s[(s.index - pd.Timedelta(hours=1)).strftime("%m-%d") != "02-29"]
    return s.values.reshape(365, 24)


@lru_cache(maxsize=64)
def weather_case(zone, year):
    """A real year's hourly shape, scaled to the base year's total energy: cases differ by weather, not zone size."""
    df = _zone_hours(zone)
    m, base = _year_matrix(df, year), _year_matrix(df, BASE_YEAR)
    return m * base.sum() / m.sum()


def zone_peak(zone):
    return float(_year_matrix(_zone_hours(zone), BASE_YEAR).max())


def zone_quality(zone):
    """Per year: hours, nulls, duplicates, peak. Problems are flagged, never hidden."""
    df = _zone_hours(zone).copy()
    df["yr"] = (df.est - pd.Timedelta(hours=1)).dt.year
    years, issues = {}, []
    for y in YEARS:
        d = df[df.yr == y]
        expected = 8784 if y % 4 == 0 else 8760
        nulls, dups = int(d.mw.isna().sum()), int(d.est.duplicated().sum())
        years[y] = {"hours": len(d), "nulls": nulls, "duplicates": dups,
                    "peak_mw": float(d.mw.max()) if len(d) else None,
                    "peak_at_est": str(d.loc[d.mw.idxmax(), "est"]) if d.mw.notna().any() else None}
        if len(d) < expected:
            issues.append(f"{y}: {expected - len(d)} hours missing (interpolated)")
        if nulls:
            issues.append(f"{y}: {nulls} null hours (interpolated)")
        if dups:
            issues.append(f"{y}: {dups} duplicate hours (first kept)")
        if len(d) and d.mw.min() <= 0:
            issues.append(f"{y}: zero or negative load values")
    return {"zone": zone, "source": "EIA-930 hourly demand by sub-region (REAL)", "years": years, "data_issue": issues or None}


@lru_cache(maxsize=16)
def _flex_file(path):
    f = pd.read_csv(path)
    missing = {"month", "hour", *DEVICES} - set(f.columns)
    if missing:
        raise ValueError(f"home flex file is missing columns {sorted(missing)}")
    return f


def home_flex(peak_mw, path=None):
    """MW each device can turn down, as 365 x 24 arrays, scaled so the program's best hour = peak_mw."""
    f = _flex_file(str(path or SAMPLE_FLEX_FILE))
    scale = peak_mw / float(f[list(DEVICES)].sum(axis=1).max())
    out = {}
    for c in DEVICES:
        mh = np.zeros((12, 24))
        mh[f.month - 1, f.hour - 1] = f[c].values * scale
        out[c] = mh[MONTH_OF_DAY]
    return out


def sample_flex_share():
    """Sample program's best hour as a share of its home zone's peak (66 MW in a 6.1 GW zone): the default scaling rule."""
    return float(_flex_file(str(SAMPLE_FLEX_FILE))[list(DEVICES)].sum(axis=1).max()) / zone_peak("PJM-PEP")
