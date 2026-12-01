"""Stage 1 — harvest the Legistar result grid for every (year, type).

Searching by year ALONE is unsafe: "Number of results" maxes at 1000 in the
combo box and 2024/2025 each exceed that, so a year-only search silently
truncates. Splitting by Type keeps every result set comfortably under 1000 and
gives an exact advertised count to assert against.

Writes one JSON per (year, type) into grid/ plus a manifest recording
advertised-vs-collected for every search, so under-collection is visible.
"""
from __future__ import annotations

import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

import legistar_search as L

TYPES = ["Bill", "Resolution", "Privileged Resolution", "COMMUNICATION"]
OUT = "grid"


def main(years: list[str]):
    os.makedirs(OUT, exist_ok=True)
    manifest_path = os.path.join(OUT, "_manifest.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1500, "height": 1200}, user_agent=L.UA)

        for year in years:
            for t in TYPES:
                key = f"{year}|{t}"
                path = os.path.join(OUT, f"{year}_{t.replace(' ', '_')}.json")
                if manifest.get(key, {}).get("complete") and os.path.exists(path):
                    print(f"[skip] {key}", flush=True)
                    continue
                t0 = time.time()
                for attempt in (1, 2):
                    try:
                        rows, adv, applied = L.search(
                            page, year=year, type_=t, max_pages=40, verbose=False)
                        break
                    except Exception as e:
                        print(f"[retry {attempt}] {key}: {e!r}", flush=True)
                        rows, adv, applied = [], None, {}
                        time.sleep(10)
                for r in rows:
                    r["year"] = year
                json.dump(rows, open(path, "w"), indent=1)
                complete = (adv is not None) and (len(rows) == adv)
                manifest[key] = {"advertised": adv, "collected": len(rows),
                                 "complete": complete, "file": path,
                                 "secs": round(time.time() - t0, 1)}
                json.dump(manifest, open(manifest_path, "w"), indent=1)
                flag = "OK " if complete else "MISMATCH"
                print(f"[{flag}] {key}: advertised={adv} collected={len(rows)} "
                      f"({time.time()-t0:.0f}s)", flush=True)
        browser.close()

    total = sum(m["collected"] for m in manifest.values())
    bad = [k for k, m in manifest.items() if not m["complete"]]
    print(f"\nTOTAL rows: {total}")
    print(f"INCOMPLETE searches: {bad if bad else 'none'}")


if __name__ == "__main__":
    years = sys.argv[1:] or ["2026", "2025", "2024"]
    main(years)
