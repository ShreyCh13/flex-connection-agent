"""
fetch_weather.py - REAL hourly temperature from NOAA (Integrated Surface Database, global-hourly), 2022-2025.

One airport station per zone, near the zone's load centre. Only the routine hourly report (FM-15, ~:52 past the hour) is
kept; readings NOAA marks missing (+9999) or suspect/erroneous (quality 2, 3, 6, 7) are dropped. A reading at 13:52 UTC
is assigned to the hour ending 14:00 UTC.

NOAA's archive lags (for DCA it stops in Aug 2025), so ERA5 reanalysis (MODELED, via Open-Meteo) is saved alongside for
every hour. The table uses NOAA where it exists and the reanalysis where it doesn't, and flags which is which.

Run:  .venv/bin/python scripts/fetch_weather.py      -> data/weather_hourly.parquet
"""
import json
import urllib.request
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent.parent / "data" / "weather_hourly.parquet"
YEARS = (2022, 2023, 2024, 2025)

# zone -> (NOAA station id, name). Add a line to cover another zone.
STATIONS = {
    "PJM-PEP": ("72405013743", "Washington Reagan National (DCA)"),
}
COORDS = {"72405013743": (38.85, -77.04)}
API = ("https://www.ncei.noaa.gov/access/services/data/v1?dataset=global-hourly&stations={st}"
       "&startDate={y}-01-01&endDate={y1}-01-01&dataTypes=TMP&format=json")


def fetch(station, year):
    with urllib.request.urlopen(API.format(st=station, y=year, y1=year + 1), timeout=300) as r:
        rows = json.load(r)
    df = pd.DataFrame(rows)
    df = df[df.REPORT_TYPE.str.strip() == "FM-15"]
    val = df.TMP.str.split(",").str[0].astype(int)
    q = df.TMP.str.split(",").str[1]
    ok = (val != 9999) & ~q.isin(["2", "3", "6", "7"])
    df = df[ok].assign(temp_c=val[ok] / 10)
    df["utc"] = pd.to_datetime(df.DATE).dt.floor("h") + pd.Timedelta(hours=1)        # hour ending
    return df.groupby("utc", as_index=False).temp_c.mean()


def reanalysis(lat, lon):
    """MODELED backup: ERA5 reanalysis via Open-Meteo, every hour 2022-2025. Used only where NOAA has no reading."""
    url = (f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}&start_date={YEARS[0]}-01-01"
           f"&end_date={YEARS[-1] + 1}-01-01&hourly=temperature_2m&timezone=GMT")
    with urllib.request.urlopen(url, timeout=300) as r:
        h = json.load(r)["hourly"]
    return pd.DataFrame({"utc": pd.to_datetime(h["time"]) + pd.Timedelta(hours=1),        # hour ending
                         "temp_c_reanalysis": h["temperature_2m"]})


def main():
    out = []
    for zone, (station, name) in STATIONS.items():
        obs = []
        for y in YEARS:
            d = fetch(station, y)
            print(f"{zone} {y}: {len(d)} hourly readings from {name}")
            obs.append(d)
        lat, lon = COORDS[station]
        d = reanalysis(lat, lon).merge(pd.concat(obs), on="utc", how="left")
        print(f"{zone}: {d.temp_c.isna().sum()} hours without a NOAA reading (ERA5 reanalysis kept alongside)")
        out.append(d.assign(zone=zone, station=station, station_name=name))
    df = pd.concat(out).drop_duplicates(["zone", "utc"])
    df.to_parquet(OUT, index=False)
    print(f"wrote {OUT} ({len(df)} rows)")


if __name__ == "__main__":
    main()
