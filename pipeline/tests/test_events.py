"""Tests for events.py: the action map, event identity, and first_seen stamping.

unittest, so `python3 -m unittest discover tests` runs them with no install.
Alerts key on these rules: a wrong id or a lost first_seen_utc re-sends old
news to every subscriber.
"""
import csv
import os
import sys
import unittest

PIPELINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(PIPELINE)  # the repository root, where data/ is committed
sys.path.insert(0, PIPELINE)
import events as E  # noqa: E402

AMAP = E.load_map(os.path.join(ROOT, E.ACTION_MAP))


def act(fn, action, date="10/29/2026", body="CITY COUNCIL", result="", tally=""):
    return {"file_number": fn, "action": action, "action_date": date, "body": body,
            "result": result, "tally": tally}


class ActionMap(unittest.TestCase):
    def test_one_action_can_be_two_events(self):
        ev, _ = E.action_events([act("260910", "Introduced and Referred")], AMAP)
        self.assertEqual(sorted(e["event_type"] for e in ev.values()), ["introduced", "referred"])

    def test_backtick_and_case_variants_match(self):
        types, _, known = E.classify("ORDERED PLACED ON THIS DAY`S FIRST READING CALENDAR",
                                     "CITY COUNCIL", "", AMAP)
        self.assertTrue(known)
        self.assertEqual(types, ["first_reading"])

    def test_failed_result_turns_passed_into_failed(self):
        types, _, _ = E.classify("PASSED", "CITY COUNCIL", "Fail", AMAP)
        self.assertEqual(types, ["failed"])

    def test_no_action_taken_depends_on_body(self):
        self.assertEqual(E.classify("NO ACTION TAKEN", "MAYOR", "", AMAP)[0], ["mayor_no_action"])
        self.assertEqual(E.classify("NO ACTION TAKEN", "CITY COUNCIL", "", AMAP)[0], ["other"])

    def test_unknown_action_is_other_and_reported(self):
        ev, unmapped = E.action_events([act("1", "SOMETHING NEW")], AMAP)
        (e,) = ev.values()
        self.assertEqual((e["event_type"], e["alert"]), ("other", "0"))
        self.assertEqual(unmapped["SOMETHING NEW"], 1)

    def test_blank_action_yields_nothing(self):
        ev, _ = E.action_events([act("1", "")], AMAP)
        self.assertEqual(ev, {})

    def test_identical_rows_collapse_and_id_is_stable(self):
        rows = [act("1", "HEARING HELD", body="Committee on Rules")] * 2
        a, _ = E.action_events(rows, AMAP)
        b, _ = E.action_events(rows[:1], AMAP)
        self.assertEqual(len(a), 1)
        self.assertEqual(set(a), set(b))

    def test_published_record_is_fully_mapped(self):
        # Every action string in the published record must be in the action map. CI points ACTIONS_CSV at
        # the open data's flattened actions.csv (scripts/build_csv.py); run by hand it falls back to the
        # build's own data/processed/actions.csv and skips when neither exists. Setting ACTIONS_CSV to a
        # file that is missing is an error, never a skip: a skipped guard looks the same as a passing one.
        env = os.environ.get("ACTIONS_CSV")
        if env and not os.path.exists(env):
            self.fail(f"ACTIONS_CSV={env} does not exist")
        path = env or os.path.join(ROOT, E.ACTIONS)
        if not os.path.exists(path):
            self.skipTest("no published actions.csv (set ACTIONS_CSV to check it against the open data)")
        with open(path, newline="", encoding="utf-8") as fh:
            rows = [{**r, "action_date": r.get("action_date") or r.get("date", "")} for r in csv.DictReader(fh)]
        self.assertGreater(len(rows), 0, "the actions file is empty")
        _, unmapped = E.action_events(rows, AMAP)
        self.assertEqual(dict(unmapped), {})


class Stamping(unittest.TestCase):
    def events(self, *actions):
        return E.action_events(list(actions), AMAP)[0]

    def test_first_build_is_all_baseline(self):
        ev = self.events(act("1", "SIGNED", body="MAYOR"))
        E.stamp(ev, {}, "T1", retype=False)
        (e,) = ev.values()
        self.assertEqual((e["first_seen_utc"], e["baseline"]), ("T1", "1"))

    def test_prior_first_seen_is_kept_and_new_events_are_news(self):
        old = self.events(act("1", "HEARING HELD", body="Committee on Rules"))
        E.stamp(old, {}, "T1", retype=False)
        ev = self.events(act("1", "HEARING HELD", body="Committee on Rules"),
                         act("1", "PASSED", date="11/06/2026"))
        n_new = E.stamp(ev, old, "T2", retype=False)
        got = {e["event_type"]: (e["first_seen_utc"], e["baseline"]) for e in ev.values()}
        self.assertEqual(got["hearing_held"], ("T1", "1"))
        self.assertEqual(got["passed"], ("T2", "0"))
        self.assertEqual(n_new, 1)

    def test_same_day_new_action_is_news_without_retype(self):
        # A vote posted after a READ on the same session day is real news.
        old = self.events(act("1", "READ"))
        E.stamp(old, {}, "T1", retype=False)
        ev = self.events(act("1", "READ"), act("1", "PASSED"))
        E.stamp(ev, old, "T2", retype=False)
        passed = next(e for e in ev.values() if e["event_type"] == "passed")
        self.assertEqual((passed["first_seen_utc"], passed["baseline"]), ("T2", "0"))

    def test_retype_inherits_and_is_not_news(self):
        old = self.events(act("1", "RECESSED", body="Committee on Rules"))
        E.stamp(old, {}, "T1", retype=False)
        for e in old.values():
            e["event_type"] = "other"  # as if the map used to say other
        old = {E.event_id("action", "1", "other", "2026-10-29", "Committee on Rules"): next(iter(old.values()))}
        ev = self.events(act("1", "RECESSED", body="Committee on Rules"))
        n_new = E.stamp(ev, old, "T2", retype=True)
        (e,) = ev.values()
        self.assertEqual((e["first_seen_utc"], e["baseline"], n_new), ("T1", "1", 0))


class Watch(unittest.TestCase):
    def test_watch_rows_keep_seen_time_and_baseline(self):
        rows = [
            {"seen_utc": "2026-10-29T19:45:57Z", "event": "baseline_item_added", "meeting_id": "9",
             "body": "CITY COUNCIL", "meeting_date": "2026-10-01", "file_number": "260298", "detail": "x"},
            {"seen_utc": "2026-10-29T23:57:55Z", "event": "new_file_number", "meeting_id": "9",
             "body": "CITY COUNCIL", "meeting_date": "2026-10-29", "file_number": "260910", "detail": "y"},
        ]
        ev = sorted(E.watch_events(rows).values(), key=lambda e: e["file_number"])
        self.assertEqual([(e["event_type"], e["baseline"]) for e in ev],
                         [("on_agenda", "1"), ("introduced", "0")])
        self.assertEqual(ev[1]["first_seen_utc"], "2026-10-29T23:57:55Z")


if __name__ == "__main__":
    unittest.main()
