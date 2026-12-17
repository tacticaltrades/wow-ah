#!/usr/bin/env python3
"""
Writes the dashboard's data files from analyze.py's results.
  python3 export_dashboard.py OUT_DIR
Each file is JSON {rows, meta}; meta carries this script and analyze.py so the
numbers can be checked and re-made.
"""
import contextlib, io, json, math, os, re, runpy, sys
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
out_dir = sys.argv[1]
os.makedirs(out_dir, exist_ok=True)
with contextlib.redirect_stdout(io.StringIO()):
    g = runpy.run_path(os.path.join(HERE, "analyze.py"), run_name="analysis")

meta = [
    {"label": "export_dashboard.py", "value": open(__file__).read(), "type": "code", "lang": "python"},
    {"label": "analyze.py", "value": open(os.path.join(HERE, "analyze.py")).read(), "type": "code", "lang": "python"},
    {"label": "professions.py", "value": open(os.path.join(HERE, "professions.py")).read(), "type": "code", "lang": "python"},
    {"label": "Input", "value": "ah.db (hourly snapshots of the Horde Auction House, house 113)"},
]

def clean(v):
    if isinstance(v, float):
        return None if math.isnan(v) else round(v, 4)
    if hasattr(v, "item"):
        return clean(v.item())
    return v

UNNAMED = re.compile(r"^item \d+$")

def write(name, rows):
    # Items no database has a name for yet ("item 287013") are useless to readers: leave them out.
    rows = [r for r in rows if not any(isinstance(r.get(k), str) and UNNAMED.match(r[k])
                                       for k in ("item", "product"))]
    rows = [{k: clean(v) for k, v in r.items()} for r in rows]
    with open(os.path.join(out_dir, name + ".json"), "w") as f:
        json.dump({"rows": rows, "meta": meta}, f)
    print(name, len(rows))

p, n_snap = g["p"], g["n_snap"]
write("summary", [{
    "snapshots": int(n_snap),
    "first": str(p.t.min().strftime("%Y-%m-%d %H:%M")),
    "last": str(p.t.max().strftime("%Y-%m-%d %H:%M")),
    "items_tracked": int(p.item_id.nunique()),
    "liquid_items": int(len(g["liquid"])),
}])

hod = g["hod"]
write("hourly", [{
    "hour": int(h),
    "price_pct": float(r["price_%"]),
    "demand_pct": float((r.demand_idx - 1) * 100),
    "supply_pct": float((r.supply - 1) * 100),
    "new_listings_pct": float((r.new_idx - 1) * 100),
} for h, r in hod.iterrows()])

ci = g["cls_idx"]
write("category_index", [dict({"day": str(d)}, **{c: float(ci.loc[d, c] * 100) for c in ci.columns})
                         for d in ci.index])

d2 = g["d2"].join(g["daily"][["van_gold_per_hr", "snaps"]])
d2 = d2[d2.snaps >= 18]   # drop days missing more than 6 hours of usable snapshots
write("daily_market", [{"day": str(d), "avg_listings": float(r.avg_listings),
                        "listed_value_k": float(r.avg_value_k), "traded_gold_per_hr": float(r.van_gold_per_hr)}
                       for d, r in d2.iterrows()])

# Biggest price moves per period: each deep-market item's median price over the last 24 hours vs
# the 24 hours that ended 1/7/30/91/365 days earlier. A period whose earlier window has fewer than
# 12 hourly snapshots (not enough history yet) writes no rows; the page says when it will fill in.
PERIODS = [("daily", 1), ("weekly", 7), ("monthly", 30), ("quarterly", 91), ("yearly", 365)]
C, liq_all = g["C"], g["liq"]
t_last = C.t.max()
def window(end):
    w = C[(C.t > end - pd.Timedelta(hours=24)) & (C.t <= end)]
    return w.groupby("item_id").market_price.median(), w.t.nunique()
now_px, _ = window(t_last)
mv = []
for period, n_days in PERIODS:
    was_end = t_last - pd.Timedelta(days=n_days)
    was_px, n_snaps = window(was_end)
    if n_snaps < 12:
        continue
    df = pd.DataFrame({"early": was_px, "late": now_px}).dropna()
    df = df[df.early >= 0.5]   # ignore sub-50s items for % moves
    df["chg"] = (df.late / df.early - 1) * 100
    df = df.join(liq_all[["name", "cls", "van_per_hr"]])
    df = df[df["name"].notna() & ~df["name"].astype(str).str.match(r"^item \d+$")]
    # 60 each way, so the page's "hide slow sellers" filter still leaves a full list
    for direction, part in (("riser", df[df.chg > 0].sort_values("chg", ascending=False).head(60)),
                            ("faller", df[df.chg < 0].sort_values("chg").head(60))):
        for iid, r in part.iterrows():
            mv.append({"key": f"{period}:{r['name']}", "period": period, "item": r["name"], "category": r.cls,
                       "direction": direction, "since": was_end.strftime("%Y-%m-%d %H:%M"),
                       "early_g": float(r.early), "late_g": float(r.late), "change_pct": float(r.chg),
                       "vanished_per_hr": float(r.van_per_hr)})
write("movers", mv)

def sellers(df):
    return [{"item": r["name"], "category": r.cls, "price_g": float(r.med_price), "listed": float(r.avg_qty),
             "vanished_per_hr": float(r.van_per_hr), "turnover_pct_hr": float(r["turnover_%/hr"]),
             "gold_per_day": float(r.gold_per_day)} for _, r in df.iterrows()]
# Lists below keep more rows than the page shows, so its "hide slow sellers" filter still leaves a full list.
write("fast_gold", sellers(g["fs"].sort_values("gold_per_day", ascending=False).head(150)))
write("fast_turnover", sellers(g["fs2"].sort_values("turnover_%/hr", ascending=False).head(150)))

# (The hand-picked "Crafting margins" list was dropped: "arbitrage" below covers every recipe.)

# ---------- new sections: flips, alerts, swings, item history ----------
asof = str(g["clean"].t.max().strftime("%Y-%m-%d %H:%M"))
byh = g["byh"]   # each item's mean (log) price by hour of day vs its 24h median
def hour_of(iid, fn):
    return int(fn(byh.loc[iid])) if iid in byh.index and byh.loc[iid].notna().any() else None
write("underpriced", [{"item": r["name"], "category": r.cls, "usual_g": float(r.usual),
                       "typical_discount_pct": float(r.typical_discount_pct), "per_day": float(r.per_day),
                       "cheap_hour": int(r.usual_hour), "profit_each_g": float(r.profit_each),
                       "profit_per_day_g": float(r.profit_per_day), "sell_hour": hour_of(iid, lambda s: s.idxmax()),
                       "sold_per_hr": float(r.van_per_hr)}
                      for iid, r in g["underpriced"][~g["underpriced"].name.str.match(r"^item \d+$")].head(200).iterrows()])

al = g["alerts"]
al = pd.concat([al.sort_values("change_pct").head(60), al.sort_values("change_pct", ascending=False).head(60)])
al = al[~al.index.duplicated()]
write("alerts", [{"item": r["name"], "category": r.cls, "usual_g": float(r.usual), "now_g": float(r.now),
                  "change_pct": float(r.change_pct), "direction": "up" if r.change_pct > 0 else "down",
                  "sold_per_hr": float(r.van_per_hr), "as_of": asof} for _, r in al.iterrows()])

write("swings", [{"item": r["name"], "category": r.cls, "price_g": float(r.med_price),
                  "swing_pct": float(r.swing_pct), "cheapest_hour": int(r.cheap_hour),
                  "dearest_hour": int(r.dear_hour), "sold_per_hr": float(r.van_per_hr)}
                 for _, r in g["vt"].sort_values("swing_pct", ascending=False).head(150).iterrows()])

# Best time to sell: every liquid item's price by hour of day, vs its own 25h rolling median.
# The pattern is checked by splitting the days in two (odd/even dates) and correlating the
# two 24-hour profiles: a pattern that repeats in both halves is real, one that doesn't is noise.
LL = g["L"].dropna(subset=["rel"]).copy()
byh_all = LL.groupby(["item_id", "hour"]).lrel.mean().unstack().reindex(columns=range(24))
LL["half"] = pd.to_datetime(LL.day).map(lambda d: d.toordinal() % 2)
halves = LL.groupby(["item_id", "half", "hour"]).lrel.mean().unstack().reindex(columns=range(24))
liq = g["liq"]
st = []
for iid, prof in byh_all.iterrows():
    if prof.notna().sum() < 20 or iid not in liq.index:
        continue
    try:
        a, b = halves.loc[(iid, 0)], halves.loc[(iid, 1)]
        ok = a.notna() & b.notna()
        r = float(np.corrcoef(a[ok], b[ok])[0, 1]) if ok.sum() >= 12 and a[ok].std() > 0 and b[ok].std() > 0 else np.nan
    except KeyError:
        r = np.nan
    best, worst = int(prof.idxmax()), int(prof.idxmin())
    gain = (math.exp(prof.max() - prof.min()) - 1) * 100
    pattern = ("Any time" if gain < 3 else "Reliable" if r >= 0.5 else "Loose" if r >= 0.2 else "No clear pattern")
    l = liq.loc[iid]
    row = {"item": l["name"], "category": l.cls, "price_g": float(l.med_price), "sold_per_hr": float(l.van_per_hr),
           "best_hour": best, "worst_hour": worst, "gain_pct": round(gain, 1),
           "best_vs_avg_pct": round((math.exp(prof.max()) - 1) * 100, 1), "pattern": pattern,
           "consistency": None if np.isnan(r) else round(r, 2)}
    for h in range(24):
        row[f"h{h}"] = None if pd.isna(prof[h]) else round((math.exp(prof[h]) - 1) * 100, 1)
    st.append(row)
st.sort(key=lambda r: -(r["price_g"] * r["sold_per_hr"]))
seen_names = set()
st = [r for r in st if not (r["item"] in seen_names or seen_names.add(r["item"]))]   # item is the row key
write("sell_timing", st)

h = g["hist"].sort_values(["name", "bucket"])
write("item_history", [{"item": r["name"], "time": r.bucket.strftime("%Y-%m-%dT%H:%M"),
                        "price_g": float(r.price), "listed": float(r.listed)} for _, r in h.iterrows()])

# ---------- profession advisor ----------
sys.path.insert(0, HERE)
from professions import build
raw, crafts, uses, patterns = build(g)
def top(df, by, n, asc=False):
    return df.sort_values(by, ascending=asc).groupby("profession", group_keys=False).head(n)
write("prof_raw", [{"profession": r.profession, "item": r["item"], "price_g": float(r.price_g),
                    "sold_per_hr": float(r.sold_per_hr), "gold_per_day": float(r.gold_per_day),
                    "change_7d_pct": None if pd.isna(r.change_7d_pct) else float(r.change_7d_pct)}
                   for _, r in top(raw, "gold_per_day", 60).iterrows()])
ok = crafts[(crafts.sold_per_hr >= 0.5)]
write("prof_crafts", [{"profession": r.profession, "recipe": r.recipe, "product": r["product"], "makes": float(r.makes),
                       "materials": r.materials, "mat_list": r.mat_list, "cost_g": float(r.cost_g), "sell_g": float(r.sell_g),
                       "profit_g": float(r.profit_g), "margin_pct": float(r.margin_pct), "sold_per_hr": float(r.sold_per_hr)}
                      for _, r in top(ok, "profit_g", 80).iterrows()])
uses_rows = uses[uses.raw_profession.notna()] if not uses.empty else uses
write("prof_uses", [{"item": r["item"], "raw_profession": r.raw_profession, "use_profession": r.use_profession,
                     "recipe": r.recipe, "raw_net_g": float(r.raw_price_g) * 0.95,
                     "per_unit_crafted_g": float(r.per_unit_crafted_g), "best": r.best,
                     "product_sold_per_hr": float(r.product_sold_per_hr)} for _, r in uses_rows.iterrows()])
pp = patterns[patterns.product_sold_per_hr >= 0.5].copy()
write("prof_patterns", [{"profession": r.profession, "pattern": r.pattern, "price_g": float(r.price_g),
                         "sold_per_hr": float(r.sold_per_hr), "craft_profit_g": float(r.craft_profit_g),
                         "product_sold_per_hr": float(r.product_sold_per_hr),
                         "crafts_to_pay_back": None if pd.isna(r.crafts_to_pay_back) else float(r.crafts_to_pay_back)}
                        for _, r in top(pp, "craft_profit_g", 60).iterrows()])

# Buy, craft, sell: every recipe's profit or loss when all its materials are bought (AH median over
# 72 hours, or the vendor price for vendor-only materials) and its product sold after the 5% AH cut.
COOLDOWNS = {"Mooncloth", "Refined Deeprock Salt (Salt Shaker)"}
# Crafts that lose money are kept too (the page hides them unless asked), so it can say what not to craft.
arb = crafts[crafts.sold_per_hr >= 0.5].sort_values("profit_g", ascending=False)
write("arbitrage", [{"key": f"{r.profession}:{r.recipe}:{r['product']}", "profession": r.profession, "recipe": r.recipe,
                     "product": r["product"], "makes": float(r.makes), "materials": r.materials, "mat_list": r.mat_list,
                     "cost_g": float(r.cost_g), "sell_g": float(r.sell_g), "cut_g": float(r.sell_g) * 0.05,
                     "profit_g": float(r.profit_g), "margin_pct": float(r.margin_pct), "sold_per_hr": float(r.sold_per_hr),
                     "vendor_mats": sum(1 for m in r.mat_list if m["from"] == "vendor"),
                     # crafts on a shared cooldown (days between crafts), so the profit is per cooldown, not per hour
                     "cooldown": bool(str(r.recipe).startswith("Transmute") or r.recipe in COOLDOWNS)}
                    for _, r in arb.iterrows()])

# Item details for the hover cards: every named item traded in the last 7 days.
cl, items = g["clean"], g["items"]
t1 = cl.t.max()
wk = cl[cl.t >= t1 - pd.Timedelta(days=7)]
prev_wk = cl[(cl.t < t1 - pd.Timedelta(days=7)) & (cl.t >= t1 - pd.Timedelta(days=14))]
r72 = cl[cl.t >= t1 - pd.Timedelta(hours=72)]
last = cl[cl.t == t1].set_index("item_id")
info = pd.DataFrame({"price_g": r72.groupby("item_id").market_price.median(),
                     "sold_per_hr": wk.groupby("item_id").vanished_qty.mean(),
                     "listed": wk.groupby("item_id").quantity.mean(),
                     "wk_px": wk.groupby("item_id").market_price.median(),
                     "prev_px": prev_wk.groupby("item_id").market_price.median()})
info = info[info.price_g.notna()].join(items[["name", "quality", "item_class", "item_subclass", "level", "required_level", "sell_price"]])
info = info[info["name"].notna()]
spark = cl[cl.t >= t1 - pd.Timedelta(days=14)].groupby(["item_id", "day"]).market_price.median().unstack()
hours = {r["item"]: r for r in st}
rows = []
for iid, r in info.iterrows():
    h = hours.get(r["name"])
    sp = spark.loc[iid].dropna() if iid in spark.index else pd.Series(dtype=float)
    rows.append({"item": r["name"], "quality": r.quality, "class": r.item_class, "subclass": r.item_subclass,
                 "level": None if pd.isna(r.level) else int(r.level),
                 "req_level": None if pd.isna(r.required_level) or not r.required_level else int(r.required_level),
                 "vendor_g": None if pd.isna(r.sell_price) or not r.sell_price else float(r.sell_price) / 10000,
                 "price_g": float(r.price_g), "now_min_g": float(last.min_price.get(iid)) if iid in last.index and pd.notna(last.min_price.get(iid)) else None,
                 "sold_per_hr": float(r.sold_per_hr) if pd.notna(r.sold_per_hr) else None,
                 "listed": float(r.listed) if pd.notna(r.listed) else None,
                 "change_7d_pct": float((r.wk_px / r.prev_px - 1) * 100) if pd.notna(r.prev_px) and r.prev_px > 0 else None,
                 "buy_hour": h["worst_hour"] if h else None, "sell_hour": h["best_hour"] if h else None,
                 "pattern": h["pattern"] if h else None,
                 "spark": [round(float(v), 4) for v in sp.values]})
seen_names = set()
rows = [r for r in sorted(rows, key=lambda r: -((r["sold_per_hr"] or 0) * r["price_g"]))
        if not (r["item"] in seen_names or seen_names.add(r["item"]))]
write("item_info", rows)

# Classes page: armor and weapons listed in the last 7 days, with slot and stats from item_details
# (fill_item_details.py). Gear sells slowly, so price is the 7-day median and "now" the latest listing.
import sqlite3
_db = sqlite3.connect(os.path.join(HERE, "ah.db"))
try:
    det = pd.read_sql("SELECT * FROM item_details", _db).set_index("id")
except Exception:
    det = pd.DataFrame()
_db.close()
# Misc armor (rings, necks, trinkets, held items) stays; cosmetics, fishing poles and misc weapons go.
gear = items[items.item_class.isin(["Armor", "Weapon"]) & items["name"].notna()
             & ~items.item_subclass.isin(["Cosmetic", "Fishing Pole"])
             & ~((items.item_class == "Weapon") & (items.item_subclass == "Miscellaneous"))]
gear = gear[gear.index.isin(wk.item_id.unique())]
gw = wk[wk.item_id.isin(gear.index)].groupby("item_id")
gstats = pd.DataFrame({"price_g": gw.market_price.median(), "listed": gw.quantity.mean(),
                       "sold_per_day": gw.vanished_qty.mean() * 24})
NUM = ["armor", "dps", "speed", "str", "agi", "sta", "int", "spi", "sp", "heal", "ap", "rap", "crit", "hit",
       "scrit", "shit", "mp5", "def", "dodge", "parry", "block"]
num = lambda v: None if v is None or pd.isna(v) else float(v)
grows = []
for iid, r in gear.iterrows():
    s = gstats.loc[iid]
    d = det.loc[iid] if len(det) and iid in det.index else None
    row = {"item": r["name"], "quality": r.quality, "class": r.item_class, "type": r.item_subclass,
           "level": None if pd.isna(r.level) else int(r.level),
           "req_level": None if pd.isna(r.required_level) else int(r.required_level),
           "price_g": num(s.price_g), "now_min_g": num(last.min_price.get(iid)) if iid in last.index else None,
           "listed_now": int(last.quantity.get(iid)) if iid in last.index and pd.notna(last.quantity.get(iid)) else 0,
           "listed": num(s.listed), "sold_per_day": num(s.sold_per_day),
           "vendor_g": num(r.sell_price) / 10000 if num(r.sell_price) else None,
           "inv_type": None, "slot": None, "stats": None, "equip": None, "classes": None, "binding": None, "has_details": False}
    if d is not None and d.fetched:
        row.update({k: d[k] if isinstance(d[k], str) else None for k in ["inv_type", "slot", "stats", "equip", "classes", "binding"]})
        row.update({k: num(d[k]) for k in NUM})
        row["has_details"] = bool(d.inv_type)
    grows.append(row)
seen_names = set()
grows = [r for r in sorted(grows, key=lambda r: -(r["listed_now"] or 0)) if not (r["item"] in seen_names or seen_names.add(r["item"]))]
write("class_gear", grows)

# Disenchant page: gear listed now whose expected disenchant materials are worth more than its price.
# Materials are valued at their 72-hour AH median, less the 5% AH cut.
from disenchant import outcomes, skill_needed
mat_px = r72.groupby("item_id").market_price.median()
mat_sold = wk.groupby("item_id").vanished_qty.mean()
by_name = {n: i for i, n in items["name"].dropna().items() if i in mat_px.index}
de_rows = []
for r in grows:
    if r["quality"] not in ("Uncommon", "Rare", "Epic") or not r["now_min_g"] or r["inv_type"] in ("BODY", "TABARD"):
        continue
    mats = []
    for mat, chance, qty in outcomes(r["quality"], r["level"], r["class"] == "Weapon"):
        mid = by_name.get(mat)
        if mid is None:
            mats = None
            break
        mats.append({"item": mat, "chance": chance, "qty": qty, "price_g": float(mat_px[mid]),
                     "sold_per_hr": num(mat_sold.get(mid))})
    if not mats:
        continue
    value = sum(m["chance"] * m["qty"] * m["price_g"] for m in mats) * 0.95
    main = max(mats, key=lambda m: m["chance"] * m["qty"] * m["price_g"])
    de_rows.append({"item": r["item"], "quality": r["quality"], "class": r["class"], "type": r["type"], "slot": r["slot"],
                    "level": r["level"], "req_level": r["req_level"], "skill": skill_needed(r["level"]),
                    "now_min_g": r["now_min_g"], "price_g": r["price_g"], "listed_now": r["listed_now"],
                    "sold_per_day": r["sold_per_day"], "vendor_g": r["vendor_g"],
                    "de_g": value, "profit_g": value - r["now_min_g"],
                    "margin_pct": (value / r["now_min_g"] - 1) * 100, "profit_median_g": value - (r["price_g"] or 0),
                    "mats": mats, "main_mat": main["item"], "main_mat_sold_per_hr": main["sold_per_hr"]})

# ---- Timing: how disenchant margins moved over the last 21 days ----
# Disenchant value is recomputed at every hourly snapshot from that hour's material prices, and compared
# with the item's cheapest listing then. Days are ET calendar days; gaps in collection are simply missing.
DE_DAYS = 21
t_cut = t1 - pd.Timedelta(days=DE_DAYS)
hist = cl[cl.t >= t_cut]
mat_ids = {m["item"]: by_name[m["item"]] for r in de_rows for m in r["mats"]}
mp = hist[hist.item_id.isin(mat_ids.values())].pivot_table(index="ts", columns="item_id", values="market_price", aggfunc="first")
mp = mp.reindex(sorted(hist.ts.unique())).ffill().bfill()
gear_id = {}
for iid, nm in gear["name"].items():          # name -> id; a duplicated name keeps the id listed most now
    if nm not in gear_id or last.quantity.get(iid, 0) > last.quantity.get(gear_id[nm], 0):
        gear_id[nm] = iid
sig_val = {}                                   # disenchant value per snapshot, shared by items with the same results
def value_series(mats):
    key = tuple((m["item"], m["chance"], m["qty"]) for m in mats)
    if key not in sig_val:
        sig_val[key] = sum(mp[mat_ids[m]] * c * q for m, c, q in key) * 0.95
    return sig_val[key]
ids = {gear_id[r["item"]]: r for r in de_rows if r["item"] in gear_id}
h = hist[hist.item_id.isin(ids.keys()) & hist.min_price.notna()][["item_id", "ts", "t", "hour", "day", "min_price"]]
day_list = sorted(hist.day.unique())
for iid, g_ in h.groupby("item_id"):
    r = ids[iid]
    v = value_series(r["mats"]).reindex(g_.ts).values
    margin = v - g_.min_price.values
    ok = margin > 0
    # Share of hours profitable at each "Minimum profit" choice on the page.
    r["profitable_pct_by"] = {str(k): float((margin > k).mean() * 100) for k in (0, 0.1, 0.5, 1, 5, 20)}
    recent = (g_.t >= t1 - pd.Timedelta(days=7)).values
    r["profitable_pct_7d_by"] = {str(k): float((margin[recent] > k).mean() * 100) for k in (0, 0.1, 0.5, 1, 5, 20)} if recent.any() else None
    r["hours_seen"] = int(len(g_))
    r["profitable_pct"] = float(ok.mean() * 100)
    r["margin_7d_g"] = float(margin[recent].mean()) if recent.any() else None
    r["margin_21d_g"] = float(margin.mean())
    # The hour deals show up most, only when they come and go (an always-profitable item has no "best hour").
    hrs = g_.hour.values[ok]
    r["dip_hour"] = int(pd.Series(hrs).mode().iloc[0]) if len(hrs) >= 3 and ok.mean() < 0.8 else None
    r["last_profitable"] = g_.t.values[ok].max().astype("datetime64[s]").astype(str) if ok.any() else None
    daily = pd.Series(margin, index=g_.day.values).groupby(level=0).median()
    r["margin_spark"] = [None if pd.isna(daily.get(d)) else round(float(daily.get(d)), 4) for d in day_list]
    dmin = g_.groupby("day").min_price.median()
    old = dmin[dmin.index <= (t1 - pd.Timedelta(days=7)).date()]
    r["price_change_7d_pct"] = float((dmin.iloc[-1] / old.iloc[-1] - 1) * 100) if len(old) and old.iloc[-1] > 0 else None
write("disenchant", sorted(de_rows, key=lambda r: -r["profit_g"]))

# Materials behind every disenchant: price now, and its change over 7 and 21 days (median of the last day with
# data against the last day with data at or before 7 / 21 days earlier). A material that's rising turns
# items into disenchant deals before sellers reprice them.
mat_rows = []
used_by = {}
for r in de_rows:
    for m in r["mats"]:
        used_by[m["item"]] = used_by.get(m["item"], 0) + 1
mh = cl[cl.item_id.isin(mat_ids.values()) & (cl.t >= t1 - pd.Timedelta(days=28))]
for name, mid in sorted(mat_ids.items()):
    d = mh[mh.item_id == mid].groupby("day").market_price.median()
    if d.empty:
        continue
    def chg(days):
        before = d[d.index <= (t1 - pd.Timedelta(days=days)).date()]
        return float((d.iloc[-1] / before.iloc[-1] - 1) * 100) if len(before) and before.iloc[-1] > 0 else None
    mat_rows.append({"item": name, "price_g": float(mat_px[mid]), "sold_per_hr": num(mat_sold.get(mid)),
                     "change_7d_pct": chg(7), "change_21d_pct": chg(21),
                     "low_21d_g": float(d[d.index >= t_cut.date()].min()), "high_21d_g": float(d[d.index >= t_cut.date()].max()),
                     "items": used_by.get(name, 0),
                     "spark": [{"day": str(k), "p": round(float(v), 4)} for k, v in d.items()]})
write("de_mats", sorted(mat_rows, key=lambda r: -(r["items"])))
write("de_days", [{"day": str(d)} for d in day_list])
