"""Assert history-seeding held, on the BUILT TABLE — not a source lint.

An assertion on what build_db.py and the pending-remap step actually wrote survives a
refactor of how they seed it; a lint over the seeding code itself would not.
Compares the just-built philacouncil.sqlite against the committed CSVs from
BEFORE this run (git HEAD, not the working copy build_db.py just rewrote).

Exit 0: every genuine-history value held or only extended (new bills/rows are
fine; a PRE-EXISTING one moving is not). Exit 1, loudly, otherwise.
"""
from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
import subprocess
import sys

DB = "philacouncil.sqlite"
# An amended re-issue of a bill: the base file number plus a letter suffix, e.g. 260766-A.
AMENDED_NUMBER = re.compile(r"^(?P<base>\d+)-[A-Z]{1,2}$")


def _git_show_head(path: str) -> str | None:
    """`git show HEAD:<path>`, or None if that path genuinely doesn't exist
    at HEAD. Re-raises any OTHER git failure instead of swallowing it — this
    script's whole purpose is to fail loudly, so a `git show` that fails for
    a reason OTHER than "no such path" (wrong cwd, a corrupt/partial
    checkout, git missing) must not be silently read as "nothing to check."
    (Found treating every failure alike, 2026-09-19 code review.)"""
    proc = subprocess.run(["git", "show", f"HEAD:{path}"],
                          capture_output=True, text=True)
    if proc.returncode == 0:
        return proc.stdout
    if "does not exist in" in proc.stderr or "exists on disk, but not in" in proc.stderr:
        return None  # genuinely new file, nothing to compare — the one benign case
    raise RuntimeError(f"git show HEAD:{path} failed unexpectedly "
                       f"(exit {proc.returncode}): {proc.stderr.strip()}")


def _committed_csv(path: str) -> list[dict]:
    """Read a file's content at git HEAD — the pre-this-run committed
    version — not the working copy, which build_db.py just overwrote."""
    raw = _git_show_head(path)
    if raw is None:
        return []
    return list(csv.DictReader(io.StringIO(raw)))


def _published_file_numbers(path: str) -> set[str]:
    """file_numbers in the working-copy file build_db.py just wrote."""
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return {r["file_number"] for r in csv.DictReader(fh)}
    except FileNotFoundError:
        return set()


def check_legislation_first_seen(con) -> list[str]:
    """Iterate the PRIOR set, not the built set.

    Iterating the built table only ever visits rows that SURVIVED, so a run
    that deletes bills has no first_seen left to regress and sails through.
    That is exactly how 2fe3c32 published a 786-row corpus over a 7,878-row
    one with this check green. check_pending_bill_status already had the
    right shape; this one did not.
    """
    prior = {r["file_number"]: r["first_seen"]
             for r in _committed_csv("data/processed/first_seen.csv")}
    have = {fn: fs for fn, fs in
            con.execute("SELECT file_number, first_seen FROM legislation")}
    # Council amends a bill on the floor by re-issuing it under a suffixed number on the same Legistar record:
    # 260766 becomes 260766-A (2026-10-01). The base number then vanishes from the grid. That is a rename, not
    # a loss, as long as the suffixed number is present; anything else still fails.
    renamed = {m.group("base"): fn for fn in have if (m := AMENDED_NUMBER.match(fn))}
    # build_db.py carries a bill this run did not see forward from the last
    # publish (merge, not overwrite). Kept in the published file is kept, not lost.
    carried = _published_file_numbers("data/processed/legislation.csv") - set(have)
    bad = []
    for fn, want in prior.items():
        if fn not in have and fn in renamed:
            print(f"legislation {fn}: renumbered to {renamed[fn]} (amended), not a loss", file=sys.stderr)
            continue
        if fn in carried:
            continue
        if fn not in have:
            bad.append(f"legislation {fn}: present at HEAD, dropped on this run")
        elif want and have[fn] != want:
            bad.append(f"legislation {fn}: first_seen regressed {want} -> {have[fn]}")
    return bad


def check_pending_bill_status(con) -> list[str]:
    prior = {r["bill_number"]: r
             for r in _committed_csv("data/processed/pending_bill_status.csv")}
    bad = []
    have = {r[0]: r for r in
            con.execute("SELECT bill_number, first_seen, last_seen, resolved_date "
                        "FROM pending_bill_status")}
    for bill, p in prior.items():
        if bill not in have:
            bad.append(f"pending_bill_status {bill}: dropped entirely on this run")
            continue
        _, first_seen, last_seen, resolved_date = have[bill]
        if p["first_seen"] and first_seen != p["first_seen"]:
            bad.append(f"pending_bill_status {bill}: first_seen regressed "
                       f"{p['first_seen']} -> {first_seen}")
        # resolved_date legitimately flips from a real date back to NULL if a
        # bill genuinely re-appears as pending -- the pending-remap step's own
        # logic sets last_seen=today, resolved_date=NULL exactly when that
        # happens. So a real re-open
        # always carries a last_seen strictly newer than the date it was
        # resolved at. If a previously-SET resolved_date goes empty WITHOUT
        # last_seen advancing past it, nothing re-opened this bill -- it's a
        # silent reset, exactly the failure class this file exists to catch.
        # (Found un-implemented, comment-only, 2026-09-19.)
        if p["resolved_date"] and not resolved_date:
            if not last_seen or last_seen <= p["resolved_date"]:
                bad.append(
                    f"pending_bill_status {bill}: resolved_date reset "
                    f"{p['resolved_date']!r} -> empty without a later "
                    f"last_seen ({last_seen!r} <= {p['resolved_date']!r})")
    return bad


def check_pending_remap_rows(con) -> list[str]:
    prior_dates = {r["snapshot_date"] for r in
                   _committed_csv("data/processed/pending_remap.csv")}
    have_dates = {r[0] for r in con.execute(
        "SELECT DISTINCT snapshot_date FROM pending_remap")}
    missing = sorted(prior_dates - have_dates)
    return [f"pending_remap: snapshot_date {d} present at HEAD, missing from this build"
            for d in missing]


def _published_paths() -> list[str]:
    """Every tracked CSV/JSONL under the published directories.

    Derived from git rather than hand-typed, so a file added to the published
    contract later is covered without anyone remembering to list it here. A
    hand-typed enumeration is the guard shape this repo keeps losing to.
    """
    out = subprocess.run(["git", "ls-files", "data/processed", "export",
                          "remap_pending"],
                         capture_output=True, check=True, text=True).stdout.split()
    return sorted(p for p in out if p.endswith((".csv", ".jsonl")))


def _rows(raw: str, path: str) -> int:
    if path.endswith(".jsonl"):
        return sum(1 for line in io.StringIO(raw) if line.strip())
    return sum(1 for _ in csv.DictReader(io.StringIO(raw)))


def _bills_that_shrank(head_raw: str, new_raw: str, path: str, show: int = 8) -> str:
    """For a per-bill file, which bills lost rows: tells a Legistar edit to one
    bill (a roll call withdrawn, a renumbering) from a collection run that silently
    came back short. Empty for a file without a file_number column."""
    if not path.endswith(".csv"):
        return ""
    def counts(raw: str) -> dict[str, int]:
        rows = csv.DictReader(io.StringIO(raw))
        if "file_number" not in (rows.fieldnames or []):
            return {}
        c: dict[str, int] = {}
        for r in rows:
            c[r["file_number"]] = c.get(r["file_number"], 0) + 1
        return c
    before, after = counts(head_raw), counts(new_raw)
    shrank = sorted(((fn, n, after.get(fn, 0)) for fn, n in before.items() if after.get(fn, 0) < n),
                    key=lambda x: x[2] - x[1])
    if not shrank:
        return ""
    head = ", ".join(f"{fn} {n}->{m}" for fn, n, m in shrank[:show])
    more = f" (+{len(shrank) - show} more)" if len(shrank) > show else ""
    return f"; bills: {head}{more}"


def check_no_published_row_loss() -> list[str]:
    """No published file may shrink against its last committed version.

    Orthogonal to the first_seen checks on purpose: those ask whether a
    surviving row kept its history, this asks whether the row survived at all.
    A deliberate reduction sets ALLOW_ROW_LOSS to a reason, which is recorded
    in the run log rather than silently tolerated.
    """
    bad = []
    for path in _published_paths():
        head_raw = _git_show_head(path)
        if head_raw is None:
            continue  # new file, nothing to compare
        try:
            with open(path, encoding="utf-8") as fh:
                new_raw = fh.read()
        except FileNotFoundError:
            bad.append(f"{path}: present at HEAD, absent after this build")
            continue
        before, after = _rows(head_raw, path), _rows(new_raw, path)
        if after < before:
            bad.append(f"{path}: rows fell {before} -> {after} "
                       f"({before - after} lost){_bills_that_shrank(head_raw, new_raw, path)}")
    reason = os.environ.get("ALLOW_ROW_LOSS", "").strip()
    if bad and reason:
        print(f"row loss allowed, ALLOW_ROW_LOSS={reason!r}:", file=sys.stderr)
        for b in bad:
            print(f"  {b}", file=sys.stderr)
        return []
    return bad


def main():
    con = sqlite3.connect(DB)
    # The daily pending refresh (pending.yml) builds with --skip-pending: it
    # does not run the pending-remap step, so the pending tables are not in this
    # build and pending_remap.csv / pending_bill_status.csv are left as
    # published. The row-loss check below still covers those two files.
    skip_pending = os.environ.get("SKIP_PENDING") == "1"
    problems = (check_legislation_first_seen(con)
                + ([] if skip_pending else check_pending_bill_status(con))
                + ([] if skip_pending else check_pending_remap_rows(con))
                + check_no_published_row_loss())
    if problems:
        print(f"HISTORY-SEEDING FAILURE: {len(problems)} violation(s)", file=sys.stderr)
        for p in problems[:50]:
            print(f"  {p}", file=sys.stderr)
        if len(problems) > 50:
            print(f"  ... and {len(problems) - 50} more", file=sys.stderr)
        return 1
    print("history OK: no first_seen regressed, no bill dropped, and no "
          "published file lost rows against the last committed version")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
