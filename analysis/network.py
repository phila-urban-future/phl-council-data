"""Co-sponsorship network — who legislates with whom.

The naive version of this measure is worthless in Philadelphia. Most members
co-sponsor almost everything: several sit above 1,000 co-sponsorships out of
~2,300 items, and the ceremonial resolutions that make up 38% of the docket are
signed by nearly the whole body as a matter of courtesy. Raw co-sponsorship
counts therefore rank members by how freely they lend a signature, not by whom
they work with.

Two corrections:

  1. Restrict to substantive items. A signature on a code amendment or a
     land-disposition bill costs something; a signature on a proclamation does
     not. The ceremonial network is computed too, precisely so the contrast is
     visible.

  2. Score LIFT, not volume. For an ordered pair (A signs B's bill), compare
     what A actually did against what A would be expected to do given A's own
     overall signing rate and how many bills B introduced:

         expected(A,B) = n_prime(B) * signing_rate(A)
         lift(A,B)     = observed(A,B) / expected(A,B)

     Lift near 1 means "A signs B's bills about as often as A signs anything."
     Lift well above 1 means A signs B's bills more often than A's own rate
     predicts; well below 1, given enough opportunities, less often. The low
     end is often the more informative half, because near-universal signing
     says little about any one pair.

  3. Only count a chance when the signer was in office. Over the full
     2000-2026 record most pairs never served together, so a signer's rate and
     a pair's opportunities are both taken over the years in which the signer
     appears in the item set at all (as prime or co-signer). Without this, the
     "widest distances" table is just pairs whose terms did not overlap.

A second, independent measure sits beside it: VOTE AGREEMENT. For every pair,
the share of contested full-Council roll calls (at least one Nay) on which the
two cast the same vote, counting only roll calls where both cast Aye or Nay —
Absent, Excused, Abstain and Present leave the denominator. Unanimous votes are
dropped because 17:0 tells you nothing about who aligns with whom. Ceremonial
items are excluded, the same `classify.CHEAP` rule as the co-sponsorship side.
Every pair prints its `n` of shared contested votes, because members whose terms
barely overlapped can share only a handful.

Data source: `csv/*.csv`, built from the records by `scripts/build_csv.py`.
`--since YYYY` / `--until YYYY`
restrict both measures to a span of years (e.g. `--since 2024` for the current
Council). `--agreement` / `--cosponsor` run only one side.
"""
from __future__ import annotations

import collections
import csv
import itertools
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The classifier lives in pipeline/; this analysis reads it from there, so there is one copy.
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "pipeline"))
import classify as C  # noqa: E402

PROCESSED = os.path.join(os.path.dirname(HERE), "csv")

SHORT = lambda m: (m.replace("Councilmember ", "")
                    .replace("Council President ", "CP "))


def _arg(flag, default=None):
    if flag in sys.argv:
        return sys.argv[sys.argv.index(flag) + 1]
    return default


SINCE = int(_arg("--since", 0))
UNTIL = int(_arg("--until", 9999))


def _year(v) -> int:
    try:
        return int(str(v)[:4])
    except ValueError:
        return 0


def _in_span(y) -> bool:
    return SINCE <= _year(y) <= UNTIL


def read_processed(name):
    with open(os.path.join(PROCESSED, name), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def items_from_csv():
    """One dict per item from legislation.csv + sponsors.csv.

    `prime`/`cosponsors` are stable `member_id`s from sponsors.csv (role
    'prime' / 'co'), not display names, so a member keeps one key across a
    title change and the two Greens stay split.
    """
    spons = collections.defaultdict(list)
    for s in read_processed("sponsors.csv"):
        spons[s["file_number"]].append(s)
    items = []
    for l in read_processed("legislation.csv"):
        ss = sorted(spons.get(l["file_number"], []), key=lambda s: int(s["seq"] or 0))
        prime = next((s["member_id"] for s in ss if s["role"] == "prime"), "")
        items.append({
            "file_number": l["file_number"], "year": _year(l["year"]),
            "type": l["type"], "work_kind": l["work_kind"],
            "title": l["title"],
            "prime": prime,
            "cosponsors": [s["member_id"] for s in ss if s["role"] == "co"],
            "n_sponsors": len(ss),
        })
    return items


_ITEMS = None


def all_items():
    global _ITEMS
    if _ITEMS is None:
        _ITEMS = items_from_csv()
    return _ITEMS


def load(kinds=None, types=None, min_sponsors=2):
    """Load items, keeping only those where co-sponsorship was actually in play.

    55% of substantive items are SOLO-sponsored — district housekeeping that
    councilmanic prerogative reserves to the district member, which nobody else
    would sign whatever their politics. Leaving them in the denominator makes
    every prolific district member look as though colleagues rarely sign their bills. `min_sponsors=2` restricts the
    measure to items that attracted at least one signature, i.e. items where
    signing or not signing was a choice.
    """
    out = []
    for i in all_items():
        if not i["prime"]:
            continue
        if not _in_span(i.get("year", 0)):
            continue
        if i["n_sponsors"] < min_sponsors:
            continue
        if kinds and i["work_kind"] not in kinds:
            continue
        if types and not any(i["type"].lower().startswith(t) for t in types):
            continue
        out.append(i)
    return out


def network(items, label, min_opportunities=15, top=25):
    members = sorted({i["prime"] for i in items} |
                     {c for i in items for c in i["cosponsors"]})
    n_prime = collections.Counter(i["prime"] for i in items)
    signed = collections.Counter()          # how many items each member signed
    obs = collections.Counter()             # (signer, prime) -> count
    tenure = collections.defaultdict(set)   # member -> years active in this set
    per_year = collections.Counter()        # year -> items
    prime_year = collections.Counter()      # (prime, year) -> items
    for i in items:
        y = i.get("year", 0)
        per_year[y] += 1
        prime_year[(i["prime"], y)] += 1
        tenure[i["prime"]].add(y)
        for c in i["cosponsors"]:
            signed[c] += 1
            obs[(c, i["prime"])] += 1
            tenure[c].add(y)

    total = len(items)
    # Chances a member had to sign = items filed in the years they were active.
    chances = {m: sum(per_year[y] for y in tenure[m]) for m in members}
    rate = {m: signed[m] / max(chances[m], 1) for m in members}

    print(f"\n\n{'='*78}\n## {label}  —  {total} items, {len(members)} members\n{'='*78}")
    print(f"\n### Signing rate (share of items filed in the member's active years co-sponsored)")
    print(f"{'member':<26}{'years':>11}{'primed':>8}{'signed':>8}{'of':>7}{'rate':>7}")
    for m in sorted(members, key=lambda m: -rate[m]):
        span = f"{min(tenure[m])}-{max(tenure[m])}"
        print(f"{SHORT(m)[:26]:<26}{span:>11}{n_prime[m]:>8}{signed[m]:>8}"
              f"{chances[m]:>7}{rate[m]:>6.0%}")

    rows = []
    for signer, prime in itertools.product(members, members):
        if signer == prime:
            continue
        opp = sum(prime_year[(prime, y)] for y in tenure[signer])
        if opp < min_opportunities:
            continue
        exp = opp * rate[signer]
        if exp < 2:
            continue
        o = obs[(signer, prime)]
        rows.append({"signer": signer, "prime": prime, "obs": o,
                     "opp": opp, "exp": exp, "lift": o / exp})

    print(f"\n### Highest lift — A signs B's items more often than A's own rate predicts")
    print(f"{'signer (A)':<24}{'author (B)':<24}{'signed':>8}{'of':>5}{'exp':>7}{'lift':>7}")
    for r in sorted(rows, key=lambda r: -r["lift"])[:top]:
        print(f"{SHORT(r['signer'])[:24]:<24}{SHORT(r['prime'])[:24]:<24}"
              f"{r['obs']:>8}{r['opp']:>5}{r['exp']:>7.1f}{r['lift']:>7.2f}")

    print(f"\n### Lowest lift — A signs B's items less often than A's own rate predicts (>= {min_opportunities} chances)")
    print(f"{'signer (A)':<24}{'author (B)':<24}{'signed':>8}{'of':>5}{'exp':>7}{'lift':>7}")
    for r in sorted(rows, key=lambda r: r["lift"])[:top]:
        print(f"{SHORT(r['signer'])[:24]:<24}{SHORT(r['prime'])[:24]:<24}"
              f"{r['obs']:>8}{r['opp']:>5}{r['exp']:>7.1f}{r['lift']:>7.2f}")

    # Symmetric affinity: average the two directions, for clustering.
    lift = {(r["signer"], r["prime"]): r["lift"] for r in rows}
    sym = []
    for a, b in itertools.combinations(members, 2):
        if (a, b) in lift and (b, a) in lift:
            sym.append((0.5 * (lift[(a, b)] + lift[(b, a)]), a, b))
    sym.sort(reverse=True)
    print(f"\n### Mutual affinity (both directions), strongest 20")
    for v, a, b in sym[:20]:
        print(f"   {v:>5.2f}   {SHORT(a)[:26]:<26} <-> {SHORT(b)}")
    print(f"\n### Mutual affinity, weakest 20")
    for v, a, b in sym[max(20, len(sym) - 20):]:   # never repeat the strongest rows
        print(f"   {v:>5.2f}   {SHORT(a)[:26]:<26} <-> {SHORT(b)}")
    return rows


CAST = {"Ayes", "Nays"}    # anything else (Absent, Excused, Abstain, Present) is not a vote cast


def load_rollcalls(exclude_kinds=C.CHEAP, kinds=None):
    """votes.csv -> {history_url: {"date", "file_number", "work_kind", "votes": {member_id: vote}}}.

    A roll call is keyed by its HistoryDetail URL (one bill can have several).
    Year filtering uses the vote's own action_date, not the file's year.
    """
    rcs = {}
    for v in read_processed("votes.csv"):
        if v["work_kind"] in exclude_kinds:
            continue
        if kinds and v["work_kind"] not in kinds:
            continue
        y = _year(v["action_date"].split("/")[-1])
        if not _in_span(y):
            continue
        rc = rcs.setdefault(v["history_url"], {
            "date": v["action_date"], "year": y, "file_number": v["file_number"],
            "work_kind": v["work_kind"], "votes": {}})
        rc["votes"][v["member_id"]] = v["vote"]
    return rcs


def agreement(rcs, label, min_shared=20, top=25):
    contested = [rc for rc in rcs.values() if "Nays" in rc["votes"].values()]
    shared = collections.Counter()      # (a, b) -> contested votes both cast
    agree = collections.Counter()       # (a, b) -> same vote
    both_no = collections.Counter()     # (a, b) -> both Nay
    cast = collections.Counter()        # member -> contested votes cast
    nays = collections.Counter()
    years = collections.defaultdict(set)
    for rc in contested:
        cv = {m: v for m, v in rc["votes"].items() if v in CAST}
        for m, v in cv.items():
            cast[m] += 1
            nays[m] += v == "Nays"
            years[m].add(rc["year"])
        for a, b in itertools.combinations(sorted(cv), 2):
            shared[(a, b)] += 1
            if cv[a] == cv[b]:
                agree[(a, b)] += 1
                both_no[(a, b)] += cv[a] == "Nays"

    print(f"\n\n{'='*78}\n## {label}  —  {len(contested)} contested of {len(rcs)} "
          f"roll calls, {len(cast)} members\n{'='*78}")
    print("\nContested = at least one Nay. Only Aye/Nay count; Absent, Excused, Abstain\n"
          "and Present leave the denominator. n = contested votes the pair both cast.")

    print(f"\n### Contested votes cast, by member")
    print(f"{'member':<26}{'years':>11}{'cast':>7}{'nay':>6}{'nay%':>7}")
    for m in sorted(cast, key=lambda m: -nays[m] / cast[m]):
        span = f"{min(years[m])}-{max(years[m])}"
        print(f"{SHORT(m)[:26]:<26}{span:>11}{cast[m]:>7}{nays[m]:>6}"
              f"{100*nays[m]/cast[m]:>6.1f}%")

    rows = [(agree[p] / n, n, agree[p], both_no[p], *p)
            for p, n in shared.items() if n >= min_shared]
    small = sum(1 for n in shared.values() if n < min_shared)
    hdr = f"{'member A':<24}{'member B':<24}{'agree':>7}{'n':>6}{'rate':>7}{'both nay':>10}"

    print(f"\n### Highest agreement on contested votes (n >= {min_shared}; "
          f"{small} pairs with smaller n not ranked)")
    print(hdr)
    for r, n, ag, bn, a, b in sorted(rows, key=lambda x: (-x[0], -x[1]))[:top]:
        print(f"{SHORT(a)[:24]:<24}{SHORT(b)[:24]:<24}{ag:>7}{n:>6}{r:>7.1%}{bn:>10}")

    print(f"\n### Lowest agreement on contested votes (n >= {min_shared})")
    print(hdr)
    for r, n, ag, bn, a, b in sorted(rows, key=lambda x: (x[0], -x[1]))[:top]:
        print(f"{SHORT(a)[:24]:<24}{SHORT(b)[:24]:<24}{ag:>7}{n:>6}{r:>7.1%}{bn:>10}")

    # Agreement alone is dominated by the 16:1 votes everyone else wins
    # together; who votes No together separates pairs more clearly.
    print(f"\n### Most frequent joint Nays (n >= {min_shared})")
    print(hdr)
    for r, n, ag, bn, a, b in sorted(rows, key=lambda x: (-x[3], x[0]))[:top]:
        if bn == 0:
            break
        print(f"{SHORT(a)[:24]:<24}{SHORT(b)[:24]:<24}{ag:>7}{n:>6}{r:>7.1%}{bn:>10}")
    return {p: (agree[p], n, both_no[p]) for p, n in shared.items()}


LAND_USE = {"zoning_map", "land_disposition"}


if __name__ == "__main__":
    span = "" if not (SINCE or UNTIL < 9999) else f"  [{SINCE or '…'}–{UNTIL if UNTIL < 9999 else '…'}]"
    src = "csv/*.csv"
    print(f"# Source: {src}{span}")
    run_co = "--agreement" not in sys.argv
    run_ag = "--cosponsor" not in sys.argv
    if run_co:
        network(load(kinds=C.SUBSTANTIVE), "SUBSTANTIVE, MULTI-SPONSOR ITEMS", min_opportunities=8)
        network(load(kinds={"ceremonial"}), "CEREMONIAL RESOLUTIONS (the courtesy network)",
                min_opportunities=20, top=12)
        network(load(kinds=LAND_USE), "ZONING MAP AND LAND DISPOSITION ONLY",
                min_opportunities=8, top=18)
    if run_ag:
        min_shared = int(_arg("--min-shared", 20))
        agreement(load_rollcalls(), "VOTE AGREEMENT — CONTESTED ROLL CALLS, CEREMONIAL EXCLUDED",
                  min_shared=min_shared)
        agreement(load_rollcalls(kinds=C.SUBSTANTIVE),
                  "VOTE AGREEMENT — SUBSTANTIVE ITEMS ONLY", min_shared=min_shared, top=15)
