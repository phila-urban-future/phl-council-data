"""The definition of a divided decision, shared by every script that counts one.

A divided decision is a full-Council roll call (actions.csv body CITY COUNCIL, not a
committee's) on an item that is not ceremonial, with at least one Yes and at least one
No among the votes cast (Ayes and Nays; Absent, Excused, Abstain and Present are not
votes cast). Roll calls with the same vote-by-vote split on the same day, or on the same
file, are one decision: a package voted together, or one bill voted again. The earliest
roll call in a group stands for it.

No numpy here, so the plain counting scripts can use it.
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CSV = os.path.join(ROOT, "csv")
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import classify as C  # noqa: E402

KNOWN_VOTES = {"Ayes", "Nays", "Absent", "Abstain", "Present", "Excused"}
CAST = {"Ayes", "Nays"}


def read(name):
    with open(os.path.join(CSV, name), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def day(s):
    return dt.date.fromisoformat(s[:10])


def collapse_packages(calls):
    """calls = {id: ((date, file), vote_vector)} -> {id: representative id}.

    Roll calls with an identical vote vector are one decision when they share a day
    or a file; grouping is transitive. The earliest roll call represents each group
    (ties by id), so a decision's date is its representative's own date."""
    parent = {h: h for h in calls}

    def find(h):
        while parent[h] != h:
            parent[h] = parent[parent[h]]
            h = parent[h]
        return h

    for key in (lambda h: (calls[h][1], calls[h][0][0]), lambda h: (calls[h][1], calls[h][0][1])):
        groups = collections.defaultdict(list)
        for h in sorted(calls):
            groups[key(h)].append(h)
        for g in groups.values():
            for h in g[1:]:
                a, b = find(g[0]), find(h)
                if a != b:
                    first, later = sorted((a, b), key=lambda x: (calls[x][0][0], x))
                    parent[later] = first
    return {h: find(h) for h in calls}


FULL_COUNCIL = "CITY COUNCIL"


def roll_call_bodies(actions=None):
    """{history_url: body} from actions.csv: which body took each recorded vote."""
    actions = read("actions.csv") if actions is None else actions
    out = {}
    for a in actions:
        if a["history_url"]:
            out.setdefault(a["history_url"], set()).add(a["body"])
    return out


def contested_decisions(start, end, votes=None, bodies=None):
    """Contested roll calls in [start, end]: full Council only, not ceremonial, at least
    one Yes and one No among the votes cast. Package votes collapse (see
    collapse_packages). `bodies` ({history_url: set of bodies}) is read from actions.csv
    when `votes` is; pass it with synthetic `votes`, or None to skip the body check.
    Returns (rc, meta, reps): rc = {roll call: {member: cast vote}}, meta = {roll call:
    (date, file_number)}, reps = {roll call: the roll call that stands for its decision}.
    The one definition of a "divided decision", shared by every output that uses one."""
    if votes is None:
        votes = read("votes.csv")
        bodies = roll_call_bodies() if bodies is None else bodies
    rc = collections.defaultdict(dict)
    meta = collections.defaultdict(set)
    for v in votes:
        if v["vote"] not in KNOWN_VOTES:
            raise ValueError(f"unknown vote value {v['vote']!r}: decide how it enters the mask")
        if v["work_kind"] in C.CHEAP or v["vote"] not in CAST:
            continue
        d = day(v["action_date"])
        if not (start <= d <= end):
            continue
        rc[v["history_url"]][v["member_id"]] = v["vote"]
        meta[v["history_url"]].add((d, v["file_number"]))
    rc = {h: vs for h, vs in rc.items() if "Nays" in vs.values() and "Ayes" in vs.values()}
    if bodies is not None:
        # A committee roll call is not a full-Council vote. A roll call with no recorded
        # body is refused rather than guessed at.
        unknown = sorted(h for h in rc if not bodies.get(h))
        if unknown:
            raise ValueError(f"{len(unknown)} roll call(s) with no body in actions.csv, e.g. {unknown[0]}")
        rc = {h: vs for h, vs in rc.items() if bodies[h] == {FULL_COUNCIL}}
    for h in rc:
        if len(meta[h]) != 1:
            raise ValueError(f"roll call {h} carries more than one date or file")
    meta = {h: next(iter(meta[h])) for h in rc}
    reps = collapse_packages({h: (meta[h], tuple(sorted(rc[h].items()))) for h in rc})
    return rc, meta, reps
