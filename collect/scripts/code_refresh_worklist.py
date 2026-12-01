"""Monthly Philadelphia Code refresh worklist, computed rather than narrated.

Replaces steps 2-8 of the Cowork code-refresh prompt (RECONCILIATION.md §6.4, Task 3).
Every rule that prompt states in prose is computed here, so the prompt can stop
asserting numbers that a backfill later invalidates: the 2026-10-28 backfill
tripled code_sections.csv and broke every count the prompt carried.

The rules, each one a defect that has shipped before:
  - ENACTED, never outcome == 'passed'. 'passed' also covers ADOPTED resolutions,
    and a resolution does not amend the Code.
  - final_action is M/D/YYYY, unpadded. It is parsed with strptime, never compared
    as a string ('6/11/2026' sorts before '12/12/2019' as text). Blank and
    unparseable values are counted separately and never dropped silently.
  - The window is strictly after the cutoff; rows landing exactly ON it are counted
    and listed, because that boundary is how a bill is counted twice or lost.
  - A bill enacted BEFORE the cutoff but published as enacted only after the last run
    is listed too, as LATE-PUBLISHED. Legistar often posts an enactment weeks late, so a
    window on final_action alone loses those bills for good: 260381 (enacted 9/17/2026,
    published enacted 10/28) fell through the Oct 1 and Nov 1 runs that way. Each run
    stores the ENACTED bills it saw; the next lists any ENACTED bill outside that set.
    With no stored set (the first run), it falls back to legislation.csv's last_changed:
    final_action within LATE_LOOKBACK_DAYS before the cutoff but changed after it. Rows
    with no final_action are never bootstrapped that way, because the 2026-10-28 backfill
    rewrote every old row's last_changed.
  - A zoning MAP amendment (zoning_map_amendments.csv) changes which district a
    parcel sits in, not what a district permits. It goes to the remapping-alerts
    path, not the zoning-rules JSON, and is labeled as such.
  - src == 'inferred' rows are flagged: the Code section came from the bill title,
    not the Clerk. If the column is missing, the output says the flag is unavailable.
  - The STALENESS block is printed on every run. The script never pulls; it makes
    the data's age visible instead.

Usage (from anywhere):
  python3 scripts/code_refresh_worklist.py [--cutoff YYYY-MM-DD] [--out PATH]
The worklist is always written to docs/CODE_REFRESH_WORKLIST.md inside this repo;
--out mirrors it to a second path as well.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
from collections import Counter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CSV = os.path.join(REPO, "data", "processed", "code_sections.csv")
MAP_CSV = os.path.join(REPO, "data", "processed", "zoning_map_amendments.csv")
LEG_CSV = os.path.join(REPO, "data", "processed", "legislation.csv")
WORKLIST = os.path.join(REPO, "docs", "CODE_REFRESH_WORKLIST.md")
SUMMARY = os.path.join(REPO, "docs", "code_refresh_worklist.json")
PULL_LOG = os.path.join(os.path.dirname(REPO), "pull-legistar.log")

TITLES = ("14", "4", "15")          # always reported, even at zero
TITLE_NAMES = {"14": "Zoning and Planning", "4": "Building Construction", "15": "Fire"}
SHARE_DRIFT = 0.20                  # relative move in a title's share of ENACTED rows
FALLBACK_DAYS = 60
LATE_LOOKBACK_DAYS = 90             # bootstrap only: how far before the cutoff a late enactment may date
CUTOFF_LINE = "CUTOFF FOR NEXT MONTH'S RUN:"

BLANK, UNPARSEABLE = "blank", "unparseable"


def parse_final_action(value: str | None):
    """Return a date, or BLANK / UNPARSEABLE. Never a string to compare."""
    if value is None or not value.strip():
        return BLANK
    try:
        return dt.datetime.strptime(value.strip(), "%m/%d/%Y").date()
    except ValueError:
        return UNPARSEABLE


def enacted(rows):
    """status == 'ENACTED' only. outcome == 'passed' also holds ADOPTED resolutions."""
    return [r for r in rows if r.get("status") == "ENACTED"]


def cutoff_from_worklist(path: str):
    """The cutoff the previous run wrote for this one, or None."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip().startswith(CUTOFF_LINE):
                m = re.search(r"(\d{4}-\d{2}-\d{2})", line)
                if m:
                    return dt.date.fromisoformat(m.group(1))
    return None


def resolve_cutoff(arg: str | None, today: dt.date, worklist: str):
    """(cutoff, how it was chosen). Says so when it falls back."""
    if arg:
        return dt.date.fromisoformat(arg), "given on the command line"
    prev = cutoff_from_worklist(worklist)
    if prev:
        return prev, f"read from the previous worklist's '{CUTOFF_LINE}' line"
    return today - dt.timedelta(days=FALLBACK_DAYS), (
        f"FALLBACK: no previous worklist with a cutoff line, so the last {FALLBACK_DAYS} days")


def window(rows, cutoff: dt.date):
    """Rows with a parsed final_action strictly after the cutoff, and those exactly on it."""
    after, on = [], []
    for r in rows:
        d = r["_date"]
        if isinstance(d, dt.date):
            if d > cutoff:
                after.append(r)
            elif d == cutoff:
                on.append(r)
    return after, on


def last_changed(path: str):
    """file_number -> date its record last changed, or None if legislation.csv is absent."""
    if not os.path.exists(path):
        return None
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            try:
                out[r["file_number"]] = dt.date.fromisoformat(r.get("last_changed", "") or "")
            except ValueError:
                pass
    return out


def late_published(rows, cutoff, prev_enacted, changed):
    """ENACTED rows dated on or before the cutoff (or undated) that were not enacted at the last run.

    With prev_enacted (the set the last run stored): any ENACTED bill outside it.
    Without it: the last_changed bootstrap, dated rows only (see the module docstring).
    Returns (rows, basis)."""
    older = [r for r in rows if not (isinstance(r["_date"], dt.date) and r["_date"] > cutoff)]
    if prev_enacted is not None:
        return [r for r in older if r["file_number"] not in prev_enacted], "bills not ENACTED at the previous run"
    if changed is None:
        return [], "UNAVAILABLE: no previous run's ENACTED set and no legislation.csv for the last_changed fallback"
    lo = cutoff - dt.timedelta(days=LATE_LOOKBACK_DAYS)
    hits = [r for r in older if isinstance(r["_date"], dt.date) and lo < r["_date"] <= cutoff
            and changed.get(r["file_number"]) and changed[r["file_number"]] > cutoff]
    return hits, (f"BOOTSTRAP (no previous ENACTED set): final_action within {LATE_LOOKBACK_DAYS} days "
                  f"before the cutoff, record changed after it; undated rows not considered")


def map_amendments(path: str):
    """file_numbers of zoning-map amendments, or None if the file is not published."""
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["file_number"] for r in csv.DictReader(fh)}


def kind_of(row, maps):
    if row.get("title_num") != "14":
        return f"Title {row.get('title_num')} text"
    if maps is None:
        return "Title 14 (map/text unknown: zoning_map_amendments.csv missing)"
    if row["file_number"] in maps:
        return "Zoning MAP amendment -> REMAPPING_ALERTS.md, not the zoning-rules JSON"
    return "Title 14 TEXT amendment -> zoning-rules JSON"


def git(*args):
    try:
        return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def staleness(csv_path: str, today: dt.date):
    head = git("rev-parse", "--short", "HEAD")
    rel = os.path.relpath(csv_path, REPO)
    last = git("log", "-1", "--format=%h|%cI|%an", "--", rel)
    out = {"head": head or "unknown (git unavailable)"}
    if last:
        sha, when, author = last.split("|", 2)
        d = dt.datetime.fromisoformat(when).date()
        out.update(csv_commit=sha, csv_commit_date=d.isoformat(), csv_commit_author=author,
                   gap_days=(today - d).days)
    else:
        out.update(csv_commit=None, csv_commit_date=None, csv_commit_author=None, gap_days=None)
    if os.path.exists(PULL_LOG):
        with open(PULL_LOG, encoding="utf-8", errors="replace") as fh:
            lines = [l.rstrip("\n") for l in fh if l.strip()]
        out["pull_log_last"] = lines[-1] if lines else "(pull log is empty)"
    else:
        out["pull_log_last"] = f"(no pull log at {PULL_LOG})"
    return out


def title_shares(rows):
    c = Counter(r.get("title_num") for r in rows)
    n = len(rows)
    return {t: (c[t] / n if n else 0.0) for t in c}


def drift(shares, previous):
    """Titles whose share of ENACTED rows moved more than SHARE_DRIFT (relative) since last run."""
    if not previous:
        return None
    flags = []
    for t in sorted(set(shares) | set(previous), key=lambda x: (len(x), x)):
        a, b = previous.get(t, 0.0), shares.get(t, 0.0)
        if a == 0.0 and b == 0.0:
            continue
        rel = abs(b - a) / a if a else float("inf")
        if rel > SHARE_DRIFT:
            flags.append({"title": t, "previous": round(a, 4), "now": round(b, 4)})
    return flags


def build(csv_path, cutoff_arg, today, worklist_path=WORKLIST, summary_path=SUMMARY, map_path=MAP_CSV,
          leg_path=LEG_CSV):
    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        has_src = "src" in (reader.fieldnames or [])
        rows = list(reader)
    en = enacted(rows)
    for r in en:
        r["_date"] = parse_final_action(r.get("final_action"))
    n_blank = sum(r["_date"] == BLANK for r in en)
    n_bad = sum(r["_date"] == UNPARSEABLE for r in en)
    parsed = [r["_date"] for r in en if isinstance(r["_date"], dt.date)]
    cutoff, how = resolve_cutoff(cutoff_arg, today, worklist_path)
    after, on = window(en, cutoff)
    maps = map_amendments(map_path)

    previous, prev_enacted = None, None
    if os.path.exists(summary_path):
        with open(summary_path, encoding="utf-8") as fh:
            prev = json.load(fh)
        previous = prev.get("title_share_of_enacted")
        if prev.get("enacted_file_numbers") is not None:
            prev_enacted = set(prev["enacted_file_numbers"])
    late, late_basis = late_published(en, cutoff, prev_enacted, last_changed(leg_path))
    late_ids = {id(r) for r in late}
    on = [r for r in on if id(r) not in late_ids]   # a late-published row is listed, not excluded
    shares = title_shares(en)
    stale = staleness(csv_path, today)

    by_title_all = Counter(r.get("title_num") for r in rows)
    by_title_en = Counter(r.get("title_num") for r in en)
    by_title_win = Counter(r.get("title_num") for r in after)
    src_split = Counter(r.get("src") for r in en) if has_src else None

    summary = {
        "run_date": today.isoformat(), "csv": os.path.relpath(csv_path, REPO),
        "cutoff": cutoff.isoformat(), "cutoff_source": how,
        "rows_total": len(rows), "rows_enacted": len(en),
        "enacted_blank_final_action": n_blank, "enacted_unparseable_final_action": n_bad,
        "enacted_parsed": len(parsed),
        "parsed_range": [min(parsed).isoformat(), max(parsed).isoformat()] if parsed else None,
        "window_rows": len(after), "window_bills": len({r["file_number"] for r in after}),
        "on_cutoff_rows": len(on),
        "late_rows": len(late), "late_bills": len({r["file_number"] for r in late}), "late_basis": late_basis,
        "titles": {t: {"all": by_title_all[t], "enacted": by_title_en[t], "window": by_title_win[t]}
                   for t in TITLES},
        "title_share_of_enacted": shares,
        "share_drift_flags": drift(shares, previous),
        "src_split_enacted": dict(src_split) if src_split is not None else None,
        "staleness": stale,
        # stored so the NEXT run can tell a late-published enactment from one it already listed
        "enacted_file_numbers": sorted({r["file_number"] for r in en}, key=lambda x: (len(x), x)),
    }
    return summary, after, on, late, has_src, maps


def render(summary, after, on, late, has_src, maps):
    s = summary
    L = [f"# Code refresh worklist — {s['run_date']}", "",
         "Generated by `scripts/code_refresh_worklist.py`. Every number below is computed from",
         f"`{s['csv']}` on this run; none is carried over from a prompt.", "",
         "## STALENESS", ""]
    st = s["staleness"]
    L += [f"- HEAD: `{st['head']}`",
          f"- newest commit touching the CSV: `{st['csv_commit']}` on {st['csv_commit_date']} by {st['csv_commit_author']}",
          f"- days since that commit: {st['gap_days']}",
          f"- last pull-log line: `{st['pull_log_last']}`", ""]
    L += ["## Window", "",
          f"- cutoff: {s['cutoff']} ({s['cutoff_source']})",
          f"- rows enacted strictly after it: {s['window_rows']} ({s['window_bills']} bill(s))",
          f"- rows exactly ON the cutoff: {s['on_cutoff_rows']}"
          + (" (excluded; listed below so nothing is lost at the boundary)" if s["on_cutoff_rows"] else ""),
          f"- LATE-PUBLISHED rows (enacted on or before the cutoff, newly enacted since the last run): "
          f"{s['late_rows']} ({s['late_bills']} bill(s)); basis: {s['late_basis']}", "",
          "## Corpus", "",
          f"- rows: {s['rows_total']}; ENACTED: {s['rows_enacted']} (status, not outcome)",
          f"- ENACTED with a blank final_action: {s['enacted_blank_final_action']}; "
          f"unparseable: {s['enacted_unparseable_final_action']}; parsed: {s['enacted_parsed']}",
          f"- parsed range: {s['parsed_range'][0]} to {s['parsed_range'][1]}" if s["parsed_range"] else "- parsed range: none",
          ]
    if s["src_split_enacted"] is not None:
        L.append("- ENACTED by source: " + ", ".join(f"{k} {v}" for k, v in sorted(s["src_split_enacted"].items())))
    else:
        L.append("- source flag UNAVAILABLE: the CSV has no `src` column, so Clerk-sourced and title-inferred rows cannot be told apart")
    L += ["", "## Titles", "", "| title | | rows | ENACTED | in window |", "|---|---|---|---|---|"]
    for t in TITLES:
        v = s["titles"][t]
        L.append(f"| {t} | {TITLE_NAMES[t]} | {v['all']} | {v['enacted']} | {v['window']} |")
    flags = s["share_drift_flags"]
    L.append("")
    if flags is None:
        L.append("Share drift: no previous run's summary, so no baseline yet. This run's summary becomes next month's.")
    elif flags:
        L.append("Share drift above 20% since the last run: " + "; ".join(
            f"Title {f['title']} {f['previous']:.1%} -> {f['now']:.1%}" for f in flags))
    else:
        L.append("Share drift: no title's share of ENACTED rows moved more than 20% since the last run.")

    def table(rows):
        out = ["| file_number | final_action | title | section_ref | src | kind | title text |",
               "|---|---|---|---|---|---|---|"]
        for r in sorted(rows, key=lambda r: (r["_date"] if isinstance(r["_date"], dt.date) else dt.date.min,
                                              r["file_number"], r.get("section_ref", ""))):
            src = r.get("src", "") if has_src else "n/a"
            src = "**inferred**" if src == "inferred" else src
            out.append(f"| [{r['file_number']}]({r.get('url', '')}) | {r['final_action']} | {r.get('title_num')} | "
                       f"{r.get('section_ref', '')} | {src} | {kind_of(r, maps)} | {r.get('title', '').replace('|', '/')} |")
        return out

    L += ["", "## Worklist", ""]
    L += table(after) if after else ["No ENACTED Code amendments in the window."]
    if late:
        L += ["", "### Late-published (enacted earlier, published as enacted since the last run)", "",
              "These belong in this month's worklist: the last run could not have seen them."] + [""] + table(late)
    if on:
        L += ["", "### On the cutoff (excluded)", ""] + table(on)
    L += ["", f"{CUTOFF_LINE} {s['run_date']}", ""]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--csv", default=DEFAULT_CSV)
    ap.add_argument("--cutoff", help="ISO date; default: the previous worklist's cutoff line, else 60 days")
    ap.add_argument("--out", help="also mirror the worklist to this path")
    ap.add_argument("--json-out", default=SUMMARY)
    ap.add_argument("--today", help=argparse.SUPPRESS)   # tests only
    a = ap.parse_args(argv)
    if not os.path.exists(a.csv):
        print(f"code_sections.csv not found at {a.csv}", file=sys.stderr)
        return 2
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    summary, after, on, late, has_src, maps = build(a.csv, a.cutoff, today, summary_path=a.json_out)
    md = render(summary, after, on, late, has_src, maps)
    os.makedirs(os.path.dirname(WORKLIST), exist_ok=True)
    for path in [WORKLIST] + ([a.out] if a.out else []):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(md)
    with open(a.json_out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
