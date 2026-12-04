"""Tests for scripts/zoning_remaps.py.

unittest, so `python3 -m unittest discover -s tests` runs them with no install. Set ZR to test a modified
copy of the script. The checks the script runs on its own output matter most here: a polygon in the wrong
place or a bill under the wrong number looks plausible on a map.
"""
import csv
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("zr", os.environ.get("ZR", os.path.join(HERE, "scripts", "zoning_remaps.py")))
Z = importlib.util.module_from_spec(spec)
spec.loader.exec_module(Z)

RING = [[-75.160, 39.950], [-75.158, 39.950], [-75.158, 39.952], [-75.160, 39.952], [-75.160, 39.950]]
SWAPPED = [[y, x] for x, y in RING]


def poly(ring=RING):
    return json.dumps({"type": "Polygon", "coordinates": [ring]})


def prow(bill, snap, oid, geom=None, area="1000.5", code="RSA-5", group="Residential"):
    return {"snapshot_date": snap, "bill_number": bill, "objectid": str(oid), "long_code": code, "zoninggroup": group,
            "area_sqft": area, "bill_url": f"https://example.test/{bill}", "geometry": geom or poly()}


def srow(bill, first, last, resolved="", n=1):
    return {"bill_number": bill, "first_seen": first, "last_seen": last, "n_polygons": str(n),
            "resolved_date": resolved, "bill_url": f"https://example.test/{bill}"}


def write(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


PCOLS = ["snapshot_date", "bill_number", "objectid", "long_code", "zoninggroup", "area_sqft", "bill_url", "geometry"]
SCOLS = ["bill_number", "first_seen", "last_seen", "n_polygons", "resolved_date", "bill_url"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.proc = os.path.join(self.tmp, "processed")
        self.out = os.path.join(self.tmp, "zoning_remaps")
        self.bills = os.path.join(self.tmp, "bills")
        os.makedirs(self.proc)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def inputs(self, rows, status, known):
        write(os.path.join(self.proc, "pending_remap.csv"), rows, PCOLS)
        write(os.path.join(self.proc, "pending_bill_status.csv"), status, SCOLS)
        write(os.path.join(self.proc, "legislation.csv"), [{"file_number": k} for k in known], ["file_number"])
        for k in known:
            os.makedirs(os.path.join(self.bills, "2026"), exist_ok=True)
            open(os.path.join(self.bills, "2026", f"{k}.toml"), "w").close()

    def basic(self):
        self.inputs([prow("260001", "2026-11-09", 1), prow("260001", "2026-11-16", 1), prow("260001", "2026-11-16", 2)],
                    [srow("260001", "2026-11-09", "2026-11-16", n=2)], ["260001"])

    def build(self):
        return Z.build(self.proc, self.out)

    def refused(self, fragment):
        with self.assertRaises(SystemExit) as cm:
            self.build()
        self.assertIn(fragment, str(cm.exception))

    def raw(self, name):
        with open(os.path.join(self.out, name), "rb") as fh:
            return fh.read()

    def doc(self, name):
        with open(os.path.join(self.out, name), encoding="utf-8") as fh:
            return json.load(fh)

    def rewrite(self, name, change):
        d = self.doc(name)
        change(d)
        with open(os.path.join(self.out, name), "w", encoding="utf-8") as fh:
            json.dump(d, fh)

    def problems(self):
        return Z.check(self.out, self.bills)


class Build(Base):
    def test_a_clean_build_passes_its_own_check(self):
        self.basic()
        self.build()
        self.assertEqual(self.problems(), [])

    def test_before_state_is_the_last_snapshot_only_and_history_is_kept(self):
        self.basic()
        idx = self.build()
        d = self.doc("260001.geojson")
        self.assertEqual(d["before_state_snapshot"], "2026-11-16")
        self.assertEqual(sorted(f["properties"]["objectid"] for f in d["features"]), [1, 2])
        self.assertEqual({f["properties"]["snapshot_date"] for f in d["features"]}, {"2026-11-16"})
        self.assertEqual(d["snapshots_seen"], 2)
        self.assertEqual(len(self.doc("snapshots/2026-11-09.geojson")["features"]), 1)
        self.assertEqual(len(self.doc("snapshots/2026-11-16.geojson")["features"]), 2)
        self.assertEqual(idx[0]["polygon_count"], 2)

    def test_a_base_number_resolves_to_its_amended_reissue(self):
        self.inputs([prow("260344", "2026-10-29", 7)], [srow("260344", "2026-10-28", "2026-10-29", "2026-11-02")],
                    ["260344-A"])
        self.build()
        d = self.doc("260344-A.geojson")
        self.assertEqual((d["file_number"], d["city_flag"]), ("260344-A", "260344"))
        self.assertEqual(d["features"][0]["properties"]["file_number"], "260344-A")
        self.assertEqual(self.problems(), [])

    def test_an_exact_match_wins_over_a_suffixed_one(self):
        self.inputs([prow("260343-A", "2026-10-29", 7)], [srow("260343-A", "2026-10-28", "2026-10-29")],
                    ["260343-A"])
        self.build()
        self.assertEqual(self.doc("260343-A.geojson")["city_flag"], "260343-A")

    def test_an_ambiguous_or_unknown_number_is_refused(self):
        self.inputs([prow("260344", "2026-10-29", 7)], [srow("260344", "2026-10-28", "2026-10-29")],
                    ["260344-A", "260344-B"])
        self.refused("ambiguous")
        self.inputs([prow("260344", "2026-10-29", 7)], [srow("260344", "2026-10-28", "2026-10-29")], ["999999"])
        self.refused("no Legistar record")

    def test_two_city_labels_for_one_bill_are_refused(self):
        self.inputs([prow("260344", "2026-10-29", 7), prow("260344-A", "2026-10-29", 8)],
                    [srow("260344", "2026-10-28", "2026-10-29"), srow("260344-A", "2026-10-28", "2026-10-29")],
                    ["260344-A"])
        self.refused("both resolve to 260344-A")

    def test_the_flag_is_set_or_cleared_never_called_resolved(self):
        self.inputs([prow("260001", "2026-10-29", 1), prow("260002", "2026-11-16", 2)],
                    [srow("260001", "2026-10-28", "2026-10-29", "2026-11-02"), srow("260002", "2026-11-09", "2026-11-16")],
                    ["260001", "260002"])
        idx = {r["file_number"]: r for r in self.build()}
        self.assertEqual((idx["260001"]["pending_flag"], idx["260002"]["pending_flag"]), ("cleared", "set"))
        self.assertNotIn("resolved", ",".join(Z.INDEX_COLS))
        self.assertIsNone(self.doc("260002.geojson")["flag_cleared_date"])

    def test_a_published_bill_missing_from_the_input_is_never_dropped(self):
        self.basic()
        self.build()
        self.inputs([prow("260009", "2026-11-16", 5)], [srow("260009", "2026-11-09", "2026-11-16")], ["260009"])
        self.refused("refusing to drop")
        self.assertTrue(os.path.exists(os.path.join(self.out, "260001.geojson")))

    def test_a_published_bill_reissued_as_an_amendment_is_renamed_not_refused(self):
        self.inputs([prow("260462", "2026-11-16", 3)], [srow("260462", "2026-11-09", "2026-11-16")], ["260462"])
        self.build()
        shutil.rmtree(self.bills)  # bills/ now has the re-issued record only
        self.inputs([prow("260462", "2026-11-16", 3)], [srow("260462", "2026-11-09", "2026-11-16")], ["260462-A"])
        self.build()
        self.assertFalse(os.path.exists(os.path.join(self.out, "260462.geojson")))
        d = self.doc("260462-A.geojson")
        self.assertEqual((d["file_number"], d["city_flag"]), ("260462-A", "260462"))
        snap = self.doc("snapshots/2026-11-16.geojson")
        self.assertEqual({f["properties"]["file_number"] for f in snap["features"]}, {"260462-A"})
        self.assertEqual(self.problems(), [])

    def test_an_unrelated_published_bill_still_blocks_a_rename(self):
        self.inputs([prow("260462", "2026-11-16", 3), prow("260001", "2026-11-16", 4)],
                    [srow("260462", "2026-11-09", "2026-11-16"), srow("260001", "2026-11-09", "2026-11-16")],
                    ["260462", "260001"])
        self.build()
        self.inputs([prow("260462", "2026-11-16", 3)], [srow("260462", "2026-11-09", "2026-11-16")], ["260462-A"])
        self.refused("260001: published before but missing")
        self.assertTrue(os.path.exists(os.path.join(self.out, "260462.geojson")))

    def test_the_build_is_byte_for_byte_repeatable(self):
        self.basic()
        self.build()
        first = {p: self.raw(p) for p in ("260001.geojson", "snapshots/2026-11-16.geojson", "index.csv")}
        self.build()
        for p, raw in first.items():
            self.assertEqual(self.raw(p), raw, p)

    def test_the_order_of_the_input_rows_does_not_change_the_output(self):
        rows = [prow("260001", "2026-11-09", 1), prow("260002", "2026-11-16", 4), prow("260001", "2026-11-16", 3),
                prow("260001", "2026-11-16", 2)]
        status = [srow("260001", "2026-11-09", "2026-11-16"), srow("260002", "2026-11-16", "2026-11-16")]
        self.inputs(rows, status, ["260001", "260002"])
        self.build()
        first = {p: self.raw(p) for p in ("260001.geojson", "260002.geojson", "snapshots/2026-11-16.geojson", "index.csv")}
        self.inputs(list(reversed(rows)), list(reversed(status)), ["260001", "260002"])
        self.build()
        for p, raw in first.items():
            self.assertEqual(self.raw(p), raw, p)

    def test_a_multipolygon_is_accepted(self):
        g = json.dumps({"type": "MultiPolygon", "coordinates": [[RING], [RING]]})
        self.inputs([prow("260001", "2026-11-16", 1, geom=g)], [srow("260001", "2026-11-09", "2026-11-16")], ["260001"])
        self.build()
        self.assertEqual(self.problems(), [])


class BadInput(Base):
    def one(self, **kw):
        self.inputs([prow("260001", "2026-11-16", 1, **kw)], [srow("260001", "2026-11-09", "2026-11-16")], ["260001"])

    def test_swapped_longitude_and_latitude_are_refused(self):
        self.one(geom=poly(SWAPPED))
        self.refused("outside Philadelphia")

    def test_an_unclosed_ring_is_refused(self):
        self.one(geom=poly(RING[:-1]))
        self.refused("not closed")

    def test_a_non_finite_coordinate_is_refused(self):
        self.one(geom='{"type": "Polygon", "coordinates": [[[NaN, 39.95], [-75.1, 39.95], [-75.1, 39.96], [NaN, 39.95]]]}')
        self.refused("finite")

    def test_geometry_that_is_not_a_polygon_or_not_json_is_refused(self):
        self.one(geom='{"type": "Point", "coordinates": [-75.16, 39.95]}')
        self.refused("not a Polygon")
        self.one(geom="not json")
        self.refused("not JSON")

    def test_an_unusable_area_is_refused(self):
        self.one(area="0")
        self.refused("usable number")
        self.one(area="abc")
        self.refused("usable number")

    def test_rows_and_status_must_pair_up(self):
        self.inputs([prow("260001", "2026-11-16", 1)], [], ["260001"])
        self.refused("no status row")
        self.inputs([], [srow("260001", "2026-11-09", "2026-11-16")], ["260001"])
        self.refused("no polygons")

    def test_last_seen_must_be_the_latest_snapshot(self):
        self.inputs([prow("260001", "2026-11-16", 1)], [srow("260001", "2026-11-09", "2026-11-09")], ["260001"])
        self.refused("latest snapshot")

    def test_the_flag_cannot_clear_before_it_was_last_seen(self):
        self.inputs([prow("260001", "2026-11-16", 1)], [srow("260001", "2026-11-09", "2026-11-16", "2026-11-16")],
                    ["260001"])
        self.refused("not after it was last seen")


class Check(Base):
    def built(self):
        self.basic()
        self.build()

    def test_a_tampered_polygon_count_is_caught(self):
        self.built()
        self.rewrite("260001.geojson", lambda d: d.update(polygon_count=9))
        self.assertTrue(any("polygon_count" in p for p in self.problems()))

    def test_a_polygon_edited_in_one_file_but_not_the_snapshot_is_caught(self):
        self.built()
        self.rewrite("260001.geojson", lambda d: d["features"][0]["properties"].update(area_sqft=1.0))
        self.assertTrue(any("differ from snapshots" in p for p in self.problems()))

    def test_swapped_coordinates_in_a_published_file_are_caught(self):
        self.built()
        self.rewrite("260001.geojson",
                     lambda d: d["features"][0]["geometry"].update(coordinates=[SWAPPED]))
        self.assertTrue(any("outside Philadelphia" in p for p in self.problems()))

    def test_a_bill_with_no_record_in_bills_is_caught_and_none_means_not_checked(self):
        self.built()
        os.remove(os.path.join(self.bills, "2026", "260001.toml"))
        self.assertTrue(any("no record in bills/" in p for p in self.problems()))
        self.assertEqual(Z.check(self.out, None), [])

    def test_a_file_and_an_index_row_must_match(self):
        self.built()
        os.remove(os.path.join(self.out, "index.csv"))
        self.assertEqual(self.problems(), ["index.csv is missing"])
        self.build()
        shutil.copy(os.path.join(self.out, "260001.geojson"), os.path.join(self.out, "260002.geojson"))
        self.assertTrue(any("260002" in p for p in self.problems()))

    def test_an_index_row_that_disagrees_with_its_file_is_caught(self):
        self.built()
        path = os.path.join(self.out, "index.csv")
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        for field, value in (("polygon_count", "9"), ("pending_flag", "cleared"),
                             ("before_state_snapshot", "2026-01-01"), ("city_flag", "999999")):
            fixed = [dict(r) for r in rows]
            fixed[0][field] = value
            write(path, fixed, Z.INDEX_COLS)
            self.assertTrue(any("index.csv disagrees" in p for p in self.problems()), field)
            write(path, rows, Z.INDEX_COLS)
        self.assertEqual(self.problems(), [])

    def test_a_flag_that_contradicts_its_date_is_caught(self):
        self.built()
        self.rewrite("260001.geojson", lambda d: d.update(pending_flag="cleared"))
        self.assertTrue(any("does not match flag_cleared_date" in p for p in self.problems()))

    def test_a_before_state_that_is_not_the_last_seen_snapshot_is_caught(self):
        self.built()
        self.rewrite("260001.geojson", lambda d: d.update(before_state_snapshot="2026-11-09"))
        self.assertTrue(any("not flag_last_seen" in p for p in self.problems()))

    def test_a_wrong_snapshots_seen_count_is_caught(self):
        self.built()
        self.rewrite("260001.geojson", lambda d: d.update(snapshots_seen=5))
        self.assertTrue(any("snapshots_seen" in p for p in self.problems()))


if __name__ == "__main__":
    unittest.main()
