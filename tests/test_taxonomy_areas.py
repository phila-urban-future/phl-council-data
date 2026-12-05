"""taxonomy/bill_areas.csv: an assertion on the OUTPUT, not on the rules that made it.

Reads the committed file and the feed, and checks what a reader relies on: every bill has exactly
one area, from the published list; a bill with topics lands in an area one of its topics belongs
to (so no rule can quietly send a tagged bill elsewhere); ceremonial and honorary bills are
ceremonial; every row names a bill in the feed and is what the rules give that bill now; and the
rules run over every bill in the feed without stopping. Bills the weekly harvest added after the file
was built, and rows for bills Legistar has since re-issued under a new number, are counted, not failed. Set LEGISLATION to point at another legislation.csv. A missing
file is an error.
"""
import collections
import csv
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "taxonomy"))
import build_areas as B  # noqa: E402

for _m in ("build_areas", "rules"):
    sys.modules.pop(_m, None)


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
        # stops (SystemExit) if any bill in the feed cannot be classified
        cls.current = {r["file_number"]: r for r in B.classify(cls.leg, cls.topics, cls.t2a, B.area_order())}

    def test_one_area_per_bill(self):
        got = collections.Counter(r["file_number"] for r in self.areas)
        self.assertEqual([k for k, n in got.items() if n > 1], [], "a bill appears twice")
        self.assertTrue(got)

    def test_the_rules_run_over_every_bill_in_the_feed(self):
        self.assertEqual(len(self.current), len({r["file_number"] for r in self.leg}))

    def test_every_row_is_a_bill_in_the_feed_and_is_current(self):
        # Legistar re-issues an amended bill under a new number (260639 -> 260639-A) and drops the old one.
        # A row keyed by the old number is a rename the next rebuild picks up, not a missing bill: report it
        # and carry on, as for newer bills, so a re-issue cannot block the weekly publish.
        reissued = {}
        for r in self.areas:
            fn = r["file_number"]
            if fn not in self.current:
                succ = [k for k in self.current if re.fullmatch(re.escape(fn) + r"-[A-Z]{1,2}", k)]
                if len(succ) == 1:
                    reissued[fn] = succ[0]
        if reissued:
            print(f"\nbill_areas.csv: {len(reissued)} row(s) for re-issued bills, rekey on the next build: "
                  + ", ".join(f"{a} -> {b}" for a, b in sorted(reissued.items())), file=sys.stderr)
        missing = [r["file_number"] for r in self.areas
                   if r["file_number"] not in self.current and r["file_number"] not in reissued]
        self.assertEqual(missing[:10], [], f"{len(missing)} rows name no bill in the feed")
        stale = [r["file_number"] for r in self.areas
                 if r["file_number"] in self.current and r != self.current[r["file_number"]]]
        self.assertEqual(stale[:10], [], f"{len(stale)} rows are stale: rerun python taxonomy/build_areas.py")

    def test_newer_bills_are_counted_not_failed(self):
        newer = set(self.current) - {r["file_number"] for r in self.areas}
        print(f"\nbill_areas.csv: {len(self.areas)} rows; {len(newer)} newer bills not in it yet", file=sys.stderr)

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
            leg = kind.get(r["file_number"])
            if leg is None:
                continue  # reported by test_every_row_is_a_bill_in_the_feed_and_is_current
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
