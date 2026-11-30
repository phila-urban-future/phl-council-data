"""Classification layer: what KIND of item is this, and what issue is it about.

Two independent axes, deliberately kept apart:

  * `work_kind` — what the item DOES. Ceremonial resolutions, hearing
    authorizations, appointments and substantive legislation all show up in
    Legistar as "Resolution", and counting them together makes a member who
    hands out proclamations look as productive as one who writes code changes.

  * `issue_bucket` — what the item is ABOUT, rolled up from Legistar's own
    933-term Index vocabulary into a short list a reader can actually use.
    The Index is applied by the Clerk, so the bucketing is a rollup of someone
    else's classification rather than our own reading of titles.

Both are auditable: every rule is a named pattern, and `classify_work_kind`
returns the rule that fired so a disputed count can be traced to a line.
"""
from __future__ import annotations

import json
import re

# ---------------------------------------------------------------- work kind

CEREMONIAL = [
    ("honoring", r"^\s*(honoring|in honor of)\b"),
    ("recognizing", r"^\s*recognizing\b"),
    ("congratulating", r"^\s*congratulat"),
    ("celebrating", r"^\s*celebrat"),
    ("commending", r"^\s*commend"),
    ("proclaiming", r"^\s*proclaim"),
    ("designating_day", r"^\s*(designating|declaring)\b.*\b(day|week|month|year)\b"),
    ("memorial", r"^\s*(mourning|remembering|memorializing|expressing (the )?(deep(est)? )?(condolences|sympath))"),
    ("welcoming", r"^\s*(welcoming|saluting|thanking|extending)\b"),
    ("street_naming", r"^\s*(re)?naming\b.*\b(block|street|way|plaza|square|corner|park|recreation center)\b"),
    ("birthday_anniversary", r"^\s*(celebrating|marking)\b.*\banniversar"),
]

HEARING_AUTH = [
    ("hearing_authorization",
     r"^\s*authorizing\b.*\b(committee|council)\b.*\b(hold|conduct)\b.*\bhearing"),
    ("hearing_generic", r"^\s*(calling for|directing)\b.*\bhearing"),
]

APPOINTMENT = [
    ("appointment", r"^\s*(approving|confirming)\b.*\b(re-?)?appointment\b"),
    ("nomination", r"^\s*(approving|confirming)\b.*\bnomination\b"),
]

ADVOCACY = [
    ("urging", r"^\s*(urging|calling (up)?on|requesting)\b"),
    ("opposing_supporting", r"^\s*(opposing|supporting|endorsing)\b"),
]

PROCEDURAL = [
    ("rules_amendment", r"^\s*amending\b.*\brules of (the )?council\b"),
    ("charter_ballot", r"^\s*(proposing|providing)\b.*\b(ballot|charter)\b"),
    ("adjournment", r"^\s*(adjourn|scheduling|setting)\b.*\b(session|meeting|recess)\b"),
]

ZONING_MAP = [
    ("zoning_map_change",
     r"amend(ing)? the philadelphia zoning maps\b|by changing the zoning designation"),
]

CODE_AMENDMENT = [
    ("code_amendment", r"^\s*amending\b.*\bphiladelphia code\b"),
    ("code_amendment_title", r"^\s*amending\b.*\btitle \d+\b"),
    ("new_chapter", r"^\s*(adding|creating|establishing)\b.*\bchapter\b"),
]

FISCAL = [
    ("appropriation", r"^\s*(making|authorizing)\b.*\b(appropriat|transfers? in appropriat)"),
    ("budget", r"^\s*(adopting|approving)\b.*\b(operating|capital) (budget|program)\b"),
    ("bond_loan", r"^\s*(authorizing|providing)\b.*\b(bonds?|loan|borrow)\b"),
]

LAND = [
    ("land_disposition",
     r"^\s*authorizing\b.*\b(sale|conveyance|transfer|acquisition|lease)\b.*\b(propert|land|premises)\b"),
    ("street_vacation", r"\bstrik(e|ing) from the city plan\b|\bvacat(e|ing)\b.*\bstreet\b"),
    ("city_plan", r"\bcity plan\b"),
]

CONTRACT = [
    ("contract", r"^\s*authorizing\b.*\b(agreement|contract|memorandum of understanding)\b"),
]

# Order matters: the first matching group wins. Zoning-map and code-amendment
# tests run before the generic "authorizing ..." land/contract tests because a
# remapping bill's title often contains both.
RULE_GROUPS = [
    ("zoning_map", ZONING_MAP),
    ("ceremonial", CEREMONIAL),
    ("hearing_authorization", HEARING_AUTH),
    ("appointment", APPOINTMENT),
    ("procedural", PROCEDURAL),
    ("advocacy", ADVOCACY),
    ("code_amendment", CODE_AMENDMENT),
    ("fiscal", FISCAL),
    ("land_disposition", LAND),
    ("contract", CONTRACT),
]

# Which work kinds count as substantive lawmaking for a scorecard.
SUBSTANTIVE = {"zoning_map", "code_amendment", "fiscal", "land_disposition",
               "contract", "other_substantive"}
CHEAP = {"ceremonial"}


def classify_work_kind(title: str, type_: str,
                        index_terms: list[str] | None = None) -> tuple[str, str]:
    """Return (work_kind, rule_that_fired).

    Zoning-map bills are the union of two independent levers: the ZONING_MAP
    title regex, and the Clerk's own "Zoning Maps" index tag. Recomputed
    2026-09-19 against the full 7,838-item corpus: the title regex alone hits
    195 (11 of them mayor's-transmittal COMMUNICATIONs, excluded above), the
    index term alone hits 111, both hit 109, and exactly 2 file numbers
    (250716, 260074) carry the index tag but a title the regex can never
    match — one framed as amending a prior ordinance's City Plan section, the
    other leading with a new Code section rather than "changing the zoning
    designation". Without the index-term fallback below, those two fall
    through to land_disposition and other_substantive respectively. The index check runs before the other RULE_GROUPS so
    it isn't shadowed by a more generic pattern like `city_plan`.
    """
    t = re.sub(r"\s+", " ", (title or "")).strip().lower()
    if (type_ or "").upper() == "COMMUNICATION":
        return "communication", "type=COMMUNICATION"
    # One loop over RULE_GROUPS, relying on the ordering it already declares
    # (zoning_map first) rather than re-asserting that order with a second,
    # separate walk of ZONING_MAP plus a skip-hack to avoid double-checking
    # it (simplified 2026-09-19 /code-review — the two-loop version worked,
    # it just did the same job twice). The index-term fallback only makes
    # sense for the zoning_map group specifically, so it's checked right
    # here, the one place RULE_GROUPS' own patterns for that group just
    # missed.
    for group, rules in RULE_GROUPS:
        for name, pat in rules:
            if re.search(pat, t):
                return group, name
        if group == "zoning_map" and index_terms and "Zoning Maps" in index_terms:
            return group, "zoning_map_index_only"
    if (type_ or "").lower().startswith("bill"):
        return "other_substantive", "fallback:bill"
    return "other_resolution", "fallback:resolution"


# ------------------------------------------------------------- issue buckets
#
# Rolled up from the Index vocabulary. Patterns are matched against the index
# TERM, not the bill title. A bill with no index term falls back to a title
# match, and then to "unclassified" — which is reported, not hidden.

ISSUE_RULES = [
    ("Zoning — map changes", [r"^zoning maps$"]),
    ("Zoning — text & overlays", [
        r"\bzoning\b", r"overlay", r"special (district )?controls", r"\bfar\b",
        r"development standards", r"land subdivision", r"zoning board"]),
    ("Housing", [
        r"\bhousing\b", r"landlord", r"\btenant", r"\brent\b", r"rental",
        r"eviction", r"homeless", r"\bhomeown", r"foreclos", r"lead paint",
        r"inclusionary", r"habitability"]),
    ("Land & property disposition", [
        r"land bank", r"redevelopment (area|authority|proposals)", r"urban renewal",
        r"vacant", r"\bland\b", r"city-owned", r"surplus propert",
        r"property review", r"tax delinquen"]),
    ("Transportation & streets", [
        r"\bstreet", r"\btraffic\b", r"bicycle", r"\bbike", r"pedestrian",
        r"transit", r"septa", r"\bbus\b", r"one way", r"speed", r"crosswalk",
        r"complete streets", r"right of way", r"sidewalk", r"vision zero",
        r"transportation", r"\bamtrak\b", r"scooter", r"\bfare"]),
    ("Parking", [r"parking", r"valet", r"loading zone", r"towing", r"\bmeter"]),
    ("Development & economy", [
        r"economic development", r"commerce", r"business improvement",
        r"neighborhood improvement", r"tax increment", r"keystone opportunity",
        r"empowerment zone", r"workforce", r"job creation", r"industrial"]),
    ("Taxes & budget", [
        r"\btax\b", r"\btaxes\b", r"budget", r"appropriation", r"revenue",
        r"\bfund\b", r"bond", r"fiscal", r"assessment", r"board of revision"]),
    ("Licenses & inspections", [
        r"licens", r"inspection", r"\bpermit", r"code enforcement",
        r"demolition", r"contractor", r"construction"]),
    ("Public safety", [
        r"police", r"\bfire\b", r"firearm", r"\bgun", r"ammunition", r"crime",
        r"violence", r"emergency", r"prison", r"curfew", r"\b911\b",
        r"public safety", r"surveillance"]),
    ("Environment & energy", [
        r"environment", r"\benergy\b", r"\bair\b", r"\bwater\b", r"stormwater",
        r"recycl", r"\bwaste\b", r"climate", r"solar", r"electric vehicle",
        r"\btree", r"green", r"sustainab", r"\bnoise\b", r"litter"]),
    ("Health & human services", [
        r"health", r"\bhospital", r"\bmedic", r"opioid", r"addiction",
        r"human services", r"\bfood\b", r"nutrition", r"childcare", r"\bchild care"]),
    ("Education & youth", [r"school", r"educat", r"\byouth\b", r"librar", r"student"]),
    ("Labor & workforce", [
        r"\blabor\b", r"\bwage", r"employ", r"union", r"collective bargain",
        r"civil service", r"pension", r"paid leave", r"worker"]),
    ("Parks, rec & culture", [
        r"\bpark(s)?\b", r"recreation", r"\bcultur", r"\bart", r"museum",
        r"historic", r"\bmural", r"tourism", r"stadium", r"\barena\b"]),
    ("Government & elections", [
        r"ethics", r"charter", r"ballot", r"election", r"procurement",
        r"contract", r"\bcouncil\b", r"city commission", r"records",
        r"open data", r"technology", r"lobbying"]),
]


def load_index_vocabulary(path="dropdowns.json") -> list[str]:
    """dropdowns.json is committed, hand-refreshed data (like index_bucket
    crosswalk), not a rebuild output. It was never captured from the live
    Legistar dropdown in code — found missing 2026-09-19 and reconstructed
    from index_term.term values already in philacouncil.sqlite, so it only
    knows terms this corpus has already seen. A term Legistar adds that has
    never appeared on a harvested bill will split incorrectly (any of its
    internal commas breaks split_index_terms's greedy match) until this file
    is refreshed against a live advanced-search page's Indexed Under dropdown.
    """
    d = json.load(open(path))
    return [t for t in d["ctl00_ContentPlaceHolder1_lstIndexedUnder"]
            if t and t != "-Select-"]


def split_index_terms(raw: str, vocab: set[str]) -> list[str]:
    """Split Legistar's comma-joined index string.

    Several index TERMS contain commas of their own ("ALLEYS, DRIVEWAYS, AND
    RETAINING WALLS"), so a naive split shreds them into fragments that match
    nothing. Greedily prefer the longest run of comma-separated fragments that
    is itself a known term.
    """
    if not raw:
        return []
    parts = [p.strip() for p in raw.split(",")]
    out, i = [], 0
    while i < len(parts):
        matched = False
        for j in range(min(len(parts), i + 5), i, -1):
            cand = ", ".join(parts[i:j]).strip()
            if cand in vocab:
                out.append(cand)
                i = j
                matched = True
                break
        if not matched:
            if parts[i]:
                out.append(parts[i])
            i += 1
    return out


def issue_bucket(terms: list[str], title: str = "") -> tuple[str, str]:
    """Return (bucket, evidence). Index terms win; title is the fallback."""
    for t in terms:
        low = t.lower()
        for bucket, pats in ISSUE_RULES:
            for p in pats:
                if re.search(p, low):
                    return bucket, f"index:{t}"
    low_title = (title or "").lower()
    for bucket, pats in ISSUE_RULES:
        for p in pats:
            if re.search(p, low_title):
                return bucket, "title"
    return "Unclassified", "none"
