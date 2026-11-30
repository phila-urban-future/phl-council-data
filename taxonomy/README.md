# Issue taxonomy for Philadelphia legislation (v1)

A shared way to sort Council legislation by subject, so that bills, hearings, testimony and other records can be grouped the same way. **This is version 1. It is rule-based, and we will keep refining the buckets as we go.**

## What is here

| File | What it is |
|---|---|
| `bill_topics.csv` | One row per bill: its subject areas and topics, how each tag was decided, and the Clerk's own category for comparison |
| `bill_acts.csv` | One row per bill: the kind of act it is (amends the Code, sells city land, urges action, and so on). This is separate from the subject |
| `shared_areas.csv` | The 12 subject areas plus "Other", with what belongs in each |
| `rules.py` | The tagging rules, readable and runnable |

## How a bill gets tagged

1. **The Clerk's subject tags first.** Legistar's index terms are matched against the rules. A bill can carry several topics.
2. **Title patterns second**, only where the Clerk tagged nothing. This is weaker evidence, so at most two topics are kept, and `tag_basis` says which route was used.
3. **Resolutions that only honor or recognize someone** get a single "Ceremonial & recognition" tag.

Each topic belongs to one subject area, and `shared_area_from_topics` is the area most of a bill's topics fall in. `shared_area_from_bucket` is the same bill's area from Legistar's older 18-way `issue_bucket`, kept so the two can be compared. The older bucket is a coarse rollup the Clerk's office does not document. We publish it for continuity, not as the recommended way to sort bills.

## Kind of act is its own question

A resolution that "urges or calls for action" is a statement of Council's position. It still has a subject, so it is tagged with one, and the kind of act sits beside it in `bill_acts.csv`.

## How much to trust it

We checked a sample against hand labels from people who work on city policy. The sample was drawn to include hard cases, so it understates how well the rules do on ordinary bills, but agreement was only about half. Common disagreements were pensions (labor or budget), street plans and street vendors (streets or economic development), and property-maintenance codes (housing or licensing). v1.1 moves several of these. Treat the tags as a starting point, not a verdict, and tell us where they are wrong.

## Report a problem or suggest a bucket

Open an issue using the "Data error" form, or suggest a change to the rules in a pull request. Changes to the rules change the tags for many bills at once, so a good report names a few bills the current rules get wrong.

## License

Data is CC BY 4.0, code is Apache-2.0, as in the rest of this repository.
