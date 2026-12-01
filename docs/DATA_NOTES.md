# What this data will and will not tell you

## Coverage

- **Items:** every file number Legistar lists for 2000 onward. 2019 onward is
  re-collected at least weekly. 2000–2018 was collected once and changes only if
  Legistar does.
- **Counts are checked.** Every collection run asserts the rows it collected
  against the totals the source itself reports, so a run that silently returned
  a partial result cannot look complete.
- **`year` vs. `file_year`:** `file_year` is the year in the file number
  (`25xxxx` is 2025) and only places the file in the tree. `year` is the year
  Legistar lists the item under. That is the same for 96.7% of items and
  later for items carried over and re-listed.
- **Missing titles:** about 700 items, nearly all Communications, have no
  title in Legistar.

## Sponsors

- **Order matters.** `seq = 0` is the prime sponsor, the first name on the
  detail page. The prime sponsor is the accountability signal.
- **Legistar's "Sponsored By" search filter also matches co-sponsors.** It
  returns 366 items for Gauthier in 2024, out of 1,128 that year. Don't use it
  to count a member's bills.
- **55% of substantive items have a single sponsor.** That's district
  housekeeping that councilmanic prerogative reserves to the district member.
  Any co-sponsorship measure that keeps them in the denominator makes every
  prolific district member look as though colleagues rarely sign their bills. `analysis/network.py` counts only
  items with at least two sponsors.
- **Ceremonial resolutions** (38% of the docket in recent years) are signed
  by nearly the whole body as a courtesy. Separate them with `work_kind`
  before measuring anything.
- **Council President's bills:** the co-sponsor on a President's bill is
  usually the member who moved it on the floor. `analysis/nullmodel.py`
  excludes the President's own prime-sponsored items by default for that
  reason.

## `work_kind`

What an item *does*: `code_amendment`, `zoning_map`, `fiscal`,
`land_disposition`, `contract`, `appointment`, `other_substantive`,
`other_resolution`, `advocacy`, `hearing_authorization`, `procedural`,
`ceremonial`, `communication`. It is assigned by the title rules in
`pipeline/classify.py`. Each rule is a named regex, so a disputed
classification can be traced to one line. "Substantive" in the analysis
scripts means `code_amendment`, `zoning_map`, `fiscal`, `land_disposition`,
`contract` and `other_substantive`.

## Votes

- **Almost all roll calls are full-Council.** Four in the record are a
  committee's (Finance, Rules, Committee of the Whole); `actions.csv` names the
  body for each. `roll_calls` on a bill record maps each
  `member_id` to `Ayes`, `Nays`, `Absent`, `Abstain`, `Present` or
  `Excused`. A bill can have several roll calls (amendments,
  reconsideration). Each is keyed by its Legistar `history_url`.
  `legistar_names` keeps the name Legistar printed for each member on that
  roll call, so the `member_id` assignment can be checked.
- **Nearly everything is unanimous.** About 1.4% of member votes are Nays.
  For "who votes with whom," use only *divided decisions*: full-Council roll
  calls with at least one Aye and one Nay, ceremonial items left out, with a
  package of identical roll calls on one day or one file counted once. The
  definition is in `analysis/decisions.py`, and every analysis script uses it,
  counting only Aye/Nay in the denominator.

## Committees

- **Legistar publishes almost no committee roll calls.** Committee rows in a
  bill's action history usually carry no result and no tally; the record holds
  four committee roll calls in all.
- **`committee_hearings/` comes from the stenographer's transcripts** on
  transcriptroom.org. A committee vote is almost always a *voice* vote, so a
  motion's `participants` record who **moved**, who **seconded**, who was
  **present** (from the caption or the roll), who was **absent at roll**, and
  anyone recorded **opposed** or **abstaining**. It is not a per-member
  Aye/Nay. `vote_basis` says which kind of vote it was:
  `voice_unanimous`, `voice_dissent_recorded` or, rarely, `roll_call`.
- `hearing_date` comes from the transcript's own caption where it has one
  (`date_source = caption`). The site's listing date is sometimes wrong and is
  kept as `listed_date`.
- `legistar_action_matched` on a motion lists the file numbers for which
  Legistar also shows a committee action on the hearing date. A file number in
  `file_numbers` but not here was taken up in the transcript without a
  matching Legistar entry.

## Index terms and Code sections

- **Index terms are the Clerk's.** They are present on about 39% of items and
  applied inconsistently. Treat an absent tag as "unknown," not "no."
- **Code sections:** Legistar's own field is filled on about a third of bills.
  Rows marked `src = inferred` were read from the title text. Relying on
  Legistar's field alone missed enacted Title 14 (Zoning) bills.

## Bill text

`bill_text/` holds enacted bills only, in Philadelphia's drafting convention:
**`{+added+}`** is italic in the original (new language), **`[deleted]`** is
bracketed in the original (removed language), and a few bills use
strikethrough, written `[-deleted-]`. `source = certified_copy_pdf` means the
web text was missing or a different version from the certified copy, so the
certified PDF was read instead. `sections_amended` lists the Code headings a
bill reprints. `sections_cited` lists sections only named in prose.
`attachments` links every file Legistar attaches to the bill (the certified
copy, amended versions, exhibits, maps), and `versions` lists its Legistar
version numbers, both in Legistar's order. The text is stored exactly as
retrieved, including the original Windows line endings.

## Agendas

`meetings/` starts in October 2026, when we began checking the calendar and
agendas frequently. Each record is one Council session or committee meeting
with its agenda items in order. `agenda_first_seen_utc` is when we first saw the
agenda posted. The agenda was public no later than that time, and may have been
posted earlier, because checks are less frequent overnight and on weekends. Use
it as an upper bound when checking notice periods.
Items stay on a record even if a later version of the agenda drops them.

## Not included (yet)

- Subject areas are in [`taxonomy/`](../taxonomy), not in the records. They are version 1 and rule-based, and we will keep refining them.
- The collection code, and its bookkeeping: when each item was first and
  last seen, content hashes, and the calendar checks' event log.
- Attachments for bills that were not enacted. Legistar has them on each
  detail page, but only enacted bills' attachments have been collected so
  far.
