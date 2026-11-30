"""Derive data/council_roster.csv from sponsors/legislation/votes.

Per-member first/last active dates come only from dates that reflect the
member's OWN action: when they introduced a bill (legislation.csv's
file_created) or cast a recorded roll-call vote (data/processed/votes.csv's
action_date). final_action is deliberately excluded — it is the bill's own
lifecycle date (e.g. a mayoral signature), which can postdate a sponsor's
departure by months and would overstate how long they served.
data/processed/first_seen.csv is also unused for this purpose: its dates are
harvest-import timestamps, not legislative dates.

Isolated vs. clustered start/exit dates are flagged in the evidence column so
mid-term turnover is visible to a human reviewer rather than silently
absorbed into a fixed-term assumption. Known name-variant merges (verified
against the raw sponsor-name strings, not assumed) are applied via
MERGE_ALIASES and recorded in data/council_roster_alias_map.csv.
"""
import csv
from collections import defaultdict
from datetime import datetime

LEGISLATION_CSV = "data/processed/legislation.csv"
SPONSORS_CSV = "data/processed/sponsors.csv"
VOTES_CSV = "data/processed/votes.csv"
ROSTER_CSV = "data/council_roster.csv"
ALIAS_MAP_CSV = "data/council_roster_alias_map.csv"
# Hand-curated from Wikipedia (data, not code): Legistar carries surnames only.
MEMBERS_CSV = "data/council_members.csv"
MEMBER_COLUMNS = ["first_name", "full_name", "council_terms", "president_terms"]

CORPUS_RELIABLE_FROM = "2000-01-01"  # the record starts here since the 2026-10-28 backfill
LOW_ACTIVITY_THRESHOLD = 20

# (alias_slug, canonical_slug, reason) — verified against raw legistar_name
# strings before merging, never assumed from slug similarity alone.
MERGE_ALIASES = [
    ("sanchez", "qui_ones_s_nchez",
     "Legistar rendered her name as bare 'Councilmember Sanchez' on 7 items "
     "2020-09-24..2021-11-18; all 7 fall inside qui_ones_s_nchez's window and "
     "her other 696 items all render as the full 'Councilmember Quiñones "
     "Sánchez'."),
]


def parse_date(s):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%m/%d/%Y")
    except ValueError:
        return None


def load_legislation():
    legis = {}
    with open(LEGISLATION_CSV) as f:
        for row in csv.DictReader(f):
            legis[row["file_number"]] = row
    return legis


def collect_member_activity(legis):
    names = defaultdict(set)
    signed = defaultdict(int)
    prime = defaultdict(int)
    dates = defaultdict(list)  # slug -> [(date, source, file_number)]
    unmatched_sponsor_rows = 0

    with open(SPONSORS_CSV) as f:
        for row in csv.DictReader(f):
            fn, slug, name, role = (
                row["file_number"], row["member_id"],
                row["legistar_name"], row["role"],
            )
            legislation_row = legis.get(fn)
            if not legislation_row:
                unmatched_sponsor_rows += 1
                continue
            names[slug].add(name)
            signed[slug] += 1
            if role == "prime":
                prime[slug] += 1
            introduced = parse_date(legislation_row["file_created"])
            if introduced:
                dates[slug].append((introduced, "introduced", fn))

    n_votes = defaultdict(int)
    with open(VOTES_CSV) as f:
        for row in csv.DictReader(f):
            slug = row["member_id"]
            names[slug].add(row["legistar_name"])
            n_votes[slug] += 1
            # "Absent" rows record that a roll call happened, not that this
            # member acted that day — excluded from date evidence so an
            # absence can't be read as their first or last active date.
            if row["vote"] == "Absent":
                continue
            voted = parse_date(row["action_date"])
            if voted:
                dates[slug].append((voted, "voted", row["file_number"]))

    return names, signed, prime, n_votes, dates, unmatched_sponsor_rows


def apply_merges(names, signed, prime, n_votes, dates):
    alias_rows = []
    merge_notes = defaultdict(list)
    for alias_slug, canonical_slug, reason in MERGE_ALIASES:
        if alias_slug not in names:
            continue
        names[canonical_slug] |= names.pop(alias_slug)
        signed[canonical_slug] += signed.pop(alias_slug)
        prime[canonical_slug] += prime.pop(alias_slug, 0)
        n_votes[canonical_slug] += n_votes.pop(alias_slug, 0)
        dates[canonical_slug].extend(dates.pop(alias_slug))
        alias_rows.append((alias_slug, canonical_slug, reason))
        merge_notes[canonical_slug].append(reason)
    return alias_rows, merge_notes


def build_rows(names, signed, prime, n_votes, dates, merge_notes):
    overall_max = max(d for dl in dates.values() for d, _, _ in dl).date()

    by_first = defaultdict(list)
    by_last = defaultdict(list)
    windows = {}
    for slug in names:
        dl = sorted(dates[slug])
        first_d = dl[0][0].date()
        last_d = dl[-1][0].date()
        windows[slug] = (first_d, last_d)
        by_first[first_d].append(slug)
        by_last[last_d].append(slug)

    rows = []
    for slug in sorted(names):
        first_d, last_d = windows[slug]
        evidence = []

        if slug in merge_notes:
            evidence.append(
                f"multi-name: {' | '.join(sorted(names[slug]))} — "
                f"{' '.join(merge_notes[slug])}"
            )
        elif len(names[slug]) > 1:
            evidence.append(
                f"multi-name: {' | '.join(sorted(names[slug]))} "
                "(title change, same person)"
            )

        if last_d == overall_max:
            evidence.append("still active as of corpus max date")
        else:
            cluster = sorted(s for s in by_last[last_d] if s != slug)
            if cluster:
                evidence.append(
                    f"exit shared with {len(cluster)} other member(s) on "
                    f"same date ({', '.join(cluster)}) — FLAG: review as "
                    "term-end or mass departure"
                )
            else:
                evidence.append(
                    "isolated exit date, no other member matches — FLAG: "
                    "review, possible resignation"
                )

        start_cluster = sorted(s for s in by_first[first_d] if s != slug)
        if start_cluster:
            evidence.append(
                f"start shared with {len(start_cluster)} other member(s) on "
                f"same date ({', '.join(start_cluster)})"
            )
        else:
            evidence.append(
                "isolated start date, no other member matches — FLAG: "
                "review, possible appointment or corpus boundary"
            )

        if str(first_d) < CORPUS_RELIABLE_FROM:
            evidence.append(
                "first_seen predates reliable corpus coverage (2019+) — "
                "treat as LOWER BOUND on true start, not confirmed"
            )

        if n_votes[slug] == 0:
            evidence.append(
                "FLAG: zero recorded votes — check whether this member "
                "ever appears in a roll call"
            )
        elif signed[slug] < LOW_ACTIVITY_THRESHOLD:
            evidence.append(
                f"FLAG: very low activity ({signed[slug]} items) — "
                "possible brief appointment"
            )

        rows.append({
            "slug": slug,
            "legistar_name": " | ".join(sorted(names[slug])),
            "first_seen": str(first_d),
            "last_seen": str(last_d),
            "n_items_signed": signed[slug],
            "n_items_prime": prime[slug],
            "evidence": "; ".join(evidence),
        })
    return rows


def main():
    legis = load_legislation()
    names, signed, prime, n_votes, dates, unmatched = collect_member_activity(legis)
    if unmatched:
        print(f"WARNING: {unmatched} sponsor row(s) had no matching "
              f"legislation.csv file_number and were dropped")
    alias_rows, merge_notes = apply_merges(names, signed, prime, n_votes, dates)
    rows = build_rows(names, signed, prime, n_votes, dates, merge_notes)

    with open(MEMBERS_CSV, encoding="utf-8") as f:
        members = {r["slug"]: r for r in csv.DictReader(f)}
    missing = [r["slug"] for r in rows if r["slug"] not in members]
    if missing:
        print(f"WARNING: no {MEMBERS_CSV} row for {missing} -- add their names and terms")
    for r in rows:
        r.update({c: members.get(r["slug"], {}).get(c, "") for c in MEMBER_COLUMNS})

    fieldnames = ["slug", "first_name", "full_name", "legistar_name",
                  "first_seen", "last_seen", "n_items_signed", "n_items_prime",
                  "council_terms", "president_terms", "evidence"]
    with open(ROSTER_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    with open(ALIAS_MAP_CSV, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["alias_slug", "canonical_slug", "reason"])
        w.writerows(alias_rows)

    print(f"wrote {len(rows)} rows to {ROSTER_CSV}")
    flagged = [r for r in rows if "FLAG" in r["evidence"]]
    print(f"{len(flagged)} rows contain a FLAG")


if __name__ == "__main__":
    main()
