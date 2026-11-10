"""Turn the pipeline's flat CSV export into gitsheets records.

    python scripts/import_legistar.py --src ../phl_council_legistar --out build/ndjson
    python scripts/load.py build/ndjson   # one gitsheets commit per sheet

`--src` is the pipeline's output folder, which holds the data contract as
`data/processed/*.csv` plus `data/council_roster.csv`, `export/members.csv` and
`data/bill_text/*.json`. This script only reshapes those files: one record per
bill (sponsors, actions, roll calls, index terms and Code sections nested
inside it), one per committee hearing (motions and participants nested), one
per member and one per enacted bill text. It writes NDJSON and never TOML;
gitsheets owns serialization, canonical form and validation.

Deliberately left out of the public records:
  * issue_bucket / issue_source: the issue-area rollup is still under review.
  * first_seen / last_seen / content_hash: pipeline bookkeeping that would
    rewrite every record every week. Git history is the change log here.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import glob
import json
import os
import re
import sys
import urllib.parse

# Public IDs are permanent, so the one mangled slug an earlier collection run produced is
# cleaned here. IDs also turn up inside free text (term_evidence names the members who
# started or left on the same day), so renamed() applies the map to every string in a
# record, and main() refuses to write a record that still carries an old ID.
RENAME = {"qui_ones_s_nchez": "quinones_sanchez"}
OLD_ID = re.compile(r"\b(" + "|".join(map(re.escape, RENAME)) + r")\b")


def mid(m: str) -> str:
    return RENAME.get(m, m)


def renamed(v):
    """Apply RENAME to every whole-word ID inside a record, nested values included."""
    if isinstance(v, str):
        return OLD_ID.sub(lambda m: RENAME[m.group(1)], v)
    if isinstance(v, list):
        return [renamed(x) for x in v]
    if isinstance(v, dict):
        return {renamed(k): renamed(x) for k, x in v.items()}
    return v


def assert_no_old_ids(line: str) -> str:
    hit = OLD_ID.search(line)
    if hit:
        raise SystemExit(f"old member ID {hit.group(1)!r} survived into a record: {line[:200]}")
    return line


def iso(d: str) -> str | None:
    """Legistar M/D/YYYY (or already-ISO) -> YYYY-MM-DD; '' -> None."""
    d = (d or "").strip()
    if not d:
        return None
    if "-" in d:
        return dt.date.fromisoformat(d[:10]).isoformat()
    m, day, y = d.split("/")
    return dt.date(int(y), int(m), int(day)).isoformat()


def file_year(fn: str) -> str:
    yy = int(fn[:2])
    return str(2000 + yy if yy < 50 else 1900 + yy)


def clean(rec: dict) -> dict:
    """Drop empty strings, None and empty lists so records carry only facts."""
    out = {}
    for k, v in rec.items():
        if v is None or v == "" or v == []:
            continue
        out[k] = v
    return out


def rows(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def by_file(path: str) -> dict[str, list[dict]]:
    g = collections.defaultdict(list)
    for r in rows(path):
        g[r["file_number"]].append(r)
    return g


def members(src: str) -> list[dict]:
    names = collections.defaultdict(set)
    for r in rows(os.path.join(src, "export", "members.csv")):
        for n in r["legistar_names"].split("|"):
            if n.strip():
                names[r["member_id"]].add(n.strip())
    out = []
    for r in rows(os.path.join(src, "data", "council_roster.csv")):
        m = r["slug"]
        ln = names.get(m) or {r["legistar_name"]}
        ln.add(r["legistar_name"])
        rec = {
            "member_id": mid(m), "full_name": r["full_name"],
            "first_name": r["first_name"], "legistar_names": sorted(ln),
            "council_terms": r["council_terms"],
            "president_terms": r["president_terms"],
            "first_seen": iso(r["first_seen"]), "last_seen": iso(r["last_seen"]),
            "term_evidence": r.get("evidence"),
        }
        out.append(clean(rec))
    cm = {r["slug"]: r for r in rows(os.path.join(src, "data", "council_members.csv"))}
    for rec in out:
        # The source file may carry the published ID or the old one; try the published first.
        old = next((k for k, v in RENAME.items() if v == rec["member_id"]), rec["member_id"])
        c = cm.get(rec["member_id"]) or cm.get(old, {})
        if c.get("source"):
            rec["source"] = urllib.parse.quote(c["source"], safe=":/#?&=%")
        if c.get("note"):
            rec["note"] = c["note"]
    return out


def bills(src: str) -> list[dict]:
    P = os.path.join(src, "data", "processed")
    spons, acts = by_file(f"{P}/sponsors.csv"), by_file(f"{P}/actions.csv")
    votes, terms = by_file(f"{P}/votes.csv"), by_file(f"{P}/index_terms.csv")
    codes = by_file(f"{P}/code_sections.csv")
    out = []
    for l in rows(f"{P}/legislation.csv"):
        fn = l["file_number"]
        ss = sorted(spons.get(fn, []), key=lambda s: int(s["seq"]))
        sponsors = [clean({"member_id": mid(s["member_id"]),
                           "legistar_name": s["legistar_name"],
                           "role": s["role"], "seq": int(s["seq"])}) for s in ss]
        rc = {}
        for v in votes.get(fn, []):
            r = rc.setdefault(v["history_url"], {
                "date": iso(v["action_date"]), "tally": v["tally"],
                "history_url": v["history_url"], "votes": {}, "legistar_names": {}})
            r["votes"][mid(v["member_id"])] = v["vote"]
            if v["legistar_name"]:
                r["legistar_names"][mid(v["member_id"])] = v["legistar_name"]
        cs = {(c["title_num"], c["section_ref"], c["src"]) for c in codes.get(fn, [])}
        rec = {
            "file_number": fn, "file_year": file_year(fn), "year": int(l["year"]),
            "type": l["type"], "work_kind": l["work_kind"], "title": l["title"],
            "status": l["status"], "outcome": l["outcome"],
            "committee": l["committee"], "file_created": iso(l["file_created"]),
            "final_action": iso(l["final_action"]), "url": l["url"],
            "prime_sponsor": next((s["member_id"] for s in sponsors if s["role"] == "prime"), None),
            "sponsors": sponsors,
            "index_terms": sorted({t["term"] for t in terms.get(fn, []) if t["term"]}),
            "code_sections": [clean({"title_num": t, "section_ref": s, "src": c})
                              for t, s, c in sorted(cs)],
            "actions": [clean({"seq": int(a["seq"]), "date": iso(a["action_date"]),
                               "body": a["body"], "action": a["action"],
                               "result": a["result"], "tally": a["tally"],
                               "history_url": a["history_url"]})
                        for a in acts.get(fn, [])],
            "roll_calls": [clean(r) for r in rc.values()],
        }
        out.append(clean(rec))
    return out


def hearings(src: str) -> list[dict]:
    P = os.path.join(src, "data", "processed")
    mot = collections.defaultdict(dict)
    for r in rows(f"{P}/committee_votes.csv"):
        m = mot[r["transcript_key"]].setdefault(int(r["motion_seq"]), {
            "seq": int(r["motion_seq"]), "motion": r["motion"],
            "outcome": r["outcome"], "vote_basis": r["vote_basis"],
            "turn": int(r["turn"]) if r["turn"] else None,
            "file_numbers": set(), "legistar_action_matched": set(),
            "participants": set()})
        if r["file_number"]:
            m["file_numbers"].add(r["file_number"])
            if r["legistar_action_matched"] == "true":
                m["legistar_action_matched"].add(r["file_number"])
        m["participants"].add((mid(r["member_id"]), r["role"], r["presence_basis"]))
    tr_ids = {f'{r["transcript_id"]}-{r["doc_type"]}': r["committee_id"]
              for r in rows(os.path.join(src, "data", "committee_transcripts_manifest.csv"))}
    out = []
    for h in rows(f"{P}/committee_hearings.csv"):
        ms = []
        for seq in sorted(mot.get(h["transcript_key"], {})):
            m = mot[h["transcript_key"]][seq]
            m["file_numbers"] = sorted(m["file_numbers"])
            m["legistar_action_matched"] = sorted(m["legistar_action_matched"])
            m["participants"] = [clean({"member_id": a, "role": b, "presence_basis": c})
                                 for a, b, c in sorted(m["participants"])]
            ms.append(clean(m))
        rec = {
            "transcript_key": h["transcript_key"], "hearing_date": iso(h["hearing_date"]),
            "date_source": h["date_source"], "listed_date": iso(h["listed_date"]),
            "committee": h["committee"],
            "transcript_room_committee": h["transcript_room_committee"],
            "transcript_room_committee_id": tr_ids.get(h["transcript_key"]),
            "file_name": h["file_name"], "url": h["url"],
            "members_present": sorted({mid(x) for x in h["caption_present"].split()}),
            "unresolved_labels": sorted({x for x in h["unresolved_labels"].split("|") if x.strip()}),
            "motions": ms,
        }
        out.append(clean(rec))
    return out


def bill_text(src: str) -> list[dict]:
    out = []
    for p in sorted(glob.glob(os.path.join(src, "data", "bill_text", "*.json"))):
        d = json.load(open(p, encoding="utf-8"))
        cc = next((a["url"] for a in d.get("attachments", [])
                   if a["name"].startswith("CertifiedCopy")), None)
        rec = {
            "file_number": d["file_number"], "file_year": file_year(d["file_number"]),
            "title": d.get("title"), "final_action": iso(d.get("final_action", "")),
            "source": d["source"], "version": d.get("version"),
            "certified_version": d.get("certified_version"),
            "has_certified_copy": d.get("has_certified_copy"),
            "certified_copy_url": cc,
            "versions": d.get("versions") or None,
            "attachments": [{"name": a["name"], "url": a["url"]}
                            for a in d.get("attachments", [])] or None,
            "sections_amended": sorted(set(d.get("sections_amended") or [])),
            "sections_cited": sorted(set(d.get("sections_cited") or [])),
            "n_additions": d.get("n_additions"), "n_deletions": d.get("n_deletions"),
            "italic_runs": d.get("italic_runs"), "strike_runs": d.get("strike_runs"),
            "retrieved": iso(d.get("retrieved", "")), "sha256": d.get("sha256"),
            "url": d["url"], "text": d["markup"],
        }
        out.append(clean(rec))
    return out


def meetings(src: str) -> list[dict]:
    P = os.path.join(src, "data", "processed")
    items = collections.defaultdict(list)
    for r in rows(f"{P}/agenda_items.csv"):
        items[r["meeting_id"]].append(clean({
            "seq": int(r["seq"]) if r["seq"] else None, "file_number": r["file_number"],
            "section": r["section"], "type": r["type"], "sponsor": r["sponsor"],
            "title": r["title"], "action": r["action"], "result": r["result"],
            "first_seen_utc": r["first_seen_utc"]}))
    out = []
    for m in rows(f"{P}/meetings.csv"):
        out.append(clean({
            "meeting_id": m["meeting_id"], "body": m["body"],
            "meeting_date": iso(m["meeting_date"]), "meeting_time": m["meeting_time"],
            "location": m["location"], "status": m["status"], "note": m["note"],
            "agenda_printed_on": iso(m["agenda_printed_on"]),
            "agenda_sha256": m["agenda_sha256"],
            "has_minutes": {"true": True, "false": False}.get(m["has_minutes"]),
            "detail_url": m["detail_url"], "agenda_url": m["agenda_url"],
            "first_seen_utc": m["first_seen_utc"],
            "agenda_first_seen_utc": m["agenda_first_seen_utc"],
            "items": items.get(m["meeting_id"], []),
        }))
    return out


def write_ndjson(path: str, recs: list[dict]) -> None:
    """The one place records are written: old IDs renamed, and refused if any survive."""
    with open(path, "w", encoding="utf-8") as fh:
        for r in recs:
            line = json.dumps(renamed(r), ensure_ascii=False, sort_keys=True)
            fh.write(assert_no_old_ids(line) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="the pipeline's output folder")
    ap.add_argument("--out", default="build/ndjson")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for name, fn in [("members", members), ("bills", bills),
                     ("committee_hearings", hearings), ("bill_text", bill_text),
                     ("meetings", meetings)]:
        recs = fn(a.src)
        write_ndjson(os.path.join(a.out, f"{name}.ndjson"), recs)
        print(f"{name:20s} {len(recs):>6,} records", file=sys.stderr)


if __name__ == "__main__":
    main()
