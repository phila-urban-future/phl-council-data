"""Enumerate Philadelphia City Council COMMITTEE hearing transcripts.

Why this exists: Legistar publishes no committee roll calls — committee rows in
a bill's action history carry no result and no tally. The only record of what
happened in committee is the hearing transcript, and those live on
transcriptroom.org, not in Legistar.

This is a DISCOVERY layer, not an ingestion pipeline. It produces a manifest of
every committee hearing transcript with its stable download URL, so an existing
transcript ingestion system can consume it. It deliberately does not download,
OCR, chunk or index anything.

Mechanics: the search is a plain GET form — no viewstate, no CSRF token, no
browser required — but the server only honours it when EVERY form field is
present, including the unselected placeholders ("-- Month --", "-- Day --") and
an empty searchTxt. Omit any one of them and it silently returns the unfiltered
landing page with no results, which reads as "this committee has no transcripts"
rather than as an error.
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone

BASE = "https://www.transcriptroom.org/tr/CAF/TranscriptsWithOutLogin"
SERVICE = "Transcript Room - Committee Hearings"
UA = "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"

# Committee IDs from the site's own dropdown (all 35 as of 2026-10-29). Its
# committee names are short labels, not Legistar's full committee strings —
# `legistar_committee` is the current Legistar body name, a label rather than a
# strict join key: bodies were renamed over the years and joint hearings carry
# their own body string, so committee_votes.py joins on date plus a keyword.
COMMITTEES = {
    "5533079": ("Rules", "Committee on Rules"),
    "1486981": ("Housing", "Committee on Housing, Neighborhood Development and The Homeless"),
    "1064186": ("Licenses and Inspections", "Committee on Licenses and Inspections"),
    "9785440": ("Streets and Services", "Committee on Streets and Services"),
    "2012771": ("Transportation", "Committee on Transportation and Public Utilities"),
    "7779859": ("Public Property", "Committee on Public Property and Public Works"),
    "9769260": ("Commerce", "Committee on Commerce & Economic Development"),
    "1832664": ("The Environment", "Committee on the Environment"),
    "1435284": ("Finance", "Committee on Finance"),
    "7296461": ("Whole Council", "Committee of the Whole"),
    "4503348": ("Appropriations", "Committee on Appropriations"),
    "6223999": ("Child Separation", "Special Committee on Child Separation In Philadelphia"),
    "2426369": ("Children and Youth", "Committee on Children and Youth"),
    "9569165": ("Criminal Justice Reform", "Special Committee on Criminal Justice Reform"),
    "3009534": ("Demolition", "Special Investigating Committee on Demolition Practices in the City of Philadelphia"),
    "8254439": ("Education", "Committee on Education"),
    "9890231": ("Energy Opportunities", "Special Committee on Energy Opportunities for Philadelphia"),
    "4022261": ("Fiscal Stability", "Committee on Fiscal Stability and Intergovernmental Cooperation"),
    "5186517": ("Global Opportunities", "Committee on Global Opportunities & Creative/Innovative Economy"),
    "9701336": ("Gun Violence Prevention", "Special Committee on Gun Violence Prevention"),
    "6274081": ("Intergenerational Affairs", "Committee on Intergenerational Affairs & Aging"),
    "6660975": ("Labor and Civil Service", "Committee on Labor and Civil Service"),
    "2747678": ("Law and Government", "Committee on Law and Government"),
    "1319612": ("Legislative Oversight", "Committee on Legislative Oversight"),
    "7080842": ("Parks and Recreation", "Committee on Parks, Recreation and Cultural Affairs"),
    "525037": ("People With Disabilities", "Committee on People with Disabilities and Special Needs"),
    "1690486": ("Poverty Reduction", "Special Committee on Poverty Reduction and Prevention"),
    "6976158": ("Public Health", "Committee on Public Health and Human Services"),
    "3251367": ("Public Safety", "Committee on Public Safety"),
    "9301943": ("Regulatory Reform", "Special Committee on Regulatory Review and Reform"),
    "2933288": ("Special Committee on DEI", "Special Committee on DEI"),
    "6509443": ("Special Committee on Kensington", "Special Committee on Kensington"),
    "6330676": ("Tax Reform Commission", "Tax Reform Commission"),
    "3935922": ("Technology", "Committee on Technology and Information Services"),
    "5406180": ("Veterans Advisory Committee", "Veterans Advisory Committee"),
}

ROW_RE = re.compile(
    r"<tr[^>]*>(?:(?!</tr>).)*?"
    r"href=\"(/tr/CAF/DownloadFile/(\d+)\?docType=(\d+)&FileName=([^\"]+))\"",
    re.S)


def fetch(cat: str, year: str, page: int = 1) -> str:
    params = urllib.parse.urlencode({
        "serviceName": SERVICE,
        "selectedCategoryApID": cat,
        "month": "-- Month --",   # every field must be present, placeholders included
        "date": "-- Day --",
        "year": year,
        "searchTxt": "",
        "page": page,
    })
    req = urllib.request.Request(f"{BASE}?{params}", headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            return urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
        except Exception:
            if attempt == 2:
                raise
            time.sleep(3 + attempt * 4)


def parse(body: str, cat: str, year: str) -> tuple[list[dict], int | None]:
    u = html.unescape(body)
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", u))
    m = re.search(r"Transcripts:\s*(\d+)", flat)
    advertised = int(m.group(1)) if m else None

    # Rows render as: <td>Committee</td><td>MM/DD/YYYY</td><td>Preview</td><td>Download</td>
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", u, re.S):
        link = re.search(r'href="(/tr/CAF/DownloadFile/(\d+)\?docType=(\d+)&FileName=([^"]+))', tr)
        if not link:
            continue
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        date = next((c for c in cells if re.match(r"^\d{2}/\d{2}/\d{4}$", c)), "")
        label, legistar = COMMITTEES[cat]
        rows.append({
            "committee": label,
            "legistar_committee": legistar,
            "committee_id": cat,
            "hearing_date": date,
            "year": year,
            "transcript_id": link.group(2),
            "doc_type": link.group(3),
            "file_name": urllib.parse.unquote(link.group(4)),
            "url": "https://www.transcriptroom.org" + html.unescape(link.group(1)),
        })
    return rows, advertised


FIRST_SEEN_FIELDS = ["transcript_key", "first_seen_utc", "baseline"]


def stamp_first_seen(rows, sidecar_path, prior_manifest_path=None, now=None):
    """Record WHEN each transcript first appeared in the listing, once, forever.

    The listing carries the hearing date and nothing about when a transcript was
    posted, so without this the lag between a hearing and its transcript cannot
    be measured: the manifest is rewritten wholesale on every run and git holds
    one commit of it. The sidecar is append-only. A key already in it keeps its
    original stamp, whatever later runs see, and a key that later drops out of
    the listing stays in it.

    BASELINE. The first run after this existed finds transcripts that were
    listed long before anyone was watching. Stamping them "now" would make a
    2019 hearing look posted in 2026, so a key already present in the prior
    manifest is recorded with baseline=1 and NO timestamp: unknown, not today.
    Lag analyses must use only baseline=0 rows. (Same convention as the
    `baseline` column in events.csv.)

    The stamp is the first run that SAW a transcript, so it is an upper bound on
    posting time: the true lag is at most this far behind, and as coarse as the
    interval between runs. Returns (all_stamps, newly_stamped_keys).
    """
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen, first_run = {}, True
    try:
        with open(sidecar_path, newline="") as fh:
            for r in csv.DictReader(fh):
                seen[r["transcript_key"]] = r
        first_run = False
    except FileNotFoundError:
        pass
    prior = set()
    if first_run and prior_manifest_path:
        try:
            with open(prior_manifest_path, newline="") as fh:
                prior = {f"{r['transcript_id']}-{r['doc_type']}" for r in csv.DictReader(fh)}
        except FileNotFoundError:
            pass
    new = []
    for r in rows:
        key = f"{r['transcript_id']}-{r['doc_type']}"
        if key in seen:
            continue
        base = key in prior
        seen[key] = {"transcript_key": key, "first_seen_utc": "" if base else now,
                     "baseline": "1" if base else "0"}
        new.append(key)
    tmp = sidecar_path + ".part"
    with open(tmp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIRST_SEEN_FIELDS)
        w.writeheader()
        w.writerows(sorted(seen.values(), key=lambda s: s["transcript_key"]))
    import os
    os.replace(tmp, sidecar_path)
    return seen, new


def main(years, committees=None, out_dir="."):
    """Resumable: each (committee, year) page result is cached to cache/.

    transcriptroom.org drops connections intermittently, so a single long run
    is not reliable. Cached pairs are skipped on re-run, EXCEPT the current
    calendar year (override: TRANSCRIPTS_REFRESH_YEARS, space-separated): a
    cached page for a year still in progress would hide every transcript posted
    after the page was first fetched, and first-seen stamps depend on seeing them.
    """
    import os
    cache = os.path.join(out_dir, "tr_cache")
    os.makedirs(cache, exist_ok=True)
    refresh = set(os.environ.get("TRANSCRIPTS_REFRESH_YEARS", str(date.today().year)).split())
    cats = committees or list(COMMITTEES)
    out, problems = [], []
    for cat in cats:
        label = COMMITTEES[cat][0]
        total = 0
        for year in years:
            cpath = os.path.join(cache, f"{cat}_{year}.json")
            if os.path.exists(cpath) and str(year) not in refresh:
                cached = json.load(open(cpath))
                rows, advertised = cached["rows"], cached["advertised"]
            else:
                try:
                    body = fetch(cat, year)
                except Exception as e:
                    problems.append(f"{label} {year}: FETCH FAILED {e!r}")
                    print(f"  [fail] {label} {year}: {e!r}", flush=True)
                    continue
                rows, advertised = parse(body, cat, year)
                # The results table pages at 15 rows via a plain &page=N link.
                # Committees with fewer than 15 hearings a year never reveal
                # this, so it reads as complete until a busy committee shows up:
                # Committee of the Whole advertised 29 for 2024 and handed back
                # 15. Keep pulling pages until the count matches what the page
                # itself claims.
                page_no = 1
                while advertised is not None and len(rows) < advertised and page_no < 25:
                    page_no += 1
                    try:
                        more, _ = parse(fetch(cat, year, page_no), cat, year)
                    except Exception as e:
                        problems.append(f"{label} {year} page {page_no}: {e!r}")
                        break
                    seen = {r["transcript_id"] for r in rows}
                    new = [r for r in more if r["transcript_id"] not in seen]
                    if not new:
                        break
                    rows.extend(new)
                    time.sleep(0.4)
                json.dump({"rows": rows, "advertised": advertised}, open(cpath, "w"))
            # Same discipline as the Legistar harvest: assert what we collected
            # against what the page says it has, rather than trusting the parse.
            if advertised is not None and advertised != len(rows):
                problems.append(f"{label} {year}: page says {advertised}, parsed {len(rows)}")
            out.extend(rows)
            total += len(rows)
            time.sleep(0.4)
        print(f"{label:<28} {total:>4} transcripts {years[0]}-{years[-1]}", flush=True)

    out.sort(key=lambda r: (r["committee"], r["hearing_date"]))
    # Stamp BEFORE the manifest is overwritten: on the first run the old manifest
    # is how already-listed transcripts are told apart from genuinely new ones.
    _, new_keys = stamp_first_seen(out, os.path.join(out_dir, "transcripts_first_seen.csv"),
                                   os.path.join(out_dir, "transcripts_manifest.csv"))
    print(f"\nnewly seen this run: {len(new_keys)}" + (f"  {', '.join(new_keys[:8])}" if new_keys else ""))
    with open(os.path.join(out_dir, "transcripts_manifest.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    with open(os.path.join(out_dir, "transcripts_manifest.jsonl"), "w") as fh:
        for r in out:
            fh.write(json.dumps(r) + "\n")

    print(f"\nTOTAL: {len(out)} transcripts")
    print(f"Distinct hearing dates: {len({(r['committee'], r['hearing_date']) for r in out})}")
    if problems:
        print("\nCOUNT MISMATCHES:")
        for p in problems:
            print("  " + p)
    else:
        print("All per-committee-year counts matched the page's own total.")


if __name__ == "__main__":
    import os
    # TRANSCRIPTS_DIR keeps the cache and manifest on the drive, not in the repo.
    yrs = sys.argv[1:] or [str(y) for y in range(2019, 2027)]
    main(yrs, out_dir=os.environ.get("TRANSCRIPTS_DIR", "."))
