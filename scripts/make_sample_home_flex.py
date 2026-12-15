"""Data prep (run offline). Writes data/sample_home_flex.csv: a SIMULATED sample home-flexibility program.

GENERATED data: MW of enrolled home load that can be turned down, by device x month x hour (EST hour-ending 1-24).
Assumptions (defensible, not measured):
- HVAC: biggest lever. Summer AC (Jun-Sep) peaks late afternoon (hr 15-20) when homes are occupied and hot, ~45 MW max in Jul/Aug.
  Winter heat pumps/resistance heat peak on cold mornings (hr 6-9) and evenings, ~22 MW max in Jan. Shoulder months small.
- EV chargers: plug in after work, so evening/overnight (hr 18-24) ~12 MW, little midday. ~10% higher in winter (battery conditioning).
- Water heaters: morning (hr 6-9) and evening (hr 18-21) draw, ~12 MW max, 20% higher in winter (colder inlet water).
- Best hour total ~70 MW (summer ~6-7pm), matching the brief's cap.
"""
import numpy as np, pandas as pd

def bump(h, center, width):
    return np.exp(-0.5 * ((h - center) / width) ** 2)

rows = []
for m in range(1, 13):
    summer = {6: 0.75, 7: 1.0, 8: 1.0, 9: 0.6}.get(m, 0.0)
    winter = {12: 0.8, 1: 1.0, 2: 0.85, 3: 0.35, 11: 0.35}.get(m, 0.0)
    for h in range(1, 25):
        hvac = 47 * summer * bump(h, 18, 2.6) + 22 * winter * (bump(h, 8, 1.6) + 0.6 * bump(h, 19, 2.0)) + 3
        ev = 12 * (1.1 if winter else 1.0) * (bump(h, 21, 2.2) + 0.4 * bump(h, 24, 1.5)) + 1
        wh = 10 * (1.2 if winter else 1.0) * (bump(h, 7.5, 1.3) + 0.9 * bump(h, 19.5, 1.5)) + 1.5
        rows.append(dict(month=m, hour=h, hvac_mw=round(hvac, 1), ev_mw=round(ev, 1), wh_mw=round(wh, 1)))
df = pd.DataFrame(rows)
df["total_mw"] = df[["hvac_mw", "ev_mw", "wh_mw"]].sum(axis=1).round(1)
from pathlib import Path
df.to_csv(Path(__file__).resolve().parent.parent / "data" / "sample_home_flex.csv", index=False)
print(df.loc[df.total_mw.idxmax()].to_dict())
print(df.pivot(index="hour", columns="month", values="total_mw").loc[[8, 14, 18, 21]].to_string())
