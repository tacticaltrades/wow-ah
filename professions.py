#!/usr/bin/env python3
"""
Profession advisor data, built on analyze.py's cleaned prices and the Forever
recipe book in ah.db (fetch_recipes.py).
  python3 professions.py            -> prints a summary
  from professions import build      -> (raw, crafts, uses) DataFrames
Prices are gold. Material costs use the last 72h AH median; items never seen
on the AH fall back to their vendor buy price (thread, vials, flux...).
"""
import contextlib, io, os, runpy, sqlite3
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
AH_CUT = 0.05
GEMS = {"Malachite", "Tigerseye", "Shadowgem", "Moss Agate", "Lesser Moonstone", "Jade", "Citrine",
        "Aquamarine", "Star Ruby", "Large Opal", "Blue Sapphire", "Huge Emerald", "Azerothian Diamond",
        "Arcane Crystal", "Black Vitriol", "Blood of the Mountain"}
# Crafts made with an item rather than a profession recipe: (profession, name, product, makes, {reagent: qty})
ITEM_CRAFTS = [("Leatherworking", "Refined Deeprock Salt (Salt Shaker)", 15409, 1, {8150: 1})]
# Enchanting essences convert both ways by right-clicking: 3 lesser <-> 1 greater. They aren't recipes,
# and their products still count as gathered (disenchanted), not crafted.
CONVERSIONS = []
for tier, (lesser, greater) in {"Magic": (10938, 10939), "Astral": (10998, 11082), "Mystic": (11134, 11135),
                                "Nether": (11174, 11175), "Eternal": (16202, 16203)}.items():
    CONVERSIONS.append(("Enchanting", f"Greater {tier} Essence (from 3 lesser)", greater, 1, {lesser: 3}))
    CONVERSIONS.append(("Enchanting", f"Lesser {tier} Essence (3 from 1 greater)", lesser, 3, {greater: 1}))
CLOTH = {"Linen Cloth", "Wool Cloth", "Silk Cloth", "Mageweave Cloth", "Runecloth", "Felcloth"}


SKINNED_LEATHER = {"Light Leather", "Medium Leather", "Heavy Leather", "Thick Leather", "Rugged Leather"}


def gathered_by(row):
    """Which profession gathers this item, or None. Only trade goods count."""
    sub, name = row.item_subclass, row["name"] or ""
    if row.item_class != "Trade Goods" and name not in GEMS:
        return None
    if row.crafted and name not in SKINNED_LEATHER:
        return None                  # made by a recipe, so it's a crafted material
    if sub == "Herb":
        return "Herbalism"
    if name in GEMS or (sub == "Metal & Stone" and (name.endswith(" Ore") or
                                                    (name.endswith(" Stone") and "Grinding" not in name))):
        return "Mining"
    if sub == "Leather" and not name.startswith("Cured") and name != "Salt":
        return "Skinning"
    if sub == "Enchanting" and ("Dust" in name or "Essence" in name or "Shard" in name):
        return "Enchanting"          # from disenchanting
    if name in CLOTH:
        return "Tailoring"           # cloth drops for anyone; listed for tailors
    return None


def build(g=None):
    if g is None:
        with contextlib.redirect_stdout(io.StringIO()):
            g = runpy.run_path(os.path.join(HERE, "analyze.py"), run_name="analysis")
    clean, items = g["clean"], g["items"]
    db = sqlite3.connect(os.path.join(HERE, "ah.db"))
    recipes = pd.read_sql("SELECT * FROM recipes WHERE crafted_item IS NOT NULL", db)
    reagents = pd.read_sql("SELECT * FROM reagents", db)
    for k, (prof, nm, out, makes, mats) in enumerate(ITEM_CRAFTS + CONVERSIONS):
        rid = -1 - k
        recipes.loc[len(recipes)] = {"id": rid, "profession": prof, "category": "Item", "name": nm,
                                     "crafted_item": out, "crafted_qty": makes}
        for m, q in mats.items():
            reagents.loc[len(reagents)] = {"recipe_id": rid, "item_id": m, "quantity": q}
    vend = pd.read_sql("SELECT id, purchase_price FROM items", db).set_index("id").purchase_price / 10000
    db.close()

    t_end = clean.t.max()
    r72 = clean[clean.t >= t_end - pd.Timedelta(hours=72)]
    wk = clean[clean.t >= t_end - pd.Timedelta(days=7)]
    price = r72.groupby("item_id").market_price.median()
    sold = wk.groupby("item_id").vanished_qty.mean()                 # units/hr, last 7 days
    prev = clean[(clean.t < t_end - pd.Timedelta(days=7)) & (clean.t >= t_end - pd.Timedelta(days=14))] \
        .groupby("item_id").market_price.median()
    name = items.name

    def cost_of(item_id):
        if item_id in price.index:
            return price[item_id], "AH"
        v = vend.get(item_id, np.nan)
        return (v, "vendor") if v and v > 0 else (np.nan, None)

    # ---- crafts: every recipe whose product trades on the AH ----
    rows = []
    for _, r in recipes.iterrows():
        out = r.crafted_item
        if out not in price.index or sold.get(out, 0) < 0.25 or not isinstance(name.get(out), str):
            continue
        mats = reagents[reagents.recipe_id == r.id]
        if mats.empty:
            continue
        cost, parts, mat_list, ok = 0.0, [], [], True
        for _, m in mats.iterrows():
            c, src = cost_of(m.item_id)
            if np.isnan(c):
                ok = False
                break
            cost += c * m.quantity
            parts.append(f"{m.quantity}× {name.get(m.item_id, m.item_id)}")
            mat_list.append({"qty": int(m.quantity), "item": str(name.get(m.item_id, m.item_id)),
                             "each_g": round(float(c), 4), "from": src})
        if not ok or cost <= 0:
            continue
        sell = price[out] * r.crafted_qty * (1 - AH_CUT)
        rows.append({"profession": r.profession, "recipe": r["name"], "item_id": out,
                     "product": name.get(out, str(out)), "makes": r.crafted_qty, "materials": ", ".join(parts), "mat_list": mat_list,
                     "cost_g": cost, "sell_g": price[out] * r.crafted_qty, "profit_g": sell - cost,
                     "margin_pct": (sell - cost) / cost * 100, "sold_per_hr": sold.get(out, np.nan)})
    crafts = pd.DataFrame(rows)

    # ---- raw materials each profession gathers ----
    it = items.loc[items.index.intersection(price.index), ["name", "item_class", "item_subclass"]].copy()
    it = it[it["name"].notna()]
    it["crafted"] = it.index.isin(set(recipes.crafted_item) - {c[2] for c in CONVERSIONS})
    it["profession"] = it.apply(gathered_by, axis=1)
    it = it.dropna(subset=["profession"])
    raw = pd.DataFrame({"profession": it.profession, "item": it["name"], "price_g": price.reindex(it.index),
                        "sold_per_hr": sold.reindex(it.index)})
    raw["gold_per_day"] = raw.price_g * raw.sold_per_hr * 24
    raw["change_7d_pct"] = (price.reindex(it.index) / prev.reindex(it.index) - 1) * 100
    raw = raw[raw.sold_per_hr >= 0.5].reset_index().rename(columns={"index": "item_id"})

    # ---- raw vs crafted: best value per unit of each raw material, per crafting profession ----
    uses = []
    raw_prof = raw.set_index("item_id").profession
    rec = recipes.set_index("id")
    if not crafts.empty:
        for iid in raw.item_id.unique():
            used_in = reagents[reagents.item_id == iid]
            for _, u in used_in.iterrows():
                if u.recipe_id not in rec.index:
                    continue
                c = crafts[(crafts.recipe == rec.name.get(u.recipe_id)) & (crafts.item_id == rec.crafted_item.get(u.recipe_id))]
                if c.empty:
                    continue
                c = c.iloc[0]
                other = c.cost_g - price.get(iid, np.nan) * u.quantity
                per_unit = (c.sell_g * (1 - AH_CUT) - other) / u.quantity
                uses.append({"item_id": iid, "item": name.get(iid), "use_profession": c.profession,
                             "raw_profession": raw_prof.get(iid),
                             "recipe": c.recipe, "per_unit_crafted_g": per_unit,
                             "raw_price_g": price.get(iid), "uses_per_craft": int(u.quantity),
                             "product_sold_per_hr": c.sold_per_hr})
    uses = pd.DataFrame(uses)
    if not uses.empty:
        uses = uses.sort_values("per_unit_crafted_g", ascending=False).drop_duplicates(["item_id", "use_profession"])
        uses["best"] = np.where(uses.per_unit_crafted_g > uses.raw_price_g * (1 - AH_CUT), "craft", "sell raw")
    # ---- patterns / recipes sold on the AH, linked to the recipe they teach ----
    pat = items[(items.item_class == "Recipe") & items.index.isin(price.index) & items["name"].notna()]
    pat = pat[pat.item_subclass != "Book"]
    best_craft = crafts.sort_values("profit_g", ascending=False).drop_duplicates(["profession", "recipe"]) \
        .set_index(["profession", "recipe"]) if not crafts.empty else pd.DataFrame()
    taught_names = set(zip(recipes.profession, recipes["name"]))
    prows = []
    for iid, r in pat.iterrows():
        teaches = r["name"].split(":", 1)[1].strip() if ":" in r["name"] else r["name"]
        prof = r.item_subclass
        key = (prof, teaches)
        c = best_craft.loc[key] if not best_craft.empty and key in best_craft.index else None
        profit = float(c.profit_g) if c is not None else np.nan
        prows.append({"profession": prof, "pattern": r["name"], "price_g": price[iid],
                      "sold_per_hr": sold.get(iid, np.nan), "teaches": teaches,
                      "known_recipe": key in taught_names,
                      "craft_profit_g": profit,
                      "product_sold_per_hr": float(c.sold_per_hr) if c is not None else np.nan,
                      "crafts_to_pay_back": price[iid] / profit if profit and profit > 0 else np.nan})
    patterns = pd.DataFrame(prows)
    patterns = patterns[patterns.sold_per_hr >= 0.25]
    return raw, crafts, uses, patterns


if __name__ == "__main__":
    raw, crafts, uses, patterns = build()
    pd.set_option("display.width", 220, "display.max_colwidth", 40)
    for prof in sorted(set(raw.profession) | set(crafts.profession)):
        print(f"\n===== {prof}")
        r = raw[raw.profession == prof].sort_values("gold_per_day", ascending=False).head(8)
        if len(r):
            print("Gather & sell:\n", r[["item", "price_g", "sold_per_hr", "gold_per_day", "change_7d_pct"]].round(2).to_string(index=False))
        c = crafts[(crafts.profession == prof) & (crafts.profit_g > 0) & (crafts.sold_per_hr >= 1)] \
            .sort_values("profit_g", ascending=False).head(8)
        if len(c):
            print("Craft:\n", c[["recipe", "cost_g", "sell_g", "profit_g", "margin_pct", "sold_per_hr"]].round(2).to_string(index=False))
    if not uses.empty:
        print("\nRaw vs crafted (sample):\n", uses.head(15)[["item", "use_profession", "recipe", "raw_price_g", "per_unit_crafted_g", "best"]].round(2).to_string(index=False))
    print("\nPatterns that pay back fastest:\n", patterns.dropna(subset=["crafts_to_pay_back"]).sort_values("crafts_to_pay_back").head(15)[["profession", "pattern", "price_g", "craft_profit_g", "product_sold_per_hr", "crafts_to_pay_back"]].round(2).to_string(index=False))
