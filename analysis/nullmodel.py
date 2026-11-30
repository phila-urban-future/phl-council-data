"""Which pairs of members act together more, or less, often than chance?

Six measures from the public record, each scored on its own and never blended
into one number:

  cosponsor               both sign the same substantive item (>= 2 sponsors)
  ceremonial              the same, on ceremonial resolutions (for contrast)
  floor_agreement         same vote on a CONTESTED full-Council roll call (Yes and No both cast)
  floor_joint_dissent     both vote No on such a roll call
  committee_co_dissent    both recorded as opposed on a committee motion
  committee_mover_second  one moves a committee motion and the other seconds it

    python analysis/nullmodel.py [--since 2024] [--until YYYY] [--samples 500]
                                 [--csv out.csv] [--keep-president] [--single-null]

THE NULL. A raw count mostly measures volume: two members who sign everything
co-sign constantly. Each count is therefore compared with a randomised record
that keeps BOTH margins fixed -- every member keeps their exact number of marks
(signatures, No votes, recorded objections) and every event keeps its exact
number -- using curveball trades (Strona et al. 2014). `z` says how far outside
that null a pair sits, in either direction: a positive z means the pair acts
together more often than chance, a negative z less often. Both halves are
published; they are the same measure.

THREE THINGS THE NULL HOLDS FIXED BESIDES THE MARGINS.

1. Roster eras. One null over a span in which members joined and left compares
   people who never served together. Members who arrived together (or left
   together) can only have co-signed inside their shared window, while a
   span-wide null spreads their signatures over items they could never have
   signed, so they score as acting together for no reason but the calendar.
   The span is therefore cut into eras at every roster change (from
   `members.csv`'s `council_terms`), the null runs inside each era, and a
   pair's observed count, expected count and variance are summed over the eras
   both served (the eras are disjoint, independent randomisations, so the
   variances add). This also stops a member whose activity changed from one
   era to the next from having that change read as a pairing.
2. Eligibility. A trade may only move a mark onto a member who could have made
   it on that event: in office on an item's filing date; cast Yes or No on a
   roll call (Absent, Excused, Abstain and Present are not votes cast); in the
   room for a committee motion.
3. Package votes. Contested roll calls with an identical vote-by-vote split
   collapse to one decision when they fall on the same day (a package voted
   together) or concern the same file (one bill voted again). Counted
   separately, one choice would count as several. Two same-day items that
   merely split alike also merge, which errs toward fewer decisions.

COMMITTEE VOTES ARE VOICE VOTES. A `present` member was in the room for a
motion nobody spoke against; that is not a recorded Yes. So committees give
no "agreement" measure, only recorded opposition, and the room (everyone
recorded as present, moving, seconding or voting) is the eligibility mask.
Recorded opposition is rare, so this measure is thin for any short span.

MOVER AND SECONDER. The committee record names a seconder on a minority of
motions ("duly seconded" is the usual entry), so this measure is thin. A chair
often moves a run of motions in one hearing that one colleague seconds: one
choice, not one per motion. So the unit is a BLOCK, one mover's motions in one
hearing, and its seconder is treated as one draw for all k motions (expected
k*p, variance k^2*p*(1-p); observed and expected stay in motions). p is each
member's seconding rate leaving out blocks this mover led, shrunk by one
pseudo-block toward the room-wide rate, then normalized over the room. The
null is analytic, not a curveball. Scored per motion, a run inflated every
z for the pair and against everyone else in the room.

The Council President's own prime-sponsored items are left out of `cosponsor`
by default (`--keep-president` keeps them): the co-sponsor on a President's
bill is usually the member who moved it on the floor, not a choice to sign.
Who was President on each filing date is read from `members.csv`.

`--single-null` runs the earlier randomization (one null over the whole span,
everyone eligible for every event) so the effect of the eras and the mask can
be checked. It is not a replica of the earlier script's output, which also
dropped light signers, and it is only meaningful for the co-signing measures:
with everyone eligible, two members who both did not vote count as agreeing. Reruns reproduce exactly: seeds are fixed and every list the null
walks is sorted first.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import itertools
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CSV = os.path.join(ROOT, "csv")
# Term prose is parsed by the pipeline's own parser, so there is one copy of it.
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import classify as C  # noqa: E402
import member_terms as T  # noqa: E402

SIGNALS = ("cosponsor", "ceremonial", "floor_agreement", "floor_joint_dissent",
           "committee_co_dissent", "committee_mover_second")
KNOWN_VOTES = {"Ayes", "Nays", "Absent", "Abstain", "Present", "Excused"}
CAST = {"Ayes", "Nays"}
KNOWN_ROLES = {"mover", "seconder", "present", "absent_at_roll", "opposed", "abstain", "aye", "nay"}
ROOM = {"mover", "seconder", "present", "opposed", "aye", "nay"}   # abstain / absent are not in the room
DISSENT = {"opposed", "nay"}
LOW_EXPECTED = 3.0


def read(name):
    with open(os.path.join(CSV, name), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def day(s):
    return dt.date.fromisoformat(s[:10])


# ---- service windows and eras --------------------------------------------------------------

def windows_from_members(members):
    """{member_id: [(start, end_or_None), ...]} from members.csv `council_terms`.

    `end` is exclusive (the successor's first day), as in pipeline/member_terms.py.
    Returns (windows, approximate): `approximate` names members with a month- or
    year-precision date, whom the eras can only place approximately.
    """
    win, approx = {}, set()
    for m in members:
        for t in T.parse_terms(m["council_terms"]):
            win.setdefault(m["member_id"], []).append(
                (day(t["start"]), day(t["end"]) if t["end"] else None))
            if t["start_precision"] != "day" or (t["end"] and t["end_precision"] != "day"):
                approx.add(m["member_id"])
    return win, approx


def presidents_from_members(members):
    """[(start, end_or_None, member_id)] from members.csv `president_terms`."""
    out = []
    for m in members:
        for part in filter(None, (p.strip() for p in m.get("president_terms", "").split(";"))):
            a, b = [x.strip() for x in part.replace("—", "–").split("–")]
            s, _ = T.parse_date(a, end=False)
            e, _ = T.parse_date(b, end=True)
            out.append((day(s), day(e) if e else None, m["member_id"]))
    return sorted(out)


def substantive_filter(prime, pres, keep_president=False):
    """Predicate for the `cosponsor` item set: not ceremonial or a communication, and
    not prime-sponsored by whoever was Council President on the filing date."""
    def substantive(l):
        if l["work_kind"] in ("communication", "ceremonial"):
            return False
        d = day(l["file_created"])
        cp = next((m for s, e, m in pres if s <= d and (e is None or d < e)), None)
        return keep_president or cp is None or prime.get(l["file_number"]) != cp
    return substantive


def serving(win, d):
    return {m for m, ws in win.items() for s, e in ws if s <= d and (e is None or d < e)}


def eras_for(win, start, end):
    """Half-open eras [from, to) covering [start, end], cut at every roster change."""
    stop = end + dt.timedelta(days=1)
    cuts = {start, stop}
    for ws in win.values():
        for s, e in ws:
            for x in (s, e):
                if x is not None and start < x < stop:
                    cuts.add(x)
    cuts = sorted(cuts)
    return list(zip(cuts[:-1], cuts[1:]))


# ---- the masked curveball null -------------------------------------------------------------

def masked_curveball(A, E, rng, trades):
    """Curveball trades on A (list of sets of column indices) that never move a mark
    onto a member outside E (the eligible set of each row). Row sums, column sums and
    the mask are preserved exactly."""
    R = len(A)
    if R < 2:
        return A
    for _ in range(trades):
        i, j = rng.integers(0, R, 2)
        if i == j:
            continue
        a, b = A[i], A[j]
        oa = (a - b) & E[j]
        ob = (b - a) & E[i]
        if not oa or not ob:
            continue
        pool = sorted(oa | ob)
        rng.shuffle(pool)
        A[i] = (a - oa) | set(pool[:len(oa)])
        A[j] = (b - ob) | set(pool[len(oa):])
    return A


def era_null(events, elig, chosen, rng, samples, stat):
    """Null for one era. events: sorted event ids; elig/chosen: {event: set(member)}.

    Returns (members, opp, obs, mu, var, ind): pair matrices over `members`, where
    `opp` counts events both were eligible for and `ind` is the independence-null
    expectation (for lift). `stat` is "both" (co-marked) or "same" (both marked, or
    both eligible and unmarked)."""
    mem = sorted({m for e in events for m in elig[e]})
    N, n = len(events), len(mem)
    if N == 0 or n < 2:
        return None
    col = {m: k for k, m in enumerate(mem)}
    M = np.zeros((N, n))
    X = np.zeros((N, n))
    for r, e in enumerate(events):
        if not chosen[e] <= elig[e]:
            raise ValueError(f"event {e}: a mark sits outside its eligibility mask")
        M[r, [col[m] for m in sorted(elig[e])]] = 1
        if chosen[e]:
            X[r, [col[m] for m in sorted(chosen[e])]] = 1

    def S(X):
        both = X.T @ X
        if stat == "both":
            return both
        U = M - X
        return both + U.T @ U

    obs = S(X)
    opp = M.T @ M
    rate = X.sum(0) / np.maximum(M.sum(0), 1)
    ind = opp * np.outer(rate, rate)
    if stat == "same":
        ind = ind + opp * np.outer(1 - rate, 1 - rate)
    if N == 1:   # nothing to trade: the null IS the observation, but it still counts
        return mem, opp, obs, obs.copy(), np.zeros_like(obs), ind
    A = [set(np.flatnonzero(r).tolist()) for r in X]
    E = [set(np.flatnonzero(r).tolist()) for r in M]
    A = masked_curveball(A, E, rng, min(40000, 30 * N))
    acc = np.zeros((n, n))
    acc2 = np.zeros((n, n))
    rows = np.arange(N)
    Xs = X
    for _ in range(samples):
        A = masked_curveball(A, E, rng, min(3000, 5 * N))
        Xs = np.zeros((N, n))
        Xs[np.repeat(rows, [len(s) for s in A]), [c for s in A for c in sorted(s)]] = 1
        c = S(Xs)
        acc += c
        acc2 += c * c
    # A null that leaks marks would still give plausible z-scores; refuse it.
    if not (np.array_equal(Xs.sum(0), X.sum(0)) and np.array_equal(Xs.sum(1), X.sum(1))
            and not (Xs > M).any()):
        raise AssertionError("masked curveball broke a margin or the eligibility mask")
    mu = acc / samples
    return mem, opp, obs, mu, np.maximum(acc2 / samples - mu ** 2, 0), ind


def score(ev, eras, signal, samples, seed, stat="both", single=False):
    """Run the null era by era and sum per pair.

    ev = {"dates": {event: date}, "elig": {event: set}, "chosen": {event: set}}.
    single=True is the earlier null: one era, everyone eligible for every event.
    Returns {(a, b): [opportunities, observed, expected, variance, independence, n_eras]}."""
    dates, elig, chosen = ev["dates"], ev["elig"], ev["chosen"]
    if single and dates:
        everyone = set().union(*elig.values())
        elig = {e: everyone for e in elig}
        eras = [(min(dates.values()), max(dates.values()) + dt.timedelta(days=1))]
    acc = {}
    sig = SIGNALS.index(signal) if signal in SIGNALS else len(SIGNALS)
    for k, (lo, hi) in enumerate(eras):
        events = sorted(e for e, d in dates.items() if lo <= d < hi)
        rng = np.random.default_rng([seed, sig, k])
        res = era_null(events, elig, chosen, rng, samples, stat)
        if res is None:
            continue
        mem, opp, obs, mu, var, ind = res
        for a, b in itertools.combinations(range(len(mem)), 2):
            if opp[a, b] == 0:
                continue
            v = acc.setdefault((mem[a], mem[b]), [0.0] * 6)
            for i, x in enumerate((opp[a, b], obs[a, b], mu[a, b], var[a, b], ind[a, b], 1)):
                v[i] += x
    return acc


# ---- loaders: each returns {"dates", "elig", "chosen"} -------------------------------------

def load_items(win, start, end, keep, label, leg=None, sponsors=None):
    """Items filed in [start, end] passing `keep`; eligible = serving on the filing date."""
    leg = read("legislation.csv") if leg is None else leg
    sponsors = read("sponsors.csv") if sponsors is None else sponsors
    spons = collections.defaultdict(set)
    for s in sponsors:
        spons[s["file_number"]].add(s["member_id"])
    dates, elig, chosen = {}, {}, {}
    dropped = collections.defaultdict(list)   # member -> filing dates of signatures left out
    thin = 0
    for l in leg:
        f = l["file_number"]
        d = day(l["file_created"])
        if not (start <= d <= end) or not keep(l) or len(spons[f]) < 2:
            continue
        # A sponsor with no service window at all is an ID mismatch, not a departed
        # member: left alone it would drop out of every mask without a word.
        unknown = sorted(spons[f] - win.keys())
        if unknown:
            raise SystemExit(f"{f}: sponsor(s) with no council_terms in members.csv: {', '.join(unknown)}")
        on = serving(win, d)
        mark = spons[f] & on
        for m in spons[f] - on:
            dropped[m].append(d)
        if len(mark) < 2:
            thin += 1
            continue
        dates[f], elig[f], chosen[f] = d, on, mark
    # Named, with dates: a signature outside a member's recorded service is as likely
    # to be an error in the service dates as a late or early signature.
    for m in sorted(dropped):
        ds = sorted(dropped[m])
        print(f"  {label}: {len(ds)} signature(s) by {m} on items filed outside their recorded "
              f"service ({ds[0]} .. {ds[-1]}), left out; check their council_terms")
    if thin:
        print(f"  {label}: {thin} item(s) left with fewer than two sponsors in office, left out")
    return {"dates": dates, "elig": elig, "chosen": chosen}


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


def load_floor(start, end, votes=None, bodies=None):
    """Divided decisions as events: chosen = members voting No; eligible = members
    casting Yes or No. Returns (event dict, n contested roll calls, n decisions)."""
    rc, meta, reps = contested_decisions(start, end, votes, bodies)
    keep = sorted(set(reps.values()))
    return ({"dates": {h: meta[h][0] for h in keep},
             "elig": {h: set(rc[h]) for h in keep},
             "chosen": {h: {m for m, v in rc[h].items() if v == "Nays"} for h in keep}},
            len(rc), len(keep))


def committee_motions(start, end, rows=None):
    """({(transcript_key, motion_seq): [rows]}, sorted motion keys after collapse).
    A joint hearing publishes the same motion under two transcripts; those (and
    in-transcript duplicates) collapse to one, the smallest key standing for it."""
    rows = read("committee_participation.csv") if rows is None else rows
    by = collections.defaultdict(list)
    for r in rows:
        if r["role"] not in KNOWN_ROLES:
            raise ValueError(f"unknown committee role {r['role']!r}: decide how it enters the room")
        if start <= day(r["hearing_date"]) <= end:
            by[(r["transcript_key"], int(r["motion_seq"]))].append(r)
    canon = {}
    for k in sorted(by):
        rs = by[k]
        sig = (rs[0]["hearing_date"], rs[0]["turn"], rs[0]["motion"], rs[0]["file_numbers"],
               tuple(sorted((r["member_id"], r["role"]) for r in rs)))
        canon.setdefault(sig, k)
    return by, sorted(canon.values())


def load_committee(start, end, rows=None, seconds=False):
    """Committee motions in [start, end]. A joint hearing publishes the same motion
    under two transcripts; those (and in-transcript duplicates) collapse to one.
    Returns (co-dissent event dict, (rows' motions, motions after collapse, with opposition)),
    plus, with seconds=True, ([(motion, mover, seconder)], {motion: room}, n_unusable):
    motions naming exactly one mover and a different seconder, and a count of the
    motions that name a seconder but cannot be used (no mover, several, or self)."""
    by, motions = committee_motions(start, end, rows)
    dates, room, dissent, ms = {}, {}, {}, []
    unusable = 0
    twins = collections.defaultdict(set)
    for k in motions:
        rs = by[k]
        dates[k] = day(rs[0]["hearing_date"])
        room[k] = {r["member_id"] for r in rs if r["role"] in ROOM}
        dissent[k] = {r["member_id"] for r in rs if r["role"] in DISSENT}
        mv = sorted(r["member_id"] for r in rs if r["role"] == "mover")
        sc = sorted(r["member_id"] for r in rs if r["role"] == "seconder")
        if len(mv) == 1 and len(sc) == 1 and mv != sc:
            ms.append((k, mv[0], sc[0]))
            r0 = rs[0]
            twins[(r0["hearing_date"], r0["turn"], r0["motion"], r0["file_numbers"], mv[0], sc[0])].add(k[0])
        elif sc:
            unusable += 1
    # A joint hearing collapses motion by motion. If only some of its motions collapse,
    # one mover's run would split into two blocks and count twice: refuse that.
    split = sorted(t for t, tks in twins.items() if len(tks) > 1)
    if seconds and split:
        raise SystemExit(f"joint hearing only partly collapsed (same motion under two transcripts): {split[0]}")
    dis = [k for k in motions if dissent[k]]
    co = {"dates": {k: dates[k] for k in dis}, "elig": {k: room[k] for k in dis},
          "chosen": {k: dissent[k] for k in dis}}
    counts = (len(by), len(motions), len(dis))
    return (co, counts, (ms, room, unusable)) if seconds else (co, counts)


def mover_second_blocks(ms, room):
    """One row per (block, candidate seconder). A block is one mover's motions in one
    hearing transcript: a run of motions seconded by one colleague is one choice, not k.

    ms = [(motion_key, mover, seconder)] with motion_key = (transcript_key, seq);
    room = {motion_key: set(member)}. Returns sorted rows
    {"block", "mover", "member", "k", "seconded", "f"}; the mover is never a candidate."""
    blocks = collections.defaultdict(list)
    for key, mv, sc in ms:
        blocks[(key[0], mv)].append((key, sc))
    rows = []
    for (tk, mv), mot in sorted(blocks.items()):
        k = len(mot)
        cands = set().union(*(room[key] for key, _ in mot)) - {mv}
        secs = collections.Counter(sc for _, sc in mot)
        for b in sorted(cands):
            rows.append({"block": (tk, mv), "mover": mv, "member": b, "k": k,
                         "seconded": secs[b], "f": secs[b] / k})
    return rows


def mover_second(ms, room):
    """Analytic null for who seconds whose committee motions, on blocks.

    Each block's seconder is one draw that applies to all k of its motions: expected
    k*p, variance k^2*p*(1-p). p is b's seconding rate, leaving out blocks this mover
    led (so a pair's own history does not set its own expectation) and shrunk by one
    pseudo-block toward the room-wide rate (so a member who seconds only one mover
    keeps a positive rate), normalized over the room in that block.
    Returns {(a, b): [opportunities, observed, expected, variance, expected, 1]} with
    counts in motions."""
    rows = mover_second_blocks(ms, room)
    if not rows:
        return {}
    rbar = sum(r["f"] for r in rows) / len(rows)
    tot = collections.defaultdict(lambda: [0.0, 0])
    pair = collections.defaultdict(lambda: [0.0, 0])
    for r in rows:
        for t in (tot[r["member"]], pair[(r["mover"], r["member"])]):
            t[0] += r["f"]
            t[1] += 1
    by_block = collections.defaultdict(list)
    for r in rows:
        ft, nt = tot[r["member"]]
        fp, np_ = pair[(r["mover"], r["member"])]
        r["w"] = (ft - fp + rbar) / (nt - np_ + 1)
        by_block[r["block"]].append(r)
    acc = {}
    for blk in sorted(by_block):
        rs = by_block[blk]
        s = sum(r["w"] for r in rs)
        for r in rs:
            p = r["w"] / s if s > 0 else 1 / len(rs)
            k = r["k"]
            v = acc.setdefault(tuple(sorted((r["mover"], r["member"]))), [0.0, 0.0, 0.0, 0.0, 0.0, 1])
            v[0] += k
            v[1] += r["seconded"]
            v[2] += k * p
            v[3] += k * k * p * (1 - p)
            v[4] += k * p
    return acc


# ---- output --------------------------------------------------------------------------------

PHRASE = {
    "cosponsor": "co-sign substantive items",
    "ceremonial": "co-sign ceremonial resolutions",
    "floor_agreement": "vote the same way on contested roll calls",
    "floor_joint_dissent": "both vote No on contested roll calls",
    "committee_co_dissent": "are both recorded as opposed in committee",
    "committee_mover_second": "are mover and seconder on the same motion (either one moving)",
}


def rows_for(signal, acc, names=None):
    names = names or {}
    out = []
    for (a, b), (opp, obs, mu, var, ind, ne) in sorted(acc.items()):
        sd = var ** 0.5
        out.append({"signal": signal, "a": a, "b": b,
                    "a_name": names.get(a, a), "b_name": names.get(b, b),
                    "opportunities": int(opp), "observed": int(round(obs)),
                    "expected": round(mu, 3), "sd": round(sd, 3),
                    "z": round((obs - mu) / sd, 3) if sd > 1e-9 else "",
                    "ratio": round(obs / mu, 3) if mu > 0 else "",
                    "lift": round(obs / ind, 3) if ind > 0 and signal in ("cosponsor", "ceremonial") else "",
                    "rate": round(obs / opp, 3), "n_eras": int(ne),
                    "low_expected": int(mu < LOW_EXPECTED)})
    return out


def report(signal, rows, header, top=8):
    print(f"\n=== {signal}: {header}")
    zs = [r for r in rows if r["z"] != "" and not r["low_expected"]]
    print(f"  {len(rows)} pairs with a shared opportunity; {len(zs)} with expected >= {LOW_EXPECTED:g} "
          f"and a non-zero null spread; |z| > 2: {sum(abs(r['z']) > 2 for r in zs)}")
    if not zs:
        return
    for word, side, key in (("MORE", lambda z: z > 0, lambda r: (-r["z"], r["a"], r["b"])),
                            ("LESS", lambda z: z < 0, lambda r: (r["z"], r["a"], r["b"]))):
        print(f"  {PHRASE[signal]} {word} often than chance:")
        for r in sorted((r for r in zs if side(r["z"])), key=key)[:top]:
            print(f"     z{r['z']:+6.1f}  {r['observed']:>5} vs {r['expected']:8.1f} expected"
                  f"  {r['a_name']} + {r['b_name']}")


def load_all():
    """Every input the null model reads, read once."""
    members = read("members.csv")
    win, approx = windows_from_members(members)
    sponsors = read("sponsors.csv")
    return {"names": {m["member_id"]: m["full_name"] for m in members},
            "win": win, "approx": approx, "pres": presidents_from_members(members),
            "leg": read("legislation.csv"), "sponsors": sponsors, "votes": read("votes.csv"),
            "cmte": read("committee_participation.csv"), "bodies": roll_call_bodies(),
            "hearings": read("committee_hearings.csv"),
            "prime": {s["file_number"]: s["member_id"] for s in sponsors if s["role"] == "prime"}}


def newest_record(data):
    return max(max(day(l["file_created"]) for l in data["leg"]),
               max(day(v["action_date"]) for v in data["votes"]),
               max(day(c["hearing_date"]) for c in data["cmte"]))


def compute(data, start, end, samples=500, seed=7, keep_president=False, single=False, show=None):
    """Every signal's pair rows for [start, end]. `show(signal, rows, header)` is called
    per signal when given (main() prints with report()); otherwise nothing is printed
    beyond the loaders' own notes."""
    win, names = data["win"], data["names"]
    eras = eras_for(win, start, end)
    substantive = substantive_filter(data["prime"], data["pres"], keep_president)
    rows = []

    def run(ev, sig, header, stat="both"):
        r = rows_for(sig, score(ev, eras, sig, samples, seed, stat, single), names)
        if show:
            show(sig, r, header)
        rows.extend(r)

    leg, sponsors = data["leg"], data["sponsors"]
    co = load_items(win, start, end, substantive, "cosponsor", leg, sponsors)
    run(co, "cosponsor", f"{len(co['dates'])} substantive items with >= 2 sponsors in office")
    ce = load_items(win, start, end, lambda l: l["work_kind"] == "ceremonial", "ceremonial", leg, sponsors)
    run(ce, "ceremonial", f"{len(ce['dates'])} ceremonial items")

    fl, n_rc, n_dec = load_floor(start, end, data["votes"], data["bodies"])
    hdr = f"{n_rc} contested roll calls, {n_dec} decisions once package votes collapse"
    run(fl, "floor_agreement", hdr, "same")
    run(fl, "floor_joint_dissent", hdr)

    cd, (n_raw, n_mot, n_dis), (ms, room, n_unusable) = load_committee(start, end, data["cmte"], seconds=True)
    run(cd, "committee_co_dissent",
        f"{n_mot} committee motions ({n_raw - n_mot} duplicate publications collapsed), "
        f"{n_dis} with recorded opposition")
    r = rows_for("committee_mover_second", mover_second(ms, room), names)
    n_blocks = len({(k[0], mv) for k, mv, _ in ms})
    if show:
        show("committee_mover_second", r,
             f"{len(ms)} of {n_mot} motions name one mover and one seconder, in {n_blocks} blocks "
             f"(one mover, one hearing); {n_unusable} more name a seconder but no single other mover, "
             f"left out")
    rows.extend(r)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", type=int, default=2024, help="first year (default: current Council, 2024)")
    ap.add_argument("--until", type=int, help="last year (default: the newest record)")
    ap.add_argument("--samples", type=int, default=500, help="null samples per era")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--keep-president", action="store_true")
    ap.add_argument("--single-null", action="store_true",
                    help="the earlier null: one randomisation over the span, no eligibility mask")
    ap.add_argument("--csv", help="write every pair's scores here")
    a = ap.parse_args(argv)

    data = load_all()
    start = dt.date(a.since, 1, 1)
    newest = newest_record(data)
    end = min(dt.date(a.until, 12, 31), newest) if a.until else newest
    print(f"{start} .. {end}: {len(eras_for(data['win'], start, end))} roster era(s)"
          + ("   [--single-null: eras and eligibility OFF]" if a.single_null else ""))
    win, approx = data["win"], data["approx"]
    touched = sorted(m for m in approx if any(s <= end and (e is None or e > start) for s, e in win[m]))
    if touched:
        print(f"  note: these members' service dates are known only to the month or year, so their "
              f"era boundaries are approximate: {', '.join(touched)}")

    rows = compute(data, start, end, a.samples, a.seed, a.keep_president, a.single_null, show=report)
    if a.csv and rows:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return rows


if __name__ == "__main__":
    main()
