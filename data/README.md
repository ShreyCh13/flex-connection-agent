# data/ — data only, no code

| Folder | What's in it |
|---|---|
| [`database/`](database/) | **The database**: every project, its uploaded files, chats, thumbs up/down, logs and lessons |
| [`reference/`](reference/) | Public datasets the app starts from: hourly zone load for 83 zones (EIA-930), daily power prices, 51 years of hourly weather for the sample sites. Also the two scripts that built them |
| [`samples/`](samples/) | Files you can upload to try the app: a messy real zone-load file (Dallas, in kW) and a simulated home-device file with odd column names. `samples/demo/` holds files to drop in the chat: real Dominion 2025 load in a messy Excel, a utility offer email (fictional, written for the demo) and a zone-load file covering only 3 months, which the app should refuse |
