"""Tests for analysis/release.py (needs numpy).

`python -m unittest discover -s tests`. Set RL to test a modified copy of the script
(place it inside analysis/ so its imports resolve).
"""
import datetime as dt
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "rl", os.environ.get("RL", os.path.join(HERE, "analysis", "release.py")))
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
D = dt.date


def sig(z, noise, opp, low=0, obs=10, term="2024-2027", s="cosponsor", a="a", b="b"):
    return {"as_of": "x", "term": term, "signal": s, "a": a, "b": b, "z": z, "z_noise": noise,
            "opportunities": opp, "observed": obs, "expected": 5.0, "low_expected": low}


class FutureRoster(unittest.TestCase):
    """A 2028 roster change needs no code change: terms and eras both come from data."""

    def test_terms_through_2028(self):
        self.assertEqual([t[0] for t in R.terms_through(D(2025, 6, 1), D(2029, 2, 1))],
                         ["2024-2027", "2028-2031"])
        (_, s, e), (_, s2, e2) = R.terms_through(D(2025, 6, 1), D(2029, 2, 1))
        self.assertEqual((s, e, s2, e2), (D(2025, 6, 1), D(2028, 1, 2), D(2028, 1, 3), D(2029, 2, 1)))

    def test_a_2028_roster_change_cuts_an_era(self):
        win = {"stay": [(D(2024, 1, 1), None)],
               "leaves": [(D(2024, 1, 1), D(2028, 1, 3))],
               "arrives": [(D(2028, 1, 3), None)]}
        self.assertEqual(R.NM.eras_for(win, D(2027, 6, 1), D(2028, 6, 1)),
                         [(D(2027, 6, 1), D(2028, 1, 3)), (D(2028, 1, 3), D(2028, 6, 2))])


class Moved(unittest.TestCase):

    def test_a_real_move_is_flagged(self):
        self.assertTrue(R.moved(sig(1.0, 0.1, 100), sig(3.5, 0.1, 110)))

    def test_no_new_events_is_never_news(self):
        self.assertFalse(R.moved(sig(1.0, 0.1, 100), sig(3.5, 0.1, 100)))

    def test_small_or_noisy_moves_are_not_news(self):
        self.assertFalse(R.moved(sig(1.0, 0.1, 100), sig(1.9, 0.1, 110)))       # under the floor
        self.assertFalse(R.moved(sig(1.0, 0.6, 100), sig(3.5, 0.6, 110)))       # under 3x noise

    def test_thin_pairs_are_not_news(self):
        self.assertFalse(R.moved(sig(1.0, 0.1, 10, low=1), sig(4.0, 0.1, 12, low=1)))
        self.assertFalse(R.moved(sig(1.0, 0.1, 10), sig(4.0, 0.1, 12, low=1)))
        self.assertFalse(R.moved(None, sig(4.0, 0.1, 12)))
        self.assertFalse(R.moved(sig("", "", 10), sig(4.0, 0.1, 12)))


class Changes(unittest.TestCase):

    def test_new_decisions_and_moves(self):
        prev_dec = [{"decision_id": "d1"}]
        dec = [{"decision_id": "d1", "term": "t", "date": "2024-01-10", "file_numbers": "F1"},
               {"decision_id": "d2", "term": "t", "date": "2024-02-10", "file_numbers": "F2"}]
        ch = R.changes(prev_dec, [sig(1.0, 0.1, 100)], dec, [sig(3.5, 0.1, 110)], "2024-02-11", "2024-01-11")
        self.assertEqual([(c["kind"], c["decision_id"] or c["signal"]) for c in ch],
                         [("new_decision", "d2"), ("signal_moved", "cosponsor")])

    def test_first_snapshot_lists_nothing(self):
        self.assertEqual(R.changes(None, None, [{"decision_id": "d1"}], [sig(3, 0.1, 1)], "x", ""), [])


class History(unittest.TestCase):

    def test_appends_and_replaces_its_own_date(self):
        old = [{**{k: "" for k in R.HISTORY_COLS}, "as_of": "2024-01-01", "term": "t", "signal": "s", "a": "a", "b": "b"},
               {**{k: "" for k in R.HISTORY_COLS}, "as_of": "2024-02-01", "term": "t", "signal": "s", "a": "a", "b": "b"}]
        now = [{**sig(2.0, 0.1, 5, term="t", s="s"), "as_of": "2024-02-01"}]
        h = R.history(old, now, "2024-02-01")
        self.assertEqual([(r["as_of"], r["z"]) for r in h], [("2024-01-01", ""), ("2024-02-01", 2.0)])


class Coverage(unittest.TestCase):

    def test_counts(self):
        leg = [{"file_created": "2024-03-01", "work_kind": "other_substantive"},
               {"file_created": "2024-03-01", "work_kind": "fiscal"}]
        votes = [{"history_url": "u1", "action_date": "2024-04-01"}, {"history_url": "u1", "action_date": "2024-04-01"}]
        hear = [{"hearing_date": "2024-05-01"}]
        cmte = [{"transcript_key": "T", "motion_seq": "1", "hearing_date": "2024-05-01", "role": r}
                for r in ("mover", "seconder", "present")] + \
               [{"transcript_key": "T", "motion_seq": "2", "hearing_date": "2024-05-01", "role": r}
                for r in ("mover", "present")] + \
               [{"transcript_key": "T", "motion_seq": "3", "hearing_date": "2024-05-01", "role": "present"}]
        (row,) = R.coverage("x", leg, votes, hear, cmte, [{"date": "2024-04-01"}])
        self.assertEqual((row["transcripts"], row["committee_motions"], row["motions_with_mover"],
                          row["seconder_named_share"], row["other_kind_share"], row["roll_calls"],
                          row["divided_decisions"]), (1, 3, 2, 0.5, 0.5, 1, 1))


if __name__ == "__main__":
    unittest.main()
