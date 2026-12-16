# Setting up a project: from "I have a site in X" to a project with every input sourced
1. Ask only for what's missing: a name, the place (city), the zone, the site size.
2. Zone: if the user attached a zone load file, follow the skill `data_parser` instead. Else fetch(kind='zones', value=<words from the place or utility>) and pick the EIA-930 code; if unsure, show the
   two or three closest and ask.
3. create_project. It fetches zone load and 51 years of temperature and assumes the case's inputs.
4. Then go through what's still assumed (project_info shows each input's source). For each, offer one of:
   the user's own number or a researched one (propose_change, with its source; they apply it), or keep the default.
   Start with the zone limit and the homes' share of zone energy: they move the answer most.
5. Home device data (an upload, or a partner's data such as Bidgely's): map_columns on the column names. Confirm
   matches with the user; for unmatched names propose a known device or a new one with a flexible share.
6. Finish with answer, and say which inputs are still defaults.
