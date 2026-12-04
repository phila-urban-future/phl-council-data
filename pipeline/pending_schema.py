"""Table definitions for the pending-remap snapshots.

These two tables hold the only state a rebuild cannot regenerate: pending_remap is a before-state
snapshot the City itself does not retain, and pending_bill_status's first_seen and resolved_date are
genuine history. build_db.py seeds them from the published CSVs, and the step that writes them takes its
schema from here, so there is exactly one definition of each table.
"""
from __future__ import annotations

import json
import math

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


EARTH_R = 6371008.8          # mean Earth radius, metres
SQFT_PER_M2 = 10.7639104


def _ring_m2(ring) -> float:
    """Area of one closed lon/lat ring on the sphere, square metres (the
    spherical-excess formula Turf and the ArcGIS geodesic tools use)."""
    total = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        total += math.radians(x2 - x1) * (2 + math.sin(math.radians(y1)) + math.sin(math.radians(y2)))
    return abs(total) * EARTH_R ** 2 / 2


def polygon_sqft(geometry) -> float | None:
    """True ground area of a GeoJSON (Multi)Polygon in EPSG:4326, square feet.

    Not the layer's Shape__Area: that is in the service's native Web Mercator,
    so it is square *metres* inflated by 1/cos^2(lat) (about 1.70x in Philly).
    Stored as area_sqft it read ~6.3x too small (found 2026-12-04)."""
    if isinstance(geometry, str):
        geometry = json.loads(geometry)
    if not geometry or geometry.get("type") not in ("Polygon", "MultiPolygon"):
        return None
    polys = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    m2 = sum(_ring_m2(p[0]) - sum(_ring_m2(h) for h in p[1:]) for p in polys if p)
    return round(m2 * SQFT_PER_M2, 2)
