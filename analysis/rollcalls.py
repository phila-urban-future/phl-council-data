"""Who dissents, and with whom, on full-Council roll calls.

The record publishes per-member votes for full-Council roll calls, and for only a
handful of committee roll calls; committee votes are mostly voice votes (see
committee_participation.csv). Most full-Council roll calls are unanimous and carry
no information about who votes with whom: that is all in the minority.

Every count here is over DIVIDED DECISIONS, defined once in analysis/decisions.py: a
full-Council roll call (not a committee's), not ceremonial, with at least one Yes and
one No cast. A package of roll calls with the same split on one day or one file counts
once, so a member who votes No on a ten-bill package has one No here, not ten.

    python analysis/rollcalls.py [--since YYYY] [--until YYYY]

Reads csv/votes.csv, actions.csv, legislation.csv and sponsors.csv (scripts/build_csv.py).
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import itertools
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROCESSED = os.path.join(os.path.dirname(HERE), "csv")
sys.path.insert(0, HERE)
import decisions as DEC  # noqa: E402


def rows(name):
    with open(os.path.join(PROCESSED, name), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def report(since=0, until=9999):
    votes = rows("votes.csv")
    bodies = DEC.roll_call_bodies(rows("actions.csv"))
    leg = {l["file_number"]: l for l in rows("legislation.csv")}
    prime = {s["file_number"]: s["member_id"] for s in rows("sponsors.csv") if s["role"] == "prime"}
    lo = dt.date(since, 1, 1) if since else dt.date.min
    hi = dt.date(until, 12, 31) if until < 9999 else dt.date.max
    rc, meta, reps = DEC.contested_decisions(lo, hi, votes, bodies)
    groups = collections.defaultdict(list)
    for h, r in reps.items():
        groups[r].append(h)
    tally = {v["history_url"]: v["tally"] for v in votes}
    kind = {v["history_url"]: v["work_kind"] for v in votes}

    full = {v["history_url"]: DEC.day(v["action_date"]) for v in votes
            if bodies.get(v["history_url"]) == {DEC.FULL_COUNCIL} and lo <= DEC.day(v["action_date"]) <= hi}
    print(f"\n# Full-Council roll calls with per-member votes: {len(full)}  (source: csv/votes.csv)")
    print(f"Divided decisions: {len(groups)}, from {len(rc)} divided roll calls")

    dissent = collections.Counter()
    cast = collections.Counter()
    pair = collections.Counter()
    for r in groups:
        for m, v in rc[r].items():
            cast[m] += 1
            dissent[m] += v == "Nays"
        noes = sorted(m for m, v in rc[r].items() if v == "Nays")
        for a, b in itertools.combinations(noes, 2):
            pair[(a, b)] += 1

    by_year = collections.defaultdict(lambda: [0, 0, 0])   # roll calls, divided decisions, nays
    for d in full.values():
        by_year[d.year][0] += 1
    for r in groups:
        y = by_year[meta[r][0].year]
        y[1] += 1
        y[2] += sum(v == "Nays" for v in rc[r].values())
    print("\n## By year of vote")
    print(f"{'year':<6}{'roll calls':>11}{'divided':>9}{'div%':>7}{'nays':>7}")
    for yr in sorted(by_year):
        n, dv, ny = by_year[yr]
        print(f"{yr:<6}{n:>11}{dv:>9}{100 * dv / max(n, 1):>6.1f}%{ny:>7}")
    print("(divided counts decisions; roll calls counts every full-Council roll call, so\n"
          " div% is a lower bound on the share of roll calls that split)")

    print("\n## No votes cast on divided decisions, by member")
    print(f"{'member':<34}{'no':>5}{'votes':>7}{'no%':>7}")
    for m, n in sorted(dissent.items(), key=lambda x: (-x[1], x[0])):
        print(f"{m[:34]:<34}{n:>5}{cast[m]:>7}{100 * n / max(cast[m], 1):>6.1f}%")

    print("\n## Who votes No together (count >= 2)")
    for (a, b), n in sorted(pair.items(), key=lambda x: (-x[1], x[0]))[:30]:
        if n < 2:
            break
        print(f"   {n:>3}   {a[:30]:<30} + {b[:30]}")

    print("\n## Every divided decision")
    for r in sorted(groups, key=lambda r: (meta[r][0], r)):
        d, f = meta[r]
        extra = f"  (+{len(groups[r]) - 1} roll call(s) with the same split)" if len(groups[r]) > 1 else ""
        noes = sorted(m for m, v in rc[r].items() if v == "Nays")
        print(f"\n   {d}  {tally[r]:>6}  {f}  [{kind[r]}] prime={prime.get(f, '')}{extra}")
        print(f"      {leg.get(f, {}).get('title', '')[:110]}")
        print(f"      NO: {', '.join(noes)}")


if __name__ == "__main__":
    def _arg(flag, default):
        return int(sys.argv[sys.argv.index(flag) + 1]) if flag in sys.argv else default
    report(since=_arg("--since", 0), until=_arg("--until", 9999))
