"""Subject area (v2) for every bill: taxonomy/bill_areas.csv.

    python taxonomy/build_areas.py [--legislation data/processed/legislation.csv]

One area per bill, from the bill's topics (taxonomy/bill_topics.csv) and its full title and work_kind
(data/processed/legislation.csv). This replaces the Clerk's older 18-way `issue_bucket` as the way to
sort bills by subject; the bucket stays in legislation.csv for continuity only.

Rules, in order:
  1. work_kind `ceremonial`                       -> ceremonial
  2. title honors or names (HONORARY_RE)         -> ceremonial   (a real street renaming or plan change
                                                     keeps its subject: see PLAN_RE)
  3. otherwise the area most of the bill's topics fall in. Ties: city_property loses to any other
     area (a deal that exists to deliver a policy belongs to the policy); other ties go to the area
     listed first in shared_areas.csv, so the result never depends on dict order.
  4. no topic                                    -> other
"""
import argparse
import collections
import csv
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rules  # noqa: E402

# The area each topic's rule area rolls up to. Every rule area must be listed: a new one in rules.py fails
# here instead of silently landing in `other`.
AREA_OF_RULE_AREA = {
    "Housing & land": "housing_land", "Zoning & land use": "housing_land",
    "Streets & mobility": "transport",
    "Taxes & revenue": "tax_budget", "Budget & finance": "tax_budget",
    "Economic development": "business_econ", "Licensing & regulation": "business_econ",
    "Environment & utilities": "env_energy",
    "Public safety & justice": "safety_justice",
    "Government & elections": "govt_ethics",
    "Health & human services": "health_human",
    "Education": "education",
    "Labor & workforce": "labor",
    "Parks, culture & recreation": "parks_arts",
    "Civic recognition": "ceremonial",
}
# v2: the routine city-business topics leave Housing and Taxes/budget for their own area; one topic
# is placed by its definition rather than by the rule area it was filed under.
TOPIC_AREA_OVERRIDE = {
    "Property disposition & lease (routine)": "city_property",
    "Procurement & contracts": "city_property",
    # rules.py v1.1 files this under Economic development; it is a tax, and tax_budget's definition says so.
    "Business tax policy (BIRT)": "tax_budget",
}
HONORARY_RE = re.compile(r"also nam|honorary|to honor|in honor|co-?nam", re.I)
# Titles of real street/plan changes, which keep their subject even when they also name a street.
PLAN_RE = re.compile(r"city plan|lines and grades|strik(?:e|ing) from|vacat(?:e|ion) of|street plan|paving", re.I)


def topic_areas():
    out = {}
    for area, topic, *_ in rules.R:
        if area not in AREA_OF_RULE_AREA:
            raise SystemExit(f"rules.py has an area with no roll-up: {area!r}; add it to AREA_OF_RULE_AREA")
        out[topic] = TOPIC_AREA_OVERRIDE.get(topic, AREA_OF_RULE_AREA[area])
    out["Ceremonial & recognition"] = "ceremonial"
    for t in TOPIC_AREA_OVERRIDE:
        if t not in out:
            raise SystemExit(f"TOPIC_AREA_OVERRIDE names a topic rules.py does not have: {t!r}")
    return out


def pick_area(topics, t2a, order):
    areas = [t2a[t] for t in topics]
    if not areas:
        return "other"
    counts = collections.Counter(areas)
    top = max(counts.values())
    tied = [a for a in counts if counts[a] == top]
    if len(tied) > 1 and "city_property" in tied:
        tied.remove("city_property")
    return min(tied, key=order.index)


def area_order():
    with open(os.path.join(HERE, "shared_areas.csv"), newline="", encoding="utf-8") as fh:
        return [r["area_id"] for r in csv.DictReader(fh)]


def bill_topics():
    with open(os.path.join(HERE, "bill_topics.csv"), newline="", encoding="utf-8") as fh:
        return {r["file_number"]: [t for t in r["topics"].split("; ") if t] for r in csv.DictReader(fh)}


def classify(leg, topics, t2a, order):
    """One row per legislation.csv row. A bill with a topic rules.py does not have stops the build."""
    unknown_area = sorted(set(t2a.values()) - set(order))
    if unknown_area:
        raise SystemExit(f"topics roll up to areas missing from shared_areas.csv: {unknown_area}")
    rows = []
    for r in leg:
        fn = r["file_number"]
        ts = topics.get(fn, [])
        bad = [t for t in ts if t not in t2a]
        if bad:
            raise SystemExit(f"{fn}: topics not in rules.py: {bad}")
        if r["work_kind"] == "ceremonial":
            area, basis = "ceremonial", "work_kind"
        elif HONORARY_RE.search(r["title"]) and not PLAN_RE.search(r["title"]):
            area, basis = "ceremonial", "honorary_title"
        elif ts:
            area, basis = pick_area(ts, t2a, order), "topics"
        else:
            area, basis = "other", "none"
        rows.append({"file_number": fn, "area_id": area, "area_basis": basis})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--legislation", default=os.path.join(HERE, "..", "data", "processed", "legislation.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "bill_areas.csv"))
    a = ap.parse_args(argv)
    order = area_order()
    with open(a.legislation, newline="", encoding="utf-8") as fh:
        leg = list(csv.DictReader(fh))
    rows = classify(leg, bill_topics(), topic_areas(), order)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["file_number", "area_id", "area_basis"])
        w.writeheader()
        w.writerows(rows)
    c = collections.Counter(r["area_id"] for r in rows)
    print(f"{len(rows)} bills -> {a.out}")
    for k in order:
        print(f"  {k:<15}{c.get(k, 0):>7}")


if __name__ == "__main__":
    main()
