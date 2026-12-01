"""Fetch per-member roll calls for every recorded vote, and score the dissent.

Philadelphia publishes NO committee roll calls — committee rows in the history
table carry no result and no tally. Full-council roll calls ARE published,
behind each action's "Action details" link.

Most of those are unanimous and carry no information. The factional signal is
entirely in the minority: who votes No, and with whom.

`--report` reads the published `data/processed/votes.csv` (the full 2000-2026
record, member IDs already resolved) joined to legislation.csv and
sponsors.csv. `--report --cache` reads the local `rollcalls.jsonl` this script
fetches instead. `--since YYYY` / `--until YYYY` restrict by vote date.
Pairwise vote agreement on contested roll calls is in `network.py`.
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import html
import itertools
import json
import os
import re
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (compatible; CPUF-legislative-tracker/1.0)"
LOCK = threading.Lock()
OUT = "rollcalls.jsonl"


def fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for a in range(3):
        try:
            body = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
            break
        except Exception:
            if a == 2:
                return {"url": url, "error": True}
            time.sleep(2 + a * 3)
    votes = []
    grid = re.search(r'id="ctl00_ContentPlaceHolder1_gridVote[^"]*"(.*?)</table>',
                     body, re.S)
    scope = grid.group(1) if grid else body
    for row in re.findall(r"<tr[^>]*(?:rgRow|rgAltRow)[^>]*>(.*?)</tr>", scope, re.S):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) >= 2 and cells[0] and re.search(
                r"^(Council ?member|Council President)", cells[0]):
            votes.append({"member": cells[0], "vote": cells[1]})
    flat = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "  ", body)))
    def lab(name):
        m = re.search(rf"{name}:\s*(.*?)\s{{2,}}", flat)
        return m.group(1).strip() if m else ""
    return {"url": url, "action": lab("Action"), "result": lab("Result"),
            "mover": lab("Mover"), "seconder": lab("Seconder"),
            "votes": votes, "n_votes": len(votes)}


def main(only_divided=False):
    items = json.load(open("items.json"))
    jobs, unlinked = [], []
    for i in items:
        for h in i.get("history", []):
            if not re.match(r"^\d+:\d+$", h.get("tally", "") or ""):
                continue
            if only_divided and int(h["tally"].split(":")[1]) == 0:
                continue
            if h.get("history_url"):
                jobs.append((i, h))
            else:
                unlinked.append(f"{i['file_number']} {h.get('date', '')} {h['tally']}")
    # A tally row with no Action-details link has a roll call nobody can fetch;
    # say so rather than letting it go missing from votes.csv without a trace.
    if unlinked:
        print(f"WARNING: {len(unlinked)} recorded vote(s) have no Action-details link, "
              f"so no roll call: {'; '.join(unlinked[:10])}"
              f"{' ...' if len(unlinked) > 10 else ''}", flush=True)
    done = set()
    try:
        for line in open(OUT):
            done.add(json.loads(line)["url"])
    except FileNotFoundError:
        pass
    todo = [j for j in jobs if j[1]["history_url"] not in done]
    print(f"{len(jobs)} recorded votes, {len(todo)} to fetch", flush=True)

    fh = open(OUT, "a")
    n = [0]

    def work(job):
        i, h = job
        rec = fetch(h["history_url"])
        rec.update({"file_number": i["file_number"], "title": i["title"],
                    "date": h["date"], "tally": h["tally"], "body": h["body"],
                    "prime": i["prime"], "issue": i["issue"],
                    "work_kind": i["work_kind"], "year": i["year"]})
        with LOCK:
            fh.write(json.dumps(rec) + "\n")
            n[0] += 1
            if n[0] % 50 == 0:
                print(f"  {n[0]}/{len(todo)}", flush=True)

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(work, todo))
    fh.close()
    print("done", n[0], flush=True)


PROCESSED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "processed")


def _date(s: str) -> dt.date:
    try:
        return dt.datetime.strptime(s, "%m/%d/%Y").date()
    except (TypeError, ValueError):
        return dt.date.min


def recs_from_csv() -> list[dict]:
    """votes.csv grouped into one record per roll call, in rollcalls.jsonl's shape.

    `member` is the stable member_id; `prime` comes from sponsors.csv
    (role='prime'), `issue`/`title` from legislation.csv.
    """
    def rows(name):
        with open(os.path.join(PROCESSED, name), newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    leg = {l["file_number"]: l for l in rows("legislation.csv")}
    prime = {s["file_number"]: s["member_id"] for s in rows("sponsors.csv")
             if s["role"] == "prime"}
    recs = {}
    for v in rows("votes.csv"):
        r = recs.get(v["history_url"])
        if r is None:
            l = leg.get(v["file_number"], {})
            r = recs[v["history_url"]] = {
                "url": v["history_url"], "file_number": v["file_number"],
                "date": v["action_date"], "tally": v["tally"],
                "title": l.get("title", ""), "issue": l.get("issue_bucket", ""),
                "work_kind": v["work_kind"], "prime": prime.get(v["file_number"], ""),
                "year": v["year"], "votes": []}
        r["votes"].append({"member": v["member_id"], "vote": v["vote"]})
    return list(recs.values())


def report(use_cache=False, since=0, until=9999):
    if use_cache:
        recs = [json.loads(l) for l in open(OUT)]
    else:
        recs = recs_from_csv()
    recs = [r for r in recs if r.get("votes")
            and since <= _date(r["date"]).year <= until]
    src = OUT if use_cache else "data/processed/votes.csv"
    print(f"\n# Roll calls with per-member votes: {len(recs)}  (source: {src})")

    NO = {"nays", "nay", "no", "noes"}
    dissent = collections.Counter()
    opportunities = collections.Counter()
    absent = collections.Counter()
    pair = collections.Counter()
    divided_recs = []
    for r in recs:
        noes = [v["member"] for v in r["votes"] if v["vote"].strip().lower() in NO]
        for v in r["votes"]:
            opportunities[v["member"]] += 1
            if v["vote"].strip().lower() not in NO and "aye" not in v["vote"].lower():
                absent[v["member"]] += 1
        for m in noes:
            dissent[m] += 1
        if noes:
            divided_recs.append((r, noes))
            for a, b in itertools.combinations(sorted(noes), 2):
                pair[(a, b)] += 1

    print(f"Divided votes: {len(divided_recs)} of {len(recs)} "
          f"({100*len(divided_recs)/max(len(recs),1):.1f}%)")

    by_year = collections.defaultdict(lambda: [0, 0, 0, 0])  # rolls, divided, member votes, nays
    for r in recs:
        y = by_year[_date(r["date"]).year]
        y[0] += 1
        y[2] += len(r["votes"])
        n_no = sum(v["vote"].strip().lower() in NO for v in r["votes"])
        y[1] += n_no > 0
        y[3] += n_no
    print("\n## By year of vote")
    print(f"{'year':<6}{'roll calls':>11}{'divided':>9}{'div%':>7}{'member votes':>14}{'nays':>7}")
    for yr in sorted(by_year):
        rc, dv, mv, ny = by_year[yr]
        print(f"{yr:<6}{rc:>11}{dv:>9}{100*dv/rc:>6.1f}%{mv:>14}{ny:>7}")

    print("\n## No votes cast, by member")
    print(f"{'member':<34}{'no':>5}{'votes':>7}{'no%':>7}")
    for m, n in dissent.most_common():
        print(f"{m[:34]:<34}{n:>5}{opportunities[m]:>7}"
              f"{100*n/max(opportunities[m],1):>6.1f}%")

    print("\n## Who votes No together (dissent dyads, count >= 2)")
    for (a, b), n in pair.most_common(30):
        if n < 2:
            break
        print(f"   {n:>3}   {a[:30]:<30} + {b[:30]}")

    print("\n## Every divided vote")
    for r, noes in sorted(divided_recs, key=lambda x: _date(x[0]["date"])):
        print(f"\n   {r['date']}  {r['tally']:>6}  {r['file_number']}  "
              f"[{r['issue']}] prime={r['prime']}")
        print(f"      {r['title'][:110]}")
        print(f"      NO: {', '.join(n.replace('Councilmember ','').replace('Council President ','CP ') for n in noes)}")


if __name__ == "__main__":
    if "--report" in sys.argv:
        def _arg(flag, default):
            return int(sys.argv[sys.argv.index(flag) + 1]) if flag in sys.argv else default
        report(use_cache="--cache" in sys.argv,
               since=_arg("--since", 0), until=_arg("--until", 9999))
    else:
        main(only_divided="--divided" in sys.argv)
