"""Council and committee agendas, and a log of when things first appear.

The weekly harvest is built around legislation; it never read meetings. This
reads Legistar's calendar for this month and next, every meeting's agenda PDF
and its meeting page, and publishes:

    data/processed/meetings.csv       one row per meeting (Council sessions and committees)
    data/processed/agenda_items.csv   one row per item on a meeting's agenda
    data/watch_log.csv                append-only: when each meeting, agenda, item,
                                      minutes and new file number was first seen

It runs hourly on weekdays (.github/workflows/watch.yml), so watch_log.csv is
how we learn when Council actually posts things: Legistar's agenda PDFs are
generated on request and carry no creation date.

Plain HTTP throughout. The calendar's period dropdown is a Telerik control, but
Legistar remembers the choice in a cookie (`Setting-30-Calendar Year`), so a GET
with that cookie set returns "Next Month" without a postback.

    python agendas.py            # refresh and write
    python agendas.py --dry-run  # print what changed, write nothing
"""
from __future__ import annotations

import csv
import hashlib
import html
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone

BASE = "https://phila.legistar.com/"
UA = "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"
PERIODS = ("This Month", "Next Month")
OUT_MEETINGS = "data/processed/meetings.csv"
OUT_ITEMS = "data/processed/agenda_items.csv"
OUT_LOG = "data/watch_log.csv"

MEETING_FIELDS = ["meeting_id", "body", "meeting_date", "meeting_time", "location", "status", "note",
                  "agenda_printed_on", "agenda_sha256", "has_minutes", "n_items",
                  "detail_url", "agenda_url", "first_seen_utc", "agenda_first_seen_utc"]
ITEM_FIELDS = ["meeting_id", "body", "meeting_date", "section", "seq", "file_number", "type",
               "sponsor", "title", "action", "result", "first_seen_utc"]
LOG_FIELDS = ["seen_utc", "event", "meeting_id", "body", "meeting_date", "file_number", "detail"]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get(url: str, cookie: str = "") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **({"Cookie": cookie} if cookie else {})})
    for attempt in range(3):
        try:
            return urllib.request.urlopen(req, timeout=60).read()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(3 + attempt * 5)


def text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# ------------------------------------------------------------------ calendar

def calendar(period: str) -> list[dict]:
    page = get(BASE + "Calendar.aspx",
               cookie=f"Setting-30-Calendar Year={period}; Setting-30-Calendar Body=All").decode("utf-8", "ignore")
    out = []
    for row in re.findall(r'<tr class="rg(?:Alt)?Row".*?</tr>', page, re.S):
        cells = [text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        links = {text(t): html.unescape(h) for h, t in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', row, re.S)}
        detail = next((h for h in links.values() if h.startswith("MeetingDetail.aspx")), "")
        m = re.search(r"ID=(\d+)", detail)
        date = next((c for c in cells if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", c)), "")
        if not (m and date):
            continue
        tm = next((c for c in cells if re.fullmatch(r"\d{1,2}:\d{2} [AP]M|Canceled|Cancelled|Recessed|Postponed", c, re.I)), "")
        body = cells[0]
        # The body cell carries any notice ("This hearing has been CANCELLED.") after the name.
        note = ""
        for c in cells:
            if c != body and re.search(r"cancel|postpone|recess|PLEASE|NOTE", c, re.I) and len(c) > 15:
                note = c
        out.append({
            "meeting_id": m.group(1), "body": body,
            "meeting_date": datetime.strptime(date, "%m/%d/%Y").date().isoformat(),
            "meeting_time": tm if re.match(r"\d", tm) else "",
            "location": next((c for c in cells if "Room" in c or "City Hall" in c or "Remote" in c), ""),
            "status": "canceled" if re.search(r"cancel", tm + note, re.I) else "scheduled",
            "note": note,
            "detail_url": BASE + detail,
            "agenda_url": BASE + links["Agenda"] if "Agenda" in links else "",
            "has_minutes": str("Minutes" in links).lower(),
        })
    return out


# ------------------------------------------------------------------ agenda PDF

FURNITURE = re.compile(r"^(City of Philadelphia\b.*|CITY COUNCIL Calendar for .*|.* Meeting Agenda .*\d{4}|"
                       r"Page \d+.*|Printed on .*|-\d+-)$")
HEADING = re.compile(r"^[A-Z][A-Z ,&/'()\-]{6,}$")


def agenda_items(pdf: bytes) -> tuple[list[dict], str]:
    """Items in agenda order with the section they sit under, and the
    "Printed on" date committee agendas carry."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as fh:
        fh.write(pdf)
        fh.flush()
        raw = subprocess.run(["pdftotext", "-layout", fh.name, "-"], capture_output=True,
                             text=True, check=True).stdout
    printed = re.search(r"Printed on (\d{1,2}/\d{1,2}/\d{4})", raw)
    items, section, cur = [], "", None
    for line in (re.sub(r"\s+", " ", l).strip() for l in raw.splitlines()):
        if not line or FURNITURE.match(line):
            continue
        m = re.match(r"^(\d{6}(?:-A+)?)\b\s*(.*)$", line)
        if m:
            cur = {"section": section, "file_number": m.group(1), "sponsor": "", "title": m.group(2)}
            items.append(cur)
            continue
        if HEADING.match(line) and not line.startswith("INTRODUCED BY"):
            section, cur = line.title(), None
            continue
        m = re.match(r"\d+ Items? for (\w+)", line)
        if m:
            section, cur = f"Items for {m.group(1)}", None
            continue
        if cur is None:
            continue
        if line.startswith("INTRODUCED BY:"):
            cur["sponsor"] = line.split(":", 1)[1].strip()
        elif line.startswith("Attachments:"):
            cur = None                       # committee agendas end an item with its attachments
        else:
            cur["title"] = (cur["title"] + " " + line).strip()
    for i, it in enumerate(items, 1):
        it["seq"] = i
        # A one-item committee agenda has no "1 Item for Discussion" heading.
        it["section"] = it["section"] or "Items for Discussion"
    return items, (datetime.strptime(printed.group(1), "%m/%d/%Y").date().isoformat() if printed else "")


def detail_items(url: str) -> dict[str, dict]:
    """The meeting page's legislation grid: type, title, and once the meeting
    has happened, the action and result."""
    page = get(url).decode("utf-8", "ignore")
    out = {}
    for row in re.findall(r'<tr class="rg(?:Alt)?Row".*?</tr>', page, re.S):
        c = [text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(c) >= 9 and re.fullmatch(r"\d{6}(?:-A+)?", c[0]):
            out[c[0]] = {"type": c[4], "title": c[5], "action": c[6], "result": c[7]}
    return out


# ------------------------------------------------------------------ state

def load(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def base(file_number: str) -> str:
    # Legistar files a bill amended in committee as "-A"; the calendar uses either.
    return file_number.split("-")[0]


def known_files() -> set[str]:
    return {base(r["file_number"]) for r in load("data/processed/legislation.csv")}


def session_section(m: dict, f: str, d: dict, prev: dict | None, legislation: set[str]) -> str:
    """Section for an item that is on the meeting page but not the printed agenda.

    At a Council session those are bills introduced that day, but also bills
    reported out of committee and read for the first time. The clerk's action
    ("Introduced and Referred", "READ AND FILED") settles it once entered,
    hours or days later; until then a file number Legistar had never shown us
    is the introduction. Recomputed every run so the action can correct it.
    """
    if m["body"] != "CITY COUNCIL":
        return (prev or {}).get("section") or "Not on printed agenda"
    action = d.get("action", "")
    if action.lower().startswith("introduced"):
        return "Introduced at session"
    if action:
        return "Other session business"
    if (prev or {}).get("section") == "Introduced at session" or base(f) not in legislation:
        return "Introduced at session"
    return "Other session business"


def refresh(dry_run: bool) -> None:
    ts = now()
    meetings = {m["meeting_id"]: m for m in load(OUT_MEETINGS)}
    items = {(i["meeting_id"], i["file_number"]): i for i in load(OUT_ITEMS)}
    log, legislation = [], known_files()
    # A file number is new once, whether the first run (baseline_) or a later one saw it.
    # The 2026-10-29 20:05Z run re-logged the 26 baseline numbers before that
    # was the rule; dedupe() drops those rows.
    old_log = dedupe(load(OUT_LOG))
    logged_new = {r["file_number"] for r in old_log if r["event"].endswith("new_file_number")}

    # The first run sees everything at once; those rows say what existed then,
    # not when it appeared, so they're marked and timing analysis skips them.
    baseline = not os.path.exists(OUT_LOG)

    def event(kind, m, file_number="", detail=""):
        log.append({"seen_utc": ts, "event": ("baseline_" if baseline else "") + kind, "meeting_id": m["meeting_id"], "body": m["body"],
                    "meeting_date": m["meeting_date"], "file_number": file_number, "detail": detail})

    listed = {}
    for period in PERIODS:
        for m in calendar(period):
            listed[m["meeting_id"]] = m
        time.sleep(0.5)

    for mid, m in sorted(listed.items(), key=lambda kv: kv[1]["meeting_date"]):
        old = meetings.get(mid)
        row = {**(old or {}), **m}
        row.setdefault("first_seen_utc", ts)
        if not old:
            event("meeting_listed", m, detail=f"{m['meeting_time']} {m['location']}".strip())
        elif old.get("status") != m["status"]:
            event("status_changed", m, detail=f"{old.get('status')} -> {m['status']}")
        if old and old.get("has_minutes") != "true" and m["has_minutes"] == "true":
            event("minutes_posted", m)

        agenda = []
        if m["agenda_url"]:
            pdf = get(m["agenda_url"])
            # Legistar serves a stub PDF before the clerk publishes; an agenda counts
            # once it names at least one file number.
            agenda, printed = agenda_items(pdf)
            if agenda:
                digest = hashlib.sha256(pdf).hexdigest()
                if not row.get("agenda_first_seen_utc"):
                    row["agenda_first_seen_utc"] = ts
                    event("agenda_posted", m, detail=f"{len(agenda)} items; printed {printed or '?'}")
                elif row.get("agenda_sha256") != digest:
                    event("agenda_changed", m, detail=f"{len(agenda)} items")
                row["agenda_sha256"], row["agenda_printed_on"] = digest, printed
            time.sleep(0.5)

        detail = detail_items(m["detail_url"])
        time.sleep(0.5)
        by_file = {a["file_number"]: a for a in agenda}
        for f in list(by_file) + [f for f in detail if f not in by_file]:
            a, d = by_file.get(f, {}), detail.get(f, {})
            key = (mid, f)
            prev = items.get(key)
            items[key] = {
                "meeting_id": mid, "body": m["body"], "meeting_date": m["meeting_date"],
                "section": a.get("section") or session_section(m, f, d, prev, legislation),
                "seq": a.get("seq") or (prev or {}).get("seq", ""),
                "file_number": f, "type": d.get("type", (prev or {}).get("type", "")),
                "sponsor": a.get("sponsor") or (prev or {}).get("sponsor", ""),
                # The PDF's title first: the meeting page renders some characters as "?".
                "title": a.get("title") or d.get("title", ""),
                "action": d.get("action", ""), "result": d.get("result", ""),
                "first_seen_utc": (prev or {}).get("first_seen_utc", ts),
            }
            if not prev:
                event("item_added", m, f, items[key]["section"])
            if base(f) not in legislation and f not in logged_new:
                # On the Thursday session's page, introduced bills appear here
                # before the weekly harvest has them.
                event("new_file_number", m, f, items[key]["title"][:200])
                logged_new.add(f)
        row["n_items"] = sum(1 for k in items if k[0] == mid)
        meetings[mid] = row

    for e in log:
        print(f"{e['event']:<16} {e['meeting_date']} {e['body'][:40]:<40} {e['file_number']} {e['detail'][:60]}")
    print(f"{len(listed)} meetings listed, {len(log)} events")
    if dry_run:
        return
    write(OUT_MEETINGS, sorted(meetings.values(), key=lambda r: (r["meeting_date"], r["body"])), MEETING_FIELDS)
    write(OUT_ITEMS, sorted(items.values(), key=lambda r: (r["meeting_date"], r["body"], int(r["seq"] or 9999), r["file_number"])), ITEM_FIELDS)
    write(OUT_LOG, old_log + log, LOG_FIELDS)


def dedupe(log: list[dict]) -> list[dict]:
    """The log minus any repeat new_file_number for an already-logged file."""
    seen, out = set(), []
    for r in log:
        if r["event"].endswith("new_file_number"):
            if r["file_number"] in seen:
                continue
            seen.add(r["file_number"])
        out.append(r)
    return out


def write(path: str, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    refresh(dry_run="--dry-run" in sys.argv)
