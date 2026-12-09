#!/usr/bin/env python3
"""
Analysis of the Horde AH data collected by ah_collector.py.
  python3 analyze.py            -> prints the report
  python3 analyze.py --json F   -> also writes the chart data to F
Prices are in gold. "Demand" = units that disappeared between snapshots while not
near expiry; this includes cancels/reposts as well as real sales, so treat it as
an upper bound on sales.
"""
import json, sqlite3, sys, os
import numpy as np, pandas as pd

HOUSE = 113
TZ = "America/New_York"
AH_CUT = 0.05
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ah.db")
pd.set_option("display.width", 200, "display.max_columns", 20, "display.max_colwidth", 34)

db = sqlite3.connect(DB)
p = pd.read_sql(f"SELECT * FROM prices WHERE house_id={HOUSE}", db)
items = pd.read_sql("SELECT * FROM items", db).set_index("id")
db.close()

p["t"] = pd.to_datetime(p.ts, unit="s", utc=True).dt.tz_convert(TZ)
for c in ("min_price", "market_price", "median_price"):
    p[c] = p[c] / 10000.0
items["sell_price_any"] = items.sell_price   # any namespace: close enough to spot trolls
items.loc[items.src != "forever", "sell_price"] = np.nan   # vendor prices only trusted from Forever data
p = p.join(items[["name", "quality", "item_class", "item_subclass", "sell_price"]], on="item_id")
p["name"] = p["name"].fillna(p.item_id.map(lambda i: f"item {i}"))
p["hour"] = p.t.dt.hour
p["day"] = p.t.dt.date
# A snapshot that follows a collection gap (>90 min) lumps several hours of sales into one,
# so its sold/new counts are dropped. Prices and stock from it are still used.
GAP_S = 90 * 60
_ts = pd.Series(sorted(p.ts.unique()))
gap_ts = set(_ts[_ts.diff() > GAP_S])
p.loc[p.ts.isin(gap_ts), ["vanished_qty", "new_qty"]] = np.nan
p["vts"] = p.ts.where(p.ts.isin(set(p.ts[p.vanished_qty.notna()])))   # snapshots with usable sold counts
n_snap = p.ts.nunique()
first_full = p.t.min().normalize() + pd.Timedelta(days=1)

# ---------- troll / laundering filter ----------
# Grey/white gear listed for tens or thousands of gold is gold-laundering or troll stock,
# not a market. Also drop rarely listed items (<3 auctions on average) priced over 50g that
# are >200x their vendor value or have no item data, and anything with a median over 3,000g.
med_mkt = p.groupby("item_id").market_price.median()
thin = p.groupby("item_id").listings.mean() < 3
it = pd.DataFrame({"med": med_mkt}).join(items[["quality", "item_class", "sell_price_any"]].rename(columns={"sell_price_any": "sell_price"}))
troll = it[((it.quality.isin(["Poor", "Common"])) & it.item_class.isin(["Armor", "Weapon"]) & (it.med > 20))
           | (thin & (it.sell_price > 0) & (it.med * 10000 > 200 * it.sell_price) & (it.med > 50))
           | (thin & it.quality.isna() & (it.med > 50))
           | (it.med > 3000)].index
clean = p[~p.item_id.isin(troll)]

# ---------- liquid item set ----------
g = clean.groupby("item_id")
liq = pd.DataFrame({
    "name": g.name.first(), "cls": g.item_class.first(),
    "seen": g.ts.nunique() / n_snap,
    "avg_qty": g.quantity.mean(), "avg_listings": g.listings.mean(),
    "med_price": g.market_price.median(),
    "van_per_hr": g.vanished_qty.mean(), "new_per_hr": g.new_qty.mean(),
})
liquid = liq[(liq.seen >= 0.9) & (liq.avg_listings >= 8) & (liq.van_per_hr >= 1)].index
core = liq[(liq.seen >= 0.95) & (liq.avg_qty >= 20) & (liq.van_per_hr >= 3)].index   # deep markets
print(f"Gap snapshots with sold counts dropped: {len(gap_ts)}")
print(f"Snapshots: {n_snap}  ({p.t.min():%b %d %H:%M} -> {p.t.max():%b %d %H:%M} ET)")
print(f"Items: {p.item_id.nunique()}, filtered as troll/laundering: {len(troll)}, liquid: {len(liquid)}, deep: {len(core)}\n")

out = {}

# ---------- 1. market overview ----------
snap = clean.groupby("t").agg(listings=("listings", "sum"), units=("quantity", "sum"),
                             value=("median_price", lambda s: 0), van=("vanished_qty", "sum"))
ref_px = clean.item_id.map(clean.groupby("item_id").market_price.median())
snap["value"] = (np.minimum(clean.median_price, 3 * ref_px) * clean.quantity).groupby(clean.t).sum() / 1e3   # k gold listed
daily = clean.assign(v=clean.vanished_qty * ref_px).groupby("day").agg(
    snaps=("vts", "nunique"), van_units=("vanished_qty", "sum"), van_gold=("v", "sum"))
daily["van_gold_per_hr"] = daily.van_gold / daily.snaps
print("== 1. Market overview (daily)")
d2 = snap.groupby(snap.index.date).agg(avg_listings=("listings", "mean"), avg_value_k=("value", "mean"))
print(d2.join(daily[["van_gold_per_hr"]]).round(0).to_string(), "\n")
out["overview"] = {str(k): v for k, v in d2.join(daily[["van_gold_per_hr"]]).round(1).to_dict("index").items()}

# ---------- 2. price trends ----------
L = clean[clean.item_id.isin(liquid)]
C = clean[clean.item_id.isin(core)]
dp = C.groupby(["item_id", "day"]).market_price.median().unstack()
days = sorted(d for d in dp.columns if pd.Timestamp(d, tz=TZ) >= first_full)
early, late = days[:3], days[-3:]
tr = pd.DataFrame({"name": liq.name, "cls": liq.cls, "early": dp[early].median(axis=1),
                   "late": dp[late].median(axis=1), "van_per_hr": liq.van_per_hr}).dropna()
tr["chg_%"] = (tr.late / tr.early - 1) * 100
tr = tr[tr.early >= 0.5]   # ignore sub-50s items for % moves
print(f"== 2. Price trends ({early[0]}..{early[-1]} vs {late[0]}..{late[-1]}, deep-market items >=50s)")
cols = ["name", "cls", "early", "late", "chg_%", "van_per_hr"]
print("Biggest risers:\n", tr.sort_values("chg_%", ascending=False).head(15)[cols].round(2).to_string())
print("Biggest fallers:\n", tr.sort_values("chg_%").head(15)[cols].round(2).to_string())
# class index: median of per-item price relative to that item's early baseline
rel = dp.div(dp[early].median(axis=1), axis=0)
rel = rel[rel.index.isin(tr.index)]
cls_idx = rel.groupby(liq.cls.reindex(rel.index)).median()[days].T
cls_idx = cls_idx[[c for c in cls_idx.columns if (liq.cls.reindex(tr.index) == c).sum() >= 15]]
print("Category price index (early = 1.00):\n", cls_idx.round(3).to_string(), "\n")
out["class_index"] = {c: [round(x, 3) for x in cls_idx[c]] for c in cls_idx}
out["days"] = [str(d) for d in days]
out["risers"] = tr.sort_values("chg_%", ascending=False).head(10)[cols].round(2).to_dict("records")
out["fallers"] = tr.sort_values("chg_%").head(10)[cols].round(2).to_dict("records")

# ---------- 3. hour of day ----------
# Detrend: compare each snapshot's price with that item's 25h centred rolling median.
L = L.sort_values("t").copy()
L["base"] = L.groupby("item_id").market_price.transform(
    lambda s: s.rolling(25, center=True, min_periods=13).median())
L["rel"] = L.market_price / L.base
L["qrel"] = L.quantity / L.groupby("item_id").quantity.transform(
    lambda s: s.rolling(25, center=True, min_periods=13).mean())
L["lrel"] = np.log(L.rel.clip(0.5, 2))
hod = L.dropna(subset=["rel"]).groupby("hour").agg(price=("lrel", "mean"), supply=("qrel", "mean"))
hod["price"] = np.exp(hod.price)
tot = clean.groupby("t")[["vanished_qty", "new_qty"]].sum(min_count=1).rename(columns={"vanished_qty": "van", "new_qty": "new"})
tot["hour"] = tot.index.hour
hod = hod.join(tot.groupby("hour")[["van", "new"]].mean())
hod["demand_idx"] = hod.van / hod.van.mean()
hod["new_idx"] = hod.new / hod.new.mean()
hod["price_%"] = (hod.price - 1) * 100
print("== 3. Hour of day (ET).  price_% = vs item's 24h median; demand/new = units vanished/listed vs avg hour")
print(hod[["price_%", "supply", "demand_idx", "new_idx"]].round(2).to_string())
# Per-class hourly price
hc = np.exp(L.dropna(subset=["rel"]).groupby(["item_class", "hour"]).lrel.mean().unstack(0))
hc = hc[[c for c in hc.columns if (liq.cls.reindex(liquid) == c).sum() >= 15]]
print("Price by hour per category (%):\n", ((hc - 1) * 100).round(2).to_string(), "\n")
out["hod"] = {k: [round(float(x), 4) for x in hod[k]] for k in ("price_%", "supply", "demand_idx", "new_idx")}
out["hod_class"] = {c: [round(float(x), 3) for x in (hc[c] - 1) * 100] for c in hc}
dow = clean.groupby(clean.t.dt.day_name()).apply(
    lambda d: d.vanished_qty.sum() / d.vts.nunique())
print("Units vanished per hour by weekday (only ~1.5 weeks of data, weak signal):\n", dow.round(0).to_string(), "\n")

# ---------- 4. fast sellers ----------
fs = liq.loc[liquid].copy()
fs["turnover_%/hr"] = fs.van_per_hr / fs.avg_qty * 100
fs["gold_per_day"] = fs.van_per_hr * fs.med_price * 24
fs["churn"] = fs.new_per_hr / fs.van_per_hr      # >1 = supply building up
c4 = ["name", "cls", "med_price", "avg_qty", "van_per_hr", "turnover_%/hr", "gold_per_day", "churn"]
print("== 4. Fast sellers")
print("By gold moved per day:\n", fs.sort_values("gold_per_day", ascending=False).head(20)[c4].round(2).to_string())
fs2 = fs[(fs.avg_qty >= 5) & (fs.med_price >= 1)]
print("By turnover (share of listed stock that clears per hour; >=1g, >=5 listed):\n",
      fs2.sort_values("turnover_%/hr", ascending=False).head(20)[c4].round(2).to_string(), "\n")
out["fast_gold"] = fs.sort_values("gold_per_day", ascending=False).head(15)[c4].round(2).to_dict("records")
out["fast_turn"] = fs2.sort_values("turnover_%/hr", ascending=False).head(15)[c4].round(2).to_dict("records")

# ---------- 5a. crafting margins ----------
VIAL = 0.05  # Crystal Vial vendor cost, ~5s
recipes = {
    "Arcanite Bar (transmute)": (12360, 1, {12359: 1, 12363: 1}),
    "Mooncloth": (14342, 1, {14256: 2}),
    "Cured Rugged Hide": (15407, 1, {8171: 1, 15409: 1}),
    "Refined Deeprock Salt": (15409, 1, {8150: 1}),
    "Flask of the Titans": (13510, 1, {8846: 30, 13423: 10, 13468: 1, "vial": 1}),
    "Flask of Supreme Power": (13512, 1, {13463: 30, 13465: 10, 13468: 1, "vial": 1}),
    "Flask of Distilled Wisdom": (13511, 1, {13463: 30, 13467: 10, 13468: 1, "vial": 1}),
    "Elixir of the Mongoose": (13452, 1, {13465: 2, 13466: 2, "vial": 1}),
    "Elixir of Brute Force": (13453, 1, {8846: 2, 13466: 2, "vial": 1}),
    "Greater Arcane Elixir": (13454, 1, {13463: 3, 13465: 1, "vial": 1}),
    "Major Mana Potion": (13444, 1, {13463: 3, 13467: 2, "vial": 1}),
    "Major Healing Potion": (13446, 1, {13464: 2, 13465: 1, "vial": 1}),
    "Greater Fire Prot. Potion": (13457, 1, {7068: 1, 13463: 1, "vial": 1}),
    "Thorium Bar (smelt)": (12359, 1, {10620: 1}),
    "Mithril Bar (smelt)": (3860, 1, {3858: 1}),
    "Truesilver Bar (smelt)": (6037, 1, {7911: 1}),
    "Gold Bar (smelt)": (3577, 1, {2776: 1}),
    "Iron Bar (smelt)": (3575, 1, {2772: 1}),
    "Bolt of Runecloth": (14048, 1, {14047: 5}),
    "Bolt of Linen Cloth": (2996, 1, {2589: 2}),
    "Bolt of Woolen Cloth": (2997, 1, {2592: 3}),
    "Bolt of Silk Cloth": (4305, 1, {4306: 4}),
    "Bolt of Mageweave": (4339, 1, {4338: 5}),
    "Copper Bar (smelt)": (2840, 1, {2770: 1}),
    "Tin Bar (smelt)": (3576, 1, {2771: 1}),
    "Silver Bar (smelt)": (2842, 1, {2775: 1}),
    "Bronze Bar (2 from copper + tin)": (2841, 2, {2840: 1, 3576: 1}),
    "Dark Iron Bar (smelt)": (11371, 1, {11370: 8}),
    "Dense Grinding Stone": (12644, 1, {12365: 4}),
}
# Enchanting essences convert both ways: 3 lesser <-> 1 greater.
for tier, (lesser, greater) in {"Magic": (10938, 10939), "Astral": (10998, 11082), "Mystic": (11134, 11135),
                                "Nether": (11174, 11175), "Eternal": (16202, 16203)}.items():
    recipes[f"Greater {tier} Essence (from 3 lesser)"] = (greater, 1, {lesser: 3})
    recipes[f"Lesser {tier} Essence (3 from 1 greater)"] = (lesser, 3, {greater: 1})
def profession(recipe):
    """Profession needed to make each recipe (Classic)."""
    r = recipe.lower()
    if "essence" in r: return "Enchanting"
    if "bolt of" in r or "mooncloth" in r: return "Tailoring"
    if "smelt" in r or "bronze bar" in r: return "Mining"
    if "rugged hide" in r or "deeprock salt" in r: return "Leatherworking"
    if "grinding stone" in r: return "Blacksmithing"
    if any(w in r for w in ("flask", "elixir", "potion", "transmute")): return "Alchemy"
    return "Unknown"

recent = clean[clean.t >= clean.t.max() - pd.Timedelta(hours=72)].groupby("item_id").market_price.median()
rows = []
for nm, (out_id, n, mats) in recipes.items():
    try:
        cost = sum((VIAL if k == "vial" else recent[k]) * q for k, q in mats.items())
        sell = recent[out_id] * n * (1 - AH_CUT)
    except KeyError:
        continue
    v = liq.van_per_hr.get(out_id, np.nan)
    rows.append((nm, profession(nm), round(cost, 2), round(recent[out_id], 2), round(sell - cost, 2),
                 round((sell - cost) / cost * 100, 1), round(v, 1)))
cr = pd.DataFrame(rows, columns=["recipe", "profession", "mat_cost", "sell_price", "profit_after_cut", "margin_%", "out_van_per_hr"])
cr = cr.sort_values("margin_%", ascending=False)
print("== 5a. Crafting margins (last 72h median market prices, 5% AH cut on the product)")
print(cr.to_string(index=False), "\n")
out["crafts"] = cr.to_dict("records")

# ---------- 5b. vendor flips & snipes in latest snapshot ----------
last = p[p.ts == p.ts.max()]
vf = last[(last.sell_price > 0) & (last.min_price * 10000 < last.sell_price)].copy()
vf["profit_each_s"] = (vf.sell_price / 10000 - vf.min_price) * 100
vf = vf.sort_values("profit_each_s", ascending=False)
print(f"== 5b. Listings below vendor sell price right now ({len(vf)} items, Forever-confirmed vendor prices) -- buy and vendor:")
print(vf.head(15)[["item_id", "name", "min_price", "sell_price", "profit_each_s", "quantity"]].to_string(index=False))
ref = clean.groupby("item_id").market_price.median()
sn = last[last.item_id.isin(liquid)].copy()
sn["ref"] = sn.item_id.map(ref)
sn["disc_%"] = (1 - sn.min_price / sn.ref) * 100
sn = sn[(sn["disc_%"] >= 30) & (sn.ref >= 1)].sort_values("disc_%", ascending=False)
print(f"\nLiquid items whose cheapest listing is >=30% under their 10-day median ({len(sn)}):")
print(sn.head(15)[["name", "min_price", "ref", "disc_%"]].round(2).to_string(index=False), "\n")

# ---------- 5c. volatility: best intraday swing traders ----------
vol = L.dropna(subset=["rel"]).groupby("item_id").rel.agg(lambda s: s.quantile(0.9) / s.quantile(0.1) - 1)
vt = liq.loc[vol.index].assign(swing_pct=vol * 100)
vt = vt[(vt.med_price >= 1) & (vt.van_per_hr >= 2)]
print("== 5c. Biggest routine price swings (p90/p10 of detrended price, >=1g, >=2 units/hr vanish)")
print(vt.sort_values("swing_pct", ascending=False).head(15)[["name", "cls", "med_price", "van_per_hr", "swing_pct"]].round(2).to_string())

# ---------- 6. flip finder, price alerts, swing timing, item history ----------
week = clean[clean.t >= clean.t.max() - pd.Timedelta(days=7)]
usual = week.groupby("item_id").market_price.median()           # 7-day median, gold
lastc = clean[clean.ts == clean.ts.max()].set_index("item_id")
fl = lastc.loc[lastc.index.intersection(liquid)].copy()
fl["usual"] = usual.reindex(fl.index)
fl["van_per_hr"] = liq.van_per_hr.reindex(fl.index)
fl["discount_pct"] = (1 - fl.min_price / fl.usual) * 100
fl["profit_each"] = fl.usual * (1 - AH_CUT) - fl.min_price
flips = fl[(fl.discount_pct >= 25) & (fl.usual >= 1) & (fl.van_per_hr >= 2) & (fl.profit_each > 0)] \
    .sort_values("profit_each", ascending=False)
print(f"== 6a. Flip finder: cheapest listing >=25% under the 7-day median ({len(flips)})")
print(flips.head(15)[["name", "min_price", "usual", "discount_pct", "profit_each", "van_per_hr"]].round(2).to_string(), "\n")

# Often underpriced: how often each item's cheapest listing drops 25%+ under its usual price.
# Usual price = trailing 7-day median of the daily median market price. A cheap listing that
# stays up for several snapshots counts as one occurrence.
DEAL_CUT = 0.75
uq = clean[clean.item_id.isin(liquid)][["item_id", "t", "ts", "day", "hour", "min_price", "market_price"]].copy()
dmed = uq.groupby(["item_id", "day"]).market_price.median().unstack()
usual7 = dmed.T.rolling(7, min_periods=3).median().T          # item x day
uq["usual"] = usual7.stack().reindex(pd.MultiIndex.from_arrays([uq.item_id, uq.day])).values
uq = uq.dropna(subset=["usual"]).sort_values(["item_id", "ts"])
uq["deal"] = uq.min_price <= DEAL_CUT * uq.usual
uq["start"] = uq.deal & ~uq.groupby("item_id").deal.shift(fill_value=False)
days_seen = uq.groupby("item_id").ts.nunique() / 24
starts = uq[uq.start].assign(profit=lambda d: d.usual * (1 - AH_CUT) - d.min_price,
                              disc=lambda d: (1 - d.min_price / d.usual) * 100)
du = pd.DataFrame({
    "name": liq.name, "cls": liq.cls,
    "usual": uq.groupby("item_id").usual.last(),
    "occurrences": starts.groupby("item_id").size(),
    "per_day": starts.groupby("item_id").size() / days_seen,
    "typical_discount_pct": starts.groupby("item_id").disc.median(),
    "profit_each": starts.groupby("item_id").profit.median(),
    "usual_hour": starts.groupby("item_id").hour.agg(lambda h: int(h.mode().iloc[0]) if len(h) else np.nan),
    "van_per_hr": liq.van_per_hr,
}).dropna(subset=["occurrences"])
du["profit_per_day"] = du.profit_each * du.per_day
underpriced = du[(du.occurrences >= 5) & (du.usual >= 1) & (du.van_per_hr >= 1) & (du.profit_each > 0)] \
    .sort_values("profit_per_day", ascending=False)
print(f"== 6a2. Often underpriced ({len(underpriced)})")
print(underpriced.head(15)[["name", "usual", "typical_discount_pct", "per_day", "usual_hour", "profit_each", "profit_per_day"]].round(2).to_string(), "\n")

# Price alerts: last 6 hours vs the 7 days before them, deep markets only.
cut6 = clean.t.max() - pd.Timedelta(hours=6)
now6 = clean[(clean.t > cut6) & clean.item_id.isin(core)].groupby("item_id").market_price.median()
prior = clean[(clean.t <= cut6) & (clean.t > cut6 - pd.Timedelta(days=7)) & clean.item_id.isin(core)] \
    .groupby("item_id").market_price.median()
al = pd.DataFrame({"name": liq.name, "cls": liq.cls, "now": now6, "usual": prior, "van_per_hr": liq.van_per_hr}).dropna()
al["change_pct"] = (al.now / al.usual - 1) * 100
alerts = al[(al.change_pct.abs() >= 20) & (al.usual >= 0.5)].sort_values("change_pct")
print(f"== 6b. Price alerts: last 6h vs prior 7 days, moves of 20%+ ({len(alerts)})")
print(alerts[["name", "usual", "now", "change_pct"]].round(2).to_string(), "\n")

# Swing timing: each swing item's cheapest and dearest hour of day.
byh = L.dropna(subset=["rel"]).groupby(["item_id", "hour"]).lrel.mean().unstack()
vt = vt.assign(cheap_hour=byh.reindex(vt.index).idxmin(axis=1), dear_hour=byh.reindex(vt.index).idxmax(axis=1))
swings = vt.sort_values("swing_pct", ascending=False).head(20)

# Item history: 6-hour buckets for the 300 items moving the most gold.
top_items = fs.sort_values("gold_per_day", ascending=False).head(300).index
hist = clean[clean.item_id.isin(top_items)].assign(bucket=lambda d: d.t.dt.floor("6h")) \
    .groupby(["item_id", "bucket"]).agg(price=("market_price", "median"), listed=("quantity", "mean")).reset_index()
hist["name"] = hist.item_id.map(liq.name)

if "--json" in sys.argv:
    with open(sys.argv[sys.argv.index("--json") + 1], "w") as f:
        json.dump(out, f, default=str)
