"""Tests for scripts/code_refresh_worklist.py.

Written as unittest classes so they run with no extra install
(`python3 -m unittest discover tests`) and are collected unchanged by pytest.
Each test pins a rule that has shipped wrong before; see the script's docstring.
"""
import csv
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import code_refresh_worklist as cr  # noqa: E402

COLS = ["file_number", "year", "status", "outcome", "final_action", "title_num", "section_ref", "src", "title", "url"]


def row(fn, status, outcome, final_action, title="14", src="legistar"):
    return {"file_number": fn, "year": "2026", "status": status, "outcome": outcome,
            "final_action": final_action, "title_num": title, "section_ref": f"Title {title}",
            "src": src, "title": f"bill {fn}", "url": ""}


def write_csv(path, rows, cols=COLS):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


class DateParsing(unittest.TestCase):
    def test_unpadded_dates_order_by_date_not_text(self):
        # Unpadded M/D/YYYY compared as text puts '6/11/2026' AFTER '10/1/2026' ('6' > '1').
        # Parsed, the June date is correctly earlier, and later than December 2019.
        self.assertGreater("6/11/2026", "10/1/2026")   # what a string comparison concludes
        june, oct_, dec = (cr.parse_final_action(x) for x in ("6/11/2026", "10/1/2026", "12/12/2019"))
        self.assertEqual(june, dt.date(2026, 6, 11))
        self.assertLess(june, oct_)
        self.assertGreater(june, dec)

    def test_blank_and_unparseable_are_distinct(self):
        self.assertEqual(cr.parse_final_action(""), cr.BLANK)
        self.assertEqual(cr.parse_final_action("   "), cr.BLANK)
        self.assertEqual(cr.parse_final_action(None), cr.BLANK)
        self.assertEqual(cr.parse_final_action("2026-10-08"), cr.UNPARSEABLE)
        self.assertEqual(cr.parse_final_action("13/45/2026"), cr.UNPARSEABLE)


class EnactedFilter(unittest.TestCase):
    def test_adopted_resolutions_are_excluded_even_when_passed(self):
        # outcome == 'passed' also covers ADOPTED resolutions, which cannot amend the Code.
        rows = [row("1", "ENACTED", "passed", "10/8/2026"),
                row("2", "ADOPTED", "passed", "10/8/2026"),
                row("3", "IN COMMITTEE", "pending", "")]
        self.assertEqual([r["file_number"] for r in cr.enacted(rows)], ["1"])
        self.assertEqual(sum(r["outcome"] == "passed" for r in rows), 2)


class WindowAndCutoff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def run_build(self, rows, cutoff="2026-10-01", worklist=None, cols=COLS):
        path = os.path.join(self.d, "code_sections.csv")
        write_csv(path, rows, cols)
        return cr.build(path, cutoff, dt.date(2026, 11, 1),
                        worklist_path=worklist or os.path.join(self.d, "none.md"),
                        summary_path=os.path.join(self.d, "summary.json"),
                        map_path=os.path.join(self.d, "maps.csv"),
                        leg_path=os.path.join(self.d, "legislation.csv"))

    def test_window_is_strictly_after_and_counts_the_boundary(self):
        rows = [row("on", "ENACTED", "passed", "10/1/2026"),
                row("after", "ENACTED", "passed", "10/2/2026"),
                row("before", "ENACTED", "passed", "9/30/2026"),
                row("blank", "ENACTED", "passed", "")]
        s, after, on, _, _, _ = self.run_build(rows)
        self.assertEqual([r["file_number"] for r in after], ["after"])
        self.assertEqual([r["file_number"] for r in on], ["on"])
        self.assertEqual(s["enacted_blank_final_action"], 1)

    def test_cutoff_read_from_previous_worklist(self):
        wl = os.path.join(self.d, "prev.md")
        with open(wl, "w", encoding="utf-8") as fh:
            fh.write(f"stuff\n{cr.CUTOFF_LINE} 2026-10-01\n")
        s, *_ = self.run_build([row("a", "ENACTED", "passed", "10/8/2026")], cutoff=None, worklist=wl)
        self.assertEqual(s["cutoff"], "2026-10-01")
        self.assertIn("previous worklist", s["cutoff_source"])

    def test_cutoff_fallback_says_so(self):
        s, *_ = self.run_build([row("a", "ENACTED", "passed", "10/8/2026")], cutoff=None)
        self.assertEqual(s["cutoff"], (dt.date(2026, 11, 1) - dt.timedelta(days=60)).isoformat())
        self.assertTrue(s["cutoff_source"].startswith("FALLBACK"))

    def test_titles_reported_even_at_zero(self):
        s, *_ = self.run_build([row("a", "ENACTED", "passed", "10/8/2026", title="16")])
        self.assertEqual(set(s["titles"]), {"14", "4", "15"})
        self.assertEqual(s["titles"]["15"], {"all": 0, "enacted": 0, "window": 0})

    def test_missing_src_column_is_reported_not_assumed(self):
        cols = [c for c in COLS if c != "src"]
        s, after, on, late, has_src, maps = self.run_build([row("a", "ENACTED", "passed", "10/8/2026")], cols=cols)
        self.assertFalse(has_src)
        self.assertIsNone(s["src_split_enacted"])
        self.assertIn("UNAVAILABLE", cr.render(s, after, on, late, has_src, maps))


class MapVersusText(unittest.TestCase):
    def test_map_amendment_routes_to_remapping_alerts(self):
        r = row("260429", "ENACTED", "passed", "10/8/2026", src="inferred")
        self.assertIn("MAP", cr.kind_of(r, {"260429"}))
        self.assertIn("TEXT", cr.kind_of(row("x", "ENACTED", "passed", "10/8/2026"), {"260429"}))
        self.assertIn("unknown", cr.kind_of(r, None))


class ShareDrift(unittest.TestCase):
    def test_flags_only_moves_above_twenty_percent(self):
        prev = {"14": 0.30, "4": 0.04}
        now = {"14": 0.34, "4": 0.06}
        flags = cr.drift(now, prev)
        self.assertEqual([f["title"] for f in flags], ["4"])
        self.assertIsNone(cr.drift(now, None))


class LatePublished(unittest.TestCase):
    """A bill enacted before the cutoff but published as enacted after the last run must be listed.
    260381 is the real case: enacted 9/17/2026, published enacted 10/28, missed by both the Oct 1
    and the Nov 1 date windows."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.d = self.tmp.name
        self.rows = [row("260381", "ENACTED", "passed", "9/17/2026"),     # late: changed 10/28
                     row("old", "ENACTED", "passed", "3/1/2020"),         # long enacted, rewritten by a backfill
                     row("undated", "ENACTED", "passed", ""),             # no final_action, rewritten too
                     row("260429", "ENACTED", "passed", "10/8/2026")]     # in the window by date
        with open(os.path.join(self.d, "legislation.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(["file_number", "last_changed"])
            for fn in ("260381", "old", "undated", "260429"):
                w.writerow([fn, "2026-10-28"])
        write_csv(os.path.join(self.d, "code_sections.csv"), self.rows)

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, prev_enacted=None):
        summ = os.path.join(self.d, "summary.json")
        if prev_enacted is not None:
            with open(summ, "w") as fh:
                json.dump({"enacted_file_numbers": prev_enacted}, fh)
        return cr.build(os.path.join(self.d, "code_sections.csv"), "2026-10-01", dt.date(2026, 11, 1),
                        worklist_path=os.path.join(self.d, "none.md"), summary_path=summ,
                        map_path=os.path.join(self.d, "maps.csv"), leg_path=os.path.join(self.d, "legislation.csv"))

    def test_bootstrap_catches_260381_and_ignores_backfill_rewrites(self):
        s, after, on, late, *_ = self.go()
        self.assertEqual([r["file_number"] for r in after], ["260429"])
        self.assertEqual([r["file_number"] for r in late], ["260381"])   # not 'old', not 'undated'
        self.assertTrue(s["late_basis"].startswith("BOOTSTRAP"))

    def test_previous_set_lists_only_bills_newly_enacted(self):
        s, after, on, late, *_ = self.go(prev_enacted=["old", "undated"])
        self.assertEqual(sorted(r["file_number"] for r in late), ["260381"])
        self.assertIn("previous run", s["late_basis"])

    def test_previous_set_lists_an_undated_new_enactment(self):
        s, after, on, late, *_ = self.go(prev_enacted=["old", "260381"])
        self.assertEqual([r["file_number"] for r in late], ["undated"])

    def test_already_listed_bill_is_not_listed_again(self):
        s, after, on, late, *_ = self.go(prev_enacted=["old", "undated", "260381", "260429"])
        self.assertEqual(late, [])

    def test_summary_stores_the_enacted_set_for_next_run(self):
        s, *_ = self.go()
        self.assertEqual(set(s["enacted_file_numbers"]), {"260381", "old", "undated", "260429"})


if __name__ == "__main__":
    unittest.main()
