"""Build one dated snapshot of "who votes together".

    python analysis/release.py --out DIR [--previous DIR] [--samples 300] [--seed 7]

Writes, every file carrying `as_of` (the date of the newest record read):

  The counted layers, from analysis/divided.py (no model):
    divided_decisions.csv, divided_votes.csv, pair_agreement.csv,
    member_terms.csv, member_years.csv
  The chance-adjusted layer, from analysis/nullmodel.py, per Council term:
    pair_signals.csv          term x signal x pair: observed, expected, z, and z_noise
  Keeping it current:
    pair_signals_history.csv  the previous snapshot's history plus this snapshot's
                              pair_signals, so a pair's z can be followed over time
    changes.csv               what is new since the previous snapshot: divided decisions
                              not in it, and pair signals that moved by more than noise
    coverage_years.csv        how complete the record is, by year
    manifest.json             as_of, the previous as_of, the code commit, seeds, settings
    NOTES.md                  a short summary for the release page

`--previous` is the directory holding the previous snapshot's files. Without it this is
a first snapshot: history holds only this one and changes.csv lists nothing as moved.

z AND ITS NOISE. Each term's null model is run K times with different seeds. `z` is the
mean over the runs; `z_noise` is its Monte Carlo standard error (the spread across runs
divided by sqrt(K)). It says how much `z` would wobble from the randomization alone, not
how much new records could move it. The analytic mover/seconder measure has no
randomization, so its z_noise is 0.

WHAT COUNTS AS "MOVED". A pair signal is listed in changes.csv only when all of these hold:
  * the pair was scored in both snapshots and neither has low_expected (expected < 3);
  * its opportunities changed (new events reached it; otherwise any change is noise);
  * |z_after - z_before| > max(MOVE_FLOOR, MOVE_K * the two snapshots' noise combined).

A snapshot reproduces from its commit: seeds are fixed, every list is sorted before the
null walks it, and history is carried forward from the files the previous release
published.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import divided as DV  # noqa: E402
import nullmodel as NM  # noqa: E402

K_SEEDS = 3
MOVE_FLOOR = 1.0
MOVE_K = 3.0
RESIDUAL_KINDS = ("other_substantive", "other_resolution")
HISTORY_COLS = ["as_of", "term", "signal", "a", "b", "opportunities", "observed",
                "expected", "z", "z_noise", "low_expected"]


def terms_through(first, last):
    """[(label, start, end)] for every Council term overlapping [first, last]."""
    out = []
    y = first.year - first.year % 4
    while True:
        start, nxt = DV.first_monday(y), DV.first_monday(y + 4)
        if start > last:
            break
        if nxt > first:
            out.append((f"{y}-{y + 3}", max(start, first), min(nxt - dt.timedelta(days=1), last)))
        y += 4
    return out


def pair_signals(data, as_of, samples, seed, terms):
    """Per term, the null model run K times; rows keyed (term, signal, a, b)."""
    out = []
    for label, start, end in terms:
        runs = [NM.compute(data, start, end, samples, seed + 1000 * k) for k in range(K_SEEDS)]
        by = collections.defaultdict(list)
        for rows in runs:
            for r in rows:
                by[(r["signal"], r["a"], r["b"])].append(r)
        for (sig, a, b), rs in sorted(by.items()):
            if len(rs) != K_SEEDS:
                raise AssertionError(f"{label} {sig} {a}|{b}: scored in {len(rs)} of {K_SEEDS} runs")
            zs = [r["z"] for r in rs]
            first = rs[0]
            if any(r["observed"] != first["observed"] or r["opportunities"] != first["opportunities"] for r in rs):
                raise AssertionError(f"{label} {sig} {a}|{b}: counts differ between seeds")
            defined = all(z != "" for z in zs)
            zbar = float(np.mean(zs)) if defined else ""
            noise = float(np.std(zs, ddof=1) / np.sqrt(K_SEEDS)) if defined else ""
            exp = float(np.mean([r["expected"] for r in rs]))
            out.append({"as_of": as_of, "term": label, "signal": sig, "a": a, "b": b,
                        "a_name": first["a_name"], "b_name": first["b_name"],
                        "opportunities": first["opportunities"], "observed": first["observed"],
                        "expected": round(exp, 3), "z": round(zbar, 3) if defined else "",
                        "z_noise": round(noise, 3) if defined else "", "rate": first["rate"],
                        "n_eras": first["n_eras"], "low_expected": int(exp < NM.LOW_EXPECTED)})
    return out


def read_csv(path):
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def history(previous, signals, as_of):
    """Previous history (minus any rows for this as_of, so a rebuild replaces itself)
    plus this snapshot."""
    rows = [r for r in (previous or []) if r["as_of"] != as_of]
    rows += [{k: s[k] for k in HISTORY_COLS} for s in signals]
    return sorted(rows, key=lambda r: (r["as_of"], r["term"], r["signal"], r["a"], r["b"]))


def moved(before, after):
    """Is the change from `before` to `after` (pair_signals rows) beyond noise?"""
    if before is None or "" in (before["z"], after["z"]):
        return False
    if int(before["low_expected"]) or int(after["low_expected"]):
        return False
    if int(before["opportunities"]) == int(after["opportunities"]):
        return False
    noise = (float(before["z_noise"] or 0) ** 2 + float(after["z_noise"] or 0) ** 2) ** 0.5
    return abs(float(after["z"]) - float(before["z"])) > max(MOVE_FLOOR, MOVE_K * noise)


def changes(prev_dec, prev_sig, decisions, signals, as_of, prev_as_of):
    base = {"as_of": as_of, "previous_as_of": prev_as_of or ""}
    blank = dict.fromkeys(["term", "signal", "a", "b", "decision_id", "date", "file_numbers",
                           "z_before", "z_after", "z_noise", "observed_before", "observed_after",
                           "opportunities_before", "opportunities_after"], "")
    out = []
    if prev_dec is not None:
        seen = {d["decision_id"] for d in prev_dec}
        for d in decisions:
            if d["decision_id"] not in seen:
                out.append({**base, "kind": "new_decision", **blank, "term": d["term"],
                            "decision_id": d["decision_id"], "date": d["date"],
                            "file_numbers": d["file_numbers"]})
    if prev_sig is not None:
        old = {(r["term"], r["signal"], r["a"], r["b"]): r for r in prev_sig}
        for s in signals:
            b = old.get((s["term"], s["signal"], s["a"], s["b"]))
            if moved(b, s):
                noise = (float(b["z_noise"] or 0) ** 2 + float(s["z_noise"] or 0) ** 2) ** 0.5
                out.append({**base, "kind": "signal_moved", **blank, "term": s["term"],
                            "signal": s["signal"], "a": s["a"], "b": s["b"],
                            "z_before": b["z"], "z_after": s["z"], "z_noise": round(noise, 3),
                            "observed_before": b["observed"], "observed_after": s["observed"],
                            "opportunities_before": b["opportunities"],
                            "opportunities_after": s["opportunities"]})
    return out


def coverage(as_of, leg, votes, hearings, cmte, decisions):
    """Per year: how much record there is, so a drop in a signal can be told apart from
    a drop in the record."""
    y = collections.defaultdict(collections.Counter)
    for h in hearings:
        if h.get("hearing_date"):
            y[h["hearing_date"][:4]]["transcripts"] += 1
    motions = collections.defaultdict(set)
    for r in cmte:
        motions[(r["transcript_key"], r["motion_seq"], r["hearing_date"][:4])].add(r["role"])
    for (_, _, yr), roles in motions.items():
        c = y[yr]
        c["committee_motions"] += 1
        if "mover" in roles:
            c["motions_with_mover"] += 1
            c["motions_with_mover_and_seconder"] += "seconder" in roles
    for l in leg:
        c = y[l["file_created"][:4]]
        c["items_filed"] += 1
        c["items_other_kind"] += l["work_kind"] in RESIDUAL_KINDS
    for h in {(v["history_url"], v["action_date"][:4]) for v in votes}:
        y[h[1]]["roll_calls"] += 1
    for d in decisions:
        y[d["date"][:4]]["divided_decisions"] += 1
    rows = []
    for yr in sorted(y):
        c = y[yr]
        share = lambda n, d: round(n / d, 4) if d else ""
        rows.append({"as_of": as_of, "year": yr, "transcripts": c["transcripts"],
                     "committee_motions": c["committee_motions"],
                     "motions_with_mover": c["motions_with_mover"],
                     "seconder_named_share": share(c["motions_with_mover_and_seconder"], c["motions_with_mover"]),
                     "items_filed": c["items_filed"],
                     "other_kind_share": share(c["items_other_kind"], c["items_filed"]),
                     "roll_calls": c["roll_calls"], "divided_decisions": c["divided_decisions"]})
    return rows


def commit():
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha
    try:
        return subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def notes(manifest, counts, ch):
    new_dec = sum(c["kind"] == "new_decision" for c in ch)
    mv = sum(c["kind"] == "signal_moved" for c in ch)
    since = f" since {manifest['previous_as_of']}" if manifest["previous_as_of"] else ""
    return (f"# Who votes together, as of {manifest['as_of']}\n\n"
            f"Built from the records at commit {manifest['commit'][:12]}.\n\n"
            f"- {counts['divided_decisions']} divided decisions in the record; "
            f"{new_dec} new{since}.\n"
            f"- {mv} pair signal(s) moved by more than noise{since} (see changes.csv).\n\n"
            "The counted files (divided_*, pair_agreement, member_*) involve no model. "
            "pair_signals.csv compares each pair with chance; z above 0 means more often "
            "than chance, below 0 less often. See the repository README for how to read "
            "each file, including the caveats on courtesy co-signing and committee voice votes.\n")


def build(out, previous=None, samples=300, seed=7):
    data = NM.load_all()
    hearings = NM.read("committee_hearings.csv")
    tables = DV.build(data["leg"], data["sponsors"], data["votes"], hearings, data["bodies"])
    as_of = tables["divided_decisions.csv"][0]["as_of"]
    first = min(NM.day(l["file_created"]) for l in data["leg"])
    signals = pair_signals(data, as_of, samples, seed, terms_through(first, dt.date.fromisoformat(as_of)))

    prev = (lambda n: read_csv(os.path.join(previous, n))) if previous else (lambda n: None)
    prev_sig, prev_dec = prev("pair_signals.csv"), prev("divided_decisions.csv")
    prev_as_of = prev_sig[0]["as_of"] if prev_sig else ""
    if prev_as_of and prev_as_of > as_of:
        raise SystemExit(f"previous snapshot is {prev_as_of}, newer than this one ({as_of})")
    ch = changes(prev_dec, prev_sig, tables["divided_decisions.csv"], signals, as_of, prev_as_of)
    tables.update({
        "pair_signals.csv": signals,
        "pair_signals_history.csv": history(prev("pair_signals_history.csv"), signals, as_of),
        "coverage_years.csv": coverage(as_of, data["leg"], data["votes"], hearings, data["cmte"],
                                       tables["divided_decisions.csv"]),
    })
    DV.write(tables, out)
    ch_cols = ["as_of", "previous_as_of", "kind", "term", "signal", "a", "b", "decision_id", "date",
               "file_numbers", "z_before", "z_after", "z_noise", "observed_before", "observed_after",
               "opportunities_before", "opportunities_after"]
    with open(os.path.join(out, "changes.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=ch_cols)        # may be empty: header only
        w.writeheader()
        w.writerows(ch)
    print(f"  {'changes.csv':24s} {len(ch):>8,} rows")
    manifest = {"as_of": as_of, "previous_as_of": prev_as_of, "commit": commit(),
                "samples_per_era": samples, "seeds": [seed + 1000 * k for k in range(K_SEEDS)],
                "move_rule": {"floor": MOVE_FLOOR, "k_noise": MOVE_K, "requires_new_opportunities": True,
                              "excludes_low_expected": True}}
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")
    with open(os.path.join(out, "NOTES.md"), "w", encoding="utf-8") as fh:
        fh.write(notes(manifest, {"divided_decisions": len(tables["divided_decisions.csv"])}, ch))
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--previous", help="directory holding the previous snapshot's files")
    ap.add_argument("--samples", type=int, default=300, help="null samples per era per run")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    m = build(a.out, a.previous, a.samples, a.seed)
    print(f"snapshot as of {m['as_of']} written to {a.out}")


if __name__ == "__main__":
    main()
