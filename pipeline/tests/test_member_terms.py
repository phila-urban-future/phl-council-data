"""Tests for member_terms.py: seat parsing, and that no seat is double-held."""
import collections
import csv
import datetime as dt
import os
import sys
import unittest

PIPELINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(PIPELINE)  # the repository root, where data/ is committed
sys.path.insert(0, PIPELINE)
os.chdir(ROOT)
import member_terms as M  # noqa: E402


class Parse(unittest.TestCase):
    def test_two_seats(self):
        t = M.parse_terms("District 7: January 4, 1988 – January 6, 1992; "
                          "At-large: July 15, 2004 – January 2, 2012")
        self.assertEqual([(x["seat"], x["district"], x["start"], x["end"]) for x in t],
                         [("district", "7", "1988-01-04", "1992-01-06"),
                          ("at-large", "", "2004-07-15", "2012-01-02")])

    def test_open_term_has_blank_end(self):
        (t,) = M.parse_terms("District 8: January 2, 2012 – present")
        self.assertEqual((t["end"], t["end_precision"]), ("", ""))

    def test_partial_dates_cover_the_whole_period(self):
        (t,) = M.parse_terms("District 7: 1996–2006")
        self.assertEqual((t["start"], t["end"], t["start_precision"]),
                         ("1996-01-01", "2006-12-31", "year"))
        (t,) = M.parse_terms("At-large: c. 1980 – October 3, 2005")
        self.assertEqual(t["start"], "1980-01-01")
        (t,) = M.parse_terms("At-large: January 7, 2008 – February 2014")
        self.assertEqual((t["end"], t["end_precision"]), ("2014-02-28", "month"))

    def test_unknown_seat_fails_loudly(self):
        with self.assertRaises(ValueError):
            M.parse_terms("Ward 5: January 1, 2000 – present")


class Roster(unittest.TestCase):
    rows = M.build()

    def test_no_seat_double_held_since_2000(self):
        # Year-precision terms (1996-2006, 2006-2008) overlap at their edges by
        # construction, so the check is limited to day-precision dates.
        exact = [r for r in self.rows if r["start_precision"] == "day"
                 and r["end_precision"] in ("day", "")]
        day, today = dt.date(2000, 1, 1), dt.date.today()
        while day <= today:
            seats = collections.Counter(r["district"] or "at-large"
                                        for r in M.holders(exact, day.isoformat()))
            for seat, n in seats.items():
                limit = 7 if seat == "at-large" else 1
                self.assertLessEqual(n, limit, f"{seat} held by {n} on {day}")
            day += dt.timedelta(days=1)

    def test_full_council_now(self):
        seats = collections.Counter(r["district"] or "at-large"
                                    for r in M.holders(self.rows, dt.date.today().isoformat()))
        self.assertEqual(seats, collections.Counter({**{str(d): 1 for d in range(1, 11)},
                                                     "at-large": 7}))

    def test_published_file_is_current(self):
        with open(M.OUT, newline="", encoding="utf-8") as fh:
            published = list(csv.DictReader(fh))
        self.assertEqual(published, self.rows,
                         "run `python member_terms.py` after editing council_members.csv")



class IDs(unittest.TestCase):
    """member_terms.csv is joined to the records on member_id, so its IDs must be
    the published ones. A term under any other ID drops that member from every
    join without an error (Quiñones Sánchez was `qui_ones_s_nchez` here)."""

    def test_every_member_id_is_a_published_member(self):
        import glob
        import tomllib
        published = set()
        for f in glob.glob(os.path.join(ROOT, "members", "*.toml")):
            with open(f, "rb") as fh:
                published.add(tomllib.load(fh)["member_id"])
        self.assertTrue(published, "no member records found")
        self.assertEqual({r["member_id"] for r in M.build()}, published,
                         "council_members.csv must list every published member under the same ID: "
                         "add or rename the row, then run `python member_terms.py`")

    def test_accented_names_slug_to_the_published_id(self):
        import build_db
        for name in ("Councilmember Quiñones Sánchez", "Councilmember Sanchez"):
            self.assertEqual(build_db.member_id_for(name)[0], "quinones_sanchez", name)
        # Characters that are not accented Latin letters still separate, as before.
        for name in ("Councilmember O'Rourke", "Councilmember O\u2019Rourke"):
            self.assertEqual(build_db.member_id_for(name)[0], "o_rourke", name)
        self.assertEqual(build_db.slugify("s\u00f8ren"), "s_ren")
        with self.assertRaises(ValueError):
            build_db.slugify("\u0394\u03b7\u03bc")

if __name__ == "__main__":
    unittest.main()
