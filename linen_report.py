#!/usr/bin/env python3
"""
Data for the "Linen vs Bolt of Linen" report.
  python3 linen_report.py OUT_DIR
Writes JSON {rows, meta} files. Prices are in copper. A Bolt of Linen Cloth is
made from 2 Linen Cloth (Classic recipe).
"""
import json, os, sqlite3, sys
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
LINEN, BOLT = 2589, 2996
NAMES = {LINEN: "Linen Cloth", BOLT: "Bolt of Linen Cloth"}

db = sqlite3.connect(os.path.join(HERE, "ah.db"))
p = pd.read_sql(f"SELECT * FROM prices WHERE house_id=113 AND item_id IN ({LINEN},{BOLT})", db)
vendor = dict(db.execute(f"SELECT id, sell_price FROM items WHERE id IN ({LINEN},{BOLT})").fetchall())
all_ts = pd.Series(sorted(r[0] for r in db.execute("SELECT DISTINCT ts FROM prices WHERE house_id=113")))
db.close()

# Sold counts after a collection gap (>90 min) lump several hours together: drop them.
gap_ts = set(all_ts[all_ts.diff() > 90 * 60])
p.loc[p.ts.isin(gap_ts), ["vanished_qty", "new_qty"]] = np.nan
p["t"] = pd.to_datetime(p.ts, unit="s", utc=True).dt.tz_convert("America/New_York")
p["key"] = p.item_id.map({LINEN: "linen", BOLT: "bolt"})

meta = [
    {"label": "linen_report.py", "value": open(__file__).read(), "type": "code", "lang": "python"},
    {"label": "Input", "value": "ah.db (hourly snapshots of the Horde Auction House, house 113)"},
]

def write(name, rows):
    def c(v):
        if hasattr(v, "item"): v = v.item()
        return None if isinstance(v, float) and np.isnan(v) else (round(v, 3) if isinstance(v, float) else v)
    rows = [{k: c(v) for k, v in r.items()} for r in rows]
    json.dump({"rows": rows, "meta": meta}, open(os.path.join(OUT, name + ".json"), "w"))
    print(name, len(rows))

# Daily: only full days (>=18 snapshots)
day = p.groupby([p.t.dt.date, "key"]).agg(mkt=("market_price", "median"), sold=("vanished_qty", "mean"),
                                          n=("ts", "nunique")).unstack("key")
day = day[(day[("n", "linen")] >= 18) & (day[("n", "bolt")] >= 18)]
write("daily", [{"day": str(d), "linen_c": r[("mkt", "linen")], "two_linen_c": 2 * r[("mkt", "linen")],
                 "bolt_c": r[("mkt", "bolt")], "linen_sold_hr": r[("sold", "linen")],
                 "bolt_sold_hr": r[("sold", "bolt")]} for d, r in day.iterrows()])

hr = p.groupby([p.t.dt.hour, "key"]).market_price.median().unstack("key")
write("hourly", [{"hour": int(h), "two_linen_c": 2 * r.linen, "bolt_c": r.bolt} for h, r in hr.iterrows()])

recent = p[p.t >= p.t.max() - pd.Timedelta(hours=72)]
rows = []
for iid in (LINEN, BOLT):
    s = recent[recent.item_id == iid]
    rows.append({"item": NAMES[iid], "market_c": s.market_price.median(), "cheapest_c": s.min_price.median(),
                 "listed": s.quantity.mean(), "sold_per_hr": s.vanished_qty.mean(), "vendor_c": vendor[iid]})
write("recent", rows)
write("coverage", [{"from": str(recent.t.min().strftime("%Y-%m-%d %H:%M")),
                    "to": str(recent.t.max().strftime("%Y-%m-%d %H:%M")),
                    "snapshots": int(recent.ts.nunique()), "all_snapshots": int(p.ts.nunique())}])
