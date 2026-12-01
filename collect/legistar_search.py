"""Generalized Legistar advanced-search harvester for phila.legistar.com.

Extends the proven approach originally prototyped in
`legistar_bills.py` in github.com/jongeeting/Meeting-agendas- (retired
2026-09-19; see that repo's docs/LEGISTAR_HARVEST.md for the
Telerik/Playwright gotchas, and RECONCILIATION.md in this repo for what
replaced it — the two repos were adjacent on disk when that doc was written,
not after this repo's 2026-09 relocation to the platform drive) to arbitrary
filter combinations: year, type, status, index (subject), sponsor, committee.

Everything here drives the public web UI with Playwright. The JSON API
(webapi.legistar.com) returns 403 for Philadelphia and is not used.

Hard-won rules preserved from the original:
  * The Index/Sponsor filters only exist in ADVANCED search mode.
  * "Number of results" caps the RESULT SET, not the page. The grid pages at 100.
  * The pager is NUMBERED links (.rgNumPart a), not rgPageNext. With >10 pages
    Telerik shows a page GROUP; advancing needs the group-advance control.
  * ALWAYS assert the collected count against the grid's advertised "N records".
"""

from __future__ import annotations

import html
import json
import re
import sys
import time

SEARCH_URL = "https://phila.legistar.com/Legislation.aspx"
BASE = "https://phila.legistar.com/"

CB = {
    "max": "ctl00_ContentPlaceHolder1_lstMax",
    "year": "ctl00_ContentPlaceHolder1_lstYearsAdvanced",
    "type": "ctl00_ContentPlaceHolder1_lstType",
    "status": "ctl00_ContentPlaceHolder1_lstStatus",
    "index": "ctl00_ContentPlaceHolder1_lstIndexedUnder",
    "sponsor": "ctl00_ContentPlaceHolder1_lstSponsoredBy",
    "committee": "ctl00_ContentPlaceHolder1_lstInControlOf",
}

ROW_RE = re.compile(r"<tr[^>]*(?:rgRow|rgAltRow)[^>]*>(.*?)</tr>", re.S)
CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
DETAIL_RE = re.compile(r'href="(LegislationDetail\.aspx[^"]+)"')


def _text(cell: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cell))).strip()


def expected_count(content: str) -> int | None:
    m = re.search(r"([\d,]+)\s+records?", content)
    return int(m.group(1).replace(",", "")) if m else None


def parse_rows(content: str) -> list[dict]:
    out = []
    for row in ROW_RE.findall(content):
        cells = [_text(c) for c in CELL_RE.findall(row)]
        if not cells or not cells[0]:
            continue
        m = DETAIL_RE.search(row)
        out.append({
            "file_number": cells[0],
            "type": cells[1] if len(cells) > 1 else "",
            "status": cells[2] if len(cells) > 2 else "",
            "file_created": cells[3] if len(cells) > 3 else "",
            "final_action": cells[4] if len(cells) > 4 else "",
            "title": cells[5] if len(cells) > 5 else "",
            "url": BASE + html.unescape(m.group(1)) if m else None,
        })
    return out


def _pick(page, base_id: str, label: str, settle: int = 1800) -> bool:
    """Choose a value in a Telerik RadComboBox by its visible label."""
    page.click(f"#{base_id}_Arrow")
    page.wait_for_timeout(900)
    target = label.strip().lower()
    for li in page.query_selector_all(f"#{base_id}_DropDown li"):
        if li.inner_text().strip().lower() == target:
            li.click()
            page.wait_for_timeout(settle)
            return True
    page.keyboard.press("Escape")
    return False


def open_advanced(page):
    page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(3500)
    page.click("#ctl00_ContentPlaceHolder1_btnSwitch")
    page.wait_for_timeout(3500)


def _click_page(page, n: int) -> bool:
    """Click numbered page n, advancing the pager group if needed."""
    for _ in range(4):
        links = page.query_selector_all(".rgNumPart a")
        labels = [a.inner_text().strip() for a in links]
        for a, lab in zip(links, labels):
            if lab == str(n):
                a.click()
                page.wait_for_timeout(5000)
                return True
        # n isn't in this group. Advance the group via "..." / next-group arrow.
        nums = [int(x) for x in labels if x.isdigit()]
        if not nums or n <= max(nums):
            return False
        advanced = False
        for sel in (".rgPageNext", "a.rgPageNext", ".rgNumPart a.rgAdvancePart"):
            el = page.query_selector(sel)
            if el:
                el.click()
                page.wait_for_timeout(5000)
                advanced = True
                break
        if not advanced:
            # Fall back to clicking the highest visible number to roll forward.
            for a, lab in zip(links, labels):
                if lab == str(max(nums)):
                    a.click()
                    page.wait_for_timeout(5000)
                    advanced = True
                    break
        if not advanced:
            return False
    return False


def search(page, *, year=None, type_=None, status=None, index=None,
           sponsor=None, committee=None, max_pages=60, verbose=True):
    """Run one advanced search; return (rows, advertised_count, filters_applied)."""
    open_advanced(page)
    applied = {}
    _pick(page, CB["max"], "1000")
    for key, val in (("year", year), ("type", type_), ("status", status),
                     ("index", index), ("sponsor", sponsor),
                     ("committee", committee)):
        if val is None:
            continue
        ok = _pick(page, CB[key], val)
        applied[key] = val if ok else f"!!NOT_OFFERED:{val}"
        if not ok:
            print(f"  [warn] {key}={val!r} not offered", file=sys.stderr)

    page.click("#visibleSearchButton")
    page.wait_for_timeout(9000)
    try:
        page.wait_for_selector("tr.rgRow, tr.rgAltRow", timeout=90000)
    except Exception:
        content = page.content()
        return [], expected_count(content) or 0, applied

    seen, rows = set(), []

    def collect():
        for r in parse_rows(page.content()):
            if r["file_number"] not in seen:
                seen.add(r["file_number"])
                rows.append(r)

    collect()
    advertised = expected_count(page.content())
    for n in range(2, max_pages + 2):
        if advertised and len(rows) >= advertised:
            break
        if not _click_page(page, n):
            break
        before = len(seen)
        collect()
        if len(seen) == before:
            break
        if verbose:
            print(f"    page {n}: {len(rows)}/{advertised}", file=sys.stderr)

    if advertised and advertised != len(rows):
        print(f"  [WARN] grid advertises {advertised} records, collected {len(rows)} "
              f"({applied})", file=sys.stderr)
    return rows, advertised, applied


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--year")
    ap.add_argument("--type")
    ap.add_argument("--status")
    ap.add_argument("--index")
    ap.add_argument("--sponsor")
    ap.add_argument("--out")
    a = ap.parse_args()
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1500, "height": 1200})
        rows, adv, applied = search(pg, year=a.year, type_=a.type,
                                    status=a.status, index=a.index,
                                    sponsor=a.sponsor)
        print(f"advertised={adv} collected={len(rows)} filters={applied}")
        if a.out:
            json.dump(rows, open(a.out, "w"), indent=1)
        b.close()
