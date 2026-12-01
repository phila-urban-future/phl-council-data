"""taxonomy/bill_areas.csv: an assertion on the OUTPUT, not on the rules that made it.

Reads the committed file and the feed, and checks what a reader relies on: every bill has exactly
one area, from the published list; a bill with topics lands in an area one of its topics belongs
to (so no rule can quietly send a tagged bill elsewhere); ceremonial and honorary bills are
ceremonial; and the file is complete against the feed. Set LEGISLATION to point at another
legislation.csv. A missing file is an error.
"""
import collections
import csv
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "taxonomy"))
import build_areas as B  # noqa: E402


def read(path):
    if not os.path.exists(path):
        raise AssertionError(f"{path} is missing")
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class BillAreas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.areas = read(os.path.join(ROOT, "taxonomy", "bill_areas.csv"))
        cls.ids = [r["area_id"] for r in read(os.path.join(ROOT, "taxonomy", "shared_areas.csv"))]
        cls.leg = read(os.environ.get("LEGISLATION", os.path.join(ROOT, "data", "processed", "legislation.csv")))
        cls.topics = {r["file_number"]: [t for t in r["topics"].split("; ") if t]
                      for r in read(os.path.join(ROOT, "taxonomy", "bill_topics.csv"))}
        cls.t2a = B.topic_areas()

    def test_one_area_per_bill_and_complete(self):
        got = collections.Counter(r["file_number"] for r in self.areas)
        self.assertEqual([k for k, n in got.items() if n > 1], [], "a bill appears twice")
        self.assertEqual(sorted({r["file_number"] for r in self.leg} ^ set(got)), [],
                         "bill_areas.csv and the feed disagree on which bills exist: rerun build_areas.py")

    def test_every_area_is_published(self):
        self.assertEqual(sorted({r["area_id"] for r in self.areas} - set(self.ids)), [])

    def test_a_tagged_bill_lands_in_one_of_its_topics_areas(self):
        bad = []
        for r in self.areas:
            if r["area_basis"] != "topics":
                continue
            ok = {self.t2a[t] for t in self.topics[r["file_number"]]}
            if r["area_id"] not in ok:
                bad.append((r["file_number"], r["area_id"], sorted(ok)))
        self.assertEqual(bad[:5], [])
        self.assertTrue(any(r["area_basis"] == "topics" for r in self.areas), "no topic-based rows read")

    def test_ceremonial_follows_work_kind_and_honorary_titles(self):
        kind = {r["file_number"]: r for r in self.leg}
        for r in self.areas:
            leg = kind[r["file_number"]]
            if leg["work_kind"] == "ceremonial":
                self.assertEqual(r["area_id"], "ceremonial", r["file_number"])
            if r["area_basis"] == "honorary_title":
                self.assertTrue(B.HONORARY_RE.search(leg["title"]), r["file_number"])
            if r["area_id"] == "ceremonial":
                self.assertIn(r["area_basis"], ("work_kind", "honorary_title"), r["file_number"])

    def test_city_property_is_only_the_routine_topics(self):
        for r in self.areas:
            if r["area_id"] == "city_property":
                self.assertTrue(set(self.topics[r["file_number"]]) & set(B.TOPIC_AREA_OVERRIDE), r["file_number"])


if __name__ == "__main__":
    unittest.main()
