"""Build one dated snapshot of "who votes together".

    python analysis/release.py --out DIR [--previous DIR] [--samples 300] [--seed 7]

Writes, every file carrying `as_of` (the date of the newest record read) and most
carrying `snapshot`, the snapshot's id: `<as_of>-<fingerprint>-<sequence>`. The
fingerprint hashes the records, the analysis code and the settings, so a change to any
of them gives a new id; the sequence counts the snapshots in the history, so records
that return to an earlier state still get a new id rather than an old one:

  The counted layers, from analysis/divided.py (no model):
    divided_decisions.csv, divided_votes.csv, pair_agreement.csv,
    member_terms.csv, member_years.csv
  The chance-adjusted layer, from analysis/nullmodel.py, per Council term:
    pair_signals.csv          term x signal x pair: observed, expected, z, and z_noise
  Keeping it current:
    pair_signals_history.csv  the previous snapshot's history plus this snapshot's
                              pair_signals, so a pair's z can be followed over time
    changes.csv               what changed since the previous snapshot: new divided
                              decisions, decisions regrouped or gone, and pair signals
                              that moved by more than noise
    coverage_years.csv        how complete the record is, by year
    manifest.json             snapshot id, as_of, fingerprint, the previous snapshot,
                              the code commit, seeds and settings
    NOTES.md                  a short summary for the release page

`--previous` is the directory holding the previous snapshot's files. Without it (or
with an empty one) this is a first snapshot: history holds only this one and
changes.csv lists nothing. A previous snapshot whose history file is missing, or does
not contain that snapshot, is refused: carrying on would silently drop the history.

z AND ITS NOISE. Each term's null model is run K times with different seeds. `z` is the
mean over the runs; `z_noise` is its Monte Carlo standard error (the spread across runs
divided by sqrt(K)). It says how much `z` would wobble from the randomization alone, not
how much new records could move it. With three runs the spread is itself rough, which is
why the move rule below also has a fixed floor. The analytic mover/seconder measure has
no randomization, so its z_noise is 0.

WHAT COUNTS AS "MOVED". A pair signal is listed in changes.csv only when all of these hold:
  * the pair was scored in the same term in both snapshots, and neither has
    low_expected (expected < 3);
  * its opportunities changed (new events reached it; otherwise any change is noise);
  * |z_after - z_before| > max(MOVE_FLOOR, MOVE_K * the two snapshots' noise combined
    as the root of the sum of squares).

A snapshot reproduces from its commit: seeds are fixed, every list is sorted before the
null walks it, and history is carried forward from the files the previous release
published.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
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
FINGERPRINTED = ("actions.csv", "committee_hearings.csv", "committee_participation.csv",
                 "legislation.csv", "members.csv", "sponsors.csv", "votes.csv")
CODE = ("analysis/decisions.py", "analysis/divided.py", "analysis/nullmodel.py", "analysis/release.py",
        "pipeline/classify.py", "pipeline/member_terms.py")
HISTORY_COLS = ["snapshot", "as_of", "term", "signal", "a", "b", "opportunities", "observed",
                "expected", "z", "z_noise", "low_expected"]
CHANGE_COLS = ["snapshot", "as_of", "previous_snapshot", "kind", "term", "signal", "a", "b",
               "decision_id", "previous_decision_ids", "date", "file_numbers",
               "z_before", "z_after", "z_noise", "observed_before", "observed_after",
               "opportunities_before", "opportunities_after"]


def fingerprint(folder=NM.CSV, names=FINGERPRINTED, code_root=ROOT, code=CODE, settings=None):
    """sha256 over the records the snapshot reads, the code that builds it and its
    settings, each in a fixed order. Any change to any of them changes the hash."""
    h = hashlib.sha256()
    for base, files in ((folder, sorted(names)), (code_root, sorted(code))):
        for n in files:
            h.update(n.encode() + b"\0")
            with open(os.path.join(base, n), "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            h.update(b"\0")
    h.update(json.dumps(settings or {}, sort_keys=True).encode())
    return h.hexdigest()


def settings_of(samples, seed):
    return {"samples": samples, "seeds": [seed + 1000 * k for k in range(K_SEEDS)],
            "move_floor": MOVE_FLOOR, "move_k": MOVE_K}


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


def combine_seeds(label, runs, as_of, snapshot):
    """Rows from K seeded runs of one term -> one row per (signal, a, b)."""
    by = collections.defaultdict(list)
    for rows in runs:
        for r in rows:
            by[(r["signal"], r["a"], r["b"])].append(r)
    out = []
    for (sig, a, b), rs in sorted(by.items()):
        if len(rs) != len(runs):
            raise AssertionError(f"{label} {sig} {a}|{b}: scored in {len(rs)} of {len(runs)} runs")
        first = rs[0]
        if any(r["observed"] != first["observed"] or r["opportunities"] != first["opportunities"] for r in rs):
            raise AssertionError(f"{label} {sig} {a}|{b}: counts differ between seeds")
        zs = [r["z"] for r in rs]
        defined = all(z != "" for z in zs)
        exp = float(np.mean([r["expected"] for r in rs]))
        out.append({"snapshot": snapshot, "as_of": as_of, "term": label, "signal": sig, "a": a, "b": b,
                    "a_name": first["a_name"], "b_name": first["b_name"],
                    "opportunities": first["opportunities"], "observed": first["observed"],
                    "expected": round(exp, 3),
                    "z": round(float(np.mean(zs)), 3) if defined else "",
                    "z_noise": round(float(np.std(zs, ddof=1) / np.sqrt(len(zs))), 3) if defined else "",
                    "rate": first["rate"], "n_eras": first["n_eras"],
                    "low_expected": int(exp < NM.LOW_EXPECTED)})
    return out


def pair_signals(data, as_of, snapshot, samples, seed, terms):
    out = []
    for label, start, end in terms:
        runs = [NM.compute(data, start, end, samples, seed + 1000 * k) for k in range(K_SEEDS)]
        out += combine_seeds(label, runs, as_of, snapshot)
    return out


def read_csv(path):
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def history(previous, signals, snapshot):
    """Previous history (minus rows for this same snapshot, so a rebuild replaces itself)
    plus this snapshot, every row in HISTORY_COLS: a column added later reads blank in
    older rows, and a column dropped later is dropped from them."""
    rows = [{k: r.get(k, "") for k in HISTORY_COLS} for r in (previous or []) if r.get("snapshot") != snapshot]
    rows += [{k: s[k] for k in HISTORY_COLS} for s in signals]
    return sorted(rows, key=lambda r: (r["as_of"], r["snapshot"], r["term"], r["signal"], r["a"], r["b"]))


def noise_of(before, after):
    return (float(before["z_noise"] or 0) ** 2 + float(after["z_noise"] or 0) ** 2) ** 0.5


def moved(before, after):
    """Is the change from `before` to `after` (pair_signals rows) beyond noise?"""
    if before is None or "" in (before["z"], after["z"]):
        return False
    if int(before["low_expected"]) or int(after["low_expected"]):
        return False
    if int(before["opportunities"]) == int(after["opportunities"]):
        return False
    return abs(float(after["z"]) - float(before["z"])) > max(MOVE_FLOOR, MOVE_K * noise_of(before, after))


def changes(prev_dec, prev_sig, decisions, signals, snapshot, as_of, prev_snapshot):
    base = {"snapshot": snapshot, "as_of": as_of, "previous_snapshot": prev_snapshot or ""}
    blank = dict.fromkeys(CHANGE_COLS, "")
    out = []
    if prev_dec is not None:
        # A decision is identified by its roll calls. If a backfilled or corrected roll
        # call changes how a package groups, the decision's id can change: report that
        # as regrouped, not as a new decision plus a silent disappearance.
        old_of = {}
        for d in prev_dec:
            for h in d["roll_calls"].split(";"):
                old_of[h] = d["decision_id"]
        now_ids = {d["decision_id"] for d in decisions}
        carried = set()
        for d in decisions:
            before = sorted({old_of[h] for h in d["roll_calls"].split(";") if h in old_of})
            carried.update(before)
            if before == [d["decision_id"]]:
                continue
            kind = "regrouped_decision" if before else "new_decision"
            out.append({**blank, **base, "kind": kind, "term": d["term"], "decision_id": d["decision_id"],
                        "previous_decision_ids": ";".join(before), "date": d["date"],
                        "file_numbers": d["file_numbers"]})
        for d in prev_dec:
            if d["decision_id"] not in now_ids and d["decision_id"] not in carried:
                out.append({**blank, **base, "kind": "removed_decision", "term": d["term"],
                            "decision_id": d["decision_id"], "date": d["date"],
                            "file_numbers": d["file_numbers"]})
    if prev_sig is not None:
        old = {(r["term"], r["signal"], r["a"], r["b"]): r for r in prev_sig}
        for s in signals:
            b = old.get((s["term"], s["signal"], s["a"], s["b"]))
            if moved(b, s):
                out.append({**blank, **base, "kind": "signal_moved", "term": s["term"],
                            "signal": s["signal"], "a": s["a"], "b": s["b"],
                            "z_before": b["z"], "z_after": s["z"], "z_noise": round(noise_of(b, s), 3),
                            "observed_before": b["observed"], "observed_after": s["observed"],
                            "opportunities_before": b["opportunities"],
                            "opportunities_after": s["opportunities"]})
    return out


def coverage(as_of, leg, votes, hearings, cmte, decisions):
    """Per year: how much record there is, so a drop in a signal can be told apart from
    a drop in the record. Committee motions are counted after joint-hearing duplicates
    collapse, as the null model counts them."""
    y = collections.defaultdict(collections.Counter)
    for h in hearings:
        if h.get("hearing_date"):
            y[h["hearing_date"][:4]]["transcripts"] += 1
    by, motions = NM.committee_motions(dt.date.min, dt.date.max, cmte)
    for k in motions:
        rs = by[k]
        roles = {r["role"] for r in rs}
        c = y[rs[0]["hearing_date"][:4]]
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
                     "seconder_share_of_moved": share(c["motions_with_mover_and_seconder"], c["motions_with_mover"]),
                     "items_filed": c["items_filed"],
                     "other_kind_share": share(c["items_other_kind"], c["items_filed"]),
                     "roll_calls": c["roll_calls"], "divided_decisions": c["divided_decisions"]})
    return rows


def commit():
    """The commit checked out, which is the one the snapshot was built from. (Under a
    workflow_run trigger GITHUB_SHA names main's tip, which may have moved on.)"""
    try:
        return subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return os.environ.get("GITHUB_SHA", "")


def notes(manifest, n_decisions, ch):
    kinds = collections.Counter(c["kind"] for c in ch)
    since = f" since snapshot {manifest['previous_snapshot']}" if manifest["previous_snapshot"] else ""
    lines = [f"# Who votes together, as of {manifest['as_of']}", "",
             f"Snapshot {manifest['snapshot']}, built from the records at commit {manifest['commit'][:12]}.", "",
             f"- {n_decisions} divided decisions in the record; {kinds['new_decision']} new{since}."]
    if kinds["regrouped_decision"] or kinds["removed_decision"]:
        lines.append(f"- {kinds['regrouped_decision']} regrouped and {kinds['removed_decision']} no longer "
                     f"in the record (corrections or backfill).")
    lines.append(f"- {kinds['signal_moved']} pair signal(s) moved by more than noise{since} (see changes.csv).")
    if manifest.get("as_of_earlier_than_previous"):
        lines.append("- This snapshot's as_of is earlier than the previous one's: a record dated later "
                     "was corrected or withdrawn.")
    lines += ["", "The counted files (divided_*, pair_agreement, member_*) involve no model. "
              "pair_signals.csv compares each pair with chance; z above 0 means more often "
              "than chance, below 0 less often. See the repository README for how to read "
              "each file, including the caveats on courtesy co-signing and committee voice votes.", ""]
    return "\n".join(lines)


def load_previous(previous):
    """(pair_signals, divided_decisions, history) of the previous snapshot, or Nones for
    a first snapshot (no folder given, or an empty one). Anything else that is not a
    complete snapshot is refused: carrying on would start the history over."""
    if not previous:
        return None, None, None
    if not os.path.isdir(previous):
        raise SystemExit(f"--previous {previous}: no such folder")
    if not os.listdir(previous):
        return None, None, None
    get = lambda n: read_csv(os.path.join(previous, n))
    sig, dec, hist = get("pair_signals.csv"), get("divided_decisions.csv"), get("pair_signals_history.csv")
    if not sig or dec is None or not hist:
        raise SystemExit(f"previous snapshot in {previous} is incomplete: pair_signals "
                         f"{len(sig) if sig is not None else 'missing'}, divided_decisions "
                         f"{'present' if dec is not None else 'missing'}, history "
                         f"{len(hist) if hist is not None else 'missing'}")
    snap = sig[0].get("snapshot", "")
    if snap and not any(r.get("snapshot") == snap for r in hist):
        raise SystemExit(f"previous history does not contain its own snapshot {snap}")
    return sig, dec, hist


def sequence(prev_hist, prev_snapshot, fp):
    """1 + the number of distinct snapshots already in the history. Rebuilding the
    previous snapshot itself (same fingerprint) keeps its number, so it replaces itself."""
    parts = prev_snapshot.split("-")
    if len(parts) == 5 and parts[3] == fp[:8] and parts[4].isdigit():
        return int(parts[4])
    return len({r["snapshot"] for r in (prev_hist or []) if r.get("snapshot")}) + 1


def build(out, previous=None, samples=300, seed=7):
    data = NM.load_all()
    hearings = data["hearings"]
    tables = DV.build(data["leg"], data["sponsors"], data["votes"], hearings, data["bodies"])
    as_of = tables["divided_decisions.csv"][0]["as_of"]
    fp = fingerprint(settings=settings_of(samples, seed))
    prev_sig, prev_dec, prev_hist = load_previous(previous)
    prev_snapshot = prev_sig[0].get("snapshot", "") if prev_sig else ""
    snapshot = f"{as_of}-{fp[:8]}-{sequence(prev_hist, prev_snapshot, fp):04d}"
    prev_as_of = prev_sig[0]["as_of"] if prev_sig else ""

    first = min(NM.day(l["file_created"]) for l in data["leg"])
    signals = pair_signals(data, as_of, snapshot, samples, seed,
                           terms_through(first, dt.date.fromisoformat(as_of)))
    ch = changes(prev_dec, prev_sig, tables["divided_decisions.csv"], signals, snapshot, as_of, prev_snapshot)
    tables.update({
        "pair_signals.csv": signals,
        "pair_signals_history.csv": history(prev_hist, signals, snapshot),
        "coverage_years.csv": coverage(as_of, data["leg"], data["votes"], hearings, data["cmte"],
                                       tables["divided_decisions.csv"]),
    })
    DV.write(tables, out)
    with open(os.path.join(out, "changes.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CHANGE_COLS)        # may be empty: header only
        w.writeheader()
        w.writerows(ch)
    print(f"  {'changes.csv':24s} {len(ch):>8,} rows")
    manifest = {"snapshot": snapshot, "as_of": as_of, "fingerprint": fp,
                "previous_snapshot": prev_snapshot, "previous_as_of": prev_as_of,
                "as_of_earlier_than_previous": bool(prev_as_of and as_of < prev_as_of),
                "commit": commit(), "samples_per_era": samples,
                "seeds": [seed + 1000 * k for k in range(K_SEEDS)],
                "move_rule": {"floor": MOVE_FLOOR, "k_noise": MOVE_K, "requires_new_opportunities": True,
                              "excludes_low_expected": True}}
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")
    with open(os.path.join(out, "NOTES.md"), "w", encoding="utf-8") as fh:
        fh.write(notes(manifest, len(tables["divided_decisions.csv"]), ch))
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out")
    ap.add_argument("--previous", help="directory holding the previous snapshot's files")
    ap.add_argument("--samples", type=int, default=300, help="null samples per era per run")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--fingerprint-only", action="store_true",
                    help="print the records' fingerprint and exit (the workflow uses it to skip "
                         "records already published)")
    a = ap.parse_args(argv)
    if a.fingerprint_only:
        print(fingerprint(settings=settings_of(a.samples, a.seed)))
        return
    if not a.out:
        ap.error("--out is required")
    m = build(a.out, a.previous, a.samples, a.seed)
    print(f"snapshot {m['snapshot']} written to {a.out}")


if __name__ == "__main__":
    main()
