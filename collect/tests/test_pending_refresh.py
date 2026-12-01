"""Tests for pending_refresh.py: which items the daily run re-fetches.

unittest, so `python3 -m unittest discover tests` runs them with no install.

The daily run restarts from the weekly scrape every day and re-fetches only
what this module selects. Anything it fails to select is rebuilt from the
stale weekly copy, so its new status and rows revert and verify_history.py
fails the run. 2026-11-29: bills 260639, 260640 and 260708 were reported out of
committee on 11/24, fell out of the live set (REPORTED FAVORABLY is outcome
"other"), and every daily run that week failed.
"""
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "pipeline"))  # build_db lives beside, not in, collect/
import build_db  # noqa: E402
import pending_refresh as P  # noqa: E402

COLS = ["file_number", "year", "outcome", "status", "last_changed"]


def write_legislation(path, rows):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow({**{"year": "2026", "last_changed": "2026-10-01"}, **r})


def live(rows, **kw):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "legislation.csv")
        write_legislation(path, rows)
        return P.live_file_numbers(path, **kw)


class LiveSet(unittest.TestCase):
    def test_reported_out_bill_is_live(self):
        # The incident: outcome "other", waiting for its vote.
        self.assertEqual(live([{"file_number": "260639", "outcome": "other",
                                "status": "REPORTED FAVORABLY, SUSPENSION"}]), {"260639"})

    def test_an_unknown_new_outcome_defaults_to_live(self):
        self.assertEqual(live([{"file_number": "1", "outcome": "some-new-bucket"}]), {"1"})

    def test_finished_bills_are_not_live(self):
        rows = [{"file_number": "1", "outcome": "passed"}, {"file_number": "2", "outcome": "died"}]
        self.assertEqual(live(rows), set())

    def test_pending_and_in_committee_stay_live(self):
        rows = [{"file_number": "1", "outcome": "pending"},
                {"file_number": "2", "outcome": "in-or-held-committee"}]
        self.assertEqual(live(rows), {"1", "2"})

    def test_an_earlier_term_is_not_live(self):
        self.assertEqual(live([{"file_number": "1", "year": "2019", "outcome": "pending"}]), set())

    def test_a_bill_changed_since_the_weekly_scrape_is_live_even_if_finished(self):
        # Passed on the 24th: no longer "live", but the weekly copy predates it.
        rows = [{"file_number": "1", "outcome": "passed", "last_changed": "2026-11-24"},
                {"file_number": "2", "outcome": "passed", "last_changed": "2026-11-20"}]
        self.assertEqual(live(rows, changed_since="2026-11-23"), {"1"})

    def test_changed_on_the_scrape_date_counts_and_the_day_before_does_not(self):
        rows = [{"file_number": "1", "outcome": "died", "last_changed": "2026-11-23"},
                {"file_number": "2", "outcome": "died", "last_changed": "2026-11-22"}]
        self.assertEqual(live(rows, changed_since="2026-11-23"), {"1"})

    def test_changed_since_ignores_the_term_cutoff(self):
        rows = [{"file_number": "1", "year": "2019", "outcome": "died", "last_changed": "2026-11-24"}]
        self.assertEqual(live(rows, changed_since="2026-11-23"), {"1"})

    def test_blank_or_malformed_last_changed_forces_nothing(self):
        rows = [{"file_number": "1", "outcome": "died", "last_changed": ""},
                {"file_number": "2", "outcome": "died", "last_changed": "11/24/2026"},
                {"file_number": "3", "outcome": "died", "last_changed": "tomorrow"}]   # sorts after any ISO date
        self.assertEqual(live(rows, changed_since="2026-11-23"), set())

    def test_without_since_nothing_is_forced_in(self):
        rows = [{"file_number": "1", "outcome": "passed", "last_changed": "2026-11-24"}]
        self.assertEqual(live(rows), set())

    def test_since_must_be_an_iso_date(self):
        with self.assertRaises(ValueError):
            live([], changed_since="11/23/2026")

    def test_the_incident_replayed(self):
        # State published by the 2026-11-24 daily run, plus controls.
        rows = [{"file_number": f, "outcome": "other", "status": "REPORTED FAVORABLY, SUSPENSION",
                 "last_changed": "2026-11-24"} for f in ("260639", "260640", "260708")]
        rows += [{"file_number": "260999", "outcome": "in-or-held-committee"},
                 {"file_number": "250001", "outcome": "passed", "last_changed": "2026-05-01"}]
        self.assertEqual(live(rows, changed_since="2026-11-23"),
                         {"260639", "260640", "260708", "260999"})


class Vocabulary(unittest.TestCase):
    """pending_refresh must agree with what build_db.outcome() actually emits."""

    def test_every_finished_status_is_terminal(self):
        for status in sorted(build_db.PASSED | build_db.DIED):
            self.assertIn(build_db.outcome(status), P.TERMINAL, status)

    def test_no_unfinished_status_is_terminal(self):
        for status in sorted(build_db.STUCK) + ["IN COUNCIL", "IN COUNCIL - FINAL PASSAGE",
                                                 "REPORTED FAVORABLY", "SOMETHING NOBODY HAS SEEN"]:
            self.assertNotIn(build_db.outcome(status), P.TERMINAL, status)


class Tags(unittest.TestCase):
    def test_the_date_comes_from_the_release_tag(self):
        self.assertEqual(P.scrape_date_from_tag("harvest-2026-11-23-45264499581"), "2026-11-23")

    def test_anything_else_is_refused(self):
        for bad in ("", None, "harvest-latest", "release-2026-11-23-1", "harvest-11-23-2026-1"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                P.scrape_date_from_tag(bad)


class Main(unittest.TestCase):
    """main() end to end in a scratch directory (the module reads relative paths)."""

    def setUp(self):
        self.old = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        os.makedirs("grid")
        with open("grid/_manifest.json", "w") as fh:
            json.dump({"2026|Bill": {"complete": True}, "2025|Bill": {"complete": True}}, fh)
        write_legislation("data/processed/legislation.csv", [
            {"file_number": "260639", "outcome": "other", "last_changed": "2026-11-24"},
            {"file_number": "250001", "outcome": "passed", "last_changed": "2026-11-24"},
            {"file_number": "250002", "outcome": "passed", "last_changed": "2026-05-01"},
        ])
        with open("details.jsonl", "w") as fh:
            for fn in ("260639", "250001", "250002"):
                fh.write(json.dumps({"file_number": fn}) + "\n")

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def run_main(self, *argv):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = P.main(list(argv))
        return code, err.getvalue()

    def kept(self):
        with open("details.jsonl") as fh:
            return {json.loads(line)["file_number"] for line in fh}

    def complete(self, key):
        with open("grid/_manifest.json") as fh:
            return json.load(fh)[key]["complete"]

    def test_clears_live_and_changed_items_only(self):
        code, _ = self.run_main("2026", "--since-tag", "harvest-2026-11-23-1")
        self.assertEqual(code, 0)
        self.assertEqual(self.kept(), {"250002"})          # 260639 live, 250001 changed since
        self.assertFalse(self.complete("2026|Bill"))
        self.assertTrue(self.complete("2025|Bill"))

    def test_dry_run_changes_nothing(self):
        code, _ = self.run_main("2026", "--since", "2026-11-23", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(self.kept(), {"260639", "250001", "250002"})

    def test_in_ci_a_missing_scrape_date_fails_loudly(self):
        old = os.environ.get("GITHUB_ACTIONS")
        os.environ["GITHUB_ACTIONS"] = "true"
        try:
            code, err = self.run_main("2026")
            self.assertEqual(code, 2)
            self.assertIn("required", err)
            self.assertEqual(self.kept(), {"260639", "250001", "250002"})
            self.assertEqual(self.run_main("2026", "--since-tag", "harvest-2026-11-23-1")[0], 0)
        finally:
            if old is None:
                os.environ.pop("GITHUB_ACTIONS", None)
            else:
                os.environ["GITHUB_ACTIONS"] = old

    def test_locally_a_missing_scrape_date_only_warns(self):
        os.environ.pop("GITHUB_ACTIONS", None)
        self.assertEqual(self.run_main("2026", "--dry-run")[0], 0)

    def test_a_bad_invocation_fails_loudly(self):
        for argv in (["2026", "--since-tag", "nonsense"], ["2026", "--since", "11/23/2026"],
                     ["2026", "--since", "2026-11-23", "--since-tag", "harvest-2026-11-23-1"],
                     ["2026", "--since-tag"], []):
            code, err = self.run_main(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("usage", err, argv)
        self.assertEqual(self.kept(), {"260639", "250001", "250002"})


if __name__ == "__main__":
    unittest.main()
