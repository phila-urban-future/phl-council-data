"""Stage 2 — fetch each bill's detail page for sponsors + index tags.

The grid gives file number, type, status, dates and title. It does NOT give
sponsors or index tags, which is where the accountability signal lives.

Detail pages are reachable over plain HTTP once you have the GUID from the grid
link (ID alone returns 19 bytes) — no browser needed, ~0.4s each, so the whole
corpus is a matter of minutes with modest concurrency.

Sponsors are returned in Legistar's own order. The FIRST name is the prime
sponsor; the rest are co-sponsors. That distinction matters: Legistar's
"Sponsored By" search filter matches co-sponsors too, so filtering by it
overcounts a member's record several-fold.

Resumable: appends JSONL keyed by file number and skips anything already done.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

OUT = "details.jsonl"
BASE_H = "https://phila.legistar.com/"
UA = "Mozilla/5.0 (compatible; CPUF-legislative-tracker/1.0)"
LOCK = threading.Lock()

# Stamped on every details.jsonl record. main() resumes only over records with
# THIS version and refetches the rest, so a parser fix reaches a local
# details.jsonl instead of being skipped as "already fetched". Bump it whenever
# a change alters what a record holds. 2 = history_url read per row (2026-11-09).
PARSER_VERSION = 2

# Match on ASP.NET control IDs, not on visible labels. The value spans sit in a
# separate <td> from their label, so a "Label:</td><td>(...)" pattern matches
# nothing — it silently returned empty sponsors for the entire corpus on the
# first pass. The IDs are stable and unambiguous.
PREFIX = "ctl00_ContentPlaceHolder1_"


def _by_id(body: str, ctrl: str) -> str:
    m = re.search(rf'<(?:span|a)[^>]*id="{PREFIX}{ctrl}"[^>]*>(.*?)</(?:span|a)>',
                  body, re.S)
    return _clean(m.group(1)) if m else ""


CONTROLS = {
    "sponsors": "lblSponsors2",
    "indexes": "lblIndexes2",
    "code_sections": "lblCode2",
    "in_control": "hypInControlOf2",
    "final_action": "lblPassed2",
    "on_agenda": "lblOnAgenda2",
    "status": "lblStatus2",
    "type": "lblType2",
}


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _labelled(text: str, label: str) -> str:
    """Pull a labelled field out of the flattened detail-page text."""
    m = re.search(rf"{label}:\s*(.*?)(?:\s{{2,}}|\n)", text)
    return m.group(1).strip() if m else ""


def fetch_one(row: dict) -> dict | None:
    url = row.get("url")
    if not url:
        return None
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            body = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
            break
        except Exception:
            if attempt == 2:
                return {"file_number": row["file_number"], "url": url, "error": True,
                        "parser": PARSER_VERSION}
            time.sleep(2 + attempt * 3)

    return parse_detail(body, row["file_number"], url)


# The row's "Action details" anchor tag (its attributes only), found by control
# ID like every other field here, and the HistoryDetail link inside it.
DETAILS_CTL_RE = re.compile(rf'<a\b[^>]*\bid="{PREFIX}gridLegislation_[^"]*_hypDetails"[^>]*>')
HISTORY_LINK_RE = re.compile(r"HistoryDetail\.aspx[^\"'<>\s]+")


def parse_history(body: str) -> list[dict]:
    """The history table, one dict per action row, in Legistar's page order.

    Committee rows carry NO result/tally in Philadelphia's instance — committee
    votes are not published here. Council roll calls are, behind each row's
    "Action details" control (id ending _hypDetails), whose HTML-escaped
    radopen('HistoryDetail.aspx?...') onclick holds the link.

    Each row's link is read from that row's own _hypDetails control. Not every
    row has one, and history_url is then blank. Some are drafts: a meeting whose
    minutes aren't finalized (e.g. a committee hearing listed the day it
    happens) shows a grey "Not available". Most are permanent, though: about
    10,800 linkless rows across 2019-2026 in a 2026-11-09 refetch, nearly all
    with a blank action. Collecting every link on the page and zipping them
    onto rows by position — what this did until 2026-11-09 — handed each later
    row the link of the row before it and left the last row blank.
    """
    history = []
    for hr in re.findall(r"<tr[^>]*(?:rgRow|rgAltRow)[^>]*>(.*?)</tr>", body, re.S):
        cells = [_clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", hr, re.S)]
        if len(cells) < 4 or not re.match(r"\d+/\d+/\d{4}", cells[0] or ""):
            continue
        ctl = DETAILS_CTL_RE.search(hr)
        link = ctl and HISTORY_LINK_RE.search(html.unescape(ctl.group(0)))
        history.append({
            "date": cells[0],
            "ver": cells[1],
            "body": cells[2],
            "action": cells[3],
            "result": cells[4] if len(cells) > 4 else "",
            "tally": cells[5] if len(cells) > 5 else "",
            "history_url": BASE_H + link.group(0) if link else "",
        })
    return history


def parse_detail(body: str, file_number: str, url: str) -> dict:
    """Parse one LegislationDetail.aspx page into a details.jsonl record."""
    rec = {"file_number": file_number, "url": url, "parser": PARSER_VERSION}
    raw = {k: _by_id(body, c) for k, c in CONTROLS.items()}

    # Sponsors are a comma-separated list in Legistar's own order: the FIRST
    # name is the prime sponsor.
    rec["sponsors"] = [s.strip() for s in raw["sponsors"].split(",") if s.strip()]
    # Index terms are also comma-joined. A handful of terms contain a comma of
    # their own ("PARKING REGULATIONS (TRUCKS)" does not, but e.g. "ALLEYS,
    # DRIVEWAYS, AND RETAINING WALLS" does), so split on commas and then
    # re-join any fragment that does not match a known term at analysis time.
    rec["indexes_raw"] = raw["indexes"]
    rec["indexes"] = [s.strip() for s in raw["indexes"].split(",") if s.strip()]
    rec["code_sections"] = raw["code_sections"]
    rec["in_control"] = raw["in_control"]
    rec["final_action"] = raw["final_action"]
    rec["on_agenda"] = raw["on_agenda"]

    history = parse_history(body)
    rec["history"] = history
    rec["n_actions"] = len(history)
    tallies = [h["tally"] for h in history if re.match(r"^\d+:\d+$", h["tally"] or "")]
    rec["tallies"] = tallies
    rec["divided"] = any(int(t.split(":")[1]) > 0 for t in tallies)
    rec["prime_sponsor"] = rec["sponsors"][0] if rec["sponsors"] else ""
    rec["cosponsors"] = rec["sponsors"][1:] if len(rec["sponsors"]) > 1 else []
    rec["n_sponsors"] = len(rec["sponsors"])
    return rec


# ---------------------------------------------------------------------------
# Optional stage: exhibit maps for zoning-map bills.
#
# Folded in from Meeting-agendas/legistar_bills.py (retired 2026-09-19; see
# RECONCILIATION.md). Zoning-map bills carry their exhibit maps INLINE as
# base64 PNGs, normally a before/after pair with the subject parcel outlined —
# e.g. bill 260342 embeds two 1023x767 images showing a Germantown parcel
# going from RSA-2 to SP-CIV. That is the substance of a rezoning and is not
# reproduced by anything else in this pipeline. Deliberately NOT fetched by
# fetch_one() above: these pages run 6MB+ because the maps are inlined.
#
# NOT WIRED INTO THE PIPELINE (found by /code-review, 2026-09-19 evening —
# genuinely dead code today, not a documentation nit): the intended call
# discipline is "only for work_kind='zoning_map' bills, only on first sight or
# status change," but that classification doesn't exist until build_db.py
# (Stage 6) runs — four stages after harvest_details.py (Stage 2), where this
# function lives. No stage in .github/workflows/harvest.yml calls it. Wiring
# it in for real needs a stage AFTER build_db.py that reads work_kind='zoning_
# map' + first_seen==today-or-status-changed from the just-built store, then
# calls this function per matching bill and commits the saved map files
# somewhere — a real addition, not a one-line fix, so it's left as a utility
# function for that future stage rather than built here.
# ---------------------------------------------------------------------------

DATA_IMG_RE = re.compile(r'src="data:image/(png|jpe?g);base64,([A-Za-z0-9+/=]+)"')


def fetch_maps(file_number: str, url: str, save_to: str) -> list[str]:
    """Download a bill's inline exhibit maps to `save_to`. Returns saved paths."""
    import base64

    req = urllib.request.Request(url, headers={"User-Agent": UA})
    body = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")

    os.makedirs(save_to, exist_ok=True)
    paths = []
    for i, (fmt, b64) in enumerate(DATA_IMG_RE.findall(body)):
        ext = "png" if fmt == "png" else "jpg"
        path = os.path.join(save_to, f"{file_number}_map_{i}.{ext}")
        with open(path, "wb") as fh:
            fh.write(base64.b64decode(b64))
        paths.append(path)
    return paths


def main(grid_dir="grid", workers=8):
    rows, seen_files = [], set()
    for fn in sorted(os.listdir(grid_dir)):
        if fn.startswith("_") or not fn.endswith(".json"):
            continue
        for r in json.load(open(os.path.join(grid_dir, fn))):
            if r["file_number"] not in seen_files:
                seen_files.add(r["file_number"])
                rows.append(r)

    # Resume only over records the current parser wrote. An older record is
    # refetched and the new one appended; build_db.py keeps the last record per
    # file_number, so the new one wins.
    done, stale = set(), set()
    if os.path.exists(OUT):
        for line in open(OUT):
            try:
                rec = json.loads(line)
            except Exception:
                continue
            (done if rec.get("parser") == PARSER_VERSION else stale).add(rec["file_number"])
    stale -= done
    todo = [r for r in rows if r["file_number"] not in done]
    print(f"{len(rows)} grid rows, {len(done)} already fetched, "
          f"{len(stale)} from an older parser to refetch, {len(todo)} to go", flush=True)

    fh = open(OUT, "a")
    n = [0]
    t0 = time.time()

    def work(r):
        rec = fetch_one(r)
        if rec is None:
            return
        with LOCK:
            fh.write(json.dumps(rec) + "\n")
            n[0] += 1
            if n[0] % 100 == 0:
                rate = n[0] / (time.time() - t0)
                print(f"  {n[0]}/{len(todo)}  {rate:.1f}/s  "
                      f"eta {(len(todo)-n[0])/max(rate,.01)/60:.1f}min", flush=True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, todo))

    # One slower pass over the pages that still failed: a timeout under eight
    # parallel fetches often loads fine alone. A success appended later wins
    # (build_db.py keeps the last record per file_number); a page that still
    # fails stays an {"error": true} record, and build_db.py skips that bill.
    failed = [r for r in todo if r.get("url")]
    with LOCK:
        fh.flush()
    errs = set()
    for line in open(OUT):
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("error"):
            errs.add(rec["file_number"])
        else:
            errs.discard(rec["file_number"])
    failed = [r for r in failed if r["file_number"] in errs]
    if failed:
        print(f"retrying {len(failed)} failed page(s) one at a time", flush=True)
        for r in failed:
            time.sleep(5)
            work(r)
    fh.close()
    print(f"done: {n[0]} fetched in {(time.time()-t0)/60:.1f} min", flush=True)


if __name__ == "__main__":
    main(workers=int(sys.argv[1]) if len(sys.argv) > 1 else 8)
