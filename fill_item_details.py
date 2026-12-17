#!/usr/bin/env python3
"""
Fetch equipment details (slot, stats, equip effects, class restrictions) for
armor and weapons into ah.db table `item_details`, for the Classes page.
  python3 fill_item_details.py TOKEN_FILE
Only items that lack details are fetched, so after the first run this is quick.
Equip effects like "+28 Attack Power" or spell damage are parsed into numbers.
"""
import json, os, re, sqlite3, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = __file__.rsplit("/", 1)[0]
db = sqlite3.connect(f"{HERE}/ah.db", timeout=60)
token = open(sys.argv[1]).read().strip()

COLS = ["inv_type", "slot", "armor", "dps", "speed", "str", "agi", "sta", "int", "spi",
        "sp", "heal", "ap", "rap", "crit", "hit", "scrit", "shit", "mp5", "def", "dodge", "parry", "block",
        "stats", "equip", "classes", "binding", "fetched"]
db.execute(f"""CREATE TABLE IF NOT EXISTS item_details (id INTEGER PRIMARY KEY, {", ".join(COLS)}, source TEXT)""")
if "source" not in [r[1] for r in db.execute("PRAGMA table_info(item_details)")]:
    db.execute("ALTER TABLE item_details ADD COLUMN source TEXT")   # tables from the first run lack it
db.commit()

STAT = {"STRENGTH": "str", "AGILITY": "agi", "STAMINA": "sta", "INTELLECT": "int", "SPIRIT": "spi"}
# Classic-style equip lines -> numeric fields. First match wins per line.
EQUIP = [
    (r"damage and healing done by magical spells and effects by up to (\d+)", ("sp", "heal")),
    (r"healing done by spells and effects by up to (\d+)", ("heal",)),
    (r"\+(\d+) ranged Attack Power", ("rap",)),
    (r"\+(\d+) Attack Power", ("ap",)),
    (r"critical strike with spells by (\d+)%", ("scrit",)),
    (r"critical strike by (\d+)%", ("crit",)),
    (r"hit with spells by (\d+)%", ("shit",)),
    (r"chance to hit by (\d+)%", ("hit",)),
    (r"[Rr]estores (\d+) mana per 5 sec", ("mp5",)),
    (r"Defense \+(\d+)", ("def",)),
    (r"dodge an attack by (\d+)%", ("dodge",)),
    (r"parry an attack by (\d+)%", ("parry",)),
    (r"block attacks with a shield by (\d+)%", ("block",)),
]


# Forever's own item data first; items it lacks (named from elsewhere) are usually in Classic's.
NAMESPACES = ["static-forever-us", "static-classic1x-us", "static-classic-us"]


def get(i, ns):
    req = urllib.request.Request(f"https://us.api.blizzard.com/data/wow/item/{i}?namespace={ns}&locale=en_US",
                                 headers={"Authorization": f"Bearer {token}"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            time.sleep(2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None          # network trouble: try again next run


def fetch(i):
    """(data, namespace it came from), ({}, 'none') if no namespace has it, or None on network trouble."""
    for ns in NAMESPACES:
        d = get(i, ns)
        if d is None:
            return None
        if d:
            return d, ns
    return {}, "none"


def parse(d):
    row = dict.fromkeys(COLS)
    row["fetched"] = int(time.time())
    if not d:
        return row
    p = d.get("preview_item") or {}
    inv = d.get("inventory_type") or p.get("inventory_type") or {}
    row["inv_type"], row["slot"] = inv.get("type"), inv.get("name")
    row["armor"] = (p.get("armor") or {}).get("value")
    w = p.get("weapon") or {}
    row["dps"] = (w.get("dps") or {}).get("value")
    sp = (w.get("attack_speed") or {}).get("value")
    row["speed"] = sp / 1000 if sp else None
    texts = []
    for s in p.get("stats") or []:
        key = STAT.get((s.get("type") or {}).get("type"))
        if key and not s.get("is_negated"):
            row[key] = (row[key] or 0) + (s.get("value") or 0)
        t = (s.get("display") or {}).get("display_string")
        if t:
            texts.append(t)
    row["stats"] = ", ".join(texts) or None
    equip = []
    for s in p.get("spells") or []:
        desc = s.get("description") or ""
        if not desc:
            continue
        equip.append(desc)
        for pat, keys in EQUIP:
            m = re.search(pat, desc)
            if m:
                for k in keys:
                    row[k] = (row[k] or 0) + int(m.group(1))
                break
    row["equip"] = " | ".join(equip) or None
    cls = ((p.get("requirements") or {}).get("playable_classes") or {}).get("links") or []
    row["classes"] = ",".join(c.get("name", "") for c in cls) or None
    row["binding"] = (p.get("binding") or {}).get("name")
    return row


# New items, plus items an earlier run found nowhere before the Classic namespaces were tried (source NULL).
todo = [r[0] for r in db.execute("""SELECT id FROM items WHERE item_class IN ('Armor', 'Weapon')
                                    AND id NOT IN (SELECT id FROM item_details WHERE inv_type IS NOT NULL OR source IS NOT NULL)""")]
print(f"{len(todo)} armor/weapon items without details", flush=True)
budget = float(os.environ.get("DETAILS_BUDGET_SECONDS", "inf"))
start, rows = time.time(), []
with ThreadPoolExecutor(8) as ex:
    for i in range(0, len(todo), 400):            # batches, so a time budget can stop between them
        if time.time() - start > budget:
            print("time budget used up; the rest next run")
            break
        chunk = todo[i:i + 400]
        for iid, got in zip(chunk, ex.map(fetch, chunk)):
            if got is not None:
                rows.append((iid, *parse(got[0]).values(), got[1]))
db.executemany(f"INSERT OR REPLACE INTO item_details VALUES ({', '.join('?' * (len(COLS) + 2))})", rows)
db.commit()
from collections import Counter
print(f"saved details for {len(rows)} items; {sum(1 for r in rows if r[1])} have a slot; by source: {dict(Counter(r[-1] for r in rows))}")
