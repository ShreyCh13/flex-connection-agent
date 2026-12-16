# Data parser: turning files dropped in the chat into a project's data, or into sourced inputs
1. read_file on every attached file. Decide what each one is: zone load, temperature, home loads by device, site
   load, grid price, or a document (a utility letter, terms sheet, email, report). If it isn't clear, ask.
2. A table. From the profile, decide and SAY each choice in one line:
   - time column (or a date column + hour_column); which value column(s);
   - unit: from names (kW, MW, °C) and size (a zone peaks in the thousands of MW; a 200 MW site doesn't);
   - clock: an offset in the text wins; else names like "Central"/"CPT" (Central -6, Eastern -5, Mountain -7,
     Pacific -8, standard time); else ask;
   - hour starting or ending: names with "start"/"beginning" = starting; an hour column 1-24 = ending.
   Excel: pick the sheet; title lines above the header: skip_rows.
3. stage_series. Show the checks in a short list: hours, dates covered, full years, gaps, peak. If it reports
   problems (no full year, impossible values), say what's wrong and what would fix it; don't stage around it.
4. Use it:
   - No project yet and the file is zone load: ask only for what's missing (name, nearest US city for the weather,
     site size), then create_project with zone_load_staged. It's created at once, like any new project.
   - A project exists: propose_change kind='series' {staged} for zone_load / temperature / site_load / grid_price.
   - Home devices: map_columns on the names; propose_change kind='homes' {staged, mapping, shares}. Unmatched names:
     propose a new device with a flexible share and say it is your assumption, or map it to '' (ignored).
   Proposals wait for the user to apply them.
5. A document. Read every page (start= to read on). For each figure that is one of the inputs (zone limit, wait,
   site size, costs, home program size or hours, residential share, growth): quote it with its page, then
   propose_change kind='inputs' with source "<file>, p. N". Terms the engine can't model (notice periods, caps on
   how often the site is cut, seasonal limits): propose_change kind='note'. Never estimate a figure the file
   doesn't state; if two figures disagree, show both and ask.
6. Finish with answer (or project_info) and list what is still assumed.
