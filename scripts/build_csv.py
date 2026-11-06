"""Flatten the gitsheets records into CSVs for analysis.

    python scripts/build_csv.py            # -> csv/*.csv

The TOML/markdown records are the source of truth; these CSVs are a rebuild
away and are not committed (each weekly release attaches a copy). They exist
because gitsheets answers "show me this bill" and "what changed this week",
not joins: for "who signs with whom" you want long tables in DuckDB, R,
pandas or a spreadsheet.

| file                        | one row per                                   |
|-----------------------------|-----------------------------------------------|
| legislation.csv             | file number                                   |
| sponsors.csv                | file number x sponsor (role prime/co, seq)    |
| votes.csv                   | full-Council roll call x member               |
| actions.csv                 | step in a file's action history               |
| index_terms.csv             | file number x Clerk index term                |
| code_sections.csv           | file number x Philadelphia Code title/section |
| members.csv                 | member                                        |
| committee_hearings.csv      | committee hearing transcript                  |
| committee_participation.csv | committee motion x member x role              |
| bill_text.csv               | enacted bill with text (body not included)    |
"""
from __future__ import annotations

import csv
import glob
import os
import tomllib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "csv")


def records(root: str, ext: str = "toml"):
    for p in sorted(glob.glob(os.path.join(HERE, root, "**", f"*.{ext}"), recursive=True)):
        raw = open(p, "rb").read().decode("utf-8")
        if ext == "md":                      # +++ frontmatter +++ body
            _, front, body = raw.split("+++\n", 2)
            rec = tomllib.loads(front)
            rec["_body"] = body
            yield rec
        else:
            yield tomllib.loads(raw)


def write(name: str, cols: list[str], rows):
    n = 0
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow(["" if r.get(c) is None else
                        (" | ".join(r[c]) if isinstance(r[c], list) else r[c]) for c in cols])
            n += 1
    print(f"{name:30s} {n:>8,} rows")


def main():
    os.makedirs(OUT, exist_ok=True)
    bills = list(records("bills"))

    write("legislation.csv",
          ["file_number", "file_year", "year", "type", "work_kind", "status", "outcome",
           "committee", "file_created", "final_action", "n_sponsors", "prime_sponsor",
           "index_terms", "title", "url"],
          ({**b, "n_sponsors": len(b.get("sponsors", []))} for b in bills))

    def each(field):
        for b in bills:
            for x in b.get(field, []):
                yield b, x

    write("sponsors.csv",
          ["file_number", "year", "work_kind", "member_id", "legistar_name", "role", "seq"],
          ({**{k: b[k] for k in ("file_number", "year", "work_kind")}, **s}
           for b, s in each("sponsors")))
    write("votes.csv",
          ["file_number", "year", "type", "work_kind", "action_date", "tally",
           "member_id", "legistar_name", "vote", "history_url"],
          ({"file_number": b["file_number"], "year": b["year"], "type": b["type"],
            "work_kind": b["work_kind"], "action_date": r["date"], "tally": r.get("tally"),
            "member_id": m, "legistar_name": r.get("legistar_names", {}).get(m),
            "vote": v, "history_url": r["history_url"]}
           for b, r in each("roll_calls") for m, v in sorted(r["votes"].items())))
    write("actions.csv",
          ["file_number", "seq", "date", "body", "action", "result", "tally", "history_url"],
          ({"file_number": b["file_number"], **a} for b, a in each("actions")))
    write("index_terms.csv", ["file_number", "term"],
          ({"file_number": b["file_number"], "term": t} for b, t in each("index_terms")))
    write("code_sections.csv",
          ["file_number", "status", "final_action", "title_num", "section_ref", "src"],
          ({"file_number": b["file_number"], "status": b.get("status"),
            "final_action": b.get("final_action"), **c} for b, c in each("code_sections")))

    write("members.csv",
          ["member_id", "full_name", "first_name", "legistar_names", "council_terms",
           "president_terms", "first_seen", "last_seen", "term_evidence", "note", "source"],
          records("members"))

    hearings = list(records("committee_hearings"))
    write("committee_hearings.csv",
          ["transcript_key", "hearing_date", "date_source", "listed_date", "committee",
           "transcript_room_committee", "transcript_room_committee_id", "n_motions", "members_present",
           "unresolved_labels", "file_name", "url"],
          ({**h, "n_motions": len(h.get("motions", []))} for h in hearings))
    write("committee_participation.csv",
          ["transcript_key", "hearing_date", "committee", "motion_seq", "motion",
           "outcome", "vote_basis", "file_numbers", "legistar_action_matched",
           "member_id", "role",
           "presence_basis", "turn"],
          ({"transcript_key": h["transcript_key"], "hearing_date": h["hearing_date"],
            "committee": h["committee"], "motion_seq": m["seq"], "motion": m["motion"],
            "outcome": m.get("outcome"), "vote_basis": m.get("vote_basis"),
            "file_numbers": m.get("file_numbers", []),
            "legistar_action_matched": m.get("legistar_action_matched", []),
            "turn": m.get("turn"), **p}
           for h in hearings for m in h.get("motions", []) for p in m.get("participants", [])))

    texts = list(records("bill_text", "md"))
    write("bill_text.csv",
          ["file_number", "final_action", "source", "version", "versions",
           "certified_version", "has_certified_copy", "certified_copy_url",
           "n_additions", "n_deletions", "italic_runs", "strike_runs",
           "sections_amended", "sections_cited", "chars", "retrieved", "sha256",
           "title", "url"],
          ({**t, "chars": len(t["_body"])} for t in texts))
    write("bill_attachments.csv", ["file_number", "seq", "name", "url"],
          ({"file_number": t["file_number"], "seq": i, **a}
           for t in texts for i, a in enumerate(t.get("attachments", []), 1)))

    meetings = list(records("meetings"))
    write("meetings.csv",
          ["meeting_id", "body", "meeting_date", "meeting_time", "location", "status",
           "note", "agenda_printed_on", "agenda_sha256", "has_minutes", "n_items",
           "detail_url", "agenda_url", "first_seen_utc", "agenda_first_seen_utc"],
          ({**m, "n_items": len(m.get("items", []))} for m in meetings))
    write("agenda_items.csv",
          ["meeting_id", "body", "meeting_date", "section", "seq", "file_number", "type",
           "sponsor", "title", "action", "result", "first_seen_utc"],
          ({"meeting_id": m["meeting_id"], "body": m["body"],
            "meeting_date": m["meeting_date"], **i}
           for m in meetings for i in m.get("items", [])))


if __name__ == "__main__":
    main()
