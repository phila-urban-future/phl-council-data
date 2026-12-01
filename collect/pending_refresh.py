"""Prepare a restored weekly scrape so the daily run re-fetches only what moves.

The weekly harvest (harvest.yml) re-scrapes 2019 onward from nothing, which
takes hours. Alerts need status changes within a day. Between Mondays,
pending.yml restores the latest weekly scrape from its `harvest-*` release
(grid/, details.jsonl, rollcalls.jsonl), runs this, then runs the same
stages as Monday. The stages are resumable, so they fetch only what this
script cleared:

  * the current year's grid searches, so new file numbers and their grid
    status are picked up (harvest_grid.py skips searches its manifest calls
    complete);
  * the detail page of every live item: one whose published outcome is not
    finished (`passed` and `died` are; everything else, including a bill
    reported out of committee that now waits for its vote, is live), from the
    current Council term on;
  * the detail page of every item that CHANGED since the weekly scrape,
    whatever its outcome or term. A daily run starts again from the weekly
    scrape, so a bill that an earlier daily run moved (reported out, passed,
    signed) and that is no longer live would be rebuilt from the stale weekly
    copy: its new status and rows would silently revert, and
    verify_history.py would stop the run. Found 2026-11-29: bills 260639,
    260640 and 260708 were reported out on 11/24, left the live set, and every
    daily run that week failed.
    harvest_details.py skips file numbers already in details.jsonl.

New actions on a re-fetched detail page carry new history links, which
rollcalls.py fetches because it skips only links it has seen. Everything else
is rebuilt from the restored files exactly as the weekly run built it, so the
published CSVs keep the weekly run's row order and a daily commit is a small
diff.

    python pending_refresh.py 2026 --since-tag harvest-2026-11-23-45264499581
    python pending_refresh.py 2026 --since 2026-11-23     # same, from a date
    python pending_refresh.py 2026 --since-tag TAG --dry-run
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys

DETAILS = "details.jsonl"
MANIFEST = "grid/_manifest.json"
LEGISLATION = "data/processed/legislation.csv"
# The 2024-2027 Council term. Bills die at the end of a term, so a pending item
# from an earlier term cannot move. Update when the term changes (January 2028).
TERM_START = 2024
# Outcomes that cannot move any more. Everything else is live, so a new or
# unexpected outcome is re-fetched by default: fetching one page too many costs
# seconds, while skipping a bill that moved reverts it. (An allow-list of live
# outcomes missed `other`, where build_db.outcome() puts REPORTED FAVORABLY.)
TERMINAL = {"passed", "died"}
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TAG_DATE = re.compile(r"^harvest-(\d{4}-\d{2}-\d{2})-")

csv.field_size_limit(10**9)


def scrape_date_from_tag(tag: str) -> str:
    """The date of a weekly scrape from its release tag, harvest-YYYY-MM-DD-<run id>."""
    m = TAG_DATE.match((tag or "").strip())
    if not m:
        raise ValueError(f"not a harvest release tag: {tag!r}")
    return m.group(1)


def live_file_numbers(path: str = LEGISLATION, term_start: int = TERM_START,
                      changed_since: str | None = None) -> set[str]:
    """File numbers whose detail page the daily run must re-fetch.

    Live: any outcome that is not terminal, from the current term on.
    Changed: any item whose published last_changed (an ISO date) is on or after
    `changed_since`, whatever its outcome or term.
    """
    if changed_since is not None and not ISO_DATE.match(changed_since):
        raise ValueError(f"changed_since must be YYYY-MM-DD, got {changed_since!r}")
    with open(path, newline="", encoding="utf-8") as fh:
        live = set()
        for r in csv.DictReader(fh):
            moved = (changed_since is not None and ISO_DATE.match(r.get("last_changed") or "")
                     and r["last_changed"] >= changed_since)
            current = (r["outcome"] not in TERMINAL and r["year"].isdigit()
                       and int(r["year"]) >= term_start)
            if moved or current:
                live.add(r["file_number"])
        return live


def drop_details(live: set[str], path: str = DETAILS) -> int:
    """Rewrite details.jsonl without the live items' records."""
    kept, dropped = [], 0
    with open(path) as fh:
        for line in fh:
            try:
                fn = json.loads(line)["file_number"]
            except Exception:
                continue  # a torn line; build_db.py skips these too
            if fn in live:
                dropped += 1
            else:
                kept.append(line)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        fh.writelines(kept)
    os.replace(tmp, path)
    return dropped


def reopen_grid(years: list[str], path: str = MANIFEST) -> list[str]:
    """Mark these years' grid searches incomplete so harvest_grid.py redoes them."""
    manifest = json.load(open(path))
    reopened = [k for k in manifest if k.split("|", 1)[0] in years]
    for k in reopened:
        manifest[k]["complete"] = False
    json.dump(manifest, open(path, "w"), indent=1)
    return reopened


def _option(argv: list[str], name: str) -> str | None:
    """The value after `name` in argv, or None. A flag with no value is an error."""
    if name not in argv:
        return None
    i = argv.index(name)
    if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
        raise ValueError(f"{name} needs a value")
    return argv[i + 1]


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    years = [a for a in argv if a.isdigit() and len(a) == 4]
    usage = "usage: pending_refresh.py YEAR [YEAR ...] [--since-tag TAG | --since YYYY-MM-DD] [--dry-run]"
    if not years:
        print(usage, file=sys.stderr)
        return 2
    try:
        tag, since = _option(argv, "--since-tag"), _option(argv, "--since")
        if tag and since:
            raise ValueError("give --since-tag or --since, not both")
        if tag:
            since = scrape_date_from_tag(tag)
        if since is not None and not ISO_DATE.match(since):
            raise ValueError(f"--since must be YYYY-MM-DD, got {since!r}")
    except ValueError as e:
        print(f"pending_refresh.py: {e}\n{usage}", file=sys.stderr)
        return 2
    if since is None and os.environ.get("GITHUB_ACTIONS") == "true":
        # Loud, not a warning: losing this argument from the workflow would
        # silently bring the reverting-bills failure back.
        print("pending_refresh.py: in CI the weekly scrape date is required (--since-tag); "
              "without it a bill that an earlier daily run changed reverts to the weekly copy\n"
              + usage, file=sys.stderr)
        return 2
    for need in (DETAILS, MANIFEST, LEGISLATION):
        if not os.path.exists(need):
            print(f"pending_refresh.py: {need} missing; restore the weekly scrape first",
                  file=sys.stderr)
            return 1
    live = live_file_numbers(changed_since=since)
    only_changed = len(live - live_file_numbers()) if since else 0
    print(f"{len(live)} item(s) to re-fetch: live since {TERM_START}"
          + (f", plus {only_changed} changed since the {since} scrape" if since else
             " (no --since: items changed since the weekly scrape are NOT forced in)"))
    if dry:
        print(f"(dry run) would reopen grid searches for {', '.join(years)}")
        return 0
    print(f"dropped {drop_details(live)} detail record(s)")
    print(f"reopened grid searches: {', '.join(reopen_grid(years)) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
