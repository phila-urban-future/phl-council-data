"""Independent verification: re-fetch a random sample of bills from Legistar and
compare field by field against what the database says.

Everything downstream — every member count, every pass rate — rests on this
harvest. A sample that agrees is worth more than any amount of internal
consistency checking, because it tests the scrape itself rather than the code
that reads it.
"""
import sqlite3, random, re, html, urllib.request, collections, json

UA = {"User-Agent": "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"}
PREFIX = "ctl00_ContentPlaceHolder1_"
con = sqlite3.connect("philacouncil.sqlite")

def by_id(body, ctrl):
    m = re.search(rf'<(?:span|a)[^>]*id="{PREFIX}{ctrl}"[^>]*>(.*?)</(?:span|a)>', body, re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else ""

random.seed(20260919)
rows = con.execute("""SELECT file_number, url, type, status, title, prime_member_id,
                             n_sponsors, committee, final_action, year
                      FROM legislation WHERE work_kind<>'communication'""").fetchall()
sample = random.sample(rows, 25)

fields = ["status", "type", "sponsors", "n_sponsors", "committee", "title"]
agree = collections.Counter(); disagree = []

for fn, url, typ, status, title, prime, nspons, cmte, final, yr in sample:
    try:
        body = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60)\
                  .read().decode("utf-8", "ignore")
    except Exception as e:
        disagree.append((fn, "fetch", repr(e)[:60], "")); continue

    live = {
        "status":    by_id(body, "lblStatus2"),
        "type":      by_id(body, "lblType2"),
        "committee": by_id(body, "hypInControlOf2"),
        "title":     by_id(body, "lblTitle2") or by_id(body, "lblTitle"),
        "sponsors":  [s.strip() for s in by_id(body, "lblSponsors2").split(",") if s.strip()],
    }
    live["n_sponsors"] = len(live["sponsors"])
    live_prime = (live["sponsors"][0] if live["sponsors"] else "")
    live_prime_slug = re.sub(r"[^a-z0-9]+", "_",
        re.sub(r"^(council president|councilmember|council member)\s+", "",
               live_prime.lower()).strip()).strip("_")

    checks = {
        "status":     (status or "").upper() == live["status"].upper(),
        "type":       (typ or "").lower() == live["type"].lower(),
        "n_sponsors": nspons == live["n_sponsors"],
        "committee":  (cmte or "").lower() == live["committee"].lower(),
        "title":      (title or "")[:80].lower() == (live["title"] or "")[:80].lower(),
        "sponsors":   (prime or "") in (live_prime_slug, "johnson_kenyatta" if "johnson" in live_prime_slug else "",
                                        "clarke_darrell" if "clarke" in live_prime_slug else ""),
    }
    for k, ok in checks.items():
        agree[k] += 1 if ok else 0
        if not ok:
            disagree.append((fn, k, str(locals().get({"status":"status","type":"typ","n_sponsors":"nspons",
                "committee":"cmte","title":"title","sponsors":"prime"}[k]))[:60],
                str(live[k] if k != "sponsors" else live_prime_slug)[:60]))

n = len(sample)
print(f"verified {n} randomly sampled bills against live Legistar pages\n")
print(f"{'field':<14}{'agree':>7}{'of':>4}{'%':>7}")
for f in fields:
    print(f"  {f:<12}{agree[f]:>7}{n:>4}{100*agree[f]/n:>6.0f}%")
if disagree:
    print("\nDISAGREEMENTS:")
    for fn, k, mine, live in disagree:
        print(f"  {fn}  {k:<12} db={mine!r}  live={live!r}")
else:
    print("\nNo disagreements.")
json.dump([{"file": d[0], "field": d[1], "db": d[2], "live": d[3]} for d in disagree],
          open("verify_report.json", "w"), indent=1)
