"""Zoning map amendments: find the document that carries Map A and Map B.

The bill title names the bounding streets but never the districts. The change
itself is two rendered images inside the certified copy - "Map A Existing
Zoning" and "Map B ... Zoning" - each with a legend listing the district codes
present. The legend is a picture, not text, so it has to be OCR'd.

Attachment naming on the detail page is consistent:
    Bill No. <file><version>            the bill text
    <file>, Map Set[, As Amended]       the maps on their own
    CertifiedCopy<file><version>        enacted text + maps, authoritative
Preference order is CertifiedCopy (what actually became law), then Map Set,
then the highest-numbered bill version.
"""
from __future__ import annotations
import html, json, os, re, sqlite3, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"
CACHE = "remap_cache"
os.makedirs(CACHE, exist_ok=True)
os.makedirs(f"{CACHE}/pdf", exist_ok=True)


def get(url: str, binary=False, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for i in range(tries):
        try:
            b = urllib.request.urlopen(req, timeout=120).read()
            return b if binary else b.decode("utf-8", "ignore")
        except Exception:
            if i == tries - 1: raise
            time.sleep(2 + 3 * i)


def attachments(detail_html: str):
    out = []
    for m in re.finditer(r'<a[^>]*href="(View\.ashx\?M=F[^"]*)"[^>]*>(.*?)</a>', detail_html, re.S):
        name = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        out.append((name, "https://phila.legistar.com/" + html.unescape(m.group(1))))
    return out


def pick(atts, file_number):
    """Certified copy first; then the map set; then the latest bill version."""
    cert = [a for a in atts if re.match(r"CertifiedCopy", a[0], re.I)]
    if cert: return max(cert, key=lambda a: a[0]), "certified"
    maps = [a for a in atts if re.search(r"map set", a[0], re.I)]
    if maps: return maps[-1], "mapset"
    bills = [a for a in atts if re.match(r"Bill No\.", a[0], re.I)]
    if bills: return max(bills, key=lambda a: a[0]), "billtext"
    return (atts[0] if atts else None), "fallback"


def one(row):
    fn, url = row["file_number"], row["url"]
    cpath = f"{CACHE}/{fn}.json"
    if os.path.exists(cpath):
        return json.load(open(cpath))
    rec = dict(row)
    try:
        atts = attachments(get(url))
        rec["n_attachments"] = len(atts)
        rec["attachment_names"] = [a[0] for a in atts]
        chosen, kind = pick(atts, fn)
        if not chosen:
            rec["error"] = "no attachments"
        else:
            rec["doc_name"], rec["doc_url"], rec["doc_kind"] = chosen[0], chosen[1], kind
            pdf = f"{CACHE}/pdf/{fn}.pdf"
            if not os.path.exists(pdf):
                b = get(chosen[1], binary=True)
                if b[:4] != b"%PDF":
                    rec["error"] = f"not a pdf ({b[:8]!r})"
                else:
                    open(pdf, "wb").write(b)
            rec["pdf"] = pdf if os.path.exists(pdf) else None
    except Exception as e:
        rec["error"] = repr(e)
    json.dump(rec, open(cpath, "w"))
    return rec


def main(limit=None):
    con = sqlite3.connect("philacouncil.sqlite"); con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("""
        SELECT l.file_number, l.year, l.status, l.final_action, l.title, l.url,
               s.member_id AS prime
        FROM legislation l LEFT JOIN sponsor s
          ON s.file_number = l.file_number AND s.seq = 0
        WHERE l.driver_form = 'zoning map change'
        ORDER BY l.year DESC, l.file_number""")]
    if limit: rows = rows[:limit]
    print(f"{len(rows)} zoning map amendments")
    out = []
    with ThreadPoolExecutor(6) as ex:
        for i, r in enumerate(ex.map(one, rows), 1):
            out.append(r)
            if i % 20 == 0: print(f"  {i}/{len(rows)}", flush=True)
    json.dump(out, open("remap_docs.json", "w"), indent=1)
    import collections
    print("doc kind:", collections.Counter(r.get("doc_kind", "-") for r in out))
    print("errors:", sum(1 for r in out if r.get("error")))
    for r in out:
        if r.get("error"): print("   ", r["file_number"], r["error"])


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
