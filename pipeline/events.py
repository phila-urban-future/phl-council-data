"""Typed change events: what happened to each item, and when we first knew.

The tracker site's alerts, weekly summaries and "what moved" pages all read
this one file instead of each re-deriving meaning from Legistar's action
strings.

Inputs
    data/processed/actions.csv   every procedural step (weekly harvest, daily pending refresh)
    data/watch_log.csv           new file numbers, agenda items and meetings (the agenda watch)
    data/action_event_map.csv    action string -> event type(s); edit this, not code
    data/processed/events.csv    the previous publish, read back for first_seen_utc

Output
    data/processed/events.csv    one row per event

An event from the action record is keyed by (file number, event type, action
date, body): two identical actions on one day by one body are one event, and a
single action can yield several events ("INTRODUCED AND REFERRED" is both
`introduced` and `referred`). Blank actions yield nothing. An action string the
map does not know becomes `other` with alert 0, and the run prints it so it can
be added.

`first_seen_utc` is when this pipeline first published the event, and is the
time an alert should key on: Legistar often posts an action days after its
date. For the agenda watch it is the watch's own `seen_utc`. `baseline` is 1
for events present when tracking began, which must never be alerted.

**After editing data/action_event_map.csv, run `python events.py --retype`.** A
changed event type is a new event_id; --retype gives any new id the
first_seen_utc of an existing event on the same item, date and body, and marks
it baseline, so a reclassification is not sent out as news. Commit the
regenerated events.csv with the map edit.

    python events.py            # rebuild data/processed/events.csv
    python events.py --retype   # after editing the action map
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import hashlib
import os
import re
import sys

ACTIONS = "data/processed/actions.csv"
WATCH_LOG = "data/watch_log.csv"
ACTION_MAP = "data/action_event_map.csv"
OUT = "data/processed/events.csv"

COLS = ["event_id", "file_number", "event_type", "event_date", "body",
        "meeting_id", "detail", "tally", "source", "alert",
        "first_seen_utc", "baseline"]

# watch_log event -> (event_type, alert). A "baseline_" prefix marks rows logged
# when the watch first started; they map the same way with baseline = 1.
WATCH_EVENTS = {
    "new_file_number": ("introduced", "1"),
    "item_added": ("on_agenda", "1"),
    "meeting_listed": ("meeting_scheduled", "1"),
    "agenda_posted": ("agenda_posted", "1"),
    "agenda_changed": ("agenda_changed", "1"),
}

csv.field_size_limit(10**9)


def norm_action(s: str) -> str:
    """Legistar writes the same action with backticks or apostrophes and
    varying case and spacing ("THIS DAY`S" / "THIS DAY'S")."""
    return re.sub(r"\s+", " ", s.replace("`", "'")).strip().upper()


def body_class(body: str) -> str:
    return body if body in ("MAYOR", "CITY COUNCIL") else "committee"


def iso_date(s: str) -> str:
    s = (s or "").strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def event_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def load_map(path: str = ACTION_MAP) -> dict[tuple[str, str], tuple[list[str], str]]:
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            types = [t.strip() for t in r["event_types"].split(";") if t.strip()]
            out[(norm_action(r["action"]), r["body_class"].strip())] = (types, r["alert"].strip() or "0")
    return out


def classify(action: str, body: str, result: str, amap) -> tuple[list[str], str, bool]:
    """(event types, alert, known) for one action row."""
    a = norm_action(action)
    hit = amap.get((a, body_class(body))) or amap.get((a, ""))
    if hit is None:
        return ["other"], "0", False
    types, alert = hit
    if result.strip() == "Fail":
        types = ["failed" if t == "passed" else t for t in types]
    return list(types), alert, True


def action_events(rows, amap) -> tuple[dict[str, dict], collections.Counter]:
    events: dict[str, dict] = {}
    unmapped = collections.Counter()
    for r in rows:
        action = (r.get("action") or "").strip()
        if not action:
            continue
        types, alert, known = classify(action, r["body"], r.get("result", ""), amap)
        if not known:
            unmapped[norm_action(action)] += 1
        date = iso_date(r["action_date"])
        for t in types:
            eid = event_id("action", r["file_number"], t, date, r["body"])
            e = events.get(eid)
            if e is None:
                events[eid] = {
                    "event_id": eid, "file_number": r["file_number"], "event_type": t,
                    "event_date": date, "body": r["body"], "meeting_id": "",
                    "detail": action, "tally": r.get("tally", ""), "source": "action",
                    "alert": alert,
                }
            else:
                if action not in e["detail"].split(" / "):
                    e["detail"] += " / " + action
                e["tally"] = e["tally"] or r.get("tally", "")
                e["alert"] = max(e["alert"], alert)
    return events, unmapped


def watch_events(rows) -> dict[str, dict]:
    events = {}
    for r in rows:
        name = r["event"]
        baseline = name.startswith("baseline_")
        name = name.removeprefix("baseline_")
        if name not in WATCH_EVENTS:
            continue
        t, alert = WATCH_EVENTS[name]
        eid = event_id("watch", name, r["meeting_id"], r["file_number"], r["seen_utc"])
        events[eid] = {
            "event_id": eid, "file_number": r["file_number"], "event_type": t,
            "event_date": iso_date(r["meeting_date"]), "body": r["body"],
            "meeting_id": r["meeting_id"], "detail": r["detail"], "tally": "",
            "source": "watch", "alert": alert,
            "first_seen_utc": r["seen_utc"], "baseline": "1" if baseline else "0",
        }
    return events


def stamp(events: dict[str, dict], prior: dict[str, dict], now: str,
          retype: bool) -> int:
    """Carry first_seen_utc/baseline forward from the previous publish; stamp
    new action events with `now`. Returns how many events are genuinely new."""
    first_build = not prior
    by_group: dict[tuple, dict] = {}
    if retype:
        for p in prior.values():
            if p["source"] == "action":
                g = (p["file_number"], p["event_date"], p["body"])
                if g not in by_group or p["first_seen_utc"] < by_group[g]["first_seen_utc"]:
                    by_group[g] = p
    n_new = 0
    for eid, e in events.items():
        if e["source"] == "watch":
            continue  # carries its own seen_utc
        if eid in prior:
            e["first_seen_utc"] = prior[eid]["first_seen_utc"]
            e["baseline"] = prior[eid]["baseline"]
        elif retype and (e["file_number"], e["event_date"], e["body"]) in by_group:
            e["first_seen_utc"] = by_group[(e["file_number"], e["event_date"], e["body"])]["first_seen_utc"]
            e["baseline"] = "1"
        else:
            e["first_seen_utc"] = now
            e["baseline"] = "1" if first_build else "0"
            n_new += 0 if first_build else 1
    return n_new


def read_csv(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def build(retype: bool = False, now: str | None = None) -> None:
    now = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    amap = load_map()
    events, unmapped = action_events(read_csv(ACTIONS), amap)
    prior = {r["event_id"]: r for r in read_csv(OUT)}
    n_new = stamp(events, prior, now, retype)
    events.update(watch_events(read_csv(WATCH_LOG)))

    rows = sorted(events.values(), key=lambda e: (
        e["event_date"], e["file_number"], e["source"], e["event_type"], e["event_id"]))
    tmp = OUT + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, OUT)

    gone = len(set(prior) - set(events))
    by_type = collections.Counter(e["event_type"] for e in rows)
    print(f"  {OUT}: {len(rows)} events, {n_new} new action events this run"
          + (f", {gone} from the last publish no longer derived" if gone else ""))
    print("  " + ", ".join(f"{t} {n}" for t, n in by_type.most_common()))
    if unmapped:
        # An Actions annotation, so a new Legistar wording is seen on the run page.
        names = "; ".join(f"{a!r} x{n}" for a, n in unmapped.most_common(10))
        print(f"::warning::{len(unmapped)} action string(s) not in {ACTION_MAP}, "
              f"published as event_type=other: {names}")


if __name__ == "__main__":
    build(retype="--retype" in sys.argv)
