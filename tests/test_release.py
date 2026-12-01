"""Tests for analysis/release.py (needs numpy).

`python -m unittest discover -s tests`. Set RL to test a modified copy of the script
(place it inside analysis/ so its imports resolve).
"""
import csv
import datetime as dt
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "rl", os.environ.get("RL", os.path.join(HERE, "analysis", "release.py")))
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
D = dt.date


def sig(z, noise, opp, low=0, obs=10, term="2024-2027", s="cosponsor", a="a", b="b"):
    return {"snapshot": "x", "as_of": "x", "term": term, "signal": s, "a": a, "b": b, "z": z,
            "z_noise": noise, "opportunities": opp, "observed": obs, "expected": 5.0, "low_expected": low}


def dec(did, rolls, date="2024-01-10", term="2024-2027"):
    return {"decision_id": did, "roll_calls": ";".join(rolls), "date": date, "term": term, "file_numbers": "F"}


def put(folder, name, rows):
    with open(os.path.join(folder, name), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


class FutureRoster(unittest.TestCase):
    """A 2028 roster change needs no code change: terms and eras both come from data."""

    def test_terms_through_2028(self):
        (t1, s, e), (t2, s2, e2) = R.terms_through(D(2025, 6, 1), D(2029, 2, 1))
        self.assertEqual((t1, t2), ("2024-2027", "2028-2031"))
        self.assertEqual((s, e, s2, e2), (D(2025, 6, 1), D(2028, 1, 2), D(2028, 1, 3), D(2029, 2, 1)))

    def test_a_2028_roster_change_cuts_an_era(self):
        win = {"stay": [(D(2024, 1, 1), None)],
               "leaves": [(D(2024, 1, 1), D(2028, 1, 3))],
               "arrives": [(D(2028, 1, 3), None)]}
        self.assertEqual(R.NM.eras_for(win, D(2027, 6, 1), D(2028, 6, 1)),
                         [(D(2027, 6, 1), D(2028, 1, 3)), (D(2028, 1, 3), D(2028, 6, 2))])


class Seeds(unittest.TestCase):

    def row(self, z, exp=4.0, opp=20, obs=9, s="cosponsor"):
        return {"signal": s, "a": "a", "b": "b", "a_name": "A", "b_name": "B", "opportunities": opp,
                "observed": obs, "expected": exp, "z": z, "rate": 0.45, "n_eras": 1}

    def test_mean_and_standard_error(self):
        (r,) = R.combine_seeds("t", [[self.row(1.0)], [self.row(2.0)], [self.row(3.0)]], "d", "snap")
        self.assertEqual((r["z"], r["z_noise"], r["expected"], r["low_expected"]), (2.0, 0.577, 4.0, 0))

    def test_low_expected_from_the_averaged_expected(self):
        (r,) = R.combine_seeds("t", [[self.row(1.0, 2.9)], [self.row(1.0, 3.0)], [self.row(1.0, 3.2)]], "d", "s")
        self.assertEqual(r["low_expected"], 0)
        (r,) = R.combine_seeds("t", [[self.row(1.0, 2.9)], [self.row(1.0, 2.9)], [self.row(1.0, 3.1)]], "d", "s")
        self.assertEqual(r["low_expected"], 1)

    def test_undefined_z_in_any_run_is_blank(self):
        (r,) = R.combine_seeds("t", [[self.row(1.0)], [self.row("")], [self.row(3.0)]], "d", "s")
        self.assertEqual((r["z"], r["z_noise"]), ("", ""))

    def test_runs_that_disagree_on_counts_are_refused(self):
        with self.assertRaises(AssertionError):
            R.combine_seeds("t", [[self.row(1.0)], [self.row(1.0, obs=8)], [self.row(1.0)]], "d", "s")
        with self.assertRaises(AssertionError):
            R.combine_seeds("t", [[self.row(1.0)], [], [self.row(1.0)]], "d", "s")


class Moved(unittest.TestCase):

    def test_a_real_move_is_flagged(self):
        self.assertTrue(R.moved(sig(1.0, 0.1, 100), sig(3.5, 0.1, 110)))

    def test_no_new_events_is_never_news(self):
        self.assertFalse(R.moved(sig(1.0, 0.1, 100), sig(3.5, 0.1, 100)))

    def test_small_or_noisy_moves_are_not_news(self):
        self.assertFalse(R.moved(sig(1.0, 0.1, 100), sig(1.9, 0.1, 110)))       # under the floor
        self.assertFalse(R.moved(sig(1.0, 0.6, 100), sig(3.5, 0.6, 110)))       # under 3x noise

    def test_noise_combines_as_root_sum_of_squares(self):
        # noise 0.5 and 0.5 combine to 0.707, so the bar is 2.12: a change of 2.3 clears it.
        # Added instead of combined, the bar would be 3.0 and the change would not.
        self.assertTrue(R.moved(sig(1.0, 0.5, 100), sig(3.3, 0.5, 110)))

    def test_thin_pairs_are_not_news(self):
        self.assertFalse(R.moved(sig(1.0, 0.1, 10, low=1), sig(4.0, 0.1, 12, low=1)))
        self.assertFalse(R.moved(sig(1.0, 0.1, 10), sig(4.0, 0.1, 12, low=1)))
        self.assertFalse(R.moved(None, sig(4.0, 0.1, 12)))
        self.assertFalse(R.moved(sig("", "", 10), sig(4.0, 0.1, 12)))


class Changes(unittest.TestCase):

    def kinds(self, ch):
        return [(c["kind"], c["decision_id"] or c["signal"], c["previous_decision_ids"]) for c in ch]

    def test_new_decisions_and_moves(self):
        ch = R.changes([dec("d1", ["d1"])], [sig(1.0, 0.1, 100)], [dec("d1", ["d1"]), dec("d2", ["d2"])],
                       [sig(3.5, 0.1, 110)], "s2", "2024-02-11", "s1")
        self.assertEqual(self.kinds(ch), [("new_decision", "d2", ""), ("signal_moved", "cosponsor", "")])

    def test_a_backfilled_roll_call_regroups_rather_than_adds(self):
        # u2 stood alone; a backfilled u1 joins its package and becomes the earliest.
        ch = R.changes([dec("u2", ["u2"])], None, [dec("u1", ["u1", "u2"])], [], "s2", "d", "s1")
        self.assertEqual(self.kinds(ch), [("regrouped_decision", "u1", "u2")])

    def test_a_decision_no_longer_in_the_record_is_reported(self):
        ch = R.changes([dec("u1", ["u1"]), dec("u2", ["u2"])], None, [dec("u1", ["u1"])], [], "s2", "d", "s1")
        self.assertEqual(self.kinds(ch), [("removed_decision", "u2", "")])

    def test_signals_match_within_the_same_term_only(self):
        before = [sig(1.0, 0.1, 100, term="2020-2023")]
        after = [sig(3.5, 0.1, 110, term="2024-2027")]
        self.assertEqual(R.changes(None, before, [], after, "s2", "d", "s1"), [])

    def test_first_snapshot_lists_nothing(self):
        self.assertEqual(R.changes(None, None, [dec("d1", ["d1"])], [sig(3, 0.1, 1)], "s", "x", ""), [])


class History(unittest.TestCase):

    def test_appends_and_replaces_its_own_snapshot(self):
        old = [{**dict.fromkeys(R.HISTORY_COLS, ""), "snapshot": s, "as_of": a, "term": "t", "signal": "s", "a": "a", "b": "b"}
               for s, a in (("2024-01-01-aa", "2024-01-01"), ("2024-02-01-bb", "2024-02-01"))]
        now = [{**sig(2.0, 0.1, 5, term="t", s="s"), "snapshot": "2024-02-01-bb", "as_of": "2024-02-01"}]
        h = R.history(old, now, "2024-02-01-bb")
        self.assertEqual([(r["snapshot"], r["z"]) for r in h], [("2024-01-01-aa", ""), ("2024-02-01-bb", 2.0)])

    def test_same_as_of_different_records_both_kept(self):
        old = [{**dict.fromkeys(R.HISTORY_COLS, ""), "snapshot": "2024-02-01-aa", "as_of": "2024-02-01"}]
        now = [{**sig(2.0, 0.1, 5), "snapshot": "2024-02-01-bb", "as_of": "2024-02-01"}]
        self.assertEqual(len(R.history(old, now, "2024-02-01-bb")), 2)

    def test_columns_are_fixed_whatever_the_previous_file_held(self):
        old = [{"snapshot": "s0", "as_of": "2024-01-01", "term": "t", "signal": "s", "a": "a", "b": "b",
                "z": "1.0", "retired_column": "x"}]                                  # no z_noise, one extra
        now = [{**sig(2.0, 0.1, 5), "snapshot": "s1", "as_of": "2024-02-01"}]
        h = R.history(old, now, "s1")
        self.assertTrue(all(list(r) == R.HISTORY_COLS for r in h))
        self.assertEqual(h[0]["z_noise"], "")


class PreviousSnapshot(unittest.TestCase):

    def test_missing_history_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            put(d, "pair_signals.csv", [sig(1.0, 0.1, 10)])
            put(d, "divided_decisions.csv", [dec("d1", ["d1"])])
            with self.assertRaises(SystemExit):
                R.load_previous(d)

    def test_history_without_its_own_snapshot_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            put(d, "pair_signals.csv", [{**sig(1.0, 0.1, 10), "snapshot": "s2"}])
            put(d, "divided_decisions.csv", [dec("d1", ["d1"])])
            put(d, "pair_signals_history.csv", [{**sig(1.0, 0.1, 10), "snapshot": "s1"}])
            with self.assertRaises(SystemExit):
                R.load_previous(d)

    def test_empty_folder_is_a_first_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(R.load_previous(d), (None, None, None))

    def test_a_missing_folder_or_a_partial_one_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                R.load_previous(os.path.join(d, "typo"))
            open(os.path.join(d, "manifest.json"), "w").write("{}")
            with self.assertRaises(SystemExit):
                R.load_previous(d)

    def test_an_empty_pair_signals_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "pair_signals.csv"), "w").write(",".join(R.HISTORY_COLS) + "\n")
            put(d, "divided_decisions.csv", [dec("d1", ["d1"])])
            put(d, "pair_signals_history.csv", [{**sig(1.0, 0.1, 10), "snapshot": "s1"}])
            with self.assertRaises(SystemExit):
                R.load_previous(d)


class Sequence(unittest.TestCase):

    def hist(self, *snaps):
        return [{"snapshot": x} for x in snaps for _ in range(2)]

    def test_counts_the_snapshots_in_the_history(self):
        self.assertEqual(R.sequence(None, "", "a" * 64), 1)
        h = self.hist("2026-11-05-aaaaaaaa-0001", "2026-11-12-bbbbbbbb-0002")
        self.assertEqual(R.sequence(h, "2026-11-12-bbbbbbbb-0002", "c" * 64), 3)

    def test_records_returning_to_an_earlier_state_get_a_new_number(self):
        h = self.hist("2026-11-05-aaaaaaaa-0001", "2026-11-12-bbbbbbbb-0002")
        self.assertEqual(R.sequence(h, "2026-11-12-bbbbbbbb-0002", "a" * 64), 3)

    def test_rebuilding_the_previous_snapshot_keeps_its_number(self):
        h = self.hist("2026-11-05-aaaaaaaa-0001", "2026-11-12-bbbbbbbb-0002")
        self.assertEqual(R.sequence(h, "2026-11-12-bbbbbbbb-0002", "b" * 64), 2)


class Coverage(unittest.TestCase):

    def test_counts_collapse_joint_hearings(self):
        leg = [{"file_created": "2024-03-01", "work_kind": "other_substantive"},
               {"file_created": "2024-03-01", "work_kind": "fiscal"}]
        votes = [{"history_url": "u1", "action_date": "2024-04-01"}, {"history_url": "u1", "action_date": "2024-04-01"}]
        hear = [{"hearing_date": "2024-05-01"}]

        def motion(tk, seq, roles, turn="1"):
            return [{"transcript_key": tk, "motion_seq": str(seq), "hearing_date": "2024-05-01", "role": r,
                     "member_id": f"m{i}", "turn": turn, "motion": "favorable", "file_numbers": "F"}
                    for i, r in enumerate(roles)]
        cmte = (motion("T", 1, ("mover", "seconder", "present"))
                + motion("T2", 1, ("mover", "seconder", "present"))       # the same motion, published twice
                + motion("T", 2, ("mover", "present"), turn="2")
                + motion("T", 3, ("present",), turn="3"))
        (row,) = R.coverage("x", leg, votes, hear, cmte, [{"date": "2024-04-01"}])
        self.assertEqual((row["transcripts"], row["committee_motions"], row["motions_with_mover"],
                          row["seconder_share_of_moved"], row["other_kind_share"], row["roll_calls"],
                          row["divided_decisions"]), (1, 3, 2, 0.5, 0.5, 1, 1))


class Fingerprint(unittest.TestCase):

    def test_records_code_and_settings_all_change_it(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.csv", "b.csv", "c.py"):
                open(os.path.join(d, n), "w").write("x\n")
            fp = lambda names=("a.csv", "b.csv"), st=None: R.fingerprint(d, names, d, ("c.py",), st)
            one = fp()
            self.assertEqual(one, fp(("b.csv", "a.csv")))
            self.assertNotEqual(one, fp(st={"samples": 5}))
            open(os.path.join(d, "c.py"), "w").write("y\n")
            two = fp()
            self.assertNotEqual(one, two)
            open(os.path.join(d, "b.csv"), "w").write("y\n")
            self.assertNotEqual(two, fp())

    def test_it_covers_every_record_file_the_build_reads(self):
        read = []
        real = R.NM.read
        R.NM.read = lambda name: read.append(name) or []
        try:
            R.NM.load_all()
        finally:
            R.NM.read = real
        self.assertTrue(read)
        self.assertLessEqual(set(read), set(R.FINGERPRINTED))

    def test_it_covers_the_code_that_builds_the_snapshot(self):
        for path in R.CODE:
            self.assertTrue(os.path.exists(os.path.join(HERE, path)), path)
        # Every module from this repository that is loaded once release.py is, except
        # the tests themselves, must be fingerprinted.
        import sys
        imported = {os.path.relpath(m.__file__, HERE) for m in list(sys.modules.values())
                    if getattr(m, "__file__", None) and os.path.abspath(m.__file__).startswith(HERE + os.sep)}
        imported = {p for p in imported if not p.startswith("tests" + os.sep) and not p.startswith("analysis/_mut")}
        self.assertIn("analysis/decisions.py", imported)
        self.assertLessEqual(imported, set(R.CODE) | {"analysis/release.py"})


if __name__ == "__main__":
    unittest.main()
