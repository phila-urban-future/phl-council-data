"""Every member ID in the published feed is the one the current ID rule makes.

An assertion on the committed output, not on the slug code: it re-derives each
sponsor and vote row's member_id from its Legistar name and year with
build_db.member_id_for(), so an ID written by an older rule (Quiñones Sánchez
was `qui_ones_s_nchez` until 2026-11-30, 7,055 rows) fails here whatever its
spelling. The files that carry IDs without a Legistar name must then use only
IDs that sponsor and vote rows produce.

Runs from the repository root, where data/ is committed. A missing file is an
error, not a skip: this repo publishes the feed.
"""
import csv
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build_db as B  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
NAMED = ("data/processed/sponsors.csv", "data/processed/votes.csv")
ID_ONLY = (("data/processed/committee_votes.csv", "member_id"),
           ("data/processed/member_terms.csv", "member_id"),
           ("data/council_members.csv", "slug"),
           ("data/council_roster.csv", "slug"),
           ("export/members.csv", "member_id"))


def rows(rel):
    path = os.path.join(ROOT, rel)
    if not os.path.exists(path):
        raise AssertionError(f"{rel} is missing; the feed is committed in this repo")
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class FeedIds(unittest.TestCase):

    def test_named_rows_carry_the_derived_id(self):
        bad, n = {}, 0
        for rel in NAMED:
            for r in rows(rel):
                n += 1
                year = int(r["year"]) if r["year"] else None
                want, _ = B.member_id_for(r["legistar_name"], year)
                if want != r["member_id"]:
                    key = (rel, r["legistar_name"], r["member_id"], want)
                    bad[key] = bad.get(key, 0) + 1
        self.assertGreater(n, 0, "no sponsor or vote rows read")
        self.assertEqual(bad, {}, "member_id differs from what member_id_for() makes: "
                                  "(file, legistar_name, committed, derived) -> rows")

    def test_id_only_files_use_known_ids(self):
        known = {r["member_id"] for rel in NAMED for r in rows(rel)}
        for rel, col in ID_ONLY:
            got = {r[col] for r in rows(rel) if r[col]}
            self.assertTrue(got, f"{rel}: no IDs read from {col!r}")
            self.assertEqual(sorted(got - known), [], f"{rel}: IDs no sponsor or vote row produces")


if __name__ == "__main__":
    unittest.main()
