"""Tests for scripts/import_legistar.py.

`python -m unittest discover -s tests`. Set IL to test a modified copy of the script.

Member IDs are permanent and joined on everywhere. The collection step now makes them
correctly (pipeline/tests/test_feed_ids.py checks the feed), so the importer passes them
through untouched. These tests pin that: no rename step, and the published member records
carry exactly the roster's IDs.
"""
import csv
import glob
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "il", os.environ.get("IL", os.path.join(HERE, "scripts", "import_legistar.py")))
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)


class IdsPassThrough(unittest.TestCase):

    def test_records_are_written_as_given(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "members.ndjson")
            I.write_ndjson(path, [{"member_id": "quinones_sanchez", "term_evidence": "(jones, domb)"}])
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(),
                                 '{"member_id": "quinones_sanchez", "term_evidence": "(jones, domb)"}\n')

    def test_there_is_no_rename_step(self):
        for name in ("RENAME", "OLD_ID", "mid", "renamed", "assert_no_old_ids"):
            self.assertFalse(hasattr(I, name), f"{name} came back: fix the ID where it is made")

    def test_published_member_records_are_the_rosters_ids(self):
        with open(os.path.join(HERE, "data", "council_roster.csv"), newline="", encoding="utf-8") as fh:
            roster = {r["slug"] for r in csv.DictReader(fh)}
        files = glob.glob(os.path.join(HERE, "members", "*.toml"))
        self.assertTrue(files, "no member records found")
        ids = set()
        for f in files:
            with open(f, encoding="utf-8") as fh:
                line = next(l for l in fh if l.startswith("member_id = "))
            ids.add(line.split('"')[1])
        self.assertEqual(sorted(ids ^ roster), [], "member records and the roster disagree on IDs")


if __name__ == "__main__":
    unittest.main()
