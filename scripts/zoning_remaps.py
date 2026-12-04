#!/usr/bin/env python3
"""Publish the before-state of every pending zoning remapping as GeoJSON.

    python scripts/zoning_remaps.py build --processed DIR   # DIR holds pending_remap.csv, pending_bill_status.csv, legislation.csv
    python scripts/zoning_remaps.py check                   # zoning_remaps/ is consistent with itself and with bills/

Writes, under zoning_remaps/:

    <file_number>.geojson       one per bill: the polygons as they stood BEFORE the bill, from the last
                                weekly snapshot in which the City still flagged them pending
    snapshots/<date>.geojson    every weekly snapshot: all flagged polygons, tagged with their bill
    index.csv                   one row per bill

Why this exists: while a rezoning bill is pending, the City's zoning layer flags the affected polygons
with the bill's number. When the bill passes the polygon is updated in place and the flag clears, and the
City keeps no history. The window in which the before-state is machine-readable is exactly the time the
flag is set, so the weekly snapshots are the only record of it.

Two traps this script exists to avoid:

* The City flags a bill by the number it used, which can be the base number (260344) after the bill was
  re-issued as an amendment (260344-A). file_number is always the Legistar record in bills/; city_flag
  keeps what the City wrote. A bill already published under the base number moves to the new one.
* "The flag cleared" is not "the bill passed". It can lag a passage by weeks, and a bill can also die or be
  amended. The data says only that the flag is set or cleared; the outcome is in the bill's record.

Never deletes a published bill: a bill missing from the input is an error, because a silently shrinking
dataset looks the same as a quiet week.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "zoning_remaps")
BILLS = os.path.join(HERE, "bills")
# Philadelphia with a margin. A longitude/latitude swap, the usual way a geometry goes wrong, lands in the ocean.
BBOX = (-75.30, 39.85, -74.90, 40.15)  # lon_min, lat_min, lon_max, lat_max
SOURCE = {
    "layer": "Zoning_BaseDistricts (City of Philadelphia, ArcGIS feature service)",
    "note": "Polygons the City flagged pending for this bill, snapshotted weekly by CPUF. "
            "long_code is the district BEFORE the bill. The proposed districts are not in this data.",
}
INDEX_COLS = ["file_number", "city_flag", "pending_flag", "flag_first_seen", "flag_last_seen",
              "flag_cleared_date", "before_state_snapshot", "polygon_count", "snapshots_seen",
              "area_sqft", "bill_url"]

csv.field_size_limit(10**9)


def read_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def positions(coords):
    if coords and isinstance(coords[0], (int, float)):
        yield coords
    else:
        for c in coords:
            yield from positions(c)


def rings(geometry: dict):
    polys = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    for poly in polys:
        yield from poly


def geometry_problems(g, where: str) -> list[str]:
    """Output-side checks on one geometry: shape, closed rings, finite numbers, inside Philadelphia."""
    if not isinstance(g, dict) or g.get("type") not in ("Polygon", "MultiPolygon"):
        return [f"{where}: geometry is not a Polygon or MultiPolygon"]
    out = []
    try:
        for ring in rings(g):
            if len(ring) < 4 or ring[0] != ring[-1]:
                out.append(f"{where}: a ring is not closed or has fewer than 4 positions")
                break
        for p in positions(g["coordinates"]):
            lon, lat = p[0], p[1]
            if not (math.isfinite(lon) and math.isfinite(lat)):
                out.append(f"{where}: a coordinate is not a finite number")
                break
            if not (BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]):
                out.append(f"{where}: position {lon}, {lat} is outside Philadelphia (longitude and latitude swapped?)")
                break
    except (TypeError, IndexError, KeyError):
        out.append(f"{where}: coordinates are malformed")
    return out


def resolve_file_numbers(flagged: set[str], known: set[str]) -> tuple[dict[str, str], list[str]]:
    """City label -> Legistar file number. A base number resolves to its one amended re-issue."""
    mapping, problems = {}, []
    for b in sorted(flagged):
        if b in known:
            mapping[b] = b
            continue
        cands = sorted(k for k in known if re.fullmatch(re.escape(b) + r"-[A-Z]{1,2}", k))
        if len(cands) == 1:
            mapping[b] = cands[0]
        else:
            problems.append(f"{b}: no Legistar record" if not cands else f"{b}: ambiguous, matches {cands}")
    seen: dict[str, str] = {}
    for b, f in mapping.items():
        if f in seen:
            problems.append(f"{b} and {seen[f]} both resolve to {f}")
        seen[f] = b
    return mapping, problems


def input_problems(rows: list[dict], status: dict[str, dict]) -> list[str]:
    out = []
    bills_with_rows = {r["bill_number"] for r in rows}
    for b in sorted(bills_with_rows - set(status)):
        out.append(f"{b}: has polygons but no status row")
    for b in sorted(set(status) - bills_with_rows):
        out.append(f"{b}: has a status row but no polygons")
    for r in rows:
        where = f"{r['bill_number']} {r['snapshot_date']} #{r['objectid']}"
        try:
            g = json.loads(r["geometry"])
        except (json.JSONDecodeError, TypeError):
            out.append(f"{where}: geometry is not JSON")
            continue
        out += geometry_problems(g, where)
        try:
            int(r["objectid"])
            if not float(r["area_sqft"]) > 0:
                raise ValueError
        except (ValueError, TypeError):
            out.append(f"{where}: objectid or area_sqft is not a usable number")
    for b, s in status.items():
        snaps = sorted({r["snapshot_date"] for r in rows if r["bill_number"] == b})
        if snaps and snaps[-1] != s["last_seen"]:
            out.append(f"{b}: status.last_seen {s['last_seen']} is not the latest snapshot {snaps[-1]}")
        if s["resolved_date"] and s["resolved_date"] <= s["last_seen"]:
            out.append(f"{b}: flag cleared {s['resolved_date']} is not after it was last seen {s['last_seen']}")
    return out


def feature(r: dict, file_number: str) -> dict:
    return {
        "type": "Feature",
        "properties": {
            "file_number": file_number,
            "city_flag": r["bill_number"],
            "objectid": int(r["objectid"]),
            "snapshot_date": r["snapshot_date"],
            "long_code": r["long_code"],
            "zoninggroup": r["zoninggroup"],
            "area_sqft": round(float(r["area_sqft"]), 2),
        },
        "geometry": json.loads(r["geometry"]),
    }


def dump(path: str, doc: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def build(processed: str, out: str = OUT, legislation: str | None = None) -> list[dict]:
    rows = read_csv(os.path.join(processed, "pending_remap.csv"))
    status = {r["bill_number"]: r for r in read_csv(os.path.join(processed, "pending_bill_status.csv"))}
    known = {r["file_number"] for r in read_csv(legislation or os.path.join(processed, "legislation.csv"))}
    problems = input_problems(rows, status)
    mapping, more = resolve_file_numbers(set(status), known)
    problems += more
    published = {os.path.basename(p)[:-len(".geojson")] for p in glob.glob(os.path.join(out, "*.geojson"))}
    # A bill published under the City's label that Legistar has since re-issued (260462 -> 260462-A) moves to
    # its new file number. That is a rename, not a drop: the same City flag, the same polygons.
    renamed = {city: fn for city, fn in mapping.items() if city != fn and city in published}
    problems += [f"{b}: published before but missing from this input; refusing to drop it"
                 for b in sorted(published - set(mapping.values()) - set(renamed))]
    if problems:
        raise SystemExit("zoning_remaps build refused:\n  " + "\n  ".join(problems))

    index, by_snapshot = [], {}
    for city in sorted(status, key=lambda b: mapping[b]):
        fn, s = mapping[city], status[city]
        mine = [r for r in rows if r["bill_number"] == city]
        snaps = sorted({r["snapshot_date"] for r in mine})
        before = [feature(r, fn) for r in sorted(mine, key=lambda r: int(r["objectid"])) if r["snapshot_date"] == snaps[-1]]
        for r in mine:
            by_snapshot.setdefault(r["snapshot_date"], []).append((fn, r))
        flag = "cleared" if s["resolved_date"] else "set"
        dump(os.path.join(out, f"{fn}.geojson"), {
            "type": "FeatureCollection",
            "file_number": fn, "city_flag": city, "bill_url": s["bill_url"], "pending_flag": flag,
            "flag_first_seen": s["first_seen"], "flag_last_seen": s["last_seen"],
            "flag_cleared_date": s["resolved_date"] or None,
            "before_state_snapshot": snaps[-1], "polygon_count": len(before),
            "snapshots_seen": len(snaps), "source": SOURCE,
            "features": before,
        })
        index.append({"file_number": fn, "city_flag": city, "pending_flag": flag, "flag_first_seen": s["first_seen"],
                      "flag_last_seen": s["last_seen"], "flag_cleared_date": s["resolved_date"],
                      "before_state_snapshot": snaps[-1], "polygon_count": len(before), "snapshots_seen": len(snaps),
                      "area_sqft": round(sum(f["properties"]["area_sqft"] for f in before), 2), "bill_url": s["bill_url"]})
    for d, pairs in sorted(by_snapshot.items()):
        pairs = sorted(pairs, key=lambda p: (p[0], int(p[1]["objectid"])))
        dump(os.path.join(out, "snapshots", f"{d}.geojson"),
             {"type": "FeatureCollection", "snapshot_date": d, "source": SOURCE,
              "features": [feature(r, fn) for fn, r in pairs]})
    with open(os.path.join(out, "index.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=INDEX_COLS)
        w.writeheader()
        w.writerows(index)
    for city, fn in sorted(renamed.items()):
        os.remove(os.path.join(out, f"{city}.geojson"))
        print(f"{city}: re-issued as {fn}; renamed {city}.geojson -> {fn}.geojson")
    return index


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def check(out: str = OUT, bills: str | None = BILLS) -> list[str]:
    """Is the published dataset consistent with itself, and does every bill exist in bills/?"""
    problems = []
    bill_files = sorted(glob.glob(os.path.join(out, "*.geojson")))
    try:
        index = {r["file_number"]: r for r in read_csv(os.path.join(out, "index.csv"))}
    except FileNotFoundError:
        return ["index.csv is missing"]
    names = {os.path.basename(p)[:-len(".geojson")] for p in bill_files}
    for b in sorted(names ^ set(index)):
        problems.append(f"{b}: in {'the files' if b in names else 'index.csv'} but not in {'index.csv' if b in names else 'the files'}")
    snap_feats: dict[tuple[str, str], list] = {}
    for p in sorted(glob.glob(os.path.join(out, "snapshots", "*.geojson"))):
        doc = load(p)
        d = os.path.basename(p)[:-len(".geojson")]
        if doc.get("snapshot_date") != d:
            problems.append(f"snapshots/{d}: snapshot_date says {doc.get('snapshot_date')}")
        for f in doc["features"]:
            pr = f["properties"]
            problems += geometry_problems(f["geometry"], f"snapshots/{d} {pr['file_number']} #{pr['objectid']}")
            snap_feats.setdefault((pr["file_number"], d), []).append(f)
    for p in bill_files:
        b = os.path.basename(p)[:-len(".geojson")]
        doc = load(p)
        if doc.get("file_number") != b:
            problems.append(f"{b}: file_number says {doc.get('file_number')}")
        feats = doc["features"]
        if len(feats) != doc["polygon_count"]:
            problems.append(f"{b}: polygon_count {doc['polygon_count']} but {len(feats)} features")
        for f in feats:
            problems += geometry_problems(f["geometry"], f"{b} #{f['properties']['objectid']}")
            if f["properties"]["snapshot_date"] != doc["before_state_snapshot"]:
                problems.append(f"{b}: a feature is from {f['properties']['snapshot_date']}, not the before-state snapshot")
        if snap_feats.get((b, doc["before_state_snapshot"])) != feats:
            problems.append(f"{b}: before-state polygons differ from snapshots/{doc['before_state_snapshot']}.geojson")
        if doc["pending_flag"] != ("cleared" if doc["flag_cleared_date"] else "set"):
            problems.append(f"{b}: pending_flag {doc['pending_flag']} does not match flag_cleared_date {doc['flag_cleared_date']}")
        if doc["before_state_snapshot"] != doc["flag_last_seen"]:
            problems.append(f"{b}: before_state_snapshot is not flag_last_seen")
        seen = len({d for (bb, d) in snap_feats if bb == b})
        if seen != doc["snapshots_seen"]:
            problems.append(f"{b}: snapshots_seen {doc['snapshots_seen']} but {seen} snapshot files hold it")
        row = index.get(b)
        if row and (int(row["polygon_count"]) != doc["polygon_count"] or row["pending_flag"] != doc["pending_flag"]
                    or row["before_state_snapshot"] != doc["before_state_snapshot"] or row["city_flag"] != doc["city_flag"]):
            problems.append(f"{b}: index.csv disagrees with its file")
        if bills and os.path.isdir(bills) and not glob.glob(os.path.join(bills, "*", f"{b}.toml")):
            problems.append(f"{b}: no record in bills/ for this file number")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--processed", required=True)
    b.add_argument("--out", default=OUT)
    b.add_argument("--legislation", help="legislation.csv listing every Legistar file number (default: in --processed)")
    c = sub.add_parser("check")
    c.add_argument("--out", default=OUT)
    c.add_argument("--bills", default=BILLS)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        index = build(a.processed, a.out, a.legislation)
        print(f"{len(index)} bills, {sum(r['polygon_count'] for r in index)} before-state polygons -> {a.out}")
        return 0
    problems = check(a.out, a.bills)
    for p in problems:
        print("PROBLEM:", p, file=sys.stderr)
    print("zoning_remaps: " + (f"{len(problems)} problem(s)" if problems else "consistent"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
