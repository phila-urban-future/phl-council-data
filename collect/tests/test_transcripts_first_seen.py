"""Tests for transcripts_enumerate.stamp_first_seen (run: python3 -m unittest discover tests)."""
import csv
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import transcripts_enumerate as te  # noqa: E402


def rows(*ids):
    return [{"transcript_id": i, "doc_type": "30"} for i in ids]


def write_manifest(path, ids):
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["transcript_id", "doc_type"])
        w.writeheader()
        w.writerows(rows(*ids))


class StampFirstSeen(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.side = os.path.join(self.d, "first_seen.csv")
        self.man = os.path.join(self.d, "manifest.csv")

    def test_first_run_marks_everything_already_listed_as_baseline_with_no_timestamp(self):
        write_manifest(self.man, ["1", "2"])
        seen, new = te.stamp_first_seen(rows("1", "2"), self.side, self.man, now="2026-12-01T00:00:00Z")
        self.assertEqual({k: (v["baseline"], v["first_seen_utc"]) for k, v in seen.items()},
                         {"1-30": ("1", ""), "2-30": ("1", "")})

    def test_a_transcript_not_in_the_prior_manifest_gets_the_run_time(self):
        write_manifest(self.man, ["1"])
        te.stamp_first_seen(rows("1"), self.side, self.man, now="2026-12-01T00:00:00Z")
        seen, new = te.stamp_first_seen(rows("1", "2"), self.side, self.man, now="2026-12-08T00:00:00Z")
        self.assertEqual(new, ["2-30"])
        self.assertEqual((seen["2-30"]["baseline"], seen["2-30"]["first_seen_utc"]), ("0", "2026-12-08T00:00:00Z"))

    def test_an_existing_stamp_is_never_overwritten(self):
        write_manifest(self.man, [])
        te.stamp_first_seen(rows("9"), self.side, self.man, now="2026-12-01T00:00:00Z")
        seen, new = te.stamp_first_seen(rows("9"), self.side, self.man, now="2027-03-01T00:00:00Z")
        self.assertEqual(new, [])
        self.assertEqual(seen["9-30"]["first_seen_utc"], "2026-12-01T00:00:00Z")

    def test_a_transcript_that_leaves_the_listing_keeps_its_stamp(self):
        write_manifest(self.man, [])
        te.stamp_first_seen(rows("7", "8"), self.side, self.man, now="2026-12-01T00:00:00Z")
        seen, _ = te.stamp_first_seen(rows("8"), self.side, self.man, now="2026-12-08T00:00:00Z")
        self.assertIn("7-30", seen)

    def test_baseline_is_decided_only_on_the_first_run(self):
        # A later run must not reclassify a new transcript just because an old manifest lists it.
        write_manifest(self.man, ["1"])
        te.stamp_first_seen(rows("1"), self.side, self.man, now="2026-12-01T00:00:00Z")
        write_manifest(self.man, ["1", "2"])
        seen, _ = te.stamp_first_seen(rows("1", "2"), self.side, self.man, now="2026-12-08T00:00:00Z")
        self.assertEqual(seen["2-30"]["baseline"], "0")

    def test_sidecar_on_disk_matches_what_is_returned(self):
        write_manifest(self.man, [])
        seen, _ = te.stamp_first_seen(rows("3", "1", "2"), self.side, self.man, now="2026-12-01T00:00:00Z")
        with open(self.side, newline="") as fh:
            disk = [r["transcript_key"] for r in csv.DictReader(fh)]
        self.assertEqual(disk, sorted(seen))
        self.assertFalse(os.path.exists(self.side + ".part"))


if __name__ == "__main__":
    unittest.main()
