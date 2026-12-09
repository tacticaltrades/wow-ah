#!/usr/bin/env python3
"""
Download WoW Forever's recipe book (every profession recipe with its reagents)
into ah.db tables `recipes` and `reagents`, plus item data for any reagent or
product the items table lacks (vendor prices for thread, vials, etc.).
  python3 fetch_recipes.py TOKEN_FILE
"""
import json, sqlite3, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = __file__.rsplit("/", 1)[0]
token = open(sys.argv[1]).read().strip()
B, Q = "https://us.api.blizzard.com/data/wow", "namespace=static-forever-us&locale=en_US"

def get(path):
    req = urllib.request.Request(f"{B}{path}{'&' if '?' in path else '?'}{Q}", headers={"Authorization": f"Bearer {token}"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None

db = sqlite3.connect(f"{HERE}/ah.db", timeout=60)
db.executescript("""
CREATE TABLE IF NOT EXISTS recipes (id INTEGER PRIMARY KEY, profession TEXT, category TEXT, name TEXT,
  crafted_item INTEGER, crafted_qty REAL);
CREATE TABLE IF NOT EXISTS reagents (recipe_id INTEGER, item_id INTEGER, quantity INTEGER,
  PRIMARY KEY (recipe_id, item_id));
""")

listing = []
for p in get("/profession/index")["professions"]:
    if "[DNT]" in p["name"]:
        continue
    prof = get(f"/profession/{p['id']}")
    for tier in prof.get("skill_tiers", []):
        t = get(f"/profession/{p['id']}/skill-tier/{tier['id']}") or {}
        for cat in t.get("categories", []):
            for r in cat.get("recipes", []):
                listing.append((r["id"], p["name"], cat["name"]))
print(len(listing), "recipes listed")

def recipe(entry):
    rid, prof, cat = entry
    return entry, get(f"/recipe/{rid}")

with ThreadPoolExecutor(10) as ex:
    results = list(ex.map(recipe, listing))

db.execute("DELETE FROM recipes"); db.execute("DELETE FROM reagents")
for (rid, prof, cat), d in results:
    if not d:
        continue
    item = (d.get("crafted_item") or d.get("alliance_crafted_item") or d.get("horde_crafted_item") or {}).get("id")
    qty = (d.get("crafted_quantity") or {}).get("value") or (d.get("crafted_quantity") or {}).get("minimum") or 1
    db.execute("INSERT OR REPLACE INTO recipes VALUES (?,?,?,?,?,?)", (rid, prof, cat, d.get("name"), item, qty))
    for rg in d.get("reagents", []):
        db.execute("INSERT OR REPLACE INTO reagents VALUES (?,?,?)", (rid, rg["reagent"]["id"], rg["quantity"]))
db.commit()

# Item data for reagents/products we have never seen on the AH (vendor goods etc.)
missing = [r[0] for r in db.execute("""SELECT DISTINCT id FROM (SELECT item_id id FROM reagents UNION SELECT crafted_item FROM recipes)
                                       WHERE id IS NOT NULL AND id NOT IN (SELECT id FROM items)""")]
def item(i):
    d = get(f"/item/{i}")
    if not d:
        return (i, None, None, None, None, None, None, None, None, None, "none")
    return (i, d.get("name"), d.get("quality", {}).get("name"), d.get("item_class", {}).get("name"),
            d.get("item_subclass", {}).get("name"), d.get("level"), d.get("required_level"),
            d.get("sell_price"), d.get("purchase_price"), d.get("max_count"), "forever")
with ThreadPoolExecutor(10) as ex:
    rows = list(ex.map(item, missing))
db.executemany("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
db.commit()
print(db.execute("SELECT profession, count(*), sum(crafted_item IS NOT NULL) FROM recipes GROUP BY 1").fetchall())
print(len(missing), "extra items fetched")
