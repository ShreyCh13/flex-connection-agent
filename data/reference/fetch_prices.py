"""
fetch_prices.py - REAL daily prices from EIA, 2022-2025 (public files, no key).

  Power  PJM Western Hub, real-time on-peak (weekdays, hours 8-23), daily weighted average $/MWh, as traded on ICE
         (EIA "Wholesale Electricity Market Data"). Daily, not hourly: context on which days cuts land on.
  Gas    Henry Hub spot $/MMBtu, daily (EIA natural gas prices). The fuel behind most onsite backup.

Weekends and holidays have no trades; they stay missing here and the table fills and flags them.
Run:  .venv/bin/python data/reference/fetch_prices.py      -> data/reference/prices_daily.parquet
"""
import io
import urllib.request
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent / "prices_daily.parquet"
YEARS = (2022, 2023, 2024, 2025)
POWER = "https://www.eia.gov/electricity/wholesale/xls/archive/ice_electric-{y}final.xlsx"
GAS = "https://www.eia.gov/dnav/ng/hist_xls/RNGWHHDd.xls"
HUB = "PJM WH Real Time Peak"


def _get(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return io.BytesIO(r.read())


def power():
    out = []
    for y in YEARS:
        x = pd.read_excel(_get(POWER.format(y=y)))
        x = x[x["Price hub"].str.strip() == HUB]
        out.append(pd.DataFrame({"date": pd.to_datetime(x["Delivery start date"]).dt.date,
                                 "power_usd_mwh": x["Wtd avg price $/MWh"].astype(float)}))
        print(f"power {y}: {len(out[-1])} trading days")
    return pd.concat(out).groupby("date", as_index=False).power_usd_mwh.mean()


def gas():
    x = pd.read_excel(_get(GAS), sheet_name="Data 1", skiprows=2, engine="xlrd")
    x.columns = ["date", "gas_usd_mmbtu"]
    x["date"] = pd.to_datetime(x.date).dt.date
    x = x[x.date.map(lambda d: d.year in YEARS)].dropna()
    print(f"gas: {len(x)} trading days")
    return x


def main():
    df = power().merge(gas(), on="date", how="outer").sort_values("date")
    df.to_parquet(OUT, index=False)
    print(f"wrote {OUT} ({len(df)} days)")


if __name__ == "__main__":
    main()
