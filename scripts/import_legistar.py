"""Turn the Legistar harvest's flat CSV export into gitsheets records.

    python scripts/import_legistar.py --src ../phl_council_legistar --out build/ndjson
    scripts/load.sh build/ndjson          # one gitsheets commit per sheet

`--src` is a checkout of the harvester, which publishes its data contract as
`data/processed/*.csv` plus `data/council_roster.csv`, `export/members.csv` and
`data/bill_text/*.json`. This script only reshapes those files: one record per
bill (sponsors, actions, roll calls, index terms and Code sections nested
inside it), one per committee hearing (motions and participants nested), one
per member and one per enacted bill text. It writes NDJSON and never TOML;
gitsheets owns serialization, canonical form and validation.

Deliberately left out of the public records:
  * issue_bucket / issue_source: the issue-area rollup is still under review.
  * first_seen / last_seen / content_hash: harvester bookkeeping that would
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
import sys
import urllib.parse

# Public IDs are permanent, so the one mangled slug the harvester produced is
# cleaned here. The old value is kept on the member record as an alias.
RENAME = {"qui_ones_s_nchez": "quinones_sanchez"}


def mid(m: str) -> str:
    return RENAME.get(m, m)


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
        }
        out.append(clean(rec))
    srcs = {r["slug"]: r["source"] for r in rows(os.path.join(src, "data", "council_members.csv"))}
    for rec in out:
        old = next((k for k, v in RENAME.items() if v == rec["member_id"]), rec["member_id"])
        if srcs.get(old):
            rec["source"] = urllib.parse.quote(srcs[old], safe=":/#?&=%")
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
                "history_url": v["history_url"], "votes": {}})
            r["votes"][mid(v["member_id"])] = v["vote"]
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
            "file_numbers": set(), "participants": set()})
        if r["file_number"]:
            m["file_numbers"].add(r["file_number"])
        m["participants"].add((mid(r["member_id"]), r["role"], r["presence_basis"]))
    out = []
    for h in rows(f"{P}/committee_hearings.csv"):
        ms = []
        for seq in sorted(mot.get(h["transcript_key"], {})):
            m = mot[h["transcript_key"]][seq]
            m["file_numbers"] = sorted(m["file_numbers"])
            m["participants"] = [clean({"member_id": a, "role": b, "presence_basis": c})
                                 for a, b, c in sorted(m["participants"])]
            ms.append(clean(m))
        rec = {
            "transcript_key": h["transcript_key"], "hearing_date": iso(h["hearing_date"]),
            "date_source": h["date_source"], "listed_date": iso(h["listed_date"]),
            "committee": h["committee"],
            "transcript_room_committee": h["transcript_room_committee"],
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
            "sections_amended": sorted(set(d.get("sections_amended") or [])),
            "sections_cited": sorted(set(d.get("sections_cited") or [])),
            "n_additions": d.get("n_additions"), "n_deletions": d.get("n_deletions"),
            "retrieved": iso(d.get("retrieved", "")), "sha256": d.get("sha256"),
            "url": d["url"], "text": d["markup"],
        }
        out.append(clean(rec))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="checkout of the harvester repo")
    ap.add_argument("--out", default="build/ndjson")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for name, fn in [("members", members), ("bills", bills),
                     ("committee_hearings", hearings), ("bill_text", bill_text)]:
        recs = fn(a.src)
        with open(os.path.join(a.out, f"{name}.ndjson"), "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
        print(f"{name:20s} {len(recs):>6,} records", file=sys.stderr)


if __name__ == "__main__":
    main()
