# The case and its numbers: how the hourly table is built and what each number means
1. A project is a zone + a data center site. The site connects now on a flexible connection instead of waiting
   (default 4 years) for a grid upgrade.
2. Every hour: cut = zone load + site - zone limit (never more than the site). Homes can take part of the cut for up
   to `home_hours` a day (the hours with the most cut). The rest is covered by onsite backup if it is cheaper than
   pausing, up to the backup capacity, and pausing covers what's left.
3. The site's load always splits four ways: grid under the limit + grid room made by homes + backup + paused.
   Power from "room made by homes" is still grid power.
4. Weather years: each of 51 years of real weather (1975-2025) is replayed on today's grid. Zone load comes from a
   fit of load against temperature plus the latest year's hour-to-hour noise; the latest weather year is the real
   metered load. "Typical" = the middle year by hours cut. Always give a range, never one "likely" year.
5. Homes: home load by device (air conditioning, electric heating, water heaters, EV chargers, everything else),
   each with a flexible share 0-1. Enrolled homes are sized so the program's best hour equals `home_cap_mw`.
6. Money: pausing costs $600/MWh of margin, taken as margin AFTER paying for power, so it is also what each MWh run
   earns. NPV vs waiting = margin on MWh run - homes - backup, each wait year at that year's load, discounted.
   Waiting earns nothing. The power bill is shown for context only.
7. Weather events: heat wave / cold snap = 3+ days in a row past the hottest (coldest) 2.5% of days.
8. Stress tests go beyond the record: hotter or longer heat waves, more growth, a lower limit.
