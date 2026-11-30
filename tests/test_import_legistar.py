"""Tests for scripts/import_legistar.py's member-ID rename.

`python -m unittest discover -s tests`. Set IL to test a modified copy of the script.

Member IDs are permanent and joined on everywhere. An old ID left inside a record,
even in a free-text note, points at a member that no longer exists under that name.
"""
import csv
import glob
import importlib.util
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "il", os.environ.get("IL", os.path.join(HERE, "scripts", "import_legistar.py")))
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)


class Rename(unittest.TestCase):

    def test_ids_inside_text_and_nested_values_are_renamed(self):
        for old, new in I.RENAME.items():
            rec = {"member_id": old,
                   "term_evidence": f"exit shared with 2 other member(s) on same date (domb, {old})",
                   "sponsors": [{"member_id": old, "role": "co"}],
                   "votes": {old: "Ayes"}}
            self.assertEqual(I.renamed(rec),
                             {"member_id": new,
                              "term_evidence": f"exit shared with 2 other member(s) on same date (domb, {new})",
                              "sponsors": [{"member_id": new, "role": "co"}],
                              "votes": {new: "Ayes"}})

    def test_only_whole_ids_are_renamed(self):
        for old in I.RENAME:
            self.assertEqual(I.renamed(f"x{old}"), f"x{old}")
            self.assertEqual(I.renamed(f"{old}2"), f"{old}2")

    def test_a_record_with_an_old_id_is_refused(self):
        for old in I.RENAME:
            with self.assertRaises(SystemExit):
                I.assert_no_old_ids(f'{{"term_evidence": "({old})"}}')
        self.assertEqual(I.assert_no_old_ids('{"member_id": "jones"}'), '{"member_id": "jones"}')

    def test_written_records_are_renamed(self):
        old, new = next(iter(I.RENAME.items()))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "members.ndjson")
            I.write_ndjson(path, [{"member_id": old, "term_evidence": f"(jones, {old})"}])
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(json.loads(fh.read()),
                                 {"member_id": new, "term_evidence": f"(jones, {new})"})

    def test_source_and_note_found_under_either_id(self):
        old, new = next(iter(I.RENAME.items()))
        for listed_as in (old, new):
            with tempfile.TemporaryDirectory() as d:
                def put(rel, cols, row):
                    os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                    with open(os.path.join(d, rel), "w", newline="", encoding="utf-8") as fh:
                        w = csv.DictWriter(fh, fieldnames=cols)
                        w.writeheader()
                        w.writerow(row)
                put("export/members.csv", ["member_id", "legistar_names"],
                    {"member_id": old, "legistar_names": "Councilmember X"})
                put("data/council_roster.csv",
                    ["slug", "legistar_name", "full_name", "first_name", "council_terms",
                     "president_terms", "first_seen", "last_seen", "evidence"],
                    {"slug": old, "legistar_name": "Councilmember X", "full_name": "X",
                     "first_name": "X", "council_terms": "", "president_terms": "",
                     "first_seen": "2008-01-24", "last_seen": "2022-06-23", "evidence": ""})
                put("data/council_members.csv", ["slug", "source", "note"],
                    {"slug": listed_as, "source": "https://example.test/x", "note": "n"})
                (rec,) = I.members(d)
                self.assertEqual((rec["member_id"], rec.get("source"), rec.get("note")),
                                 (new, "https://example.test/x", "n"), listed_as)

    def test_published_member_records_carry_no_old_id(self):
        files = glob.glob(os.path.join(HERE, "members", "*.toml"))
        self.assertTrue(files, "no member records found")
        for f in files:
            with open(f, encoding="utf-8") as fh:
                hit = I.OLD_ID.search(fh.read())
            self.assertIsNone(hit, f"{os.path.basename(f)} still carries {hit and hit.group(1)!r}")


if __name__ == "__main__":
    unittest.main()
