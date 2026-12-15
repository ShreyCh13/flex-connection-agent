"""
inputs.py - every input the analysis uses: its group, a good default, where that default comes from, and why.

Inputs are grouped the way a developer thinks about a deal (Site, Grid offer, Backup and permit, Home program,
Costs, Decision, Modelling). In each group, Basic inputs are the few to confirm first; Advanced ones have defaults
that are fine to start with. Every resolved value carries a source tag:
  "you"               set by the developer (in the app, or by telling the analyst)
  "found by analyst"  the analyst found it (e.g. on the web) and the developer approved it; the note holds the link
  "what-if"           changed for one question or a preview only, not saved
  "zone data"         derived from the zone's real load (e.g. the default limit)
  "default"           a starting assumption, to be replaced when better information exists
"""
from dataclasses import dataclass

from . import data

GROUPS = ["Site", "Grid offer", "Backup and permit", "Home program", "Costs", "Decision", "Modelling"]


@dataclass(frozen=True)
class Input:
    name: str
    group: str
    label: str
    level: str          # "basic" or "advanced"
    default: object     # a value, or None when a rule below supplies it
    unit: str
    why: str
    lo: float = None
    hi: float = None
    choices: tuple = None


INPUTS = [
    # Site
    Input("dc_mw", "Site", "Data center size", "basic", 200, "MW", "Flat load around the clock; AI and cloud sites run close to flat.", 1, 5000),
    # Grid offer
    Input("limit_mw", "Grid offer", "Zone limit", "basic", None, "MW",
          "Use the figure in the utility's offer. Until then: the zone's 2025 peak minus the headroom (advanced).", 100, 100000),
    Input("wait_years", "Grid offer", "Upgrade wait", "basic", 4, "years", "How long the full connection would take.", 1, 10),
    Input("headroom_mw", "Grid offer", "Headroom for the default limit", "advanced", 350, "MW", "Used only when no zone limit is given.", -5000, 20000),
    # Backup and permit
    Input("permit_hours", "Backup and permit", "Backup permit line", "basic", 50, "h/yr",
          "Hours a year the air permit lets backup run for this. 50 is a placeholder: confirm with your permit "
          "(EPA allows emergency engines up to 100 h/yr in total). Hours past the line are covered by pausing compute.", 0, 8760),
    Input("backup_mw", "Backup and permit", "Backup capacity", "advanced", None, "MW", "Default: the full site, as most data centers carry.", 0, 5000),
    # Home program
    Input("home_flex_peak_mw", "Home program", "Home flex at its best hour", "basic", None, "MW",
          "Default: the sample program (66 MW in a 6.1 GW zone) scaled to this zone. Replace with the program's enrolled MW, "
          "or upload its profile.", 0, 5000),
    Input("home_hours_per_day", "Home program", "Home hours per day", "advanced", 4, "h", "Most a home program can be called each day.", 0, 24),
    Input("homes_rule", "Home program", "How home MW count", "advanced", "brief", "",
          "brief: every home MW is one MW the site does not cut. physical: when the zone alone is over the limit, homes "
          "cannot reduce the site's cut.", choices=("brief", "physical")),
    # Costs
    Input("pause_cost", "Costs", "Pausing compute", "basic", 600, "$/MWh", "Margin lost per MWh not run. Also prices the cost of waiting.", 0, 10000),
    Input("backup_cost", "Costs", "Onsite backup", "basic", 250, "$/MWh", "Fuel and running cost of onsite generation.", 0, 10000),
    Input("home_cost", "Costs", "Home turn-down", "advanced", 150, "$/MWh", "What the home program charges per MWh turned down.", 0, 10000),
    # Decision
    Input("energy_floor_pct", "Decision", "Least grid energy the site accepts", "advanced", 99.0, "%",
          "If the worst year leaves the site less of its energy from the grid than this, the offer doesn't work as is. "
          "99% follows research that frames flexible load as up to about 1% curtailment.", 50, 100),
    # Modelling
    Input("growth_pct", "Modelling", "Zone load growth", "advanced", 0.0, "%/yr", "Load growth in the zone while the upgrade is built.", -5, 15),
    Input("fcst_mape_pct", "Modelling", "Forecast error when calling homes", "advanced", 0.0, "%",
          "0 = homes scheduled knowing the day's load. About 3% = a typical day-ahead miss.", 0, 15),
    Input("weather_years", "Modelling", "Weather years", "advanced", list(data.YEARS), "",
          "Real years of zone load used as weather cases; more years = a better read on a bad year."),
]
BY_NAME = {i.name: i for i in INPUTS}


def validate(name, value):
    """Return an error message, or None if the value is allowed. None clears an input back to its default."""
    spec = BY_NAME.get(name)
    if spec is None:
        return f"unknown input '{name}'. Inputs: {sorted(BY_NAME)}"
    if value is None:
        return None
    if spec.choices:
        return None if value in spec.choices else f"{name} must be one of {list(spec.choices)}"
    if name == "weather_years":
        ok = isinstance(value, list) and value and all(y in data.YEARS for y in value)
        return None if ok else f"weather_years must be a non-empty subset of {list(data.YEARS)}"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"{name} must be a number"
    if not spec.lo <= value <= spec.hi:
        return f"{name}={value} is outside {spec.lo}..{spec.hi} {spec.unit}"
    return None


def resolve(zone, saved=None, what_if=None):
    """Full parameter set for one site, plus where each value came from.
    saved: {name: {"value", "note"}} from the site profile. what_if: {name: value} for one question only."""
    saved, what_if = saved or {}, what_if or {}
    for name, value in what_if.items():
        err = validate(name, value)
        if err:
            raise ValueError(err)
    params, found = {}, {}
    ruled = ("limit_mw", "home_flex_peak_mw", "backup_mw")          # defaults that depend on other inputs
    for spec in [s for s in INPUTS if s.name not in ruled] + [BY_NAME[n] for n in ruled]:
        if spec.name in what_if and what_if[spec.name] is not None:
            value, source, note = what_if[spec.name], "what-if", ""
        elif spec.name in saved and saved[spec.name].get("value") is not None:
            entry = saved[spec.name]
            value, note = entry["value"], entry.get("note", "")
            source = "found by analyst" if entry.get("by") == "analyst" else "you"
        else:
            value, note = _default(spec.name, zone, params), ""
            source = "zone data" if spec.name in ("limit_mw", "home_flex_peak_mw") else "default"
        params[spec.name] = value
        found[spec.name] = (value, source, note)
    prov = [{"input": s.name, "label": s.label, "value": found[s.name][0], "unit": s.unit, "source": found[s.name][1],
             "group": s.group, "level": s.level, "why": s.why, **({"note": found[s.name][2]} if found[s.name][2] else {})} for s in INPUTS]
    params["zone"] = zone
    return params, prov


def _default(name, zone, params):
    if name == "limit_mw":
        return round(data.zone_peak(zone) - params["headroom_mw"])
    if name == "home_flex_peak_mw":
        return round(data.sample_flex_share() * data.zone_peak(zone), 1)
    if name == "backup_mw":
        return params["dc_mw"]
    return BY_NAME[name].default
