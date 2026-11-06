"""What KIND of item is this? The `work_kind` field on every bill record.

Ceremonial resolutions, hearing authorizations, appointments and substantive
legislation all show up in Legistar as "Resolution", and counting them
together makes a member who hands out proclamations look as productive as one
who writes code changes. Every rule is a named pattern, and
`classify_work_kind` returns the rule that fired, so a disputed count can be
traced to a line.

The harvester applies this when it builds the records; it is published here so
the classification can be audited and reused (e.g. on another legislature's
titles). Patterns match the lower-cased, whitespace-collapsed title.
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
