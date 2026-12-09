#!/usr/bin/env python3
"""
Fill in item names the collector has seen but the items table lacks.
  python3 fill_item_names.py TOKEN_FILE
Tries Blizzard's Forever item data first, then Wowhead's public tooltip data
(Classic, then other game versions). Items found nowhere stay unnamed.
"""
import json, os, sqlite3, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = __file__.rsplit("/", 1)[0]
db = sqlite3.connect(f"{HERE}/ah.db", timeout=60)
token = open(sys.argv[1]).read().strip()
QUALITY = {0: "Poor", 1: "Common", 2: "Uncommon", 3: "Rare", 4: "Epic", 5: "Legendary", 6: "Artifact", 7: "Heirloom"}
WOWHEAD_ENVS = [4, 5, 11, 12, 13, 1]   # Classic flavours first, retail last

def get_json(url, headers):
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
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

def blizzard(i):
    d = get_json(f"https://us.api.blizzard.com/data/wow/item/{i}?namespace=static-forever-us&locale=en_US",
                 {"Authorization": f"Bearer {token}"})
    if not d:
        return None
    return dict(name=d.get("name"), quality=d.get("quality", {}).get("name"), item_class=d.get("item_class", {}).get("name"),
                item_subclass=d.get("item_subclass", {}).get("name"), level=d.get("level"),
                required_level=d.get("required_level"), sell_price=d.get("sell_price"),
                purchase_price=d.get("purchase_price"), max_count=d.get("max_count"), src="forever")

def wowhead(i):
    for env in WOWHEAD_ENVS:
        d = get_json(f"https://nether.wowhead.com/tooltip/item/{i}?dataEnv={env}", {"User-Agent": "Mozilla/5.0"})
        if d and d.get("name"):
            return dict(name=d["name"], quality=QUALITY.get(d.get("quality")), src="wowhead")
        time.sleep(0.2)
    return None

db.execute("""CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, name TEXT, quality TEXT,
  item_class TEXT, item_subclass TEXT, level INTEGER, required_level INTEGER,
  sell_price INTEGER, purchase_price INTEGER, max_count INTEGER, src TEXT)""")
db.commit()
# Read what needs naming, then do all network work before writing anything,
# so the hourly collector is never blocked by a long-held lock.
new_ids = [r[0] for r in db.execute("SELECT DISTINCT item_id FROM prices WHERE item_id NOT IN (SELECT id FROM items)")]
todo = new_ids + [r[0] for r in db.execute("SELECT id FROM items WHERE name IS NULL")]
print(f"{len(new_ids)} new items, {len(todo)} without a name", flush=True)

with ThreadPoolExecutor(8) as ex:
    found = dict(zip(todo, ex.map(blizzard, todo)))
left = [i for i in todo if not found[i]]
budget = float(os.environ.get("WOWHEAD_BUDGET_SECONDS", "inf"))   # CI caps this so a slow Wowhead can't stall the run
start = time.time()
for i in left:                       # Wowhead: gently, one at a time
    if time.time() - start > budget:
        print(f"Wowhead time budget used up; {sum(1 for j in left if j not in found or found[j] is None)} items left for next time")
        break
    found[i] = wowhead(i)

db.executemany("INSERT OR IGNORE INTO items (id, src) VALUES (?, 'none')", [(i,) for i in new_ids])
n_bliz = n_wh = 0
for i, d in found.items():
    if not d:
        continue
    n_bliz += d["src"] == "forever"; n_wh += d["src"] == "wowhead"
    cols = ", ".join(f"{k}=?" for k in d)
    db.execute(f"UPDATE items SET {cols} WHERE id=?", (*d.values(), i))
db.commit()
print(f"named from Blizzard: {n_bliz}, from Wowhead: {n_wh}, still unknown: {sum(1 for d in found.values() if not d)}")
