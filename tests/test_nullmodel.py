"""Tests for analysis/nullmodel.py (needs numpy).

`python -m unittest discover -s tests`. Set NM to test a modified copy of the script.

The two synthetic rosters below are the reason the roster-era fix exists: each builds a
record in which every member signs independently of every other member, so no pair
truly acts together, and checks that the null does not say otherwise. Each also checks
that the earlier null DOES say otherwise on the same record, so the test cannot pass
because the case is too easy.
"""
import datetime as dt
import importlib.util
import os
import unittest

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "nm", os.environ.get("NM", os.path.join(HERE, "analysis", "nullmodel.py")))
N = importlib.util.module_from_spec(spec)
spec.loader.exec_module(N)

D = dt.date
START, END = D(2020, 1, 1), D(2021, 12, 31)
CUT = D(2021, 1, 1)
STAYERS = [f"s{i}" for i in range(1, 9)]
COHORT_A = ["a1", "a2", "a3"]     # served 2020 only
COHORT_B = ["b1", "b2", "b3"]     # served 2021 only
SAMPLES = 300


def roster():
    win = {m: [(START, None)] for m in STAYERS}
    win.update({m: [(START, CUT)] for m in COHORT_A})
    win.update({m: [(CUT, None)] for m in COHORT_B})
    return win


def synthetic_items(rate, per_year=80, seed=1):
    """Items in 2020 and 2021; each member in office signs independently with
    probability rate(member, year). Items with fewer than two signatures are dropped,
    as the script drops them."""
    rng = np.random.default_rng(seed)
    win = roster()
    dates, elig, chosen = {}, {}, {}
    for y in (2020, 2021):
        for i in range(per_year):
            d = D(y, 1, 1) + dt.timedelta(days=int(i * 360 / per_year))
            on = N.serving(win, d)
            mark = {m for m in sorted(on) if rng.random() < rate(m, y)}
            if len(mark) >= 2:
                f = f"{y}-{i:03d}"
                dates[f], elig[f], chosen[f] = d, on, mark
    return {"dates": dates, "elig": elig, "chosen": chosen}


def z_of(acc):
    return {k: (v[1] - v[2]) / v[3] ** 0.5 for k, v in acc.items() if v[3] > 0}


def within(cohort):
    return [(a, b) for i, a in enumerate(cohort) for b in cohort[i + 1:]]


class RosterEras(unittest.TestCase):

    def test_eras_cut_at_every_roster_change(self):
        self.assertEqual(N.eras_for(roster(), START, END),
                         [(START, CUT), (CUT, END + dt.timedelta(days=1))])

    def test_disjoint_cohorts_are_not_scored_as_acting_together(self):
        # Everyone signs at the same rate; two cohorts served in disjoint windows.
        ev = synthetic_items(lambda m, y: 0.5, per_year=150)
        eras = N.eras_for(roster(), START, END)
        new = z_of(N.score(ev, eras, "cosponsor", SAMPLES, 7))
        old = z_of(N.score(ev, eras, "cosponsor", SAMPLES, 7, single=True))
        pairs = within(COHORT_A) + within(COHORT_B)
        # The earlier null: every within-cohort pair looks like it acts together.
        self.assertGreater(min(old[p] for p in pairs), 2.5, {p: round(old[p], 1) for p in pairs})
        # The era null: none does.
        self.assertLess(max(abs(new[p]) for p in pairs), 2.5, {p: round(new[p], 1) for p in pairs})
        # Members who never served together are not scored at all (the earlier null
        # scored them, strongly negative).
        self.assertNotIn(("a1", "b1"), new)
        self.assertLess(old[("a1", "b1")], -2.5)

    def test_activity_change_across_a_roster_change_is_not_a_pairing(self):
        # s1, s2 sign heavily before the roster change and rarely after; s3, s4 the
        # reverse. Each member still signs independently of every other one. The
        # eligibility mask alone does not stop a span-wide null from spreading s1's
        # 2020 signatures into 2021, which makes s1 + s2 look like a pair.
        hi = {("s1", 2020), ("s2", 2020), ("s3", 2021), ("s4", 2021)}
        lo = {("s1", 2021), ("s2", 2021), ("s3", 2020), ("s4", 2020)}
        ev = synthetic_items(lambda m, y: 0.7 if (m, y) in hi else 0.08 if (m, y) in lo else 0.3)
        eras = N.eras_for(roster(), START, END)
        new = z_of(N.score(ev, eras, "cosponsor", SAMPLES, 7))
        span = z_of(N.score(ev, [(START, END + dt.timedelta(days=1))], "cosponsor", SAMPLES, 7))
        for p in (("s1", "s2"), ("s3", "s4")):
            self.assertGreater(span[p], 2.5, (p, span[p]))
            self.assertLess(abs(new[p]), 2.5, (p, new[p]))

    def test_variances_add_over_eras(self):
        ev = synthetic_items(lambda m, y: 0.35)
        acc = N.score(ev, N.eras_for(roster(), START, END), "cosponsor", 50, 7)
        self.assertEqual(acc[("s1", "s2")][5], 2)     # a stayer pair spans both eras
        self.assertEqual(acc[("a1", "a2")][5], 1)


class NullMechanics(unittest.TestCase):

    def test_masked_curveball_keeps_margins_and_mask(self):
        rng = np.random.default_rng(3)
        R, C_ = 40, 12
        M = rng.random((R, C_)) < 0.7
        X = M & (rng.random((R, C_)) < 0.4)
        A = [set(np.flatnonzero(r).tolist()) for r in X]
        E = [set(np.flatnonzero(r).tolist()) for r in M]
        B = N.masked_curveball([set(a) for a in A], E, rng, 5000)
        Xs = np.zeros((R, C_), dtype=bool)
        for r, s in enumerate(B):
            Xs[r, list(s)] = True
        self.assertTrue((Xs.sum(0) == X.sum(0)).all())
        self.assertTrue((Xs.sum(1) == X.sum(1)).all())
        self.assertFalse((Xs & ~M).any())
        self.assertNotEqual(A, B)     # it did trade

    def test_reruns_reproduce_exactly(self):
        ev = synthetic_items(lambda m, y: 0.35)
        eras = N.eras_for(roster(), START, END)
        self.assertEqual(N.score(ev, eras, "cosponsor", 40, 7), N.score(ev, eras, "cosponsor", 40, 7))
        self.assertNotEqual(N.score(ev, eras, "cosponsor", 40, 7), N.score(ev, eras, "cosponsor", 40, 8))

    def test_below_chance_is_published_with_its_sign(self):
        # m1 signs the first half of the items, m2 the second half: never together.
        rng = np.random.default_rng(5)
        others = [f"o{i}" for i in range(6)]
        ev = {"dates": {}, "elig": {}, "chosen": {}}
        for i in range(100):
            f = f"x{i:03d}"
            mark = {o for o in others if rng.random() < 0.4} | {"m1" if i < 50 else "m2"}
            ev["dates"][f], ev["elig"][f], ev["chosen"][f] = D(2024, 3, 1), set(others) | {"m1", "m2"}, mark
        rows = N.rows_for("cosponsor", N.score(ev, [(D(2024, 1, 1), D(2025, 1, 1))], "cosponsor", 200, 7))
        r = next(r for r in rows if (r["a"], r["b"]) == ("m1", "m2"))
        self.assertEqual(r["observed"], 0)
        self.assertLess(r["z"], -3)

    def test_single_event_era_still_counts(self):
        ev = {"dates": {"e1": D(2024, 2, 1)}, "elig": {"e1": {"p", "q", "r"}}, "chosen": {"e1": {"p", "q"}}}
        acc = N.score(ev, [(D(2024, 1, 1), D(2025, 1, 1))], "cosponsor", 10, 7)
        self.assertEqual(acc[("p", "q")][:4], [1.0, 1.0, 1.0, 0.0])


def vote(url, date, file, member, v, kind="other_substantive"):
    return {"history_url": url, "action_date": date, "file_number": file, "member_id": member,
            "vote": v, "work_kind": kind}


def split(url, date, file, nays, ayes=("c", "d", "e"), kind="other_substantive"):
    return [vote(url, date, file, m, "Nays", kind) for m in nays] + \
           [vote(url, date, file, m, "Ayes", kind) for m in ayes]


class Floor(unittest.TestCase):

    def test_package_votes_collapse(self):
        rows = (split("u1", "2024-05-01", "F1", ["a"]) + split("u2", "2024-05-01", "F2", ["a"])  # same day, same split
                + split("u3", "2024-06-01", "F1", ["a"])                                       # same file as u1, later
                + split("u4", "2024-07-01", "F4", ["a"])                                       # unrelated day and file
                + split("u5", "2024-05-01", "F5", ["b"])                                       # same day, other split
                + [vote("u6", "2024-05-01", "F6", m, "Ayes") for m in "abcde"]                 # unanimous: not contested
                + split("u7", "2024-05-01", "F7", ["a"], kind="ceremonial"))                   # ceremonial: out
        ev, n_rc, n_dec = N.load_floor(D(2024, 1, 1), D(2024, 12, 31), rows)
        self.assertEqual((n_rc, n_dec), (5, 3))
        self.assertEqual(sorted(ev["dates"]), ["u1", "u4", "u5"])

    def test_only_cast_votes_are_eligible(self):
        rows = split("u1", "2024-05-01", "F1", ["a"]) + [vote("u1", "2024-05-01", "F1", "z", "Absent"),
                                                        vote("u1", "2024-05-01", "F1", "y", "Present")]
        ev, _, _ = N.load_floor(D(2024, 1, 1), D(2024, 12, 31), rows)
        self.assertEqual(ev["elig"]["u1"], {"a", "c", "d", "e"})
        self.assertEqual(ev["chosen"]["u1"], {"a"})

    def test_unknown_vote_value_refused(self):
        with self.assertRaises(ValueError):
            N.load_floor(D(2024, 1, 1), D(2024, 12, 31), [vote("u1", "2024-05-01", "F1", "a", "Yea")])


def part(tk, seq, member, role, date="2024-03-05", turn="10", motion="favorable", files="240001"):
    return {"transcript_key": tk, "motion_seq": str(seq), "hearing_date": date, "turn": turn,
            "motion": motion, "file_numbers": files, "member_id": member, "role": role}


class Committee(unittest.TestCase):

    def test_present_is_room_not_aye(self):
        rows = [part("T1", 1, "a", "mover"), part("T1", 1, "b", "seconder"), part("T1", 1, "c", "present"),
                part("T1", 1, "d", "opposed"), part("T1", 1, "e", "abstain"), part("T1", 1, "f", "absent_at_roll"),
                part("T1", 2, "a", "mover", turn="20"), part("T1", 2, "c", "present", turn="20")]
        co, (n_raw, n_mot, n_dis) = N.load_committee(D(2024, 1, 1), D(2024, 12, 31), rows)
        self.assertEqual((n_raw, n_mot, n_dis), (2, 2, 1))   # motion 2 had no opposition: not an event
        k = ("T1", 1)
        self.assertEqual(co["elig"][k], {"a", "b", "c", "d"})
        self.assertEqual(co["chosen"][k], {"d"})

    def test_joint_hearing_published_twice_counts_once(self):
        one = [("a", "mover"), ("b", "opposed"), ("c", "present")]
        rows = [part("T1", 1, m, r) for m, r in one] + [part("T2", 4, m, r) for m, r in one]
        co, (n_raw, n_mot, n_dis) = N.load_committee(D(2024, 1, 1), D(2024, 12, 31), rows)
        self.assertEqual((n_raw, n_mot, n_dis), (2, 1, 1))

    def test_unknown_role_refused(self):
        with self.assertRaises(ValueError):
            N.load_committee(D(2024, 1, 1), D(2024, 12, 31), [part("T1", 1, "a", "yes")])


class Items(unittest.TestCase):

    def test_out_of_office_signature_dropped_and_unknown_member_refused(self):
        win = {"p": [(D(2020, 1, 1), None)], "q": [(D(2020, 1, 1), None)], "r": [(D(2020, 1, 1), D(2024, 1, 1))]}
        leg = [{"file_number": "F1", "file_created": "2024-02-01", "work_kind": "fiscal"}]
        sp = [{"file_number": "F1", "member_id": m} for m in ("p", "q", "r")]
        ev = N.load_items(win, D(2024, 1, 1), D(2024, 12, 31), lambda l: True, "t", leg, sp)
        self.assertEqual(ev["chosen"]["F1"], {"p", "q"})
        self.assertEqual(ev["elig"]["F1"], {"p", "q"})
        with self.assertRaises(SystemExit):
            N.load_items(win, D(2024, 1, 1), D(2024, 12, 31), lambda l: True, "t", leg,
                         sp + [{"file_number": "F1", "member_id": "nobody"}])



class AuditGaps(unittest.TestCase):
    """Cases a review found that no earlier test covered."""

    def test_eras_sum_observed_expected_and_variance(self):
        ev = synthetic_items(lambda m, y: 0.35)
        eras = N.eras_for(roster(), START, END)
        acc = N.score(ev, eras, "cosponsor", 60, 7)
        want = np.zeros(4)
        for k, (lo, hi) in enumerate(eras):
            events = sorted(e for e, d in ev["dates"].items() if lo <= d < hi)
            rng = np.random.default_rng([7, N.SIGNALS.index("cosponsor"), k])
            mem, opp, obs, mu, var, _ = N.era_null(events, ev["elig"], ev["chosen"], rng, 60, "both")
            i, j = mem.index("s1"), mem.index("s2")
            want += [opp[i, j], obs[i, j], mu[i, j], var[i, j]]
        np.testing.assert_allclose(acc[("s1", "s2")][:4], want)

    def test_an_event_on_a_roster_change_counts_once(self):
        ev = synthetic_items(lambda m, y: 0.35)
        self.assertIn(CUT, ev["dates"].values())
        acc = N.score(ev, N.eras_for(roster(), START, END), "cosponsor", 5, 7)
        both = sum(1 for e in ev["dates"] if {"s1", "s2"} <= ev["elig"][e])
        self.assertEqual(acc[("s1", "s2")][0], both)

    def test_same_counts_both_marked_or_both_eligible_and_unmarked(self):
        ev = {"dates": {e: D(2024, 2, 1) for e in ("e1", "e2", "e3", "e4")},
              "elig": {"e1": {"p", "q", "r"}, "e2": {"p", "q", "r"}, "e3": {"p", "q", "r"}, "e4": {"p", "r"}},
              "chosen": {"e1": {"p", "q"}, "e2": {"r"}, "e3": {"p"}, "e4": {"r"}}}
        acc = N.score(ev, [(D(2024, 1, 1), D(2025, 1, 1))], "floor_agreement", 5, 7, stat="same")
        # p and q: e1 both marked, e2 both unmarked, e3 split; q not eligible on e4.
        self.assertEqual(acc[("p", "q")][:2], [3.0, 2.0])

    def test_president_items_left_out_by_filing_date(self):
        pres = [(D(2012, 1, 2), D(2024, 1, 1), "clarke"), (D(2024, 1, 2), None, "johnson")]
        prime = {"A": "clarke", "B": "clarke", "C": "johnson"}
        keep = N.substantive_filter(prime, pres)
        item = lambda f, d, kind="fiscal": {"file_number": f, "file_created": d, "work_kind": kind}
        self.assertFalse(keep(item("A", "2020-05-01")))     # Clarke's own item while President
        self.assertTrue(keep(item("B", "2024-06-01")))      # Clarke's item under Johnson
        self.assertFalse(keep(item("C", "2024-06-01")))
        self.assertTrue(keep(item("D", "2024-01-01")))      # no prime, no President that day
        self.assertTrue(keep(item("B", "2024-01-01")))      # a term's end date is exclusive
        self.assertFalse(keep(item("E", "2020-05-01", "ceremonial")))
        self.assertTrue(N.substantive_filter(prime, pres, keep_president=True)(item("A", "2020-05-01")))

    def test_package_collapse_is_transitive(self):
        v = ("a", "Nays"), ("b", "Ayes")
        calls = {"u1": ((D(2024, 5, 1), "F1"), v), "u3": ((D(2024, 5, 1), "F3"), v),
                 "u2": ((D(2024, 6, 1), "F3"), v)}
        self.assertEqual(N.collapse_packages(calls), {"u1": "u1", "u2": "u1", "u3": "u1"})

    def test_motions_at_different_turns_stay_apart(self):
        one = [("a", "mover"), ("b", "opposed"), ("c", "present")]
        rows = [part("T1", 1, m, r, turn="249") for m, r in one] + \
               [part("T1", 4, m, r, turn="259") for m, r in one]
        co, (n_raw, n_mot, n_dis) = N.load_committee(D(2024, 1, 1), D(2024, 12, 31), rows)
        self.assertEqual((n_raw, n_mot), (2, 2))


def sim_motions(seed, plant=None, hearings=150):
    """Simulated committee hearings under the null: no partnerships, each member has a
    habit of seconding, and each run of motions one member moves in a hearing is
    seconded by ONE colleague drawn from the room by habit -- the clustering real
    committee records show. `plant=(a, b)` makes b second a's runs 85% of the time."""
    rng = np.random.default_rng(seed)
    mem = [chr(ord("a") + i) for i in range(9)]
    habit = dict(zip(mem, rng.uniform(0.3, 3, len(mem))))
    ms, room = [], {}
    for h in range(hearings):
        rm = sorted(rng.choice(mem, 6, replace=False).tolist())
        for mv in sorted(rng.choice(rm, 2, replace=False).tolist()):
            k = 1 + int(rng.poisson(5))
            cand = [m for m in rm if m != mv]
            if plant and mv == plant[0] and plant[1] in cand and rng.random() < 0.85:
                sec = plant[1]
            else:
                w = np.array([habit[c] for c in cand])
                sec = cand[int(rng.choice(len(cand), p=w / w.sum()))]
            for i in range(k):
                key = (f"h{h:03d}", f"{mv}{i:02d}")
                ms.append((key, mv, sec))
                room[key] = set(rm)
    return ms, room


class MoverSecond(unittest.TestCase):

    def test_a_hearing_run_is_one_block(self):
        ms = [(("t1", 1), "a", "b"), (("t1", 2), "a", "b"), (("t1", 3), "a", "c")]
        room = {k: {"a", "b", "c"} for k, _, _ in ms}
        rows = N.mover_second_blocks(ms, room)
        self.assertEqual([(r["member"], r["k"], r["seconded"]) for r in rows], [("b", 3, 2), ("c", 3, 1)])

    def test_null_runs_score_like_a_standard_normal(self):
        zs = np.array([z for s in range(1, 5) for z in z_of(N.mover_second(*sim_motions(s))).values()])
        self.assertLess(abs(zs.mean()), 0.35, zs.mean())
        self.assertTrue(0.6 < zs.std() < 1.4, zs.std())
        self.assertLess((np.abs(zs) > 3).mean(), 0.03)

    def test_a_planted_partnership_is_found(self):
        z = z_of(N.mover_second(*sim_motions(9, plant=("a", "b"))))
        self.assertGreater(z[("a", "b")], 3)
        others = [v for p, v in z.items() if "a" in p and p != ("a", "b")]
        self.assertGreater(min(others), -5)

    def test_dedicated_seconder(self):
        # Ten hearings, room {a, b, c, d}. a moves four motions and b seconds all of
        # them; c moves four and d seconds all of them. b never moves and seconds no
        # one else. Without leave-this-mover-out, b's own rate absorbs the pairing;
        # without the pseudo-block, b's rate outside a is 0 and z is undefined.
        ms, room = [], {}
        for h in range(10):
            for mv, sc in (("a", "b"), ("c", "d")):
                for i in range(4):
                    key = (f"h{h:02d}", f"{mv}{i}")
                    ms.append((key, mv, sc))
                    room[key] = {"a", "b", "c", "d"}
        acc = N.mover_second(ms, room)
        opp, obs, mu, var = acc[("a", "b")][:4]
        self.assertEqual((opp, obs), (40, 40))
        self.assertGreater(mu, 0)
        self.assertGreater(var, 0)
        self.assertGreater((obs - mu) / var ** 0.5, 8)



class MoverSecondEdges(unittest.TestCase):
    """Cases a review found that the first mover/seconder tests did not cover."""

    def test_which_motions_are_used(self):
        rows = ([part("T1", 1, "a", "mover"), part("T1", 1, "b", "seconder"), part("T1", 1, "c", "present")]
                + [part("T1", 2, "a", "mover", turn="20"), part("T1", 2, "a", "seconder", turn="20")]   # self
                + [part("T1", 3, "b", "seconder", turn="30"), part("T1", 3, "c", "present", turn="30")]  # no mover
                + [part("T1", 4, "a", "mover", turn="40"), part("T1", 4, "c", "mover", turn="40"),
                   part("T1", 4, "b", "seconder", turn="40")])                                           # two movers
        _, _, (ms, room, unusable) = N.load_committee(D(2024, 1, 1), D(2024, 12, 31), rows, seconds=True)
        self.assertEqual(ms, [(("T1", 1), "a", "b")])
        self.assertEqual(unusable, 3)

    def test_partly_collapsed_joint_hearing_is_refused(self):
        rows = []
        for tk in ("T1", "T2"):
            for seq, turn in ((1, "10"), (2, "20")):
                rows += [part(tk, seq, "a", "mover", turn=turn), part(tk, seq, "b", "seconder", turn=turn)]
        rows.append(part("T2", 2, "d", "present", turn="20"))   # T2's second motion now differs
        with self.assertRaises(SystemExit):
            N.load_committee(D(2024, 1, 1), D(2024, 12, 31), rows, seconds=True)
        N.load_committee(D(2024, 1, 1), D(2024, 12, 31), rows[:-1], seconds=True)   # full collapse: fine

    def test_block_candidates_are_the_whole_room(self):
        ms = [(("t1", 1), "a", "b"), (("t1", 2), "a", "b")]
        rows = N.mover_second_blocks(ms, {("t1", 1): {"a", "b"}, ("t1", 2): {"a", "b", "c"}})
        self.assertEqual([r["member"] for r in rows], ["b", "c"])

    def test_exact_values_pool_both_directions(self):
        # T1: a moves 2, b seconds both; room {a, b, c}. T2: c moves 1, a seconds; room
        # {a, b, c}. T3: b moves 1, c seconds; room {a, b, c, d}. Seven (block, candidate)
        # rows, f summing to 3, so the pseudo-block rate is 3/7. Worked by hand:
        #   a moving, b candidate:  w_b = (1 - 1 + 3/7) / (2 - 1 + 1) = 3/14,
        #                           w_c = (1 - 0 + 3/7) / 2 = 5/7, so p_b = 3/13 (k = 2)
        #   b moving, a candidate:  w_a = 5/7, w_c = 3/14, w_d = 3/7, so p_a = 10/19 (k = 1)
        ms = [(("T1", 1), "a", "b"), (("T1", 2), "a", "b"), (("T2", 1), "c", "a"), (("T3", 1), "b", "c")]
        room = {("T1", 1): {"a", "b", "c"}, ("T1", 2): {"a", "b", "c"},
                ("T2", 1): {"a", "b", "c"}, ("T3", 1): {"a", "b", "c", "d"}}
        opp, obs, mu, var = N.mover_second(ms, room)[("a", "b")][:4]
        self.assertEqual((opp, obs), (3, 2))
        self.assertAlmostEqual(mu, 2 * 3 / 13 + 10 / 19)
        self.assertAlmostEqual(var, 4 * (3 / 13) * (10 / 13) + (10 / 19) * (9 / 19))


if __name__ == "__main__":
    unittest.main()
