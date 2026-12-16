"""
fetch_zone_load.py - data prep (run offline, not by the product).

Builds data/reference/zones_load_2022_2025.parquet: hourly demand for every EIA-930 sub-region (83 zones in
PJM, ERCOT, CAISO, NYISO, ISO-NE, MISO, SPP, PNM), 2022-2025. REAL public data, no API key needed.
Downloads the six-month files (~26 MB each) into data/raw_eia/ (git-ignored).

Run:  .venv/bin/python data/reference/fetch_zone_load.py
"""
import urllib.request
from pathlib import Path

import duckdb

DATA = Path(__file__).resolve().parent          # data/reference/
RAW = DATA / "raw_eia"
URL = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_SUBREGION_{y}_{h}.csv"
OUT = DATA / "zones_load_2022_2025.parquet"

RAW.mkdir(parents=True, exist_ok=True)
for y in (2022, 2023, 2024, 2025):
    for h in ("Jan_Jun", "Jul_Dec"):
        dest = RAW / f"EIA930_SUBREGION_{y}_{h}.csv"
        if not dest.exists():
            print("downloading", dest.name)
            urllib.request.urlretrieve(URL.format(y=y, h=h), dest)

duckdb.sql(f"""
copy (
  select "Balancing Authority" || '-' || "Sub-Region" as zone,
         strptime("UTC Time at End of Hour", '%m/%d/%Y %I:%M:%S %p') as utc,
         cast(try_cast(replace("Demand (MW)", ',', '') as double) as float) as mw
  from read_csv('{RAW}/*.csv', all_varchar=true, header=true)
  order by zone, utc
) to '{OUT}' (compression zstd)
""")
print("wrote", OUT, duckdb.sql(f"select count(distinct zone) zones, count(*) as n_hours from '{OUT}'").fetchall())
