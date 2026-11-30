"""Tests for scripts/import_legistar.py's member-ID rename.

`python -m unittest discover -s tests`. Set IL to test a modified copy of the script.

Member IDs are permanent and joined on everywhere. An old ID left inside a record,
even in a free-text note, points at a member that no longer exists under that name.
"""
import glob
import importlib.util
import os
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

    def test_published_member_records_carry_no_old_id(self):
        files = glob.glob(os.path.join(HERE, "members", "*.toml"))
        self.assertTrue(files, "no member records found")
        for f in files:
            with open(f, encoding="utf-8") as fh:
                hit = I.OLD_ID.search(fh.read())
            self.assertIsNone(hit, f"{os.path.basename(f)} still carries {hit and hit.group(1)!r}")


if __name__ == "__main__":
    unittest.main()
