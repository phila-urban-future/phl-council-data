"""Committee votes from Council committee hearing transcripts.

Legistar publishes no committee roll calls: committee rows in a bill's action
history carry no result and no tally. The only record of a committee vote is
the stenographer's transcript on transcriptroom.org, which
`transcripts_enumerate.py` discovers.

What a transcript records is a VOICE vote — "All those in favor... (Aye.)...
Those opposed? (No response.) The ayes have it." — not a per-member roll call.
So what is published is per-member PARTICIPATION in each committee motion:

    mover, seconder       verbatim ("I move that Bill No. 250574...")
    opposed, abstain      verbatim, only when a member speaks up at "opposed?"
    present               on the most recent attendance roll before the motion
                          (presence_basis=roll), or failing that the page-1
                          PRESENT caption (presence_basis=caption) — the
                          caption is who came to the hearing, not who stayed
    absent_at_roll        called on that roll, "(No response.)"
    aye, nay              only for a clerk-called roll-call vote
                          (vote_basis=roll_call), which is rare

Nothing here reads "present at a unanimous voice vote" as "voted aye"; that
inference belongs to whoever analyses the file, and vote_basis says which it is.

Stages, each resumable and cached under $PPI_DATA_ROOT/philly-platform/
committee-transcripts (PDFs and text stay on the drive, never in git):

    python committee_votes.py fetch     # manifest -> pdf/ -> txt/ (pdftotext -layout)
    python committee_votes.py parse     # txt/ -> data/processed/committee_*.csv
    python committee_votes.py sample N  # parse a stratified sample, print a census
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime

ROOT = os.path.join(os.environ.get("PPI_DATA_ROOT", "/Volumes/Elements"),
                    "philly-platform", "committee-transcripts")
PDF_DIR, TXT_DIR = os.path.join(ROOT, "pdf"), os.path.join(ROOT, "txt")
MANIFEST = os.path.join(ROOT, "transcripts_manifest.csv")
OUT_VOTES = "data/processed/committee_votes.csv"
OUT_HEARINGS = "data/processed/committee_hearings.csv"
OUT_MANIFEST = "data/committee_transcripts_manifest.csv"   # what was enumerated, for coverage diffs
# When each transcript FIRST appeared in the listing (written by transcripts_enumerate.py). Published
# beside the manifest so the posting lag can be measured from the repo alone; baseline=1 rows predate
# the stamps and carry no timestamp.
FIRST_SEEN = os.path.join(ROOT, "transcripts_first_seen.csv")
OUT_FIRST_SEEN = "data/committee_transcripts_first_seen.csv"
FIRST_YEAR = 2000          # Legistar's record, and so member_ids, start here
UA = "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"


# ------------------------------------------------------------------ fetch

def manifest() -> list[dict]:
    with open(MANIFEST, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if int(r["year"]) >= FIRST_YEAR]
    for r in rows:
        r["key"] = f"{r['transcript_id']}-{r['doc_type']}"
    return rows


def fetch_one(r: dict) -> str | None:
    """Download and textify one transcript; returns an error string or None."""
    pdf = os.path.join(PDF_DIR, r["key"] + ".pdf")
    txt = os.path.join(TXT_DIR, r["key"] + ".txt")
    if os.path.exists(txt):
        return None
    if not os.path.exists(pdf):
        req = urllib.request.Request(r["url"], headers={"User-Agent": UA})
        for attempt in range(3):
            try:
                body = urllib.request.urlopen(req, timeout=120).read()
                break
            except Exception as e:
                if attempt == 2:
                    return f"download: {e!r}"
                time.sleep(4 + attempt * 6)
        if not body.startswith(b"%PDF"):
            return f"not a PDF ({len(body)} bytes)"
        with open(pdf + ".part", "wb") as fh:
            fh.write(body)
        os.replace(pdf + ".part", pdf)
        time.sleep(0.5)
    # -layout keeps each transcript line in reading order; the default mode
    # reorders short lines ("Opposed?") away from their neighbours.
    p = subprocess.run(["pdftotext", "-layout", pdf, txt + ".part"], capture_output=True)
    if p.returncode:
        return f"pdftotext rc={p.returncode}"
    os.replace(txt + ".part", txt)
    return None


def cmd_fetch(rows: list[dict]) -> None:
    os.makedirs(PDF_DIR, exist_ok=True)
    os.makedirs(TXT_DIR, exist_ok=True)
    fails = []
    for i, r in enumerate(rows, 1):
        err = fetch_one(r)
        if err:
            fails.append((r["key"], r["file_name"], err))
            print(f"  [fail] {r['key']} {r['file_name']}: {err}", flush=True)
        if i % 100 == 0:
            print(f"{i}/{len(rows)} fetched", flush=True)
    with open(os.path.join(ROOT, "fetch_failures.json"), "w") as fh:
        json.dump(fails, fh, indent=1)
    print(f"done: {len(rows) - len(fails)} ok, {len(fails)} failed")


# ------------------------------------------------------------------ text

NOISE = re.compile(
    r"Lexitas|lexitaslegal|Registration #|Strehlow|Associates, Inc|Reporting|"
    r"\(215\)\s*\d|\b\d{3}-\d{3}-\d{4}\b|www\.|Page\s+\d+\s*$|^\s*\d+\s*$|^\s*\d{1,2}/\d{1,2}/\d{2,4}\s*$", re.I)
# Older transcripts run a header on line 1 of each page: "3/31/05 - RULES - BILL 050058".
RUNNING_HEAD = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}\s+-\s+")


def clean_lines(raw: str) -> list[str]:
    """Transcript text, one stenographer line per entry, numbers and furniture gone."""
    out = []
    for line in raw.replace("·", " ").replace("\f", "\n").splitlines():
        s = line.strip()
        if not s or NOISE.search(s):
            continue
        s = re.sub(r"^\d{1,2}\s+", "", s)            # stenographer line number
        if not s or RUNNING_HEAD.match(s) or re.fullmatch(r"[\d\s]+", s):
            continue
        if re.fullmatch(r"(COMMITTEE|Committee) (ON|on|OF|of) [A-Za-z ,&]+", s) and len(out) > 30:
            continue                                  # newer running head
        out.append(re.sub(r"\s+", " ", s))
    return out


TITLE = r"(?:COUNCIL\s*(?:MAN|WOMAN|MEMBER|PERSON)|COUNCIL PRESIDENT|PRESIDENT|CHAIR(?:MAN|WOMAN|PERSON)?|VICE[- ]CHAIR(?:MAN|WOMAN)?|MAJORITY LEADER|MINORITY LEADER|MR\.|MS\.|MRS\.|DR\.|MISS)"
LABEL = re.compile(
    r"(?<![A-Za-z])(THE CLERK|THE CHAIR(?:MAN|WOMAN|PERSON)?|MEMBERS|"
    + TITLE + r"\s+[A-Z][A-Za-z.'’À-Þ\- ]*?(?:,\s*(?:JR|SR)\.?)?)\s*:")


def _labels(text: str):
    # "...VICE-CHAIR COUNCILMAN JONES BILLS: 250574" in a caption is not a speaker.
    return (m for m in LABEL.finditer(text)
            if not re.search(r"\b(?:BILLS?|RESOLUTIONS?|PRESENT|NOS?)\b", m.group(1)))


def turns(lines: list[str]) -> list[tuple[str, str]]:
    """Split the transcript into (speaker label, what they said)."""
    text = " ".join(lines)
    out, last, speaker = [], 0, ""
    for m in _labels(text):
        if speaker or text[last:m.start()].strip():
            out.append((speaker, text[last:m.start()].strip()))
        speaker, last = re.sub(r"\s+", " ", m.group(1)).strip(), m.end()
    out.append((speaker, text[last:].strip()))
    return out


def front_matter(lines: list[str]) -> str:
    """Page-1 caption: everything before the first speaker label."""
    head = " ".join(lines[:80])
    m = next(_labels(head), None)
    return head[:m.start()] if m else head


# ------------------------------------------------------------------ members

def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


class Members:
    """Surname -> member_id, checked against each member's own vote years.

    Labels give title + surname ("COUNCILWOMAN GILMORE RICHARDSON"), sometimes
    a full name in the caption ("COUNCILMAN WILLIAM K. GREENLEE, CHAIR"). The
    longest token suffix that names a member wins. Unresolvable labels come
    back None and are counted, never guessed.
    """
    SPECIAL = {  # member_id -> extra surname keys
        "johnson_kenyatta": ["johnson"], "clarke_darrell": ["clarke"],
        "verna_anna": ["verna"], "quinones_sanchez": ["quinones sanchez", "sanchez", "quinones"],
        "reynolds_brown": ["reynolds brown", "brown"], "gilmore_richardson": ["gilmore richardson", "richardson"],
        "o_neill": ["o neill", "oneill"], "dicicco": ["di cicco"], "o_brien": ["o brien", "obrien"], "o_rourke": ["o rourke", "orourke"],
    }

    def __init__(self, votes_csv: str = "data/processed/votes.csv"):
        years = defaultdict(set)
        with open(votes_csv, newline="") as fh:
            for r in csv.DictReader(fh):
                years[r["member_id"]].add(int(r["year"]))
        self.span = {m: (min(y), max(y)) for m, y in years.items()}
        self.keys = defaultdict(set)
        for m in self.span:
            base = "green" if m.startswith("green_") else m.replace("_", " ")
            for k in [base] + self.SPECIAL.get(m, []):
                self.keys[k].add(m)

    def resolve(self, label: str, year: int) -> str | None:
        name = re.sub(TITLE, " ", label.upper())
        name = re.sub(r",.*$", "", name)                       # ", CHAIR", ", JR."
        toks = _fold(name).split()
        toks = [t for t in toks if t not in {"jr", "sr", "chair", "the"}]
        for n in range(min(3, len(toks)), 0, -1):
            cands = self.keys.get(" ".join(toks[-n:]))
            if not cands:
                continue
            # Allow a year of slack: the vote record bounds a member's term from
            # inside, and committee work can precede a first floor vote.
            live = [m for m in cands if self.span[m][0] - 1 <= year <= self.span[m][1] + 1]
            if len(live) == 1:
                return live[0]
            if len(cands) == 1 and not live:
                return None                                   # name fits, years don't
        return None


# ------------------------------------------------------------------ parse

FILE_NO = re.compile(r"\b(?:Bills?|Resolutions?|Nos?\.?|Numbers?)\s*(?:Nos?\.?|Numbers?)?\s*"
                     r"((?:\d{6}(?:-A+)?(?:\s*(?:,|and|&)\s*)?)+)", re.I)
IN_FAVOR = re.compile(r"\b(?:all|those)\s+(?:those\s+)?in\s+favor\b|\bin favor (?:will|say|signify)", re.I)
MOVE = re.compile(r"\bI\s+(?:would\s+)?(?:like\s+to\s+|hereby\s+)?(?:move|make\s+a\s+motion|ask for approval|request approval|offer\s+(?:an?\s+)?amendments?)\b|\bso moved\b", re.I)
# A member's answer at "opposed?", not the chair asking it.
DISSENT = re.compile(r"^(?:no|nay)\b(?!\s+response)|\bI (?:vote|am voting) (?:no|nay)\b|\bI(?:'m| am) opposed\b|\brecord (?:reflect|show)s? (?:that )?I (?:vote|voted|am) (?:no|nay|opposed)", re.I)
OPPOSED = re.compile(r"\bopposed\??", re.I)
CARRIED = re.compile(r"ayes have it|motion carries|motion is carried|(?:is|are) (?:approved|adopted)|motion passes|"
                     r"majority passes|motion does carry|motion carried|bill passes|(?:are|were) none opposed|will be reported|(?:is|be) reported out", re.I)
ABSTAIN_SELF = re.compile(r"^(?:abstention|abstain|I(?:'m| am| will| would like to)?\s+(?:abstain|recus)|.{0,80}\brecuse myself)", re.I)
ABSTAIN_NOTED = re.compile(r"(?:Councilman|Councilwoman|Councilmember|Council President)\s+([A-Z][\w'\u2019.\- ]+?)\s+(?:has\s+)?(?:abstain|recus)", re.I)
FAILED = re.compile(r"nays have it|noes have it|motion fails|motion is defeated|motion does not carry", re.I)
SECOND_TURN = re.compile(r"^(?:I\s+)?second(?:ed)?(?:\s+(?:the|that)\s+motion)?[.!]?$|^Second\b", re.I)
NOTED_SECOND = re.compile(r"(?:Councilman|Councilwoman|Councilmember|Council President)\s+([A-Z][\w'’.\- ]+?)\s+(?:has\s+)?seconded", re.I)


def file_numbers(text: str) -> list[str]:
    """Every file number after the first "Bill No."-style anchor. A long list
    ("Bill Nos. 220906, 220939, ... and 220974") crosses page breaks, so the
    list itself can't be the pattern; six-digit tokens after an anchor are file
    numbers (phone numbers and dates in leaked page furniture aren't six digits)."""
    m = FILE_NO.search(text)
    if not m:
        return []
    return list(dict.fromkeys(re.findall(r"(?<![\d-])\d{6}(?:-A+)?(?![\d-])", text[m.start():])))


def motion_kind(text: str) -> str:
    t = text.lower()
    if "amend" in t and "favorabl" not in t:
        return "amend"
    if "unfavorabl" in t:
        return "unfavorable"
    if "without recommendation" in t or "no recommendation" in t:
        return "without_recommendation"
    if "favorabl" in t and "amend" in t:
        return "favorable_as_amended"
    if "favorabl" in t and "suspen" in t:
        return "favorable_rule_suspension"
    if "favorabl" in t:
        return "favorable"
    if re.search(r"\b(hold|held|table)\b", t):
        return "hold"
    if "recess" in t:
        return "recess"
    if "adjourn" in t:
        return "adjourn"
    return "other"


def parse_rolls(T: list[tuple[str, str]], members: Members, year: int) -> list[dict]:
    """Attendance rolls: the chair asks for the roll, the clerk calls names.

    Returns [{'at': turn index of the call, 'end': index after the last answer,
    'kind': 'attendance'|'vote', 'calls': {member_id: answer}}].
    """
    rolls, i = [], 0
    while i < len(T):
        if not re.search(r"call (?:the|a) roll|roll call", T[i][1], re.I):
            i += 1
            continue
        calls, j, last = {}, i + 1, i
        while j < len(T) and j < i + 80:
            spk, said = T[j]
            called = re.search(r"(?:Councilm[ae]n|Councilwoman|Councilmember|Council President|Chair(?:man|woman)?|Vice[- ]Chair)\s+"
                               r"([A-Z][\w'’\- .]+?)\.?(?:\s*\(No response\.\))?\s*$", said) if spk in ("THE CLERK", "") or "CHAIR" in spk.upper() else None
            if called:
                who = members.resolve(called.group(1), year)
                if who:
                    if "(No response" in said:
                        calls[who] = "no_response"
                        last = j
                    elif j + 1 < len(T):
                        nspk, nsaid = T[j + 1]
                        ans = nsaid.split(".")[0].strip().lower() if nspk else nsaid.strip().lower()
                        if nspk and members.resolve(nspk, year) == who or ans.startswith("(no response"):
                            calls[who] = ("no_response" if ans.startswith("(no response")
                                          else "present" if re.match(r"(i am |i'm )?(present|here)", ans)
                                          else "aye" if re.match(r"(aye|yes|yea)", ans)
                                          else "nay" if re.match(r"(no|nay)\b", ans)
                                          else "abstain" if "abstain" in ans
                                          else "other:" + ans[:30])
                            last = j + 1
                j += 1
                continue
            # The chair answering their own name ("I am present") closes the roll.
            if re.search(r"\b(?:I am|I'm) present\b", said, re.I) and spk:
                who = members.resolve(spk, year)
                if who:
                    calls.setdefault(who, "present")
                    last = j
                break
            if j - last > 3:
                break
            j += 1
        if calls:
            answers = Counter(v for v in calls.values())
            kind = "vote" if answers["aye"] + answers["nay"] > answers["present"] else "attendance"
            rolls.append({"at": i, "end": last + 1, "kind": kind, "calls": calls})
        i = max(i + 1, last + 1)
    return rolls


def caption_present(front: str, members: Members, year: int) -> list[str]:
    # Older captions are mixed case and run straight into the court reporter's
    # letterhead or the witness index.
    m = re.search(r"PRESENT\s*:(.*?)(?:ALSO PRESENT|(?:BILLS?|RESOLUTIONS?)\s*(?:NOS?\.?)?\s*:?\s*\d|- - -|"
                  r"WITNESS|INDEX|Incorporated|\b(?:[A-Z] ){3}|$)", front, re.S | re.I)
    if not m:
        return []
    out = []
    for name in re.split(r"\b(?:COUNCIL\s*(?:MAN|WOMAN|MEMBER|PERSON)|COUNCIL PRESIDENT)\b", m.group(1), flags=re.I)[1:]:
        who = members.resolve(name.split(",")[0], year)
        if who and who not in out:
            out.append(who)
    return out


CAPTION_DATE_WORDS = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})")
CAPTION_DATE_NUMERIC = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def caption_dates(front: str) -> list:
    """Every date written in the front matter, in either form, as (position, date)."""
    out = []
    for m in CAPTION_DATE_WORDS.finditer(front):
        try:
            out.append((m.start(), datetime.strptime(" ".join(m.groups()), "%B %d %Y").date()))
        except ValueError:
            pass
    for m in CAPTION_DATE_NUMERIC.finditer(front):
        try:
            out.append((m.start(), datetime(int(m.group(3)), int(m.group(1)), int(m.group(2))).date()))
        except ValueError:
            pass
    return sorted(out)


def hearing_date(r: dict, front: str) -> tuple[str, str]:
    """(ISO date, source): the page-1 caption, then the filename, then the listing.

    The caption date is the FIRST date on the page, in words ("December 12, 2000") or
    in figures ("12/12/2000"). Taking the first written-out date instead misread a
    caption dated 12/12/2000 as 1999-12-16, a date quoted in the resolution below it."""
    listed_year = int(r["hearing_date"][-4:])
    found = caption_dates(front)
    if found:
        d = found[0][1]
        # A stenographer's typo ("November 19, 2044") or a misfiled
        # transcript; the caption is trusted only within a year of the listing.
        if abs(d.year - listed_year) <= 1:
            return d.isoformat(), "caption"
    m = re.search(r"(\d{2})(\d{2})(\d{2})(?:\D*\.pdf)$", r["file_name"]) or re.search(r"(\d{2})(\d{2})[a-z](\d)\.pdf$", r["file_name"])
    if m and len(m.group(3)) == 2:
        try:
            return datetime.strptime("".join(m.groups()), "%m%d%y").date().isoformat(), "filename"
        except ValueError:
            pass
    return datetime.strptime(r["hearing_date"], "%m/%d/%Y").date().isoformat(), "listing"


def parse_transcript(r: dict, members: Members) -> tuple[dict, list[dict]]:
    with open(os.path.join(TXT_DIR, r["key"] + ".txt"), errors="ignore") as fh:
        lines = clean_lines(fh.read())
    front = front_matter(lines)
    date, date_source = hearing_date(r, front)
    year = int(date[:4])
    T = turns(lines)
    rolls = parse_rolls(T, members, year)
    caption = caption_present(front, members, year)
    unresolved = Counter()

    rows, seq = [], 0
    for v in [k for k, (_, said) in enumerate(T) if IN_FAVOR.search(said)]:
        # Look back for the motion: the nearest member turn that moves something.
        mover_at = next((k for k in range(v, max(-1, v - 8), -1)
                         if T[k][0] and MOVE.search(T[k][1])), None)
        if mover_at is None:
            continue
        mover = members.resolve(T[mover_at][0], year)
        if not mover:
            unresolved[T[mover_at][0]] += 1
        span_text = " ".join(s for _, s in T[mover_at:v + 1])
        kind = motion_kind(T[mover_at][1] + " " + span_text)
        if kind == "adjourn":
            continue
        bills = file_numbers(span_text)

        seconder = None
        for k in range(mover_at + 1, v + 1):
            spk, said = T[k]
            if spk and SECOND_TURN.match(said):
                seconder = members.resolve(spk, year)
                break
            noted = NOTED_SECOND.search(said)
            if noted:
                seconder = members.resolve(noted.group(1), year)
                break

        # From the vote call to the chair's ruling: who spoke up, and the result.
        # Recusals are usually announced between the motion and the call.
        opposed, abstained, outcome, end = [], [], "unknown", v
        chair = members.resolve(T[v][0], year) if T[v][0] else None
        for k in range(mover_at + 1, min(len(T), v + 3)):
            spk, said = T[k]
            if spk and ABSTAIN_SELF.search(said.strip()):
                who = members.resolve(spk, year)
                if who:
                    abstained.append(who)
        for k in range(v, min(len(T), v + 10)):
            spk, said = T[k]
            if k == v:                      # the call restates the motion; read only what follows it
                said = said[IN_FAVOR.search(said).end():]
            who = members.resolve(spk, year) if spk else None
            # The chair answering their own "opposed?" with "No. The ayes have it"
            # is a ruling, not a dissent.
            # A dissent is a short answer ("Nay.", "No, Madam Chair"); a speech
            # that says the member will vote no later is about the floor vote.
            if (k > v and who and who != chair and len(said) < 200 and DISSENT.search(said.strip())
                    and not said.strip().endswith("?") and not CARRIED.search(said)):
                opposed.append(who)
            noted = ABSTAIN_NOTED.search(said)
            if noted and members.resolve(noted.group(1), year):
                abstained.append(members.resolve(noted.group(1), year))
            if FAILED.search(said):
                outcome, end = "failed", k
                break
            if CARRIED.search(said) or re.search(r"hearing none", said, re.I) and k > v:
                outcome, end = "carried", k
                break

        roll = next((rl for rl in reversed(rolls) if rl["at"] < v), None)
        vote_roll = next((rl for rl in rolls if rl["kind"] == "vote" and v < rl["at"] <= end + 2), None)
        seq += 1
        base = {
            "file_numbers": " ".join(bills), "committee": r["legistar_committee"],
            "hearing_date": date, "motion_seq": seq, "motion": kind, "outcome": outcome,
            "transcript_key": r["key"], "turn": mover_at,
        }
        roles: dict[str, str] = {}
        if vote_roll:
            vote_basis = "roll_call"
            for m, a in vote_roll["calls"].items():
                roles[m] = {"aye": "aye", "nay": "nay", "abstain": "abstain"}.get(a, "absent_at_roll" if a == "no_response" else a)
        else:
            vote_basis = "voice_dissent_recorded" if opposed or abstained else "voice_unanimous"
            if roll and roll["kind"] == "attendance":
                presence_basis = "roll"
                for m, a in roll["calls"].items():
                    roles[m] = "present" if a == "present" else "absent_at_roll"
            else:
                presence_basis = "caption" if caption else "none"
                for m in caption:
                    roles[m] = "present"
            for m in opposed:
                roles[m] = "opposed"
            for m in abstained:
                roles[m] = "abstain"
        presence = "roll" if vote_roll else presence_basis
        if seconder and roles.get(seconder) not in ("opposed", "abstain", "nay"):
            roles[seconder] = "seconder"
        if mover and roles.get(mover) not in ("opposed", "abstain", "nay"):
            roles[mover] = "mover"
        abstained = list(dict.fromkeys(abstained))
        for m, role in sorted(roles.items()):
            rows.append({**base, "member_id": m, "role": role,
                         "vote_basis": vote_basis, "presence_basis": presence})

    # An amendment motion often names no bill ("I offer an amendment on behalf
    # of..."); it amends the bill the next as-amended motion reports out.
    for i, row in enumerate(rows):
        if not row["file_numbers"] and row["motion"] == "amend":
            nxt = next((x for x in rows[i:] if x["motion_seq"] > row["motion_seq"] and x["file_numbers"]), None)
            if nxt:
                row["file_numbers"] = nxt["file_numbers"]

    hearing = {
        "transcript_key": r["key"], "committee": r["legistar_committee"],
        "transcript_room_committee": r["committee"], "hearing_date": date,
        "date_source": date_source, "listed_date": datetime.strptime(r["hearing_date"], "%m/%d/%Y").date().isoformat(),
        "file_name": r["file_name"], "url": r["url"],
        "n_motions": seq, "n_rolls": len(rolls),
        "n_vote_rolls": sum(rl["kind"] == "vote" for rl in rolls),
        "caption_present": " ".join(caption),
        "unresolved_labels": "; ".join(f"{k} x{n}" for k, n in unresolved.items()),
    }
    return hearing, rows


# ------------------------------------------------------------------ Legistar join

def legistar_index():
    """{file_number: set(type)} and {(file_number, iso date): [committee bodies]}."""
    files = set()
    with open("data/processed/legislation.csv", newline="") as fh:
        for r in csv.DictReader(fh):
            files.add(r["file_number"])
    acts = defaultdict(list)
    with open("data/processed/actions.csv", newline="") as fh:
        for r in csv.DictReader(fh):
            if "ommittee" in r["body"]:
                try:
                    d = datetime.strptime(r["action_date"], "%m/%d/%Y").date().isoformat()
                except ValueError:
                    continue
                acts[(r["file_number"], d)].append(r["body"])
    return files, acts


def explode(rows: list[dict], files: set, acts: dict) -> list[dict]:
    """One row per (file_number, member, motion); `legistar_action_matched` says
    whether Legistar has a committee action for that bill on the hearing date."""
    out = []
    for r in rows:
        nums = r["file_numbers"].split() or [""]
        for f in nums:
            # Legistar files a bill amended in committee under "-A" ("-AA" for a
            # second amendment) and keeps no row for the original number, while
            # the transcript reads the number as introduced.
            f = next((c for c in (f, f + "-A", f + "-AA") if c in files), f) if f else f
            out.append({**{k: v for k, v in r.items() if k != "file_numbers"},
                        "file_number": f,
                        "in_legistar": str(f in files).lower() if f else "",
                        "legistar_action_matched": str(bool(acts.get((f, r["hearing_date"])))).lower() if f else ""})
    return out


FIELDS = ["file_number", "committee", "hearing_date", "motion_seq", "motion", "outcome",
          "member_id", "role", "vote_basis", "presence_basis", "in_legistar",
          "legistar_action_matched", "transcript_key", "turn"]


def run(rows_in: list[dict], write: bool) -> None:
    members = Members()
    files, acts = legistar_index()
    hearings, votes, errors = [], [], []
    for r in rows_in:
        if not os.path.exists(os.path.join(TXT_DIR, r["key"] + ".txt")):
            continue
        try:
            h, rows = parse_transcript(r, members)
        except Exception as e:                      # one bad PDF must not stop the run
            errors.append(f"{r['key']} {r['file_name']}: {e!r}")
            continue
        hearings.append(h)
        votes += explode(rows, files, acts)
    census(hearings, votes, errors)
    if write:
        hearings.sort(key=lambda h: (h["hearing_date"], h["committee"], h["transcript_key"]))
        votes.sort(key=lambda v: (v["hearing_date"], v["transcript_key"], v["motion_seq"], v["file_number"], v["member_id"]))
        for path, rows, fields in ((OUT_HEARINGS, hearings, list(hearings[0])), (OUT_VOTES, votes, FIELDS)):
            with open(path, "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)
            print(f"wrote {path}: {len(rows)} rows")
        shutil.copyfile(MANIFEST, OUT_MANIFEST)
        print(f"wrote {OUT_MANIFEST}")
        if os.path.exists(FIRST_SEEN):
            shutil.copyfile(FIRST_SEEN, OUT_FIRST_SEEN)
            print(f"wrote {OUT_FIRST_SEEN}")


def census(hearings: list[dict], votes: list[dict], errors: list[str]) -> None:
    motions = {(v["transcript_key"], v["motion_seq"]) for v in votes}
    by_motion = defaultdict(list)
    for v in votes:
        by_motion[(v["transcript_key"], v["motion_seq"])].append(v)
    first = {k: rs[0] for k, rs in by_motion.items()}
    print(f"hearings parsed: {len(hearings)}   with >=1 motion: {sum(h['n_motions'] > 0 for h in hearings)}"
          f"   errors: {len(errors)}")
    print(f"motions: {len(motions)}   member rows: {len(votes)}")
    for field in ("motion", "outcome", "vote_basis", "presence_basis"):
        print(f"  {field}: " + ", ".join(f"{k}={n}" for k, n in Counter(r[field] for r in first.values()).most_common()))
    print("  roles: " + ", ".join(f"{k}={n}" for k, n in Counter(v["role"] for v in votes).most_common()))
    has_mover = sum(any(x["role"] == "mover" for x in rs) for rs in by_motion.values())
    has_second = sum(any(x["role"] == "seconder" for x in rs) for rs in by_motion.values())
    with_bill = [r for r in first.values() if r["file_number"]]
    print(f"  mover resolved {has_mover}/{len(by_motion)}, seconder named {has_second}/{len(by_motion)}")
    print(f"  motions naming a bill {len(with_bill)}/{len(first)}; in Legistar "
          f"{sum(r['in_legistar'] == 'true' for r in with_bill)}; committee action that day "
          f"{sum(r['legistar_action_matched'] == 'true' for r in with_bill)}")
    print(f"  hearings with a vote roll call: {sum(h['n_vote_rolls'] > 0 for h in hearings)}; "
          f"date from caption {sum(h['date_source'] == 'caption' for h in hearings)}, "
          f"caption != listing {sum(h['hearing_date'] != h['listed_date'] for h in hearings)}")
    unres = Counter()
    for h in hearings:
        for part in filter(None, h["unresolved_labels"].split("; ")):
            unres[part.rsplit(" x", 1)[0]] += int(part.rsplit(" x", 1)[1])
    if unres:
        print("  unresolved mover labels: " + ", ".join(f"{k}={n}" for k, n in unres.most_common(10)))
    for e in errors[:10]:
        print("  ERROR " + e)


def stratified(rows: list[dict], n: int) -> list[dict]:
    """About n transcripts spread evenly over years, committees mixed within a year."""
    by_year = defaultdict(list)
    for r in sorted(rows, key=lambda r: (r["committee"], r["hearing_date"])):
        by_year[r["year"]].append(r)
    per = max(1, n // max(1, len(by_year)))
    out = []
    for y in sorted(by_year):
        rs = by_year[y]
        step = max(1, len(rs) // per)
        out += rs[::step][:per]
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "parse"
    rows = manifest()
    if cmd == "fetch":
        cmd_fetch(rows)
    elif cmd == "sample":
        pick = stratified(rows, int(sys.argv[2]) if len(sys.argv) > 2 else 40)
        cmd_fetch(pick)
        run(pick, write=False)
    elif cmd == "parse":
        run(rows, write=True)
    else:
        sys.exit(__doc__)
