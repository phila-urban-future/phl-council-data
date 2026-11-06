"""Is a co-sponsorship affinity real, or just "both of them sign rarely"?

A simple lift score uses an independence null: E[c_ab] = N * p(a) * p(b). That
ignores ITEM SIZE. A 16-name proclamation contributes to 120 pairs, a 2-name
bill to one. If light signers concentrate their few signatures on the big
items, independence understates their expected co-occurrence and their lift
spikes for no political reason. (In the 2024- Council, lift correlated about -0.7
with how often a pair signs anything at all.)

The fix is the standard bipartite null: randomise the sponsorship matrix while
holding BOTH margins fixed -- every member keeps their exact number of
signatures, every item keeps its exact number of sponsors. Curveball trades
(Strona et al. 2014) do this exactly. What survives that null is structure the
margins cannot explain; `z` says how far outside it a pair sits.

    python analysis/nullmodel.py [--since 2024] [--samples 500] [--csv out.csv]

The Council President's own prime-sponsored items are excluded from the
substantive matrix by default (`--keep-president` keeps them). The co-sponsor
on a Council President's bill is usually the member who moved it on the floor,
not an ally choosing to sign: checked against the agendas' own INTRODUCED BY
lines, which credit the same member Legistar lists as the first co-sponsor.
Left in, those procedural signatures read as an alliance with the President.
"""
from __future__ import annotations

import argparse
import collections
import csv
import itertools
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CSV = os.path.join(os.path.dirname(HERE), "csv")


def read(name):
    with open(os.path.join(CSV, name), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def incidence(keep, since, minsig=8):
    """Item x member 0/1 matrix over items with >= 2 sponsors."""
    leg = {l["file_number"]: l for l in read("legislation.csv")}
    items = collections.defaultdict(set)
    for s in read("sponsors.csv"):
        l = leg.get(s["file_number"])
        if l and int(l["year"]) >= since and keep(l):
            items[s["file_number"]].add(s["member_id"])
    items = {k: v for k, v in items.items() if len(v) >= 2}
    cnt = collections.Counter(m for v in items.values() for m in v)
    mem = sorted(m for m in cnt if cnt[m] >= minsig)
    idx = {m: i for i, m in enumerate(mem)}
    B = np.zeros((len(items), len(mem)), dtype=np.int32)   # int32: int8 overflows
    for r, v in enumerate(items.values()):
        for m in v:
            if m in idx:
                B[r, idx[m]] = 1
    return B, mem


def curveball(A, rng, trades):
    """`trades` curveball trades. A is a list of sets of column indices."""
    R = len(A)
    for _ in range(trades):
        i, j = rng.integers(0, R, 2)
        if i == j:
            continue
        a, b = A[i], A[j]
        both = a & b
        ij, ji = a - b, b - a
        if not ij or not ji:
            continue
        pool = list(ij | ji)
        rng.shuffle(pool)
        A[i] = both | set(pool[:len(ij)])
        A[j] = both | set(pool[len(ij):])
    return A


def analyse(keep, label, since, NS=500, warm=40000, step=3000, seed=7, names=None):
    names = names or {}
    B, mem = incidence(keep, since)
    N, n = B.shape
    obs = (B.T @ B).astype(float)
    rate = B.sum(0) / N
    ind = N * np.outer(rate, rate)

    rng = np.random.default_rng(seed)
    A = curveball([set(np.flatnonzero(r)) for r in B], rng, warm)
    acc = np.zeros((n, n)); acc2 = np.zeros((n, n))
    for _ in range(NS):
        A = curveball(A, rng, step)
        X = np.zeros((N, n), dtype=np.int32)
        for r, s in enumerate(A):
            for m in s:
                X[r, m] = 1
        c = (X.T @ X).astype(float)
        acc += c; acc2 += c * c
    mu = acc / NS
    sd = np.sqrt(np.maximum(acc2 / NS - mu ** 2, 0)) + 1e-9

    rows = []
    for a, b in itertools.combinations(range(n), 2):
        if ind[a, b] < 2:
            continue
        rows.append({"set": label, "a": mem[a], "b": mem[b], "n": int(obs[a, b]),
                     "expected": round(mu[a, b], 2),
                     "lift": round(obs[a, b] / ind[a, b], 3),
                     "ratio": round(obs[a, b] / mu[a, b], 3),
                     "z": round((obs[a, b] - mu[a, b]) / sd[a, b], 2),
                     "mrate": (rate[a] + rate[b]) / 2})
    L = np.array([r["lift"] for r in rows]); Z = np.array([r["z"] for r in rows])
    RT = np.array([r["ratio"] for r in rows]); MR = np.array([r["mrate"] for r in rows])
    nm = lambda m: names.get(m, m)
    print(f"\n=== {label}: {N} items, {n} members, {len(rows)} pairs")
    print(f"  lift (independence null)   {L.min():.2f}-{L.max():.2f}   corr with pair signing rate {np.corrcoef(L, MR)[0, 1]:+.2f}")
    print(f"  ratio (both margins fixed) {RT.min():.2f}-{RT.max():.2f}   corr with pair signing rate {np.corrcoef(RT, MR)[0, 1]:+.2f}")
    print(f"  corr(lift, ratio) = {np.corrcoef(L, RT)[0, 1]:+.2f}    |z|>2: {(np.abs(Z) > 2).sum()}/{len(rows)}")
    print("  top 8 by z under the margins-fixed null:")
    for r in sorted(rows, key=lambda r: -r["z"])[:8]:
        print(f"     z{r['z']:+5.1f}  ratio {r['ratio']:.2f}  lift {r['lift']:.2f}  {nm(r['a'])} + {nm(r['b'])}")
    print("  bottom 8 by z (sign together least, given their margins):")
    for r in sorted(rows, key=lambda r: r["z"])[:8]:
        print(f"     z{r['z']:+5.1f}  ratio {r['ratio']:.2f}  lift {r['lift']:.2f}  {nm(r['a'])} + {nm(r['b'])}")
    for r in rows:
        del r["mrate"]
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", type=int, default=2024, help="first year (default: current Council, 2024)")
    ap.add_argument("--samples", type=int, default=500)
    ap.add_argument("--president", default="johnson_kenyatta",
                    help="member_id of the Council President for the span")
    ap.add_argument("--keep-president", action="store_true")
    ap.add_argument("--csv", help="write every pair's scores here")
    a = ap.parse_args()
    names = {m["member_id"]: m["full_name"] for m in read("members.csv")}
    prime = {s["file_number"]: s["member_id"] for s in read("sponsors.csv") if s["role"] == "prime"}

    def substantive(l):
        if l["work_kind"] in ("communication", "ceremonial"):
            return False
        return a.keep_president or prime.get(l["file_number"]) != a.president

    rows = analyse(substantive, "substantive", a.since, NS=a.samples, names=names)
    rows += analyse(lambda l: l["work_kind"] == "ceremonial", "ceremonial", a.since,
                    NS=a.samples, names=names)
    if a.csv:
        with open(a.csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)


if __name__ == "__main__":
    main()
