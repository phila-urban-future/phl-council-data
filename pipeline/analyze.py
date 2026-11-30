"""Join grid + details, classify, and print the first-pass tables."""
from __future__ import annotations

import collections
import json
import os
import re
import sys

import classify as C

GRID = "grid"
DETAILS = "details.jsonl"


def load(years=None):
    grid = {}
    for fn in sorted(os.listdir(GRID)):
        if fn.startswith("_") or not fn.endswith(".json"):
            continue
        for r in json.load(open(os.path.join(GRID, fn))):
            grid[r["file_number"]] = r
    det = {}
    for line in open(DETAILS):
        try:
            d = json.loads(line)
        except Exception:
            continue
        det[d["file_number"]] = d

    vocab = set(C.load_index_vocabulary())
    items = []
    for fn, g in grid.items():
        d = det.get(fn, {})
        yr = g.get("year") or ("20" + fn[:2] if len(fn) >= 6 else "")
        if years and yr not in years:
            continue
        terms = C.split_index_terms(d.get("indexes_raw", ""), vocab)
        kind, rule = C.classify_work_kind(g["title"], g["type"], terms)
        bucket, evid = C.issue_bucket(terms, g["title"])
        items.append({
            **g,
            "year": yr,
            "sponsors": d.get("sponsors", []),
            "prime": d.get("prime_sponsor", ""),
            "cosponsors": d.get("cosponsors", []),
            "n_sponsors": d.get("n_sponsors", 0),
            "index_terms": terms,
            "committee": d.get("in_control", ""),
            "history": d.get("history", []),
            "tallies": d.get("tallies", []),
            "divided": d.get("divided", False),
            "work_kind": kind,
            "kind_rule": rule,
            "issue": bucket,
            "issue_evidence": evid,
            "has_detail": fn in det,
        })
    return items


PASSED = {"ENACTED", "ADOPTED"}
DIED = {"LAPSED", "WITHDRAWN", "WITHDRAWN WHILE IN COMMITTEE",
        "WITHDRAWN FROM CALENDAR", "FAILED", "POCKET VETOED", "VETOED",
        "PLACED ON FILE"}
STUCK = {"HELD IN COMMITTEE", "IN COMMITTEE"}


def outcome(status: str) -> str:
    s = (status or "").upper().strip()
    if s in PASSED:
        return "passed"
    if s in STUCK:
        return "in/held committee"
    if s in DIED:
        return "died"
    return "pending" if s.startswith("IN ") else "other"


def tab(title, counter, total=None, top=None):
    print(f"\n### {title}")
    rows = counter.most_common(top) if top else sorted(counter.items(), key=lambda x: -x[1])
    t = total or sum(counter.values())
    for k, v in rows:
        print(f"   {str(k)[:52]:<52} {v:>6}  {100*v/t:>5.1f}%")
    print(f"   {'TOTAL':<52} {t:>6}")


def main(years):
    items = [i for i in load(years) if i["type"].upper() != "COMMUNICATION"]
    print(f"# Philadelphia City Council legislative record — {', '.join(years)}")
    print(f"\nItems (excluding Communications): {len(items)}")
    print(f"Detail pages joined: {sum(i['has_detail'] for i in items)}")
    print(f"Items with at least one sponsor: {sum(1 for i in items if i['sponsors'])}")
    print(f"Items with at least one index term: {sum(1 for i in items if i['index_terms'])}")

    tab("Type", collections.Counter(i["type"] for i in items))
    tab("Work kind", collections.Counter(i["work_kind"] for i in items))
    tab("Outcome", collections.Counter(outcome(i["status"]) for i in items))
    tab("Status (raw)", collections.Counter(i["status"] for i in items))
    tab("Issue bucket", collections.Counter(i["issue"] for i in items))
    tab("Issue evidence", collections.Counter(i["issue_evidence"].split(":")[0]
                                              for i in items))

    # Where the unclassified sit — a bucket scheme is only as good as its residue.
    unc = [i for i in items if i["issue"] == "Unclassified"]
    print(f"\n### Unclassified sample ({len(unc)})")
    for i in unc[:12]:
        print(f"   {i['file_number']} [{i['work_kind']}] {i['title'][:88]}")

    # ---- members -------------------------------------------------------
    print("\n\n## Prime-sponsored vs co-sponsored, by member")
    prime = collections.Counter(i["prime"] for i in items if i["prime"])
    co = collections.Counter(c for i in items for c in i["cosponsors"])
    prime_bills = collections.Counter(
        i["prime"] for i in items if i["prime"] and i["type"].lower().startswith("bill"))
    prime_cer = collections.Counter(
        i["prime"] for i in items if i["prime"] and i["work_kind"] == "ceremonial")
    prime_sub = collections.Counter(
        i["prime"] for i in items if i["prime"] and i["work_kind"] in C.SUBSTANTIVE)
    passed_sub = collections.Counter(
        i["prime"] for i in items
        if i["prime"] and i["work_kind"] in C.SUBSTANTIVE and outcome(i["status"]) == "passed")
    stuck_sub = collections.Counter(
        i["prime"] for i in items
        if i["prime"] and i["work_kind"] in C.SUBSTANTIVE
        and outcome(i["status"]) == "in/held committee")

    hdr = (f"{'member':<34}{'prime':>7}{'co':>7}{'bills':>7}{'cerem':>7}"
           f"{'subst':>7}{'s.pass':>8}{'s.stuck':>8}{'pass%':>7}")
    print(hdr)
    print("-" * len(hdr))
    for m, n in prime.most_common():
        sub = prime_sub[m]
        pct = f"{100*passed_sub[m]/sub:.0f}%" if sub else "–"
        print(f"{m[:34]:<34}{n:>7}{co[m]:>7}{prime_bills[m]:>7}{prime_cer[m]:>7}"
              f"{sub:>7}{passed_sub[m]:>8}{stuck_sub[m]:>8}{pct:>7}")

    # ---- vote tallies --------------------------------------------------
    print("\n\n## How unanimous is Council, really?")
    tl = collections.Counter()
    divided = []
    for i in items:
        for h in i["history"]:
            t = h.get("tally", "")
            if re.match(r"^\d+:\d+$", t):
                tl[t] += 1
                if int(t.split(":")[1]) > 0:
                    divided.append((i, h))
    tab("Recorded vote tallies (all actions)", tl, top=18)
    print(f"\nActions with at least one NO vote: {len(divided)}")
    seen = set()
    for i, h in divided:
        k = i["file_number"]
        if k in seen:
            continue
        seen.add(k)
        print(f"   {h['tally']:>6}  {i['file_number']} [{i['issue']}] "
              f"prime={i['prime'][:24]:<24} {i['title'][:60]}")

    # ---- committee chokepoints ----------------------------------------
    print("\n\n## Where bills stop: committee of referral x outcome (Bills only)")
    bills = [i for i in items if i["type"].lower().startswith("bill")]
    byc = collections.defaultdict(collections.Counter)
    for i in bills:
        byc[i["committee"] or "(none)"][outcome(i["status"])] += 1
    rows = sorted(byc.items(), key=lambda kv: -sum(kv[1].values()))
    print(f"{'committee':<52}{'n':>5}{'passed':>8}{'stuck':>7}{'pass%':>7}")
    for c, cnt in rows[:22]:
        n = sum(cnt.values())
        p = cnt["passed"]
        print(f"{c[:52]:<52}{n:>5}{p:>8}{cnt['in/held committee']:>7}"
              f"{100*p/n:>6.0f}%")

    json.dump(items, open("items.json", "w"), indent=1)
    print(f"\n\n(wrote items.json — {len(items)} rows)")


if __name__ == "__main__":
    main(sys.argv[1:] or ["2024", "2025", "2026"])
