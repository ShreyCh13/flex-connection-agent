---
name: refresh-data
description: Re-fetch the real data (zone load, temperature, prices) and confirm nothing moved unexpectedly. Use when the data is stale or a new month or year is available.
---

# Refresh the data

1. Record the state before: `.venv/bin/python -c "from flexconnect import table, answer; print(table.manifest()); print(answer.one_minute_answer()['range_across_weather_years'])"`.
2. Fetch: `scripts/fetch_eia.py` (needs an EIA key), `scripts/fetch_weather.py`, `scripts/fetch_prices.py`.
3. Compare with step 1: rows and date range per file, the 2025 peak (it sets the zone limit), filled hours, and the
   one-minute ranges. Report every difference. A changed peak moves the limit and every number after it: say so first.
4. Run `/check-data`, then the full tests (`.venv/bin/python evals.py`). Known-answer tests will fail if the data
   moved; update their expected values only after a person agrees the new data is right.
5. Note the fetch date in the commit message. `table.manifest()` shows it on the Data and checks page.
