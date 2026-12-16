"""
dictionary.py - the semantic layer: every input, column, home device and headline number is defined once here, with the
words the app shows and the "?" text behind it. Pages, the engine, the agent and the evals all read from this file,
so a name means the same thing everywhere.

  INPUTS    what a project needs (site size, limit, costs...), with defaults and where each can come from
  DEVICES   home loads, each with a flexible share between 0 and 1 and the other names it goes by
  COLUMNS   the project's hourly table, in order: zone -> weather -> homes -> site -> costs
  METRICS   the headline numbers on cards and the project page
"""
import re

# name: (label, unit, default, help, ways to fill it)       default None = worked out from the data
INPUTS = {
    "dc_mw": ("Site size", "MW", 200, "The data center's load, flat around the clock.", "assume"),
    "headroom_mw": ("Limit below peak", "MW", 350, "The zone limit is set this far below the zone's peak in the "
                    "latest full year (the case: peak minus 350 MW).", "assume research"),
    "limit_mw": ("Zone limit", "MW", None, "The most the zone's grid can carry. Blank: latest-year peak minus the "
                 "'limit below peak'. A utility's own figure goes here.", "assume research"),
    "wait_years": ("Upgrade wait", "years", 4, "Years until the network upgrade gives a full connection.", "assume research"),
    "growth_pct": ("Zone load growth", "%/yr", 1.0, "How fast the zone's load grows during the wait. Cuts grow with it "
                   "because the limit stays put.", "assume research"),
    "res_share_pct": ("Homes' share of zone energy", "%", 35.0, "Residential sales as a share of all sales in the "
                      "zone over a year (EIA-861). Hour by hour it moves: homes are a bigger share on hot afternoons.",
                      "assume research upload"),
    "home_cap_mw": ("Home program at its best hour", "MW", 70, "The most the enrolled homes can turn down in any hour "
                    "(the case: about 70 MW). Sets how many homes are enrolled.", "assume research upload"),
    "home_hours": ("Home hours per day", "h", 4, "Homes can be called for at most this many hours a day. The operator "
                   "picks the hours with the most excess.", "assume"),
    "home_cost": ("Homes", "$/MWh", 150, "Paid per MWh the homes turn down.", "assume"),
    "backup_cost": ("Onsite backup", "$/MWh", 250, "Cost per MWh of running the site on its own generators.", "assume"),
    "backup_mw": ("Backup capacity", "MW", None, "How much the generators can carry. Blank: the whole site.", "assume"),
    "pause_cost": ("Pausing compute", "$/MWh", 600, "Margin lost per MWh of compute paused. Taken as margin AFTER "
                   "paying for power, so it is also what each MWh run earns.", "assume"),
    "grid_price": ("Average grid price", "$/MWh", 45, "Average wholesale power price. Hourly prices rise with zone "
                   "load. Context only: the power bill is the same whichever way a cut is covered.", "assume research upload"),
    "discount_rate_pct": ("Discount rate", "%", 8.0, "For the NPV. A placeholder: use the developer's own rate.", "assume"),
}
DEFAULTS = {k: v[2] for k, v in INPUTS.items()}

# The values each input may take. The zone limit is checked against the zone's own peak (projects.check_inputs).
RANGES = {"dc_mw": (1, 5000), "headroom_mw": (0, 5000), "wait_years": (0, 15), "growth_pct": (-5, 10),
          "res_share_pct": (1, 90), "home_cap_mw": (0, 5000), "home_hours": (0, 24), "home_cost": (0, 10000),
          "backup_cost": (0, 10000), "backup_mw": (0, 10000), "pause_cost": (0, 100000), "grid_price": (-100, 5000),
          "discount_rate_pct": (0, 30)}

# key: (label, flexible share 0-1, other names it may arrive under, help)
DEVICES = {
    "cooling": ("Air conditioning", 0.30, ("ac", "a c", "air conditioning", "air conditioner", "cooling", "central air"),
                "Thermostats can be nudged up a few degrees: about 30% of the load for a few hours."),
    "heating": ("Electric heating", 0.20, ("heating", "electric heat", "space heat", "resistance heat", "furnace"),
                "Heat pumps and resistance heat can ease off a little: about 20%."),
    "water": ("Water heaters", 1.00, ("water heater", "water heating", "hot water", "dhw", "wh"),
              "A full tank keeps the water hot, so heating can wait a few hours: all of it."),
    "ev": ("EV chargers", 1.00, ("ev", "evs", "electric vehicle", "charging", "charger", "vehicle"),
           "Charging can move to later in the night: all of it."),
    "other": ("Everything else", 0.00, ("other", "lighting", "appliance", "appliances", "plug", "misc", "cooking",
                                        "electronics", "rest"),
              "Lights, cooking, electronics: not flexible."),
}

# key: (label, unit, help) - the project's hourly table, in reading order
COLUMNS = {
    "time": ("Hour", "", "Hour ending, local standard time, on the latest year's calendar."),
    "weather_year": ("Weather year", "", "Whose weather this hour is replayed with. Each of 51 years of real weather "
                     "(1975-2025) is run on today's grid."),
    "zone_mw": ("Zone load", "MW", "Load in the zone. The latest year is the real metered load; other weather years "
                "come from a fit of load against temperature plus the latest year's hour-to-hour noise."),
    "temp_f": ("Temperature", "°F", "Hourly air temperature (ERA5 reanalysis via Open-Meteo)."),
    "event": ("Weather event", "", "'heat wave' or 'cold snap': 3+ days in a row hotter (colder) than all but the "
              "hottest (coldest) 2.5% of days in 51 years."),
    "res_pct": ("Homes' share of zone load", "%", "Home load as a share of the zone in this hour."),
    # res_<device>_mw columns go here, one per device
    "flex_mw": ("Homes can turn down", "MW", "Enrolled homes' flexible load this hour: each device's load times its "
                "flexible share, for the enrolled homes."),
    "dc_mw": ("Site load", "MW", "What the data center wants to use."),
    "limit_mw": ("Zone limit", "MW", "Zone load plus the site must stay at or under this."),
    "cut_mw": ("Cut", "MW", "How far zone load plus the site would go over the limit (never more than the site)."),
    "grid_fits_mw": ("Grid, under the limit", "MW", "Site load the grid carries without going over the limit."),
    "grid_homes_mw": ("Grid, room made by homes", "MW", "Still grid power: room the homes freed by turning down."),
    "backup_mw": ("Backup", "MW", "Site load carried by onsite generators."),
    "paused_mw": ("Paused", "MW", "Compute paused. The four 'site' parts always add up to the site load."),
    "grid_price": ("Grid price", "$/MWh", "Hourly wholesale price, rising with zone load. Context only."),
    "cost_homes": ("Homes cost", "$", "Turn-down paid to homes."),
    "cost_backup": ("Backup cost", "$", "Fuel and running cost of the generators."),
    "cost_paused": ("Paused cost", "$", "Margin lost on paused compute."),
    "grid_bill": ("Power bill", "$", "What the site pays for grid power. The same whichever way a cut is covered."),
}
SITE_PARTS = ["grid_fits_mw", "grid_homes_mw", "backup_mw", "paused_mw"]
COSTS = ["cost_homes", "cost_backup", "cost_paused"]

# key: (label, help) - headline numbers. "Typical" = the median of the 51 weather years.
METRICS = {
    "cut_hours": ("Hours cut", "Hours in a year when zone load plus the site would go over the limit. Typical = the "
                  "middle of 51 weather years; the range runs from the mildest to the worst."),
    "cut_mwh": ("Energy cut", "MWh the site must give up from the grid in a year."),
    "homes_mwh": ("Homes cover", "MWh of the cut that enrolled homes take by turning down."),
    "left_mwh": ("Left for the site", "MWh still to cover after the homes: backup or pausing."),
    "cover": ("Cheapest cover", "Backup at its cost per MWh if cheaper than pausing, up to its capacity; pausing for "
              "the rest."),
    "cost_year": ("Cost per year", "Homes + backup + pausing in the first year. Excludes the normal power bill."),
    "npv": ("NPV vs waiting", "Margin earned by running during the wait, minus the cost of covering cuts, discounted. "
            "Waiting earns nothing until the upgrade, so this is the value of connecting now. Load grows each year."),
    "event_share": ("Cuts in weather events", "Share of cut hours inside heat waves or cold snaps."),
}


def device_label(key):
    return DEVICES[key][0] if key in DEVICES else key.replace("_", " ").capitalize()


def column_help(col):
    if col.startswith("res_") and col.endswith("_mw"):
        d = col[4:-3]
        return device_label(d) + " (MW)", (DEVICES.get(d, (None, None, None, "An uploaded home load."))[3])
    label, unit, text = COLUMNS.get(col, (col, "", ""))
    return label + (f" ({unit})" if unit else ""), text


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def match_device(name):
    """An uploaded column name -> a known device, or None. The longest other-name found in it wins, so 'hvac_cooling_kw'
    is air conditioning and 'heat pump water heater' is a water heater."""
    n = f" {_norm(name)} "
    hits = [(len(a), key) for key, d in DEVICES.items() for a in (key, _norm(d[0]), *d[2]) if f" {a} " in n]
    return max(hits)[1] if hits else None
