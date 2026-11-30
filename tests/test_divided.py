"""Tests for analysis/divided.py (needs numpy, through analysis/nullmodel.py).

`python -m unittest discover -s tests`. Set DV to test a modified copy of the script
(place it inside analysis/ so its imports resolve).
"""
import datetime as dt
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "dv", os.environ.get("DV", os.path.join(HERE, "analysis", "divided.py")))
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)
D = dt.date


def roll(url, date, file, votes, kind="fiscal"):
    return [{"history_url": url, "action_date": date, "file_number": file, "member_id": m,
             "vote": v, "work_kind": kind} for m, v in votes.items()]


class Terms(unittest.TestCase):

    def test_terms_start_on_the_first_monday_of_january_every_four_years(self):
        self.assertEqual(V.term_of(D(2024, 1, 1)), "2024-2027")      # a Monday
        self.assertEqual(V.term_of(D(2020, 1, 3)), "2016-2019")      # before the 2020 first Monday
        self.assertEqual(V.term_of(D(2020, 1, 6)), "2020-2023")
        self.assertEqual(V.term_of(D(2027, 12, 31)), "2024-2027")
        # No code change for a future term:
        self.assertEqual(V.term_of(D(2028, 1, 2)), "2024-2027")
        self.assertEqual(V.term_of(D(2028, 1, 3)), "2028-2031")


class Build(unittest.TestCase):

    def setUp(self):
        five = {"a": "Ayes", "b": "Ayes", "c": "Ayes", "d": "Nays", "e": "Nays"}
        self.votes = (
            roll("u1", "2024-03-07", "F1", five)
            + roll("u2", "2024-03-07", "F2", five)                       # same day, same split: one decision
            + roll("u3", "2024-04-04", "F3", {**five, "c": "Nays", "e": "Absent"})   # 2-2 tie among cast
            + roll("u4", "2024-05-02", "F4", {m: "Ayes" for m in "abcde"})           # unanimous: not divided
            + roll("u5", "2024-05-02", "F5", five, kind="ceremonial"))               # ceremonial: out
        self.leg = [{"file_number": f, "file_created": "2024-02-01", "work_kind": "fiscal"}
                    for f in ("F1", "F2", "F3", "F4")]
        self.leg.append({"file_number": "F5", "file_created": "2024-02-01", "work_kind": "ceremonial"})
        self.sponsors = [{"file_number": "F1", "member_id": m} for m in "abc"] + \
                        [{"file_number": "F2", "member_id": m} for m in "ab"] + \
                        [{"file_number": "F5", "member_id": m} for m in "abcde"]
        self.t = V.build(self.leg, self.sponsors, self.votes, [{"hearing_date": "2024-06-01"}])

    def test_decisions(self):
        dec = self.t["divided_decisions.csv"]
        self.assertEqual([(r["decision_id"], r["n_roll_calls"], r["ayes"], r["nays"], r["not_cast"]) for r in dec],
                         [("u1", 2, 3, 2, 0), ("u3", 1, 2, 2, 1)])
        self.assertEqual(dec[0]["file_numbers"], "F1;F2")
        self.assertEqual({r["as_of"] for r in dec}, {"2024-06-01"})
        votes = [(r["decision_id"], r["member_id"], r["vote"]) for r in self.t["divided_votes.csv"]]
        self.assertIn(("u3", "e", "Absent"), votes)
        self.assertEqual(len(votes), 10)

    def test_pairs_and_members(self):
        pa = {(r["a"], r["b"]): (r["n"], r["same"], r["both_no"]) for r in self.t["pair_agreement.csv"]}
        self.assertEqual(pa[("a", "b")], (2, 2, 0))
        self.assertEqual(pa[("d", "e")], (1, 1, 1))      # e did not vote on u3
        self.assertEqual(pa[("c", "d")], (2, 1, 1))
        mt = {r["member_id"]: r for r in self.t["member_terms.csv"]}
        # u1: d and e lose (2 of 5); u3 is a tie, so nobody loses.
        self.assertEqual((mt["d"]["divided_cast"], mt["d"]["voted_no"], mt["d"]["losing_side"]), (2, 2, 1))
        self.assertEqual((mt["c"]["voted_no"], mt["c"]["losing_side"]), (1, 0))
        # Co-sponsorship: substantive items only (F5 is ceremonial).
        self.assertEqual((mt["a"]["cosponsored"], mt["a"]["top_cosigner"], mt["a"]["top_cosigner_items"]), (2, "b", 2))
        self.assertEqual(mt["c"]["top_cosigner"], "a")          # tie with b at 1; lower id wins
        # Two shared decisions is under MIN_SHARED, so no agreement partner is named.
        self.assertEqual(mt["a"]["top_agreement_partner"], "")
        yr = {r["member_id"]: r for r in self.t["member_years.csv"]}
        self.assertEqual((yr["d"]["year"], yr["d"]["divided_cast"]), ("2024", 2))

    def test_agreement_partner_needs_enough_shared_decisions(self):
        votes = []
        for i in range(V.MIN_SHARED):
            votes += roll(f"w{i:02d}", f"2024-03-{i + 1:02d}", f"G{i}",
                          {"a": "Ayes", "b": "Ayes", "c": "Nays" if i % 2 else "Ayes", "z": "Nays"})
        t = V.build(self.leg, self.sponsors, votes, [])
        mt = {r["member_id"]: r for r in t["member_terms.csv"]}
        self.assertEqual((mt["a"]["top_agreement_partner"], mt["a"]["top_agreement_rate"]), ("b", 1.0))

    def test_empty_table_is_refused(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            V.write({"x.csv": []}, d)


if __name__ == "__main__":
    unittest.main()
