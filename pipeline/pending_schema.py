"""Table definitions for the pending-remap snapshots.

These two tables hold the only state a rebuild cannot regenerate: pending_remap is a before-state
snapshot the City itself does not retain, and pending_bill_status's first_seen and resolved_date are
genuine history. build_db.py seeds them from the published CSVs, and the step that writes them takes its
schema from here, so there is exactly one definition of each table.
"""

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
