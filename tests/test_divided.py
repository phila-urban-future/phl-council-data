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
            + roll("u5", "2024-05-02", "F5", five, kind="ceremonial")                # ceremonial: out
            + roll("u6", "2024-05-09", "F6", {m: "Nays" for m in "abcde"})           # unanimous No: not divided
            + roll("u7", "2024-05-16", "F7", five)                                   # a committee's roll call
            + roll("u8", "2024-07-01", "F8", {"a": "Ayes", "b": "Ayes", "c": "Ayes", "d": "Nays", "e": "Absent"}))
        self.leg = [{"file_number": f, "file_created": "2024-02-01", "work_kind": "fiscal"}
                    for f in ("F1", "F3", "F4", "F6", "F7", "F8")]
        self.leg.append({"file_number": "F2", "file_created": "2024-02-01", "work_kind": "contract"})
        self.leg.append({"file_number": "F9", "file_created": "2024-02-01", "work_kind": "communication"})
        self.leg.append({"file_number": "F10", "file_created": "2024-02-01", "work_kind": "fiscal"})
        self.leg.append({"file_number": "F5", "file_created": "2024-02-01", "work_kind": "ceremonial"})
        self.sponsors = [{"file_number": "F1", "member_id": m} for m in "abc"] + \
                        [{"file_number": "F2", "member_id": m} for m in "ab"] + \
                        [{"file_number": "F5", "member_id": m} for m in "abcde"] + \
                        [{"file_number": "F9", "member_id": m} for m in "ab"] + \
                        [{"file_number": "F10", "member_id": "a"}]
        bodies = {u: {"CITY COUNCIL"} for u in ("u1", "u2", "u3", "u4", "u5", "u6", "u8")}
        bodies["u7"] = {"Committee on Finance"}
        self.t = V.build(self.leg, self.sponsors, self.votes, [{"hearing_date": "2024-06-01"}], bodies)

    def test_decisions(self):
        dec = self.t["divided_decisions.csv"]
        self.assertEqual([(r["decision_id"], r["n_roll_calls"], r["ayes"], r["nays"], r["not_cast"]) for r in dec],
                         [("u1", 2, 3, 2, 0), ("u3", 1, 2, 2, 1), ("u8", 1, 3, 1, 1)])
        self.assertEqual((dec[0]["file_numbers"], dec[0]["work_kinds"]), ("F1;F2", "contract;fiscal"))
        # as_of is the newest record of any kind: here a roll call, newer than the hearing.
        self.assertEqual({r["as_of"] for r in dec}, {"2024-07-01"})
        votes = [(r["decision_id"], r["member_id"], r["vote"]) for r in self.t["divided_votes.csv"]]
        self.assertIn(("u3", "e", "Absent"), votes)
        self.assertEqual(len(votes), 15)

    def test_a_committee_roll_call_without_a_body_is_refused(self):
        with self.assertRaises(ValueError):
            V.build(self.leg, self.sponsors, self.votes, [], {"u1": {"CITY COUNCIL"}})

    def test_a_decision_is_dated_by_its_earliest_roll_call(self):
        split = {"a": "Ayes", "b": "Ayes", "c": "Nays"}
        votes = roll("u1", "2024-03-08", "F1", split) + roll("u2", "2024-03-07", "F1", split)
        (d,) = V.build(self.leg, self.sponsors, votes, [])["divided_decisions.csv"]
        self.assertEqual((d["decision_id"], d["date"]), ("u2", "2024-03-07"))

    def test_pairs_and_members(self):
        pa = {(r["a"], r["b"]): (r["n"], r["same"], r["both_no"]) for r in self.t["pair_agreement.csv"]}
        self.assertEqual(pa[("a", "b")], (3, 3, 0))
        self.assertEqual(pa[("d", "e")], (1, 1, 1))      # e did not vote on u3 or u8
        self.assertEqual(pa[("c", "d")], (3, 1, 1))
        mt = {r["member_id"]: r for r in self.t["member_terms.csv"]}
        # u1: d and e lose (2 of 5); u3 is a tie, so nobody loses; u8: d loses, e absent.
        self.assertEqual((mt["d"]["divided_cast"], mt["d"]["voted_no"], mt["d"]["losing_side"]), (3, 3, 2))
        self.assertEqual((mt["e"]["divided_cast"], mt["e"]["voted_no"]), (1, 1))   # Absent is not cast
        self.assertEqual((mt["c"]["voted_no"], mt["c"]["losing_side"]), (1, 0))
        # Co-sponsorship: substantive items with two or more sponsors only (not the
        # ceremonial F5, the communication F9, or the one-sponsor F10).
        self.assertEqual((mt["a"]["cosponsored"], mt["a"]["top_cosigners"], mt["a"]["top_cosigner_items"]), (2, "b", 2))
        self.assertEqual((mt["c"]["top_cosigners"], mt["c"]["top_cosigner_items"]), ("a;b", 1))   # tied: both
        # Three shared decisions is under MIN_SHARED, so no agreement partner is named.
        self.assertEqual(mt["a"]["top_agreement_partners"], "")
        yr = {r["member_id"]: r for r in self.t["member_years.csv"]}
        self.assertEqual((yr["d"]["year"], yr["d"]["divided_cast"], yr["a"]["cosponsored"]), ("2024", 3, 2))

    def test_agreement_partner_needs_enough_shared_decisions(self):
        votes = []
        for i in range(V.MIN_SHARED):
            votes += roll(f"w{i:02d}", f"2024-03-{i + 1:02d}", f"G{i}",
                          {"a": "Ayes", "b": "Ayes", "c": "Nays" if i % 2 else "Ayes", "z": "Nays"})
        t = V.build(self.leg, self.sponsors, votes, [])
        mt = {r["member_id"]: r for r in t["member_terms.csv"]}
        self.assertEqual((mt["a"]["top_agreement_partners"], mt["a"]["top_agreement_rate"]), ("b", 1.0))
        # b and z tie for c (half of c's votes go each way), so both are named.
        self.assertEqual(mt["c"]["top_agreement_partners"], "a;b;z")

    def test_rates_that_only_round_alike_do_not_tie(self):
        # c agrees with a on 199 of 200 decisions and with b on 198 of 199: both round to
        # 0.995, but only a is the top partner.
        votes = []
        for i in range(200):
            v = {"a": "Ayes", "c": "Ayes", "z": "Nays"}
            if i < 199:
                v["b"] = "Nays" if i == 0 else "Ayes"
            if i == 1:
                v["a"] = "Nays"
            day = (D(2024, 1, 2) + dt.timedelta(days=i)).isoformat()   # separate days: not one package
            votes += roll(f"x{i:03d}", day, f"H{i}", v)
        mt = {r["member_id"]: r for r in V.build(self.leg, self.sponsors, votes, [])["member_terms.csv"]}
        self.assertEqual((mt["c"]["top_agreement_partners"], mt["c"]["top_agreement_rate"]), ("a", 0.995))

    def test_empty_table_is_refused(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            V.write({"x.csv": []}, d)


if __name__ == "__main__":
    unittest.main()
