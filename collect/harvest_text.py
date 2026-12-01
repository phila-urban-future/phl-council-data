"""Stage 7 — enacted bill text, with the amendment markup kept.

The grid and detail pages say WHICH bills amended the Code. The code-JSON
refresh needs WHAT they changed. Legistar renders each bill's full text at
`LegislationDetail.aspx?...&FullText=1` (plain HTTP, no token; the JSON API
403s for Philadelphia), and Philadelphia's drafting convention survives in that
HTML:

  * additions are italic spans (`font-style:italic`)  -> written as {+added+}
  * deletions are [bracketed] in the text itself     -> kept as [deleted]

A plain-text strip loses the italics, i.e. loses which words are new. So the
markup text is the product, and the raw HTML is never kept (it is re-fetchable).

The full-text page shows the LATEST version (the version dropdown's selected
option), which for an ENACTED bill is the passed text. The captured version and
the version count are recorded, and so is whether a CertifiedCopy PDF is
attached, so a bill whose web text and certified copy might differ is visible
rather than assumed away.

Output: one committed JSON per bill in data/bill_text/<file_number>.json.
Enacted text does not change, so the cache is append-only: CI (stateless, see
the workflow) only fetches bills that have no file yet. --refresh refetches.

    python harvest_text.py                 # every ENACTED bill without a file
    python harvest_text.py --titles 14     # only bills amending Title 14
    python harvest_text.py --titles 14 4 15 --limit 20
    python harvest_text.py --files 240058 210474-AA --refresh
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

OUT_DIR = Path("data/bill_text")
LEGISLATION = Path("data/processed/legislation.csv")
CODE_SECTIONS = Path("data/processed/code_sections.csv")
BASE = "https://phila.legistar.com/"
UA = "Mozilla/5.0 (compatible; CPUF-legislative-tracker/1.0)"
PREFIX = "ctl00_ContentPlaceHolder1_"
LOCK = threading.Lock()

_BLOCK_TAGS = {"p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4"}


def full_text_url(detail_url: str) -> str:
    """Detail URL from the grid -> the same page with the full text expanded."""
    base = re.sub(r"&(Options|Search|FullText)=[^&]*", "", detail_url)
    return base + "&FullText=1"


class _TextParser(HTMLParser):
    """Walk the divText subtree, emitting text with italic runs marked.

    Only the subtree under id=...divText is read. Italic = an <i>/<em> tag or a
    style containing font-style:italic on any open element. Strikethrough is
    counted (Philadelphia does not use it, but if it ever appears the count says
    so rather than the text silently losing a deletion).
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0  # >0 while inside divText
        self.stack: list[tuple[str, bool, bool]] = []  # (tag, italic, strike)
        self.chunks: list[tuple[str, bool]] = []
        self.counts = {"italic_runs": 0, "strike_runs": 0}

    @staticmethod
    def _style_flags(tag: str, attrs: dict) -> tuple[bool, bool]:
        style = (attrs.get("style") or "").replace(" ", "").lower()
        italic = tag in ("i", "em") or "font-style:italic" in style
        strike = tag in ("s", "strike", "del") or "line-through" in style
        return italic, strike

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.depth == 0:
            if a.get("id") == f"{PREFIX}divText":
                self.depth = 1
                self.stack.append((tag, False, False))
            return
        if tag in _BLOCK_TAGS:
            self.chunks.append(("\n", False))
        if tag in ("br",):  # void
            return
        italic, strike = self._style_flags(tag, a)
        if italic:
            self.counts["italic_runs"] += 1
        if strike:
            self.counts["strike_runs"] += 1
        parent_i = self.stack[-1][1] if self.stack else False
        parent_s = self.stack[-1][2] if self.stack else False
        self.stack.append((tag, italic or parent_i, strike or parent_s))
        self.depth += 1

    def handle_endtag(self, tag):
        if self.depth == 0 or tag == "br":
            return
        # Pop to the matching tag (HTML from Legistar is not always balanced).
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                popped = len(self.stack) - i
                del self.stack[i:]
                self.depth -= popped
                break
        if tag in _BLOCK_TAGS:
            self.chunks.append(("\n", False))
        if self.depth <= 0:
            self.depth = 0
            self.stack.clear()

    def handle_data(self, data):
        if self.depth == 0:
            return
        italic = self.stack[-1][1] if self.stack else False
        strike = self.stack[-1][2] if self.stack else False
        if strike:
            data = f"[-{data}-]"
        self.chunks.append((data, italic))


def to_markup(chunks: list[tuple[str, bool]]) -> str:
    """Merge adjacent italic chunks into one {+...+} run; whitespace stays outside."""
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if not run:
            return
        s = "".join(run)
        lead = s[: len(s) - len(s.lstrip())]
        trail = s[len(s.rstrip()):]
        core = s.strip()
        out.append(f"{lead}{{+{core}+}}{trail}" if core else s)
        run.clear()

    # A whitespace-only non-italic chunk between two italic chunks belongs to the run
    # (otherwise "{+a+} {+b+}" splits one addition in two).
    merged: list[tuple[str, bool]] = []
    for i, (text, italic) in enumerate(chunks):
        if (not italic and text.strip() == "" and "\n" not in text and merged and merged[-1][1]
                and i + 1 < len(chunks) and chunks[i + 1][1]):
            italic = True
        merged.append((text, italic))
    for text, italic in merged:
        if italic and text != "\n":
            run.append(text)
        elif italic:  # line break inside an italic run: close and reopen
            flush()
            out.append(text)
        else:
            flush()
            out.append(text)
    flush()
    s = "".join(out).replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


# Pasted hyperlinks to the code library ("14-705(1) <https://codelibrary...>")
# are the only underlined text in the corpus (checked 2026-10-03): noise, not markup.
_LINK_RE = re.compile(r"\s*<https?://[^>\s]+>")
# A section heading the bill reprints, at the start of a line. Seen forms:
# "§ 14-702.", "§ 14-701 Dimensional", "Section 14-516.", "? 14-202." (the §
# arrives as "?" in some of Legistar's stored text), a bare "14-601. Use
# Categories", and a whole section deleted or added: "[§ 14-1009. ..." /
# "{+§ 14-546. ...". Repeal-only bills reprint no section and stay empty.
_HEADING_RE = re.compile(
    r"^(?:\{\+|\[)?(?:(?:§|\?|Section)\s*(\d{1,2}-\d{3,4}[A-Z]?)\b"
    r"|(\d{1,2}-\d{3,4}[A-Z]?)\.\s+[A-Z])", re.M)


# Title 4 (building, fire, plumbing, property maintenance...) numbers sections by
# subcode letter, IBC style: "SECTION B-903 ...", "§ P-1.1 ...", "Section B-1.1",
# or a bare "F-703.1 Maintenance." line. Indexed at the section level
# (B-903, P-306, F-703, PM-302) so it joins like Title 14's "14-702".
# Only the subcodes the bills themselves name ("Subcode “PM”"), and only in a
# bill that mentions Title 4 or a Subcode: otherwise zoning district names at
# the start of a table line (RM-2, C-1, I-3) read as sections.
_T4_SUBCODES = ("A", "B", "EB", "EC", "F", "G", "M", "PC", "PM", "P", "R")
_T4_BILL_RE = re.compile(r"\bTitle 4\b|\bSubcode\b")


def _t4_heading_re(subcodes: tuple[str, ...]) -> re.Pattern:
    """Section headings for the given Title 4 subcodes."""
    alt = "|".join(sorted(subcodes, key=len, reverse=True))
    # Prefixed form ("SECTION B-903", "§ P-1.1") as is; a bare form ("F-703.1
    # Maintenance.") must be followed by a capitalized title word on the same line,
    # since a lone "R-600" table cell is a refrigerant, not a Subcode R section.
    sec = rf"((?:{alt})-\d+[A-Z]?)(?:\.\d+)*\b"
    return re.compile(
        rf"^(?:\{{\+|\[)?(?:(?:SECTION|Section|§)\s+{sec}(?=\s|$|:)|{sec}\s+[A-Z][a-z])",
        re.M)


_T4_HEADING_RE = _t4_heading_re(_T4_SUBCODES)


def describe(markup: str) -> dict:
    """Sections and markup counts for a bill's markup text (web page or PDF)."""
    # Amended = section headings the bill reprints (Philadelphia bills restate
    # each section they change, with "* * *" for untouched parts). Cited =
    # sections only named in prose ("Section 21-1605"); kept apart so a
    # cross-reference is never read as an amendment.
    # A bare "14-600." is the chapter heading, not a section.
    t4: set[str] = set()
    if _T4_BILL_RE.search(markup):
        # All subcodes, not just the ones the bill names: bills amend Subcode A
        # sections without ever writing 'Subcode "A"' (210389, 220384). The
        # title-word rule for bare headings is what keeps table cells out.
        t4 = {x or y for x, y in _T4_HEADING_RE.findall(markup)}
    amended = sorted({a or b for a, b in _HEADING_RE.findall(markup)
                      if a or not re.search(r"-\d*00$", b)} | t4)
    # (?<!\w) not \b: "\b§" never matches after a space (both are non-word chars).
    cited = sorted(set(re.findall(
        r"(?<!\w)(?:Sections?|§|\?)\s*(\d{1,2}-\d{3,4}[A-Z]?)\b", markup)) - set(amended))
    return {
        "sections_amended": amended,
        "sections_cited": cited,
        "n_additions": markup.count("{+"),
        # Brackets and strikethrough [-...-]; not the drafting footer
        # ("[Brackets] indicate matter deleted").
        "n_deletions": len(re.findall(r"\[(?!Brackets\])[^\]]*\]", markup)),
    }


def _normalize(markup: str) -> str:
    """Styling that the italics convention would otherwise count as added matter:
    the italic enacting clause and Legistar's 'Title'/'Body' labels."""
    markup = markup.replace("{+THE COUNCIL OF THE CITY OF PHILADELPHIA HEREBY ORDAINS:+}",
                            "THE COUNCIL OF THE CITY OF PHILADELPHIA HEREBY ORDAINS:")
    return re.sub(r"(?m)^\{\+(Title|Body)\+\}$", r"\1", markup)


def parse_page(body: str) -> dict:
    p = _TextParser()
    p.feed(body)
    markup = _normalize(_LINK_RE.sub("", to_markup(p.chunks)))

    sel = re.search(
        rf'id="{PREFIX}lstVersion2".*?<option[^>]*selected="selected"[^>]*value="([^"]*)"',
        body, re.S)
    versions = re.findall(
        r'<option[^>]*value="([^"]*)"',
        (re.search(rf'id="{PREFIX}lstVersion2"(.*?)</select>', body, re.S) or [None, ""])[1])
    attachments = [
        {"name": html.unescape(n).strip(), "url": BASE + html.unescape(u)}
        for u, n in re.findall(r'href="(View\.ashx\?M=F[^"]*)"[^>]*>([^<]*)<', body)
    ]
    return {
        "source": "web_full_text",
        "version": sel.group(1) if sel else "",
        "versions": versions,
        "attachments": attachments,
        "has_certified_copy": any("certified" in a["name"].lower() for a in attachments),
        **describe(markup),
        "italic_runs": p.counts["italic_runs"],
        "strike_runs": p.counts["strike_runs"],
        "markup": markup,
    }


def pdf_markup(pdf_bytes: bytes) -> str:
    """Markup text from a certified-copy PDF: italic fonts -> {+...+}.

    Fallback for bills whose web page carries no text. Same convention as the
    web text (brackets are literal; additions are set in an italic face), read
    from each character's font name.
    """
    import io

    import pdfplumber

    chunks: list[tuple[str, bool]] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            for line in page.extract_text_lines(return_chars=True):
                # The PDFs carry no space characters: a word break is a gap
                # between glyphs wider than ~a fifth of the font size.
                prev = None
                for ch in line["chars"]:
                    font = ch.get("fontname", "").lower()
                    italic = "italic" in font or "oblique" in font
                    if prev is not None and ch["x0"] - prev["x1"] > 0.2 * ch.get("size", 10):
                        chunks.append((" ", italic and prev_italic))
                    chunks.append((ch["text"], italic))
                    prev, prev_italic = ch, italic
                chunks.append(("\n", False))
            chunks.append(("\n", False))
    markup = to_markup(chunks)
    # Running heads and folios on every certified-copy page.
    markup = re.sub(r"(?m)^(?:\{\+)?City of Philadelphia(?:\+\})?(?: - \d+ -)?\s*$\n?", "", markup)
    markup = re.sub(r"(?m)^(?:\{\+)?BILL NO\.(?:\+\})? [\dA-Z-]+ (?:\{\+)?continued(?:\+\})?"
                    r"(?: Certified Copy)?\s*$\n?", "", markup)
    markup = re.sub(r"(?m)^\s*- \d+ -\s*$\n?", "", markup)
    return _normalize(markup)


def fetch(url: str) -> str | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            return urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
        except Exception:
            if attempt == 2:
                return None
            time.sleep(2 + attempt * 3)
    return None


def fetch_bytes(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            return urllib.request.urlopen(req, timeout=120).read()
        except Exception:
            if attempt == 2:
                return None
            time.sleep(2 + attempt * 3)
    return None


def _certified(attachments: list[dict]) -> dict | None:
    return next((a for a in attachments if "certified" in a["name"].lower()), None)


def _certified_version(name: str) -> str:
    """'CertifiedCopy25098300' -> '0'; the last two digits are the version."""
    m = re.search(r"(\d{2})\s*$", name)
    return str(int(m.group(1))) if m else ""


def harvest_one(row: dict) -> dict:
    try:
        return _harvest_one(row)
    except Exception as e:  # one bad page or PDF must not crash the whole run
        return {"file_number": row["file_number"], "error": f"fetch failed: {type(e).__name__}: {e}"}


def _harvest_one(row: dict) -> dict:
    url = full_text_url(row["url"])
    body = fetch(url)
    # Legistar answers a bad request with HTTP 200 and a ~19-byte body; a real
    # detail page is 100+ KB and always has the text container (single-version
    # bills have no version list, so don't require that).
    if body is None or len(body) < 1000 or f"{PREFIX}divText" not in body:
        return {"file_number": row["file_number"], "error": "fetch failed"}
    rec = {
        "file_number": row["file_number"],
        "final_action": row.get("final_action", ""),
        "title": row.get("title", ""),
        "url": url,
        "retrieved": date.today().isoformat(),
        **parse_page(body),
    }
    cert = _certified(rec["attachments"])
    rec["certified_version"] = _certified_version(cert["name"]) if cert else ""
    # The page shows the latest version; the certified copy is what passed. When
    # they differ (250983, 250947: web v1, certified v0), the certified text wins.
    mismatch = bool(cert and rec["version"] and rec["certified_version"]
                    and rec["certified_version"] != rec["version"])
    if mismatch or not rec["markup"]:
        pdf = fetch_bytes(cert["url"]) if cert else None
        if pdf:
            markup = pdf_markup(pdf)
            rec.update({"source": "certified_copy_pdf", "source_url": cert["url"],
                        "web_version_differs": mismatch, **describe(markup), "markup": markup})
        elif mismatch:
            return {"file_number": row["file_number"], "error": "fetch failed: certified copy"}
    rec["sha256"] = hashlib.sha256(rec["markup"].encode()).hexdigest()
    if not rec["markup"]:
        # Not cached: text or certified copy may not be posted yet; retried next run.
        return {"file_number": row["file_number"], "error": "fetch failed: no text yet"}
    return rec


def targets(titles: list[str] | None, files: list[str] | None) -> list[dict]:
    rows = [r for r in csv.DictReader(LEGISLATION.open(encoding="utf-8"))
            if r["status"] == "ENACTED" and r["type"] == "Bill" and r["url"]]
    if files:
        want = set(files)
        return [r for r in rows if r["file_number"] in want]
    if titles:
        hit = {c["file_number"] for c in csv.DictReader(CODE_SECTIONS.open(encoding="utf-8"))
               if c["title_num"] in titles}
        rows = [r for r in rows if r["file_number"] in hit]
    return rows


INDEX = Path("data/processed/bill_text.csv")
INDEX_SECTIONS = Path("data/processed/bill_text_sections.csv")


def write_index() -> int:
    """One row per cached bill, plus one row per (bill, amended section).

    The section table is the code-refresh join: "which enacted bills rewrote
    § 14-702, and when" without opening any JSON.
    """
    recs = sorted((json.loads(f.read_text(encoding="utf-8")) for f in OUT_DIR.glob("*.json")),
                  key=lambda r: r["file_number"])
    cols = ["file_number", "final_action", "source", "version", "has_certified_copy",
            "n_additions", "n_deletions", "sections_amended", "sections_cited",
            "chars", "sha256", "retrieved", "error", "title"]
    with INDEX.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        for r in recs:
            w.writerow({**{c: r.get(c, "") for c in cols},
                        "sections_amended": ";".join(r.get("sections_amended", [])),
                        "sections_cited": ";".join(r.get("sections_cited", [])),
                        "chars": len(r.get("markup", ""))})
    with INDEX_SECTIONS.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file_number", "final_action", "section"])
        for r in recs:
            for sec in r.get("sections_amended", []):
                w.writerow([r["file_number"], r.get("final_action", ""), sec])
    return len(recs)


def out_path(file_number: str) -> Path:
    return OUT_DIR / f"{re.sub(r'[^A-Za-z0-9-]', '_', file_number)}.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--titles", nargs="*", help="Code titles to restrict to (e.g. 14 4 15)")
    ap.add_argument("--files", nargs="*", help="Specific file numbers")
    ap.add_argument("--refresh", action="store_true", help="Refetch even if a file exists")
    ap.add_argument("--limit", type=int, default=0, help="Fetch at most N bills this run")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    todo = [r for r in targets(args.titles, args.files)
            if args.refresh or not out_path(r["file_number"]).exists()]
    if args.limit:
        todo = todo[: args.limit]
    print(f"bill text: {len(todo)} to fetch", flush=True)

    errors: list[str] = []
    done = 0

    def work(row: dict) -> None:
        nonlocal done
        rec = harvest_one(row)
        with LOCK:
            done += 1
            if rec.get("error"):
                errors.append(f"{rec['file_number']}: {rec['error']}")
                return  # no file written: the next run retries it
            out_path(rec["file_number"]).write_text(
                json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            if done % 50 == 0:
                print(f"  {done}/{len(todo)}", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(work, todo))

    n = write_index()
    print(f"bill text: fetched {done - len(errors)} ok, {len(errors)} errors; "
          f"index {INDEX} has {n} bills", flush=True)
    for e in errors[:20]:
        print("  ERROR", e, flush=True)
    # Count-assert like the rest of the harvest: every target must now have a file.
    missing = [r["file_number"] for r in targets(args.titles, args.files)
               if not out_path(r["file_number"]).exists()]
    print(f"bill text coverage: {len(missing)} target bills without text", flush=True)
    if missing:
        print("  missing:", ", ".join(missing[:30]), flush=True)
    return 1 if errors and len(errors) > max(5, len(todo) // 20) else 0


if __name__ == "__main__":
    sys.exit(main())
