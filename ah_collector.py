#!/usr/bin/env python3
"""
WoW Forever auction house collector.
Pulls every auction house (items + commodities), stores per-item price stats
in SQLite, and estimates demand from listings that disappear between snapshots.

Setup (once):
  export BLIZZ_ID="your client id"
  export BLIZZ_SECRET="your client secret"
Run:
  python3 ah_collector.py
Uses only the Python standard library.
"""
import base64, gzip, json, os, sqlite3, sys, time, urllib.error, urllib.parse, urllib.request
from email.utils import parsedate_to_datetime

REGION = "us"
RULESET = 2                      # 2 = Normal (all rulesets currently list the same houses)
NAMESPACE = f"dynamic-forever-{REGION}"
API = f"https://{REGION}.api.blizzard.com"
HOUSE_IDS = {113}           # PvP Horde AH (confirmed). The ruleset in the URL is ignored: house ids alone pick the AH
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ah.db")


def get_token():
    cid, secret = os.environ.get("BLIZZ_ID"), os.environ.get("BLIZZ_SECRET")
    if not cid or not secret:
        sys.exit("Set BLIZZ_ID and BLIZZ_SECRET environment variables first.")
    auth = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    req = urllib.request.Request(
        "https://oauth.battle.net/token",
        data=b"grant_type=client_credentials",
        headers={"Authorization": f"Basic {auth}"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["access_token"]


def api_get(path, token):
    url = f"{API}{path}?" + urllib.parse.urlencode({"namespace": NAMESPACE, "locale": "en_US"})
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                lm = r.headers.get("Last-Modified")
                ts = int(parsedate_to_datetime(lm).timestamp()) if lm else int(time.time())
                return (json.loads(raw) if raw else {}), ts
        except Exception as e:
            if attempt == 2:
                raise
            print(f"  retry {path}: {e}")
            time.sleep(5 * (attempt + 1))


def init_db(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS houses (
        id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE IF NOT EXISTS snapshots (
        house_id INTEGER, ts INTEGER, PRIMARY KEY (house_id, ts));
    CREATE TABLE IF NOT EXISTS prices (
        house_id INTEGER, ts INTEGER, item_id INTEGER,
        min_price INTEGER,      -- cheapest unit price, copper
        market_price INTEGER,   -- qty-weighted avg of cheapest 15% of units
        median_price INTEGER,   -- qty-weighted median unit price
        quantity INTEGER,       -- units listed (supply)
        listings INTEGER,       -- number of auctions
        vanished_qty INTEGER,   -- units gone since last snapshot, not near expiry (demand proxy)
        new_qty INTEGER,        -- units newly listed since last snapshot
        PRIMARY KEY (house_id, ts, item_id));
    CREATE INDEX IF NOT EXISTS idx_prices_item ON prices (item_id, house_id, ts);
    -- previous snapshot's auctions, used to detect sales/cancels
    CREATE TABLE IF NOT EXISTS last_auctions (
        house_id INTEGER, auction_id INTEGER, item_id INTEGER,
        quantity INTEGER, time_left TEXT,
        PRIMARY KEY (house_id, auction_id));
    """)


def unit_listings(data):
    """Yield (auction_id, item_id, quantity, unit_price, time_left)."""
    for a in data.get("auctions", []) or []:
        qty = a.get("quantity", 1) or 1
        if "unit_price" in a:
            unit = a["unit_price"]
        elif a.get("buyout"):
            unit = a["buyout"] // qty   # assumes buyout is for the whole stack
        else:
            continue                    # bid-only auction, no price signal
        yield a["id"], a["item"]["id"], qty, unit, a.get("time_left", "")


def stats(rows):
    """rows: list of (unit_price, qty). Returns min, market(15%), median, qty, listings."""
    rows.sort()
    total = sum(q for _, q in rows)
    cutoff, acc, spent = max(1, round(total * 0.15)), 0, 0
    for p, q in rows:
        take = min(q, cutoff - acc)
        spent += p * take
        acc += take
        if acc >= cutoff:
            break
    half, run, median = total / 2, 0, rows[-1][0]
    for p, q in rows:
        run += q
        if run >= half:
            median = p
            break
    return rows[0][0], spent // acc, median, total, len(rows)


def collect_house(db, token, house_id, name):
    items, ts = api_get(f"/data/wow/ruleset/{RULESET}/auctions/{house_id}", token)
    comms, _ = api_get(f"/data/wow/ruleset/{RULESET}/auctions/{house_id}/commodities", token)

    if db.execute("SELECT 1 FROM snapshots WHERE house_id=? AND ts=?", (house_id, ts)).fetchone():
        print(f"  {house_id} {name}: no new data since last run")
        return

    current = {}
    by_item = {}
    for src in (items, comms):
        for aid, iid, qty, unit, tl in unit_listings(src):
            current[aid] = (iid, qty, tl)
            by_item.setdefault(iid, []).append((unit, qty))

    # Demand proxy: auctions present last time, gone now, and not about to expire.
    prev = db.execute("SELECT auction_id, item_id, quantity, time_left FROM last_auctions WHERE house_id=?",
                      (house_id,)).fetchall()
    had_prev = bool(prev)
    prev_ids = set()
    vanished = {}
    for aid, iid, qty, tl in prev:
        prev_ids.add(aid)
        if aid not in current and tl != "SHORT":
            vanished[iid] = vanished.get(iid, 0) + qty
    new = {}
    for aid, (iid, qty, _) in current.items():
        if aid not in prev_ids:
            new[iid] = new.get(iid, 0) + qty

    rows = []
    for iid, listings in by_item.items():
        mn, mkt, med, qty, n = stats(listings)
        rows.append((house_id, ts, iid, mn, mkt, med, qty, n,
                     vanished.get(iid, 0) if had_prev else None,
                     new.get(iid, 0) if had_prev else None))
    # Items that sold out completely still count toward demand.
    for iid, qty in vanished.items():
        if iid not in by_item:
            rows.append((house_id, ts, iid, None, None, None, 0, 0, qty, 0))

    db.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    db.execute("DELETE FROM last_auctions WHERE house_id=?", (house_id,))
    db.executemany("INSERT INTO last_auctions VALUES (?,?,?,?,?)",
                   [(house_id, aid, iid, qty, tl) for aid, (iid, qty, tl) in current.items()])
    db.execute("INSERT INTO snapshots VALUES (?,?)", (house_id, ts))
    db.commit()
    print(f"  {house_id} {name}: {len(current)} auctions, {len(by_item)} items")


STALE_HOURS = 36   # GitHub delays scheduled runs by up to ~20h, so only a gap longer than this is a failure


def fail(msg):
    # A non-zero exit turns the GitHub run red, and GitHub emails a failed scheduled run.
    print(f"{time.strftime('%Y-%m-%d %H:%M')} — FAILED: {msg}")
    sys.exit(1)


def main():
    db = sqlite3.connect(DB_PATH, timeout=60)   # wait out brief locks from analysis scripts
    init_db(db)
    try:
        token = get_token()
        index, _ = api_get(f"/data/wow/ruleset/{RULESET}/auctions/", token)
    except urllib.error.HTTPError as e:
        # Blizzard answered with an error: that won't fix itself, so fail loudly.
        db.close()
        body = e.read()[:300].decode("utf-8", "replace")
        hint = " Blizzard rejected the credentials: renew BLIZZ_SECRET (or BLIZZ_ID) in the repo's secrets." if e.code in (401, 403) else ""
        fail(f"HTTP {e.code} from {e.url.split('?')[0]}.{hint} Response: {body}")
    except urllib.error.URLError as e:
        # Network/DNS down or Blizzard unreachable: usually passes, so skip this hour (the staleness check below catches a long outage).
        print(f"{time.strftime('%Y-%m-%d %H:%M')} — SKIPPED, network error: {getattr(e, 'reason', e)}")
        index = None
    failed = []
    if index is not None:
        houses = [h for h in index.get("auctions", []) if h["id"] in HOUSE_IDS]
        print(f"{time.strftime('%Y-%m-%d %H:%M')} — {len(houses)} houses")
        if len(houses) < len(HOUSE_IDS):
            failed.append(f"houses {sorted(HOUSE_IDS - {h['id'] for h in houses})} missing from Blizzard's auction index")
        for h in houses:
            db.execute("INSERT OR REPLACE INTO houses VALUES (?,?)", (h["id"], h["name"]))
            try:
                collect_house(db, token, h["id"], h["name"])
            except Exception as e:
                print(f"  {h['id']} failed: {e}")
                failed.append(f"house {h['id']}: {e}")
        db.commit()
    newest = db.execute("SELECT max(ts) FROM snapshots").fetchone()[0] or 0
    db.close()
    age_h = (time.time() - newest) / 3600
    if age_h > STALE_HOURS:
        failed.append(f"newest snapshot is {age_h:.0f} hours old")
    if failed:
        fail("; ".join(failed))


if __name__ == "__main__":
    main()
