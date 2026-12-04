"""Build the canonical SQLite store from the harvested JSON, and export flats.

Design notes
------------
SQLite rather than a spreadsheet because the data is one-to-many in four
directions at once (sponsors, index terms, code sections, actions/votes).
Flattening it once, here, and exporting CSVs keeps every consumer — an R script,
a notebook, a dashboard, a website — reading the same join rather than each re-parsing its own
pipe-delimited strings.

Two things are deliberately DATA, not code:

  * `index_bucket` maps Legistar index terms to issue buckets. Editing a
    row re-buckets everything downstream; nobody has to touch a regex to move
    STREETERIES from Transportation to Commerce.
  * `member` maps Legistar's display strings to a stable person id. Legistar
    names members by CURRENT TITLE, so Kenyatta Johnson is "Councilmember
    Johnson" before his presidency and "Council President Johnson" after.
    Across a multi-year window that silently splits one person in two.

Change detection: every legislation row carries `content_hash`, `first_seen`
and `last_seen`, so a weekly re-run yields "what moved this week" as a diff
rather than a recomputation.
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import hashlib
import json
import os
import re
import unicodedata
import sqlite3
import sys

import classify as C
from verify_history import AMENDED_NUMBER

DB = "philacouncil.sqlite"
EXPORT = "export"

# Published contract for outside consumers: plain CSVs under data/processed/ that
# a downstream warehouse reads in place. Plain CSVs rather than a gzipped SQLite
# because a rebuilt SQLite re-gzips to a fresh, non-deltifiable blob every run;
# CSVs with stable row order diff and delta far better under weekly re-commits.
PROCESSED = "data/processed"

# Published tables that hold rows per bill. Publishing MERGES into these rather
# than overwriting them: a bill this run did not see keeps its last published
# rows (see _carried_rows). The 2026-09-19 partial run that replaced 7,877 bills
# with 786 could not happen this way, and a run that loses part of Legistar
# still publishes what it did get instead of failing every week.
PER_BILL = ("legislation.csv", "first_seen.csv", "sponsors.csv", "votes.csv",
            "actions.csv", "index_terms.csv", "code_sections.csv",
            "zoning_map_amendments.csv")

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS legislation (
  file_number   TEXT PRIMARY KEY,
  year          TEXT,
  type          TEXT,          -- Bill / Resolution / Privileged Resolution / COMMUNICATION
  title         TEXT,
  status        TEXT,          -- Legistar's own status string
  outcome       TEXT,          -- passed / in-or-held-committee / died / pending
  work_kind     TEXT,          -- ceremonial / code_amendment / zoning_map / ...
  kind_rule     TEXT,          -- which rule fired, so a disputed count is traceable
  issue_bucket  TEXT,          -- rolled up from index_bucket, else title fallback
  issue_source  TEXT,          -- index | title | none
  committee     TEXT,          -- committee of referral ("In control")
  file_created  TEXT,
  final_action  TEXT,
  n_sponsors    INTEGER,
  prime_member_id TEXT,
  url           TEXT,
  content_hash  TEXT,
  first_seen    TEXT,
  last_seen     TEXT,
  last_changed  TEXT    -- date content_hash last moved; == first_seen until it changes
);

CREATE TABLE IF NOT EXISTS member (
  member_id     TEXT PRIMARY KEY,   -- stable: surname slug, disambiguated
  display_name  TEXT,               -- canonical human-readable
  legistar_names TEXT,              -- every string Legistar uses, pipe-delimited
  active        INTEGER
);

CREATE TABLE IF NOT EXISTS sponsor (
  file_number TEXT,
  member_id   TEXT,
  legistar_name TEXT,
  role        TEXT,   -- prime | co
  seq         INTEGER,
  PRIMARY KEY (file_number, member_id)
);

CREATE TABLE IF NOT EXISTS index_term (
  file_number TEXT, term TEXT,
  PRIMARY KEY (file_number, term)
);

CREATE TABLE IF NOT EXISTS index_bucket (
  term   TEXT PRIMARY KEY,   -- Legistar index term
  bucket TEXT,               -- issue bucket  <-- EDIT THIS TABLE, not code
  n_uses INTEGER,
  source TEXT                -- auto | manual
);

CREATE TABLE IF NOT EXISTS code_section (
  file_number TEXT,
  title_num   TEXT,          -- e.g. "14" — drives the code-JSON refresh worklist
  section_ref TEXT,
  src         TEXT,          -- legistar | inferred
  PRIMARY KEY (file_number, section_ref)
);

CREATE TABLE IF NOT EXISTS action (
  file_number TEXT, seq INTEGER, action_date TEXT, body TEXT,
  action TEXT, result TEXT, tally TEXT, history_url TEXT,
  PRIMARY KEY (file_number, seq)
);

CREATE TABLE IF NOT EXISTS vote (
  file_number TEXT, history_url TEXT, action_date TEXT, tally TEXT,
  member_id TEXT, legistar_name TEXT, vote TEXT,
  PRIMARY KEY (file_number, history_url, member_id)
);

CREATE INDEX IF NOT EXISTS ix_leg_year   ON legislation(year);
CREATE INDEX IF NOT EXISTS ix_leg_kind   ON legislation(work_kind);
CREATE INDEX IF NOT EXISTS ix_leg_issue  ON legislation(issue_bucket);
CREATE INDEX IF NOT EXISTS ix_spon_mem   ON sponsor(member_id, role);
CREATE INDEX IF NOT EXISTS ix_code_title ON code_section(title_num);
CREATE INDEX IF NOT EXISTS ix_vote_mem   ON vote(member_id, vote);
"""

# --------------------------------------------------------------- identities
#
# Legistar names members by CURRENT title, so one person appears under several
# strings across years. Surname alone is not enough: Legistar's own dropdown
# carries two distinct "Councilmember Green" entries, and Parker appears as a
# member before becoming Mayor. Anything ambiguous is flagged rather than
# guessed.

TITLE_RE = re.compile(r"^(Council President|Councilmember|Council Member)\s+", re.I)

# Surnames that are NOT safely collapsible on surname alone.
AMBIGUOUS: set[str] = set()

MANUAL_ALIASES = {
    # legistar string (lowercased, title stripped) -> member_id
    "johnson": "johnson_kenyatta",
    "clarke": "clarke_darrell",
    "verna": "verna_anna",
    # María Quiñones Sánchez, rendered both ways; no other Sanchez has sat on Council.
    "sanchez": "quinones_sanchez",
}

# One surname, two people, told apart by Council term. Legistar's dropdown has
# two "Councilmember Green" entries: Bill Green (at-large 2008 to January 2014)
# and Derek Green (at-large from January 2016). Neither served in 2015, and the
# record has no Green activity that year, so the year alone separates them.
# key -> ((last year, member_id), ...), first match wins.
BY_TERM = {
    "green": ((2014, "green_bill"), (9999, "green_derek")),
}


def slugify(key: str) -> str:
    """'quiñones sánchez' -> 'quinones_sanchez'. Only combining accent marks are
    removed (é -> e); every other character outside a-z0-9, including a curly
    apostrophe or a letter like ø, still becomes a separator, as it always did.
    An empty result is refused rather than issued as an ID."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", key) if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "_", bare).strip("_")
    if not slug:
        raise ValueError(f"name {key!r} gives an empty member ID")
    return slug


def member_id_for(name: str, year: int | None = None) -> tuple[str, bool]:
    """Return (member_id, is_ambiguous). `year` is the bill's year for a
    sponsor, the vote's year for a vote; it splits the surnames in BY_TERM."""
    bare = TITLE_RE.sub("", (name or "").strip())
    bare = re.sub(r"\s*\(inactive\)\s*$", "", bare, flags=re.I).strip()
    key = bare.lower()
    if key in BY_TERM:
        if year is None:
            return slugify(key), True
        return next(mid for last, mid in BY_TERM[key] if year <= last), False
    if key in MANUAL_ALIASES:
        return MANUAL_ALIASES[key], False
    return slugify(key), key in AMBIGUOUS


def _year_of(date: str) -> int | None:
    """The year of a Legistar M/D/YYYY date, or None."""
    m = re.search(r"(\d{4})$", (date or "").strip())
    return int(m.group(1)) if m else None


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
        return "in-or-held-committee"
    if s in DIED:
        return "died"
    return "pending" if s.startswith("IN ") else "other"


def load_all():
    grid = {}
    for fn in sorted(os.listdir("grid")):
        if fn.startswith("_") or not fn.endswith(".json"):
            continue
        for r in json.load(open(os.path.join("grid", fn))):
            grid[r["file_number"]] = r
    det = {}
    for line in open("details.jsonl"):
        try:
            d = json.loads(line)
        except Exception:
            continue
        det[d["file_number"]] = d
    votes = collections.defaultdict(list)
    if os.path.exists("rollcalls.jsonl"):
        for line in open("rollcalls.jsonl"):
            try:
                v = json.loads(line)
            except Exception:
                continue
            if v.get("votes"):
                votes[v["file_number"]].append(v)
    return grid, det, votes


def current_rollcalls(detail: dict, rollcalls: list[dict]) -> list[dict]:
    """The cached roll calls whose URL is still one of this bill's history links.

    rollcalls.jsonl is an append-only cache keyed by URL. A record fetched
    through a link the bill's history no longer carries, e.g. one that
    an earlier version of the collector attached to the wrong row, would
    otherwise be written into votes.csv under that wrong row's date and tally.
    """
    live = {h.get("history_url") for h in detail.get("history", []) if h.get("history_url")}
    return [rc for rc in rollcalls if rc.get("url") in live]


# ---------------------------------------------------------------------------
# History seeding: philacouncil.sqlite is no longer committed —
# data/processed/*.csv IS the durable record now. Any column the
# code calls "genuine history, not a rebuild output" — first_seen,
# resolved_date — has to be READ BACK from those CSVs on a fresh checkout,
# not just written out at the end. Found 2026-09-19: without this, a clean
# checkout's first `python build_db.py` (exactly what CI does every week,
# since actions/checkout gives it no sqlite) silently reset first_seen to
# `today` for every one of 7,838 rows and reported them all as new. It did
# not error — the class of bug this repo's own conventions call the worst
# kind: a plausible number instead of one that's wrong loudly.
#
# Enumerated from the CLASS (every table/column export_processed() documents
# as genuine history), not hand-picked for the one instance that broke:
#   legislation.first_seen                <- first_seen.csv
#   legislation.last_changed              <- first_seen.csv
#   pending_bill_status.first_seen        <- pending_bill_status.csv
#   pending_bill_status.resolved_date     <- pending_bill_status.csv
# content_hash IS seeded (as of the /code-review that caught this): without
# it, "changed" detection was not just weak on a first post-checkout run but
# permanently dead in CI, since philacouncil.sqlite is never persisted
# between Actions runs — every row's `prev` lookup came back empty on EVERY
# run, forever, so n_changed could never be anything but 0. Seeding
# content_hash from the same first_seen.csv that already publishes it
# restores real week-over-week change detection in the actual environment
# this code runs in.
# ---------------------------------------------------------------------------

def _seed_from_csv(con, csv_name: str, create_sql: str, insert_sql: str,
                    row_to_params) -> int:
    """Shared shape for every seed_* function below: read a committed CSV,
    create the table if a fresh checkout doesn't have it yet, INSERT OR
    IGNORE each row (never overwrites what THIS run already computed), commit,
    return the count read. `row_to_params` maps one csv.DictReader row to the
    INSERT's positional tuple."""
    path = os.path.join(PROCESSED, csv_name)
    if not os.path.exists(path):
        return 0
    # executescript, not execute: create_sql may be a multi-statement DDL
    # block (pending_schema.DDL creates two tables plus an index in one string).
    con.executescript(create_sql)
    n = 0
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            con.execute(insert_sql, row_to_params(row))
            n += 1
    con.commit()
    return n


def load_seeded_first_seen() -> dict[str, tuple[str, str, str, str]]:
    """file_number -> (first_seen, content_hash, last_changed, last_seen),
    from the last committed first_seen.csv. `last_changed` falls back to
    `first_seen` when reading an older CSV written before that column
    existed."""
    path = os.path.join(PROCESSED, "first_seen.csv")
    if not os.path.exists(path):
        return {}
    with open(path, newline="") as fh:
        return {row["file_number"]: (row["first_seen"], row["content_hash"],
                                      row.get("last_changed") or row["first_seen"],
                                      row.get("last_seen") or "")
                for row in csv.DictReader(fh)}


# Single source of truth for the inferred-section_ref label: build() renders
# it with .format(t=...) below, and the regex is derived from the same
# template (rather than duplicated by hand) so the two can't drift apart —
# see load_seeded_code_sections()'s docstring for what happens if they do.
INFERRED_SECTION_REF_TMPL = "Title {t} (inferred from title)"
_tmpl_prefix, _tmpl_suffix = INFERRED_SECTION_REF_TMPL.split("{t}")
_INFERRED_SECTION_REF_RE = re.compile(
    "^" + re.escape(_tmpl_prefix) + r"\d+" + re.escape(_tmpl_suffix) + "$")


def load_seeded_code_sections() -> dict[str, list[tuple[str, str, str]]]:
    """file_number -> [(title_num, section_ref, src), ...], from the last
    committed code_sections.csv.

    Used ONLY to cover a bill whose detail-page fetch failed this run
    (the collector's error stub for a page that failed after retries carries no
    "code_sections" key at all — not "fetched, genuinely has none"). Without
    this, build()'s `d.get("code_sections", "")` cannot tell a real empty
    field apart from a fetch that never happened, so a single flaky page
    fetch on a live external site silently drops that bill's code sections
    from the published corpus — the exact "plausible number instead of one
    that's wrong loudly" failure mode first_seen already
    guards against. Scoped to error bills only (not seeded unconditionally like
    first_seen/pending_remap): a bill whose fetch DID succeed this run must
    still be free to lose a stale reference, so seeding must not paper over
    that case too.

    src is recovered from section_ref's own text rather than read from
    code_sections.csv's own `src` column, so this can't drift from how
    build() actually assigns src below: the title-inference branch always
    renders INFERRED_SECTION_REF_TMPL — anything else came from Legistar's
    own field. Getting this wrong would silently relabel a low-confidence
    inferred row as Legistar-sourced the moment its bill hits a fetch error,
    corrupting the exact field README.md tells consumers to trust for
    provenance."""
    path = os.path.join(PROCESSED, "code_sections.csv")
    if not os.path.exists(path):
        return {}
    out = collections.defaultdict(list)
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            ref = row["section_ref"]
            if ref:
                src = "inferred" if _INFERRED_SECTION_REF_RE.match(ref) else "legistar"
                out[row["file_number"]].append((row["title_num"], ref, src))
    return out


def seed_pending_bill_status(con) -> int:
    """Restore first_seen/resolved_date for bills already known to
    pending_bill_status.csv, before the pending-remap step's per-run update logic
    touches the table. Schema comes from pending_schema.DDL — the ONE place
    that table is defined — rather than a second hand-typed copy here that
    could silently drift out of column-order sync with it."""
    import pending_schema as R
    return _seed_from_csv(
        con, "pending_bill_status.csv", R.DDL,
        "INSERT OR IGNORE INTO pending_bill_status VALUES (?,?,?,?,?,?)",
        lambda row: (row["bill_number"], row["first_seen"], row["last_seen"],
                     row["n_polygons"] or None, row["resolved_date"] or None,
                     row["bill_url"]))


def seed_pending_remap(con) -> int:
    """Restore prior snapshot_date rows, before the pending-remap step adds
    today's. That step only ever inserts TODAY's snapshot — a fresh checkout
    with no sqlite would otherwise silently drop every past snapshot_date from
    data/processed/pending_remap.csv the next time it's exported. Schema comes
    from pending_schema.DDL, same reasoning as seed_pending_bill_status.

    area_sqft is re-measured from the stored geometry rather than read back:
    rows written before 2026-12-04 hold the layer's Web Mercator Shape__Area
    (~6.3x too small), and this way they correct themselves on the next export."""
    import pending_schema as R
    return _seed_from_csv(
        con, "pending_remap.csv", R.DDL,
        "INSERT OR IGNORE INTO pending_remap VALUES (?,?,?,?,?,?,?,?)",
        lambda row: (row["snapshot_date"], row["bill_number"], row["objectid"],
                     row["long_code"], row["zoninggroup"],
                     R.polygon_sqft(row["geometry"]) or row["area_sqft"] or None,
                     row["bill_url"], row["geometry"]))


def build(keep_last_seen: bool = False):
    """keep_last_seen: leave each known bill's last_seen as the last
    committed first_seen.csv has it, instead of setting it to today.

    The daily pending refresh searches only the current year and carries
    every other bill forward, so stamping today's date on all ~8,000 rows
    would claim a sighting that didn't happen -- and rewrite every line of
    legislation.csv and first_seen.csv five times a week, burying the few
    bills that actually changed. last_seen therefore means "last weekly full
    harvest that listed it"; the weekly run (no flag) still advances it.
    Bills new to this run still get today."""
    today = dt.date.today().isoformat()
    grid, det, votes = load_all()
    vocab = set(C.load_index_vocabulary())
    seeded_first_seen = load_seeded_first_seen()
    seeded_code_sections = load_seeded_code_sections()

    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    # CREATE TABLE IF NOT EXISTS does not migrate a legislation table left
    # over from before last_changed existed — same footgun driver.py already
    # works around for its own added columns (PRAGMA table_info + ALTER
    # TABLE). Without this, re-running against a pre-existing local
    # philacouncil.sqlite crashes on the first row with "no such column:
    # last_changed" instead of just picking up the new column.
    if not any(c[1] == "last_changed"
               for c in con.execute("PRAGMA table_info(legislation)")):
        con.execute("ALTER TABLE legislation ADD COLUMN last_changed TEXT")
    cur = con.cursor()

    # ---- pass 1: index term frequency, to build the crosswalk ----------
    term_uses = collections.Counter()
    per_file_terms = {}
    for fn, d in det.items():
        terms = C.split_index_terms(d.get("indexes_raw", ""), vocab)
        per_file_terms[fn] = terms
        term_uses.update(terms)

    existing = {r[0]: r[1] for r in cur.execute(
        "SELECT term, bucket FROM index_bucket WHERE source='manual'")}
    for term, n in term_uses.items():
        if term in existing:
            cur.execute("UPDATE index_bucket SET n_uses=? WHERE term=?", (n, term))
            continue
        bucket, _ = C.issue_bucket([term])
        cur.execute(
            "INSERT INTO index_bucket(term,bucket,n_uses,source) VALUES(?,?,?,'auto') "
            "ON CONFLICT(term) DO UPDATE SET bucket=excluded.bucket, n_uses=excluded.n_uses",
            (term, bucket, n))
    crosswalk = {r[0]: r[1] for r in cur.execute("SELECT term,bucket FROM index_bucket")}

    # ---- pass 2: legislation and children ------------------------------
    members = {}
    ambiguous = set()
    n_new = n_changed = 0

    # A bill whose detail page failed to load (the collector writes an
    # {"error": true} record after its retries) or never loaded is SKIPPED,
    # not built from an empty page: export_processed()'s merge then keeps its
    # last published rows, and the run names it in the "not seen" warning.
    # Built from the empty page, it published with no sponsors, actions or
    # votes (2026-10-28: 250003, 250005, 250071 and others, a different set
    # each run, all intact on Legistar).
    failed = {fn for fn in grid if fn not in det or det[fn].get("error")}
    if failed:
        print(f"  {len(failed)} bill(s) skipped, detail page did not load: "
              f"{', '.join(sorted(failed)[:10])}{' ...' if len(failed) > 10 else ''}")

    for fn, g in grid.items():
        if fn in failed:
            continue
        d = det[fn]
        terms = per_file_terms.get(fn, [])
        year = g.get("year") or ("20" + fn[:2] if len(fn) >= 6 else "")
        kind, rule = C.classify_work_kind(g["title"], g["type"], terms)

        buckets = [crosswalk[t] for t in terms
                   if crosswalk.get(t) and crosswalk[t] != "Unclassified"]
        if buckets:
            issue, src = collections.Counter(buckets).most_common(1)[0][0], "index"
        else:
            # Ceremonial items get their own bucket rather than being scored on
            # title text — otherwise 'Renaming the 1500 block of ...' lands in
            # Transportation and inflates every street-related count.
            if kind == "ceremonial":
                issue, src = "Ceremonial", "kind"
            else:
                issue, src = C.issue_bucket([], g["title"])
                src = "title" if issue != "Unclassified" else "none"

        sponsors = d.get("sponsors", [])
        prime_id = ""
        payload = json.dumps([g["title"], g["status"], g["final_action"],
                              sponsors, terms, d.get("in_control", "")],
                             sort_keys=True)
        chash = hashlib.sha256(payload.encode()).hexdigest()[:16]

        for seq, nm in enumerate(sponsors):
            mid, amb = member_id_for(nm, int(year) if str(year).isdigit() else None)
            if amb:
                ambiguous.add(nm)
            members.setdefault(mid, set()).add(nm)
            if seq == 0:
                prime_id = mid
            cur.execute(
                "INSERT OR REPLACE INTO sponsor(file_number,member_id,legistar_name,role,seq)"
                " VALUES(?,?,?,?,?)",
                (fn, mid, nm, "prime" if seq == 0 else "co", seq))

        prev = cur.execute(
            "SELECT content_hash, first_seen, last_changed, last_seen"
            " FROM legislation WHERE file_number=?", (fn,)).fetchone()
        prior_last_seen = ""
        if prev:
            first_seen = prev[1]
            prior_last_seen = prev[3] or ""
            if prev[0] != chash:
                last_changed = today
                n_changed += 1
            else:
                last_changed = prev[2] or first_seen
        elif fn in seeded_first_seen:
            # Known to a prior run's committed first_seen.csv, just not to
            # THIS (freshly created) sqlite — the normal case in CI, every
            # run. content_hash is seeded too now, so real change detection
            # still works even though no live sqlite carried over.
            (first_seen, prior_chash, prior_last_changed,
             prior_last_seen) = seeded_first_seen[fn]
            if prior_chash != chash:
                last_changed = today
                n_changed += 1
            else:
                last_changed = prior_last_changed
        else:
            first_seen = last_changed = today
            n_new += 1
        last_seen = (prior_last_seen if keep_last_seen and prior_last_seen
                     else today)

        cur.execute("""INSERT OR REPLACE INTO legislation
            (file_number,year,type,title,status,outcome,work_kind,kind_rule,
             issue_bucket,issue_source,committee,file_created,final_action,
             n_sponsors,prime_member_id,url,content_hash,first_seen,last_seen,
             last_changed)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (fn, year, g["type"], g["title"], g["status"], outcome(g["status"]),
             kind, rule, issue, src, d.get("in_control", ""), g["file_created"],
             g["final_action"] or d.get("final_action", ""), len(sponsors),
             prime_id, g["url"], chash, first_seen, last_seen, last_changed))

        for t in terms:
            cur.execute("INSERT OR IGNORE INTO index_term VALUES(?,?)", (fn, t))

        if d.get("error") or not d:
            # Either the fetch failed for this bill after retries (d
            # is an error stub with no "code_sections" key), or the fetch never
            # reached it at all (d is {} — load_all()'s det.get(fn, {})).
            # Either way there is no real "code_sections" answer for this run,
            # so recomputing here would read the absence as "fetched,
            # genuinely has none" and silently drop whatever was last
            # published. Carry the prior snapshot forward instead; it will be
            # recomputed for real next time the fetch succeeds.
            for title_num, ref, src in seeded_code_sections.get(fn, []):
                cur.execute("INSERT OR IGNORE INTO code_section"
                            "(file_number,title_num,section_ref,src) VALUES(?,?,?,?)",
                            (fn, title_num, ref, src))
        else:
            # Legistar's own "Code sections" field is the authoritative link
            # from a bill to the Code it amends — but the Clerk populates it
            # on only about a third of bills. Relying on it alone missed 8
            # enacted Title 14 bills in 2024-2026, which for a code-refresh
            # worklist is a miss in the worst direction. Fall back to the
            # title, and record which source was used.
            cs = d.get("code_sections", "")
            refs = [x.strip() for x in re.split(r";|(?<=\))\s*,", cs) if x.strip()]
            for ref in refs:
                m = re.match(r"(?:Title\s+)?(\d+)", ref)
                cur.execute("INSERT OR IGNORE INTO code_section"
                            "(file_number,title_num,section_ref,src) VALUES(?,?,?,'legistar')",
                            (fn, m.group(1) if m else "", ref))
            if not refs:
                ttl = g["title"] or ""
                found = set(re.findall(r"\bTitle\s+(\d+)\b", ttl))
                found |= {m.split("-")[0] for m in
                          re.findall(r"\b(?:Section|Chapter)s?\s+(\d{1,2}-\d+)", ttl)}
                if re.search(r"zoning (code|maps|and planning)", ttl, re.I):
                    found.add("14")
                for t in sorted(x for x in found if x.isdigit()):
                    cur.execute("INSERT OR IGNORE INTO code_section"
                                "(file_number,title_num,section_ref,src) VALUES(?,?,?,'inferred')",
                                (fn, t, INFERRED_SECTION_REF_TMPL.format(t=t)))

        for seq, h in enumerate(d.get("history", [])):
            cur.execute("INSERT OR REPLACE INTO action VALUES(?,?,?,?,?,?,?,?)",
                        (fn, seq, h.get("date", ""), h.get("body", ""),
                         h.get("action", ""), h.get("result", ""),
                         h.get("tally", ""), h.get("history_url", "")))

        for rc in current_rollcalls(d, votes.get(fn, [])):
            for v in rc["votes"]:
                mid, amb = member_id_for(v["member"], _year_of(rc.get("date", "")))
                members.setdefault(mid, set()).add(v["member"])
                cur.execute("INSERT OR REPLACE INTO vote VALUES(?,?,?,?,?,?,?)",
                            (fn, rc["url"], rc.get("date", ""), rc.get("tally", ""),
                             mid, v["member"], v["vote"]))

    for mid, names in members.items():
        canon = sorted(names, key=len)[-1]
        cur.execute(
            "INSERT OR REPLACE INTO member(member_id,display_name,legistar_names,active)"
            " VALUES(?,?,?,?)",
            (mid, TITLE_RE.sub("", canon), "|".join(sorted(names)),
             0 if any("(inactive)" in n for n in names) else 1))

    con.commit()
    print(f"legislation rows: {cur.execute('SELECT count(*) FROM legislation').fetchone()[0]}"
          f"  (new this run: {n_new}, changed: {n_changed})")
    for t in ("member", "sponsor", "index_term", "index_bucket", "code_section",
              "action", "vote"):
        print(f"  {t:<14} {cur.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
    if ambiguous:
        print(f"\n!! AMBIGUOUS member names needing a manual alias: {sorted(ambiguous)}")
    return con


def _write_csv_queries(con, out_dir: str, queries: dict[str, str],
                       carried: dict[str, list[dict]] | None = None) -> None:
    """Run each query, write its result as a CSV named by its key in
    out_dir. Shared by export() and export_processed() — they used to carry
    this loop twice, verbatim except for the directory (found by
    /code-review, 2026-09-19: the two copies had already drifted once, in
    the print column width).

    `carried` appends, after the query's rows, rows kept from the previous
    publish of that file (export_processed's merge). Columns are matched by
    name, so a column added since that publish is left blank on those rows."""
    carried = carried or {}
    for name, q in queries.items():
        cur = con.execute(q)
        cols = [d[0] for d in cur.description]
        keep = carried.get(name, [])
        with open(os.path.join(out_dir, name), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            n = 0
            for row in cur:
                w.writerow(row)
                n += 1
            for row in keep:
                w.writerow([row.get(c, "") for c in cols])
        extra = f" (+{len(keep)} carried from last publish)" if keep else ""
        print(f"  {out_dir}/{name:<28} {n} rows{extra}")


def _carried_rows(name: str, seen: set[str], renamed: set[str]) -> list[dict]:
    """Rows of the currently published `name` for bills this run did not see.

    A bill absent from this run keeps its last published rows rather than
    vanishing from the record. The one deliberate drop is an amended bill
    re-issued under a suffixed number (260766 -> 260766-A): its base number
    is retired, not lost, and verify_history.py logs it as a rename."""
    path = os.path.join(PROCESSED, name)
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh)
                if r["file_number"] not in seen and r["file_number"] not in renamed]


def export(con):
    os.makedirs(EXPORT, exist_ok=True)
    queries = {
        "legislation.csv": """
            SELECT l.file_number, l.year, l.type, l.work_kind, l.issue_bucket,
                   l.issue_source, l.status, l.outcome, l.committee,
                   l.file_created, l.final_action, l.n_sponsors,
                   m.display_name AS prime_sponsor,
                   (SELECT group_concat(s.legistar_name, ' | ') FROM sponsor s
                     WHERE s.file_number=l.file_number AND s.role='co') AS cosponsors,
                   (SELECT group_concat(t.term, ' | ') FROM index_term t
                     WHERE t.file_number=l.file_number) AS index_terms,
                   (SELECT group_concat(DISTINCT c.title_num) FROM code_section c
                     WHERE c.file_number=l.file_number) AS code_titles,
                   l.title, l.url, l.first_seen, l.last_seen, l.last_changed
            FROM legislation l LEFT JOIN member m ON m.member_id=l.prime_member_id
            ORDER BY l.file_number DESC""",
        "sponsors.csv": """
            SELECT s.file_number, l.year, l.type, l.work_kind, l.issue_bucket,
                   l.outcome, s.member_id, s.legistar_name, s.role, s.seq
            FROM sponsor s JOIN legislation l USING(file_number)""",
        "votes.csv": """
            SELECT v.file_number, l.year, l.type, l.issue_bucket, v.action_date,
                   v.tally, v.member_id, v.legistar_name, v.vote, l.title
            FROM vote v JOIN legislation l USING(file_number)""",
        "code_sections.csv": """
            SELECT c.file_number, l.year, l.type, l.status, l.outcome,
                   l.final_action, c.title_num, c.section_ref, c.src, l.title,
                   l.url
            FROM code_section c JOIN legislation l USING(file_number)
            ORDER BY c.title_num, l.final_action DESC""",
        # Genuinely regenerated here now (not just in export_processed()'s
        # data/processed/ copy) — found 2026-09-19 that this file was in the
        # weekly commit's `git add` list but nothing actually wrote it after
        # the one-time migration that first populated it, so it was silently
        # going stale relative to data/processed/zoning_map_amendments.csv
        # every week. Same query, same `source` column, both directories.
        "zoning_map_amendments.csv": """
            SELECT l.file_number, l.year, l.status, l.file_created,
                   l.final_action, m.member_id AS prime_sponsor, l.n_sponsors,
                   CASE
                     WHEN l.kind_rule = 'zoning_map_index_only' THEN 'index'
                     WHEN EXISTS (SELECT 1 FROM index_term it
                                   WHERE it.file_number=l.file_number
                                     AND it.term='Zoning Maps') THEN 'both'
                     ELSE 'title'
                   END AS source,
                   l.title, l.url
            FROM legislation l LEFT JOIN member m ON m.member_id=l.prime_member_id
            WHERE l.work_kind='zoning_map'
            ORDER BY l.file_number DESC""",
        "index_terms.csv": """
            SELECT t.file_number, l.year, t.term, b.bucket, l.issue_bucket
            FROM index_term t JOIN legislation l USING(file_number)
            LEFT JOIN index_bucket b ON b.term=t.term""",
        "index_bucket_crosswalk.csv":
            "SELECT term, bucket, n_uses, source FROM index_bucket ORDER BY n_uses DESC",
        "members.csv": "SELECT * FROM member ORDER BY member_id",
        "actions.csv": """
            SELECT a.file_number, l.year, a.seq, a.action_date, a.body, a.action,
                   a.result, a.tally FROM action a JOIN legislation l USING(file_number)""",
    }
    _write_csv_queries(con, EXPORT, queries)

    cur = con.execute(queries["legislation.csv"])
    cols = [d[0] for d in cur.description]
    with open(os.path.join(EXPORT, "legislation.jsonl"), "w") as fh:
        for row in cur:
            fh.write(json.dumps(dict(zip(cols, row))) + "\n")
    print("  export/legislation.jsonl")


def export_processed(con, skip_pending: bool = False):
    """Publish the platform-convention contract: data/processed/*.csv.

    Same queries `export()` uses for export/legislation.csv etc., plus the
    zoning-map corpus with a `source` column recording which lever
    (`title` | `index` | `both`) caught each bill.

    `skip_pending=True` omits pending_remap.csv/pending_bill_status.csv —
    for a checkout where the pending-remap step hasn't run yet,
    so those tables don't exist. See __main__'s --skip-pending.
    """
    os.makedirs(PROCESSED, exist_ok=True)
    queries = {
        "legislation.csv": """
            SELECT l.file_number, l.year, l.type, l.work_kind, l.issue_bucket,
                   l.issue_source, l.status, l.outcome, l.committee,
                   l.file_created, l.final_action, l.n_sponsors,
                   m.display_name AS prime_sponsor,
                   (SELECT group_concat(t.term, ' | ') FROM index_term t
                     WHERE t.file_number=l.file_number) AS index_terms,
                   l.title, l.url, l.first_seen, l.last_seen, l.last_changed
            FROM legislation l LEFT JOIN member m ON m.member_id=l.prime_member_id
            ORDER BY l.file_number""",
        "sponsors.csv": """
            SELECT s.file_number, l.year, l.work_kind, s.member_id,
                   s.legistar_name, s.role, s.seq
            FROM sponsor s JOIN legislation l USING(file_number)
            ORDER BY s.file_number, s.seq""",
        "zoning_map_amendments.csv": """
            SELECT l.file_number, l.year, l.status, l.file_created,
                   l.final_action, m.member_id AS prime_sponsor, l.n_sponsors,
                   CASE
                     WHEN l.kind_rule = 'zoning_map_index_only' THEN 'index'
                     WHEN EXISTS (SELECT 1 FROM index_term it
                                   WHERE it.file_number=l.file_number
                                     AND it.term='Zoning Maps') THEN 'both'
                     ELSE 'title'
                   END AS source,
                   l.title, l.url
            FROM legislation l LEFT JOIN member m ON m.member_id=l.prime_member_id
            WHERE l.work_kind='zoning_map'
            ORDER BY l.file_number DESC""",
        "code_sections.csv": """
            SELECT c.file_number, l.year, l.status, l.outcome, l.final_action,
                   c.title_num, c.section_ref, c.src, l.title, l.url
            FROM code_section c JOIN legislation l USING(file_number)
            ORDER BY c.title_num, l.final_action DESC""",
        "first_seen.csv": """
            SELECT file_number, first_seen, last_seen, content_hash, last_changed
            FROM legislation
            ORDER BY file_number""",
        # Per-member full-Council roll calls, every procedural step, and the
        # Clerk's subject tags. Published since 2026-10-28; before that they
        # were rebuilt every run and thrown away with the CI machine.
        "votes.csv": """
            SELECT v.file_number, l.year, l.type, l.work_kind, v.action_date,
                   v.tally, v.member_id, v.legistar_name, v.vote, v.history_url
            FROM vote v JOIN legislation l USING(file_number)
            ORDER BY v.file_number, v.history_url, v.member_id""",
        "actions.csv": """
            SELECT a.file_number, l.year, a.seq, a.action_date, a.body,
                   a.action, a.result, a.tally, a.history_url
            FROM action a JOIN legislation l USING(file_number)
            ORDER BY a.file_number, a.seq""",
        "index_terms.csv": """
            SELECT t.file_number, l.year, t.term, b.bucket
            FROM index_term t JOIN legislation l USING(file_number)
            LEFT JOIN index_bucket b ON b.term=t.term
            ORDER BY t.file_number, t.term""",
    }
    # philacouncil.sqlite stopped being committed 2026-09-19 — these two tables are the only state a
    # rebuild cannot regenerate: pending_remap is a before-state snapshot the
    # city itself does not retain, and pending_bill_status's
    # first_seen/resolved_date is genuine history, not a rebuild output.
    # Their primary keys include snapshot_date/first_seen, so a full-table
    # dump every run is naturally append-only — no snapshot is ever
    # overwritten, only added to. Populated by the pending-remap step,
    # which runs before this script.
    if skip_pending:
        print("  (--skip-pending: not writing pending_remap.csv / "
              "pending_bill_status.csv)")
    else:
        queries["pending_remap.csv"] = """
            SELECT snapshot_date, bill_number, objectid, long_code, zoninggroup,
                   area_sqft, bill_url, geometry
            FROM pending_remap
            ORDER BY snapshot_date, bill_number, objectid"""
        queries["pending_bill_status.csv"] = """
            SELECT bill_number, first_seen, last_seen, n_polygons,
                   resolved_date, bill_url
            FROM pending_bill_status
            ORDER BY bill_number"""

    seen = {fn for (fn,) in con.execute("SELECT file_number FROM legislation")}
    renamed = {m.group("base") for fn in seen if (m := AMENDED_NUMBER.match(fn))}
    carried = {name: _carried_rows(name, seen, renamed) for name in PER_BILL}
    # Bills from years this run did not search (the 2000-2018 backfill, when
    # the weekly run covers 2019 on) are carried forward by design. Only a bill
    # missing from a year the run DID search is news.
    searched = {y for (y,) in con.execute("SELECT DISTINCT year FROM legislation")}
    missing = [r["file_number"] for r in carried["legislation.csv"] if r["year"] in searched]
    other = len(carried["legislation.csv"]) - len(missing)
    if other:
        print(f"  {other} bill(s) from years this run did not search kept as published")
    if missing:
        # A CI annotation, so a run that published partly from the
        # last publish is visible on the run page, not just in the log.
        print(f"::warning::{len(missing)} bill(s) not seen this run kept their last "
              f"published rows (e.g. {', '.join(missing[:5])})")
    _write_csv_queries(con, PROCESSED, queries, carried)


def _pending_tables_present() -> bool:
    """Whether philacouncil.sqlite already has pending_remap and
    pending_bill_status — i.e. the pending-remap step has run against
    this checkout's db. Those tables are never created by this script; they
    exist only if that step put them there."""
    if not os.path.exists(DB):
        return False
    con = sqlite3.connect(DB)
    try:
        names = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('pending_remap', 'pending_bill_status')")}
        return names == {"pending_remap", "pending_bill_status"}
    finally:
        con.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Build philacouncil.sqlite from the harvested JSON and "
                     "export CSVs.")
    parser.add_argument(
        "--skip-pending", action="store_true",
        help="Build and export everything except pending_remap.csv/"
             "pending_bill_status.csv, for a checkout where the pending-remap "
             "step hasn't been run yet.")
    parser.add_argument(
        "--keep-last-seen", action="store_true",
        help="Leave last_seen as published for bills already known (daily "
             "pending refresh); only the weekly full harvest advances it.")
    args = parser.parse_args()

    # Fail before doing any build work, not 7,877 legislation rows and 2,130
    # code sections in, at CSV-export time — found 2026-09-20 running this
    # standalone on a fresh checkout that hadn't run the pending-remap step: the
    # crash then was sqlite3.OperationalError: no such table: pending_remap,
    # thrown deep inside _write_csv_queries with no hint of the step to run.
    if not args.skip_pending and not _pending_tables_present():
        sys.exit(
            f"build_db.py: pending_remap / pending_bill_status not found in "
            f"{DB}.\nRun the pending-remap step first so this "
            f"run can publish a real pending-zoning snapshot, or pass "
            f"--skip-pending to build and export everything else without it.")

    con = build(keep_last_seen=args.keep_last_seen)
    print("\nExports:")
    export(con)
    print("\nPublished (data/processed/):")
    export_processed(con, skip_pending=args.skip_pending)
