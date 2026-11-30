"""Council seats per member, one row per term: data/processed/member_terms.csv.

data/council_members.csv (hand-curated from Wikipedia) records each member's
seats as prose, e.g. "District 7: January 4, 1988 – January 6, 1992;
At-large: July 15, 2004 – January 2, 2012". The tracker needs them as rows to
answer "who represents District 3 on this date" and to match district follows.

Some sources give only a month or a year ("District 7: 1996–2006", "c. 1980").
Such a date is written as the first day of that month or year (an end date:
the last day), and `start_precision` / `end_precision` say which. An open
term ("present") has a blank `end`. `end` is the successor's first day, as
Wikipedia gives it, so read it as exclusive (see holders()).

    python member_terms.py      # regenerate after editing council_members.csv
"""
from __future__ import annotations

import calendar
import csv
import datetime as dt
import re

MEMBERS = "data/council_members.csv"
OUT = "data/processed/member_terms.csv"
COLS = ["member_id", "full_name", "seat", "district", "start", "start_precision",
        "end", "end_precision"]

MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}


def parse_date(s: str, end: bool) -> tuple[str, str]:
    """('YYYY-MM-DD', precision) for 'January 2, 2012', 'November 1984',
    '1996' or 'c. 1980'; ('', '') for 'present'."""
    s = s.strip().removeprefix("c.").strip()
    if s.lower() == "present":
        return "", ""
    m = re.fullmatch(r"([A-Z][a-z]+) (\d{1,2}), (\d{4})", s)
    if m:
        return dt.date(int(m[3]), MONTHS[m[1]], int(m[2])).isoformat(), "day"
    m = re.fullmatch(r"([A-Z][a-z]+) (\d{4})", s)
    if m:
        y, mo = int(m[2]), MONTHS[m[1]]
        d = calendar.monthrange(y, mo)[1] if end else 1
        return dt.date(y, mo, d).isoformat(), "month"
    m = re.fullmatch(r"(\d{4})", s)
    if m:
        return dt.date(int(m[1]), 12 if end else 1, 31 if end else 1).isoformat(), "year"
    raise ValueError(f"unrecognized date {s!r}")


def parse_terms(text: str) -> list[dict]:
    """'District 8: A – B; At-large: C – D' -> one dict per term."""
    out = []
    for part in filter(None, (p.strip() for p in text.split(";"))):
        seat, _, span = part.partition(":")
        seat = seat.strip()
        m = re.fullmatch(r"District (\d{1,2})", seat)
        if not m and seat != "At-large":
            raise ValueError(f"unrecognized seat {seat!r} in {text!r}")
        pieces = re.split(r"\s*[–—]\s*", span.strip())
        if len(pieces) != 2:
            raise ValueError(f"expected 'start – end' in {part!r}")
        s, sp = parse_date(pieces[0], end=False)
        e, ep = parse_date(pieces[1], end=True)
        out.append({"seat": "district" if m else "at-large",
                    "district": m[1] if m else "",
                    "start": s, "start_precision": sp, "end": e, "end_precision": ep})
    return out


def build() -> list[dict]:
    rows = []
    with open(MEMBERS, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            for t in parse_terms(r["council_terms"]):
                rows.append({"member_id": r["slug"], "full_name": r["full_name"], **t})
    rows.sort(key=lambda r: (r["member_id"], r["start"]))
    return rows


def holders(rows: list[dict], on: str) -> list[dict]:
    """Terms in force on ISO date `on`. `end` is exclusive: Wikipedia ends a
    term on the day the successor is sworn in (Campbell's District 4 term
    ends January 7, 2008, the day Jones's begins), so on that day the seat
    is the successor's."""
    return [r for r in rows if r["start"] <= on and (not r["end"] or on < r["end"])]


def main() -> None:
    rows = build()
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    print(f"  {OUT}: {len(rows)} terms for {len({r['member_id'] for r in rows})} members")


if __name__ == "__main__":
    main()
