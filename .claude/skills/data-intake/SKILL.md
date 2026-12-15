---
name: data-intake
description: Check a file or a connector feed a developer wants to use in place of a default (for example a home flexibility program's own data) before it is used. Use for any uploaded or connected data.
---

# Take in someone's data

A user's data replaces a default only after it passes, and the input keeps its source ("from you" or "from a
connected source") with a note.

1. **Home program profile** (MW each device type can turn down). Expected: one row per month (1-12) and hour ending
   (1-24), columns `month, hour, hvac_mw, wh_mw, ev_mw`, 288 rows, no blanks, no negatives. Validate with
   `flexconnect.homes.read_profile(path)`; it lists every problem and returns a summary (best hour, average, share by
   device).
2. **Ask about what the file cannot tell you:** time zone and whether hours are hour-ending; whether MW are what can
   be turned down or the device's whole load; how many hours a day and events a season the program allows.
3. **Never fix silently.** If rows are missing or units look wrong, say so and stop. Do not interpolate a user's data.
4. **Show the effect before it is accepted:** `answer.rerun({"home_profile": path})` gives what homes cover before and
   after, per weather year.
5. Over MCP the same profile comes from `flexconnect.connectors.home_profile_csv(program_id)` and goes through the
   same validation.
