---
name: add-zone
description: Bring a new grid zone into the tool (load is already there; weather, the homes' share and a peak cross-check are not). Use when asked to analyse a site outside the Pepco zone, or to "add a zone".
---

# Add a zone

Hourly load for 83 zones ships in `data/zones_load_2022_2025.parquet`. A zone also needs weather, the homes' share
and, where one exists, the grid operator's own peak figures to check against. Do these in order and stop at any
step that fails.

1. **Confirm the zone code** exists: `.venv/bin/python -c "from flexconnect import data; print(data._zone_hours('PJM-DOM').shape)"`.
2. **Weather station.** Pick the airport station nearest the zone's load centre (NOAA ISD id). Add it to `STATIONS`
   and its coordinates to `COORDS` in `scripts/fetch_weather.py`, then run `.venv/bin/python scripts/fetch_weather.py`.
   Report how many hours came from the station and how many from ERA5.
3. **Homes' share.** From EIA-861 (Sales to Ultimate Customers), sum residential and total sales for **every** utility
   in the zone, not just the largest. Check the total: the zone's EIA-930 annual load should be 3-8% above the summed
   sales (line losses). A bigger gap means a utility is missing; that is how SMECO was found for the Pepco zone.
   Write the result in the same shape as `data/residential_share.json`.
4. **Peak cross-check.** If the grid operator publishes zonal load at its peak hours, add those hours to
   `data/reference.json` with the source link.
5. **Point the tool at the zone.** `flexconnect/table.py` has one constant, `ZONE`; `homes.RES_SHARE` and
   `checks.REFERENCE` read the two JSON files. Today the tool carries one zone at a time: say so, and make these
   keyed by zone if two zones are needed at once.
6. **Run `/check-data`.** Every data check must pass or be explained before any brief for the new zone is shown.
7. Update the README's data table and `docs/WALKTHROUGH.md`.
