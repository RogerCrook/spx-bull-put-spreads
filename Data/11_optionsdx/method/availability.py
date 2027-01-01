"""Count intraday and stock-close timestamps with finite 45-90 day put Greeks."""
from pathlib import Path
import sys
import pandas as pd
import numpy as np
tmp = Path(sys.argv[1])
ref = Path(__file__).resolve().parent
if not (ref/"sessions.csv").exists():
    ref = tmp/"method"
session = pd.read_csv(ref/"sessions.csv",dtype=str).set_index("date").close
rows = []
gaps = []
for path in sorted((tmp/"clean").glob("spx_????-??.csv")):
    m = path.stem[4:]
    times = set(pd.read_csv(path,usecols=["quote_datetime"]).quote_datetime)
    g = pd.read_csv(tmp/"greeks"/path.name,usecols=["quote_datetime","dte","option_type","delta"])
    kept = set(g.quote_datetime)
    assert kept <= times
    potential = (g.option_type=="P") & g.dte.between(45,90)
    band = set(g.loc[potential & np.isfinite(g.delta),"quote_datetime"])
    valid = set(g.loc[np.isfinite(g.delta),"quote_datetime"])
    # These are data availability counts. No trade rules are evaluated.
    for segment in ["intraday","stock_close","opening"]:
        all_slots = set()
        for d,end in session.items():
            if d.startswith(m):
                slots = pd.date_range(d+" 09:30",d+" "+end,freq="30min")
                if segment=="intraday":
                    all_slots.update(str(s) for s in slots[1:-1])
                elif segment=="stock_close":
                    all_slots.add(str(slots[-1]))
                else:
                    all_slots.add(str(slots[0]+pd.Timedelta(seconds=10)))
        clean = all_slots & times
        priced = all_slots & kept
        available = all_slots & valid
        puts = all_slots & band
        rows.append(dict(month=m,segment=segment,expected=len(all_slots),clean=len(clean),
                         with_forward=len(priced),with_any_finite_delta=len(available),
                         with_finite_45_90_put_delta=len(puts)))
        for t in sorted(clean-available):
            gaps.append(dict(quote_datetime=t,segment=segment,reason="no forward" if t not in kept else "no finite delta"))
inventory = pd.DataFrame(rows)
assert inventory.clean.sum()==10318
inventory.to_csv(tmp/"availability.csv",index=False)
pd.DataFrame(gaps).to_csv(tmp/"pricing_gaps.csv",index=False)
print(inventory.groupby([inventory.month.str[:4],"segment"]).sum(numeric_only=True).to_string())
print("Times without a usable delta after cleaning",len(gaps),gaps[:3])
