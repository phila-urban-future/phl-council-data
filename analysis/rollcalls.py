"""Who dissents, and with whom, on full-Council roll calls.

Philadelphia publishes NO committee roll calls: committee rows in the action
history carry no result and no tally (see committee_participation.csv for what
the hearing transcripts do record). Full-Council roll calls ARE published, per
member.

Most of those are unanimous and carry no information. The factional signal is
entirely in the minority: who votes No, and with whom.

    python analysis/rollcalls.py [--since YYYY] [--until YYYY]

Reads csv/votes.csv, legislation.csv and sponsors.csv (scripts/build_csv.py).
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


def _date(s: str) -> dt.date:
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return dt.date.min

def recs_from_csv() -> list[dict]:
    """votes.csv grouped into one record per roll call,.

    `member` is the stable member_id; `prime` comes from sponsors.csv
    (role='prime'), `title` and `work_kind` from legislation.csv.
    """
    def rows(name):
        with open(os.path.join(PROCESSED, name), newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    leg = {l["file_number"]: l for l in rows("legislation.csv")}
    prime = {s["file_number"]: s["member_id"] for s in rows("sponsors.csv")
             if s["role"] == "prime"}
    recs = {}
    for v in rows("votes.csv"):
        r = recs.get(v["history_url"])
        if r is None:
            l = leg.get(v["file_number"], {})
            r = recs[v["history_url"]] = {
                "url": v["history_url"], "file_number": v["file_number"],
                "date": v["action_date"], "tally": v["tally"],
                "title": l.get("title", ""),
                "work_kind": v["work_kind"], "prime": prime.get(v["file_number"], ""),
                "year": v["year"], "votes": []}
        r["votes"].append({"member": v["member_id"], "vote": v["vote"]})
    return list(recs.values())


def report(since=0, until=9999):
    recs = recs_from_csv()
    recs = [r for r in recs if r.get("votes")
            and since <= _date(r["date"]).year <= until]
    src = "csv/votes.csv"
    print(f"\n# Roll calls with per-member votes: {len(recs)}  (source: {src})")

    NO = {"nays", "nay", "no", "noes"}
    dissent = collections.Counter()
    opportunities = collections.Counter()
    absent = collections.Counter()
    pair = collections.Counter()
    divided_recs = []
    for r in recs:
        noes = [v["member"] for v in r["votes"] if v["vote"].strip().lower() in NO]
        for v in r["votes"]:
            opportunities[v["member"]] += 1
            if v["vote"].strip().lower() not in NO and "aye" not in v["vote"].lower():
                absent[v["member"]] += 1
        for m in noes:
            dissent[m] += 1
        if noes:
            divided_recs.append((r, noes))
            for a, b in itertools.combinations(sorted(noes), 2):
                pair[(a, b)] += 1

    print(f"Divided votes: {len(divided_recs)} of {len(recs)} "
          f"({100*len(divided_recs)/max(len(recs),1):.1f}%)")

    by_year = collections.defaultdict(lambda: [0, 0, 0, 0])  # rolls, divided, member votes, nays
    for r in recs:
        y = by_year[_date(r["date"]).year]
        y[0] += 1
        y[2] += len(r["votes"])
        n_no = sum(v["vote"].strip().lower() in NO for v in r["votes"])
        y[1] += n_no > 0
        y[3] += n_no
    print("\n## By year of vote")
    print(f"{'year':<6}{'roll calls':>11}{'divided':>9}{'div%':>7}{'member votes':>14}{'nays':>7}")
    for yr in sorted(by_year):
        rc, dv, mv, ny = by_year[yr]
        print(f"{yr:<6}{rc:>11}{dv:>9}{100*dv/rc:>6.1f}%{mv:>14}{ny:>7}")

    print("\n## No votes cast, by member")
    print(f"{'member':<34}{'no':>5}{'votes':>7}{'no%':>7}")
    for m, n in dissent.most_common():
        print(f"{m[:34]:<34}{n:>5}{opportunities[m]:>7}"
              f"{100*n/max(opportunities[m],1):>6.1f}%")

    print("\n## Who votes No together (dissent dyads, count >= 2)")
    for (a, b), n in pair.most_common(30):
        if n < 2:
            break
        print(f"   {n:>3}   {a[:30]:<30} + {b[:30]}")

    print("\n## Every divided vote")
    for r, noes in sorted(divided_recs, key=lambda x: _date(x[0]["date"])):
        print(f"\n   {r['date']}  {r['tally']:>6}  {r['file_number']}  "
              f"[{r['work_kind']}] prime={r['prime']}")
        print(f"      {r['title'][:110]}")
        print(f"      NO: {', '.join(n.replace('Councilmember ','').replace('Council President ','CP ') for n in noes)}")


if __name__ == "__main__":
    def _arg(flag, default):
        return int(sys.argv[sys.argv.index(flag) + 1]) if flag in sys.argv else default
    report(since=_arg("--since", 0), until=_arg("--until", 9999))
