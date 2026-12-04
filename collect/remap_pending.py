"""Freeze the BEFORE state of every pending zoning remapping.

The bills do not name parcels - they describe a bounded area in prose and put
the geometry in two images. The city's zoning layer solves this from the other
side: while a remapping bill is pending, the affected polygons carry
`pending='Yes'` and `pendingbill=<file number>`, at parcel resolution.

That flag is ephemeral. When the bill passes, the polygon is updated in place
and the flag clears; `sunsetbillnum` is populated on 1 polygon out of 29,206, so
the city retains no history. The window in which a remapping is machine-readable
is exactly the period the bill is pending. Miss it and the only record left is a
picture.

So: snapshot weekly, keep every snapshot, and when a bill's polygons vanish from
the pending set, mark it resolved - the last snapshot before that is the
authoritative before-state to hand the buildability engine.
"""
from __future__ import annotations
import datetime as dt, json, os, sqlite3, sys, urllib.parse, urllib.request

SERVICE = ("https://services.arcgis.com/fLeGjb7u4uXqeF9q/ArcGIS/rest/services/"
           "Zoning_BaseDistricts/FeatureServer/0/query")
UA = "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"
SNAPDIR = "remap_pending"
DB = "philacouncil.sqlite"

DDL = """
CREATE TABLE IF NOT EXISTS pending_remap (
  snapshot_date TEXT NOT NULL,
  bill_number   TEXT NOT NULL,
  objectid      INTEGER NOT NULL,
  long_code     TEXT,          -- district as it stands BEFORE the bill
  zoninggroup   TEXT,
  area_sqft     REAL,
  bill_url      TEXT,
  geometry      TEXT,          -- GeoJSON Polygon/MultiPolygon, EPSG:4326
  PRIMARY KEY (snapshot_date, objectid)
);
CREATE INDEX IF NOT EXISTS ix_pending_bill ON pending_remap(bill_number);
CREATE TABLE IF NOT EXISTS pending_bill_status (
  bill_number    TEXT PRIMARY KEY,
  first_seen     TEXT,
  last_seen      TEXT,   -- last snapshot in which it was still pending
  n_polygons     INTEGER,
  resolved_date  TEXT,   -- first snapshot in which it had vanished
  bill_url       TEXT
);
"""


def fetch(where="pending = 'Yes'"):
    params = {"f": "geojson", "where": where, "outFields": "*",
              "returnGeometry": "true", "outSR": "4326"}
    url = SERVICE + "?" + urllib.parse.urlencode(params)
    raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}),
                                 timeout=180).read()
    return json.loads(raw)


def main(today=None):
    today = today or dt.date.today().isoformat()
    os.makedirs(SNAPDIR, exist_ok=True)
    gj = fetch()
    feats = gj.get("features", [])
    path = f"{SNAPDIR}/{today}.geojson"
    json.dump(gj, open(path, "w"))

    con = sqlite3.connect(DB)
    con.executescript(DDL)

    # philacouncil.sqlite is no longer committed —
    # a fresh checkout has neither of these tables. Restore them from the
    # last committed data/processed/*.csv BEFORE this run's update logic
    # below touches anything, or every bill's first_seen/resolved_date
    # silently resets to today/None and every past snapshot_date vanishes
    # from pending_remap the next time build_db.py exports it — even though
    # the raw remap_pending/*.geojson for those dates is still sitting right
    # here in git. See build_db.py's seed_pending_* for why.
    import build_db as B
    from pending_schema import polygon_sqft
    B.seed_pending_bill_status(con)
    B.seed_pending_remap(con)

    rows, bills = [], {}
    for f in feats:
        p = f.get("properties", {})
        bill = (p.get("pendingbill") or "").strip()
        if not bill or bill == "N/A":
            continue                      # flagged pending with no bill named
        rows.append((today, bill, p.get("objectid"), p.get("long_code"),
                     p.get("zoninggroup"), polygon_sqft(f.get("geometry")),
                     p.get("pendingbillurl"), json.dumps(f.get("geometry"))))
        bills.setdefault(bill, {"n": 0, "url": p.get("pendingbillurl")})
        bills[bill]["n"] += 1
    con.executemany("INSERT OR REPLACE INTO pending_remap VALUES (?,?,?,?,?,?,?,?)", rows)

    for bill, d in bills.items():
        cur = con.execute("SELECT first_seen FROM pending_bill_status WHERE bill_number=?",
                          (bill,)).fetchone()
        if cur:
            con.execute("""UPDATE pending_bill_status
                           SET last_seen=?, n_polygons=?, resolved_date=NULL WHERE bill_number=?""",
                        (today, d["n"], bill))
        else:
            con.execute("INSERT INTO pending_bill_status VALUES (?,?,?,?,NULL,?)",
                        (bill, today, today, d["n"], d["url"]))

    # anything previously pending and absent today has resolved: its last
    # snapshot is the before-state worth keeping.
    gone = con.execute("""SELECT bill_number, last_seen FROM pending_bill_status
                          WHERE resolved_date IS NULL AND last_seen < ?""", (today,)).fetchall()
    for bill, last in gone:
        con.execute("UPDATE pending_bill_status SET resolved_date=? WHERE bill_number=?",
                    (today, bill))
    con.commit()

    print(f"snapshot {today}: {len(feats)} pending polygons, {len(bills)} bills -> {path}")
    for bill, d in sorted(bills.items()):
        try:
            # This script runs BEFORE build_db.py in the pipeline (see
            # README.md's ordering) — the legislation/sponsor tables it joins
            # against here are informational only (this run's console report),
            # populated by the PRIOR run's build_db.py. On a fresh checkout
            # with no philacouncil.sqlite at all (every CI run), neither table
            # exists yet on the very first run. Found 2026-09-19 when a live
            # CI test crashed here — sqlite3.OperationalError: no such table:
            # legislation — with none of the reporting print output actually
            # feeding anything committed downstream, so degrading gracefully
            # here is correct, not a data-loss risk like the seeding bug was.
            t = con.execute("""SELECT l.title, l.status, s.member_id FROM legislation l
                               LEFT JOIN sponsor s ON s.file_number=l.file_number AND s.seq=0
                               WHERE l.file_number=?""", (bill,)).fetchone()
        except sqlite3.OperationalError:
            t = None
        codes = con.execute("""SELECT long_code, count(*), round(sum(area_sqft)) FROM pending_remap
                               WHERE snapshot_date=? AND bill_number=? GROUP BY 1
                               ORDER BY 3 DESC""", (today, bill)).fetchall()
        print(f"  {bill}  {d['n']:>3} polygons  [{t[2] if t else '?'} / {t[1] if t else 'not in harvest'}]")
        for c, n, a in codes:
            print(f"      {c:<10} {n:>3} polygons  {a:,.0f} sq ft" if a else f"      {c:<10} {n:>3}")
        if t: print(f"      {t[0][:120]}")
    if gone:
        print("\nresolved since last snapshot (before-state now frozen):")
        for bill, last in gone: print(f"  {bill}  last pending {last}")
    return len(feats)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
