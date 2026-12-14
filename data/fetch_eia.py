"""
fetch_eia.py - rebuild data/pep_load_2022_2025.parquet from public EIA-930 files (REAL data, no API key).

Downloads the six-month sub-region files for 2022-2025 (~26 MB each) into data/raw_eia/,
keeps PJM sub-region PEP (Pepco), and writes one small parquet file.
Run:  .venv/bin/python data/fetch_eia.py
"""
import urllib.request
from pathlib import Path

import duckdb

HERE = Path(__file__).parent
RAW = HERE / "raw_eia"
URL = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_SUBREGION_{y}_{h}.csv"

RAW.mkdir(exist_ok=True)
for y in (2022, 2023, 2024, 2025):
    for h in ("Jan_Jun", "Jul_Dec"):
        dest = RAW / f"EIA930_SUBREGION_{y}_{h}.csv"
        if not dest.exists():
            print("downloading", dest.name)
            urllib.request.urlretrieve(URL.format(y=y, h=h), dest)

duckdb.sql(f"""
copy (
  select strptime("UTC Time at End of Hour", '%m/%d/%Y %I:%M:%S %p') as utc,
         strptime("Local Time at End of Hour", '%m/%d/%Y %I:%M:%S %p') as lt,
         try_cast(replace("Demand (MW)", ',', '') as double) as mw
  from read_csv('{RAW}/*.csv', all_varchar=true, header=true)
  where "Balancing Authority" = 'PJM' and "Sub-Region" = 'PEP'
  order by utc
) to '{HERE / "pep_load_2022_2025.parquet"}'
""")
print("wrote", HERE / "pep_load_2022_2025.parquet")
