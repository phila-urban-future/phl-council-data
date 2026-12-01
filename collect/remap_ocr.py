"""Read the district codes off Map A and Map B.

Each map page is a single rendered image with a "Zoning Districts" legend
listing every district shown on that map. OCR the page, keep tokens that match
the Philadelphia district vocabulary, and the before/after sets fall out:
what is in B and not A was added, what is in A and not B was removed.

The legend lists districts *present on the map*, which includes unchanged
surroundings - so the set difference is the change, not the whole set.
"""
from __future__ import annotations
import json, os, re, subprocess, sys

CACHE = "remap_cache"
os.makedirs(f"{CACHE}/png", exist_ok=True)
os.makedirs(f"{CACHE}/ocr", exist_ok=True)

# Philadelphia zoning districts, base districts only (overlays ignored for v1).
DISTRICTS = [
    "RSD-1","RSD-2","RSD-3","RSD-AR","RSA-1","RSA-2","RSA-3","RSA-4","RSA-5",
    "RTA-1","RM-1","RM-2","RM-3","RM-4","RMX-1","RMX-2","RMX-3",
    "CA-1","CA-2","CMX-1","CMX-2","CMX-2.5","CMX-3","CMX-4","CMX-5",
    "I-1","I-2","I-3","IRMX","ICMX","IP","PORT",
    "SP-ENT","SP-STA","SP-INS","SP-PO-A","SP-PO-P","SP-AIR",
]
# OCR renders the separator inconsistently: "RSD 3", "RSD-3", "RSD‑3".
PAT = re.compile(r"\b(" + "|".join(
    d.replace("-", r"[\s\-‐-―_]?").replace(".", r"\.")
    for d in sorted(DISTRICTS, key=len, reverse=True)) + r")\b", re.I)
CANON = {d.replace("-", "").upper(): d for d in DISTRICTS}


def canon(tok: str) -> str | None:
    k = re.sub(r"[\s\-‐-―_]", "", tok).upper()
    return CANON.get(k)


def page_text(pdf: str, page: int, fn: str) -> str:
    """Render one page and OCR it. Cached; the render is the slow part."""
    stem = f"{CACHE}/png/{fn}-{page}"
    txt = f"{CACHE}/ocr/{fn}-{page}.txt"
    if os.path.exists(txt):
        return open(txt, encoding="utf-8", errors="ignore").read()
    if not os.path.exists(stem + ".png"):
        subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-r", "200",
                        "-png", "-singlefile", pdf, stem], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["tesseract", stem + ".png", f"{CACHE}/ocr/{fn}-{page}", "--psm", "6"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return open(txt, encoding="utf-8", errors="ignore").read()


def find_maps(pdf: str, fn: str, maxpages=12):
    """Locate the Map A and Map B pages, and pull the districts from each."""
    n = int(re.search(rb"/Count (\d+)", subprocess.run(
        ["pdfinfo", pdf], capture_output=True).stdout or b"") .group(1)) if False else None
    info = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True).stdout
    pages = int(re.search(r"Pages:\s+(\d+)", info).group(1))
    a_page = b_page = None; texts = {}
    for p in range(1, min(pages, maxpages) + 1):
        t = page_text(pdf, p, fn)
        texts[p] = t
        low = re.sub(r"\s+", " ", t).lower()
        if a_page is None and re.search(r"map\s*[a4]\b.{0,30}zoning", low): a_page = p
        if b_page is None and re.search(r"map\s*b\b.{0,30}zoning", low): b_page = p
        if a_page and b_page: break
    def districts(p):
        if not p: return []
        seen, out = set(), []
        for m in PAT.finditer(texts[p]):
            c = canon(m.group(1))
            if c and c not in seen: seen.add(c); out.append(c)
        return sorted(out)
    return {"page_a": a_page, "page_b": b_page, "pages": pages,
            "before": districts(a_page), "after": districts(b_page)}


def main(limit=None):
    docs = json.load(open("remap_docs.json"))
    out = []
    for i, r in enumerate(docs, 1):
        if limit and i > limit: break
        rec = dict(r)
        if r.get("pdf") and os.path.exists(r["pdf"]):
            try:
                rec.update(find_maps(r["pdf"], r["file_number"]))
            except Exception as e:
                rec["ocr_error"] = repr(e)
        out.append(rec)
        print(f"{r['file_number']:<8} pages {rec.get('pages','-'):<3} "
              f"A:{rec.get('page_a','-')} B:{rec.get('page_b','-')}  "
              f"{','.join(rec.get('before',[])) or '-'}  ->  {','.join(rec.get('after',[])) or '-'}"
              f"  {rec.get('ocr_error','')}", flush=True)
    json.dump(out, open("remap_maps.json", "w"), indent=1)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
