"""
data.py - data adapters. The rest of the product asks for data only through these functions,
so a new source (a utility's own hourly data, a developer's upload, a live feed) plugs in here.

  Zone load       REAL: EIA-930 hourly demand for 83 US grid zones, 2022-2025 (scripts/fetch_eia.py)
Temperature, prices and the homes' share are read in table.py and homes.py (scripts/fetch_weather.py, fetch_prices.py).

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
YEARS = (2022, 2023, 2024, 2025)
BASE_YEAR = 2025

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
