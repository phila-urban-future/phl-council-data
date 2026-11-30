"""Who votes together, counted directly from the record, with no model.

    python analysis/divided.py [--out DIR]

Writes five CSVs (default directory: build/votes):

  divided_decisions.csv   one row per divided decision: a full-Council roll call with
                          at least one No among the votes cast, ceremonial items left out.
                          Roll calls with an identical vote-by-vote split on the same day,
                          or on the same file, are one decision (a package voted together,
                          or one bill voted again), as in analysis/nullmodel.py.
  divided_votes.csv       one row per decision x member: the vote recorded on the roll
                          call that stands for the decision (Ayes, Nays, Absent, ...).
  pair_agreement.csv      per Council term and pair: decisions on which both cast Yes or
                          No (n), how many they voted the same way, and how many both No.
  member_terms.csv        per term and member: divided votes cast, No votes, votes on the
                          losing side, the partner they voted with most often, and
                          co-sponsorship volume and most frequent co-signer.
  member_years.csv        the same counts by calendar year, for time series.

Every row carries `as_of`, the date of the newest record the build read, so files
from different weeks can sit side by side.

How to read it:
  * Philadelphia Council votes are lopsided. Most roll calls are unanimous and are not
    here at all; most divided ones are 16 to 1 or similar. So two members "voting the
    same way" mostly means neither was the lone No. agree_rate is high for nearly every
    pair; compare pairs with each other, never with 50%.
  * "Losing side" is the side with fewer Yes-or-No votes cast. A tie has no losing side.
    It is not the same as whether the bill passed, which needs a majority of the whole
    Council, not of those voting.
  * Co-sponsorship counts every name on substantive items with at least two sponsors.
    Many signatures are courtesy, and some members sign far more than others, so a raw
    count mostly shows how freely each member signs. analysis/nullmodel.py adjusts for
    that; this file does not.
  * Council terms are four years from the first Monday of January in a year divisible
    by four (2000, 2004, ... 2024, 2028).
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import itertools
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import nullmodel as NM  # noqa: E402

MIN_SHARED = 10      # a "most frequent partner" needs at least this many shared decisions
CHEAP_ITEMS = ("communication", "ceremonial")


def first_monday(year):
    d = dt.date(year, 1, 1)
    return d + dt.timedelta(days=(7 - d.weekday()) % 7)


def term_of(d):
    """'2024-2027' for any date in the term that began the first Monday of January 2024."""
    y = d.year - d.year % 4
    if d < first_monday(y):
        y -= 4
    return f"{y}-{y + 3}"


def as_of(leg, votes, hearings):
    dates = [NM.day(l["file_created"]) for l in leg] + [NM.day(v["action_date"]) for v in votes]
    dates += [NM.day(h["hearing_date"]) for h in hearings if h.get("hearing_date")]
    return max(dates).isoformat()


def decisions(votes):
    """[(decision_id, date, [roll calls], {member: recorded vote})], date-sorted.

    decision_id is the roll call standing for the group (collapse_packages' choice);
    the votes are that roll call's full record, including Absent and the like."""
    lo, hi = dt.date.min, dt.date.max
    rc, meta, reps = NM.contested_decisions(lo, hi, votes)
    groups = collections.defaultdict(list)
    for h, r in reps.items():
        groups[r].append(h)
    full = collections.defaultdict(dict)
    keep = set(groups)
    for v in votes:
        if v["history_url"] in keep:
            full[v["history_url"]][v["member_id"]] = v["vote"]
    out = [(r, min(meta[h][0] for h in hs), sorted(hs), full[r]) for r, hs in groups.items()]
    return sorted(out, key=lambda x: (x[1], x[0])), meta


def losing_side(cast):
    """'Ayes', 'Nays' or None (tie) among cast votes."""
    c = collections.Counter(v for v in cast.values() if v in NM.CAST)
    if c["Ayes"] == c["Nays"]:
        return None
    return "Ayes" if c["Ayes"] < c["Nays"] else "Nays"


def cosponsor_items(leg, sponsors):
    """{file_number: (date, set(member))} for substantive items with >= 2 sponsors."""
    by = collections.defaultdict(set)
    for s in sponsors:
        by[s["file_number"]].add(s["member_id"])
    out = {}
    for l in leg:
        ms = by.get(l["file_number"], set())
        if l["work_kind"] not in CHEAP_ITEMS and len(ms) >= 2:
            out[l["file_number"]] = (NM.day(l["file_created"]), ms)
    return out


def build(leg, sponsors, votes, hearings):
    stamp = as_of(leg, votes, hearings)
    decs, meta = decisions(votes)
    work = {l["file_number"]: l["work_kind"] for l in leg}

    dec_rows, vote_rows = [], []
    pair = collections.defaultdict(lambda: [0, 0, 0])          # (term, a, b) -> n, same, both_no
    mem = collections.defaultdict(lambda: collections.Counter())  # (term|year, member) -> counts
    for did, d, hs, rec in decs:
        cast = {m: v for m, v in rec.items() if v in NM.CAST}
        lose = losing_side(cast)
        files = sorted({meta[h][1] for h in hs})
        dec_rows.append({"as_of": stamp, "decision_id": did, "date": d.isoformat(), "term": term_of(d),
                         "file_numbers": ";".join(files), "work_kind": work.get(meta[did][1], ""),
                         "n_roll_calls": len(hs), "ayes": sum(v == "Ayes" for v in cast.values()),
                         "nays": sum(v == "Nays" for v in cast.values()),
                         "not_cast": len(rec) - len(cast), "roll_calls": ";".join(hs)})
        for m in sorted(rec):
            vote_rows.append({"as_of": stamp, "decision_id": did, "date": d.isoformat(),
                              "member_id": m, "vote": rec[m]})
        t = term_of(d)
        for key in ((t, "term"), (str(d.year), "year")):
            for m, v in cast.items():
                c = mem[(key, m)]
                c["divided_cast"] += 1
                c["voted_no"] += v == "Nays"
                c["losing_side"] += lose is not None and v == lose
        for a, b in itertools.combinations(sorted(cast), 2):
            p = pair[(t, a, b)]
            p[0] += 1
            p[1] += cast[a] == cast[b]
            p[2] += cast[a] == "Nays" and cast[b] == "Nays"

    co = cosponsor_items(leg, sponsors)
    cosig = collections.Counter()                               # (term, a, b) -> shared items
    for f, (d, ms) in co.items():
        t = term_of(d)
        for key in ((t, "term"), (str(d.year), "year")):
            for m in ms:
                mem[(key, m)]["cosponsored"] += 1
        for a, b in itertools.combinations(sorted(ms), 2):
            cosig[(t, a, b)] += 1

    pair_rows = [{"as_of": stamp, "term": t, "a": a, "b": b, "n": n, "same": same,
                  "agree_rate": round(same / n, 4), "both_no": both_no}
                 for (t, a, b), (n, same, both_no) in sorted(pair.items())]

    def top(t, m, score):
        """m's highest-scoring partner in term t as (partner, value); ties go to the
        lower member_id. Pairs scored None are not eligible."""
        cands = [((b if a == m else a), v) for (tt, a, b), v in score.items()
                 if tt == t and m in (a, b) and v is not None]
        return min(cands, key=lambda x: (-x[1], x[0])) if cands else ("", "")

    agree = {k: (round(same / n, 4) if n >= MIN_SHARED else None) for k, (n, same, _) in pair.items()}
    term_rows, year_rows = [], []
    for (key, m), c in sorted(mem.items()):
        period, kind = key
        row = {"as_of": stamp, kind: period, "member_id": m,
               "divided_cast": c["divided_cast"], "voted_no": c["voted_no"],
               "no_rate": round(c["voted_no"] / c["divided_cast"], 4) if c["divided_cast"] else "",
               "losing_side": c["losing_side"],
               "losing_rate": round(c["losing_side"] / c["divided_cast"], 4) if c["divided_cast"] else "",
               "cosponsored": c["cosponsored"]}
        if kind == "term":
            pa, ra = top(period, m, agree)
            pc, rc_ = top(period, m, cosig)
            row.update({"top_agreement_partner": pa, "top_agreement_rate": ra,
                        "top_cosigner": pc, "top_cosigner_items": rc_})
            term_rows.append(row)
        else:
            year_rows.append(row)
    return {"divided_decisions.csv": dec_rows, "divided_votes.csv": vote_rows,
            "pair_agreement.csv": pair_rows, "member_terms.csv": term_rows,
            "member_years.csv": year_rows}


def write(tables, out):
    os.makedirs(out, exist_ok=True)
    for name, rows in tables.items():
        if not rows:
            raise SystemExit(f"{name}: no rows; refusing to write an empty table")
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"  {name:24s} {len(rows):>8,} rows")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "build", "votes"))
    a = ap.parse_args(argv)
    tables = build(NM.read("legislation.csv"), NM.read("sponsors.csv"), NM.read("votes.csv"),
                   NM.read("committee_hearings.csv"))
    write(tables, a.out)


if __name__ == "__main__":
    main()
