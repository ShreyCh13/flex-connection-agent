# engine/ — the machinery: gets the data, stores it, calculates the numbers

No AI here. Plain code, so every number can be checked.

| File | What it does |
|---|---|
| `dictionary.py` | **The dictionary.** Every input, column, home device and headline number, defined once with its "?" text. Also matches other people's column names (`HVAC_Cooling_kW`) to the right device |
| `fetchers.py` | **Gets public data**: zone load (EIA-930), 51 years of weather, a city's location. Also reads uploaded files |
| `parser.py` | **Reads files dropped in the chat**: a table's profile, a document's text (PDF, Word, email); cleans a table into an hourly series (UTC, hour ending, MW) with checks. The analyst decides what a file is; this does the reading and the arithmetic |
| `projects.py` | **Makes and changes projects**: create, change, delete. Every change is range-checked and kept in a history for Undo; changes from the AI wait as proposals (apply / edit / discard) |
| `calculate.py` | **The calculator.** A project's data and inputs → its hourly table for 51 weather years → hours cut, cost, NPV, stress tests |
| `database.py` | **Reads and writes the database** (which lives in [`data/database/`](../data/database/)) |
