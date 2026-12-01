# Philadelphia City Council legislative record, 2000–present

Every Bill, Resolution, Privileged Resolution and Communication filed with
Philadelphia City Council since 2000: 27,089 items. Each comes with its
sponsors, action history, full-Council roll calls, the Clerk's subject tags and
the Philadelphia Code sections it amends. Enacted bills also have their text and
attachments. The data covers member participation in committee hearings and
Council and committee agendas too. Every record is a plain-text file you can
read, diff and cite.

Published by the **Center for Philadelphia's Urban Future**. The data is
collected from [phila.legistar.com](https://phila.legistar.com) and
[transcriptroom.org](https://www.transcriptroom.org) and refreshed at least weekly.
We publish it so nobody has to collect it again. Please use this data
instead of collecting it yourself.

## What's here

| Folder | One file per | Count |
|---|---|---:|
| [`bills/`](bills) `YYYY/<file_number>.toml` | Legistar file number, with its sponsors, actions, roll calls, index terms and Code sections | 27,089 |
| [`members/`](members) `<member_id>.toml` | Council member since 2000 | 50 |
| [`committee_hearings/`](committee_hearings) `YYYY/<transcript_key>.toml` | committee hearing transcript, with each motion and who took part | 3,602 |
| [`bill_text/`](bill_text) `YYYY/<file_number>.md` | enacted bill, full text with additions and deletions marked, plus links to its attachments | 1,101 |
| [`meetings/`](meetings) `YYYY/<meeting_id>.toml` | Council session or committee meeting since October 2026, with its agenda items | 51 |
| [`zoning_remaps/`](zoning_remaps) `<file_number>.geojson` | rezoning bill, with the zoning polygons as they stood before it (the City keeps no history) | 14 |
| [`pipeline/`](pipeline) | the build, classifier, event feed and checks that turn collected records into this data | |
| [`taxonomy/`](taxonomy) | a subject area and topics for every bill, rule-based (version 1) | 27,089 |
| [`analysis/`](analysis) | scripts for "who legislates with whom" | |

The records are a [gitsheets](https://github.com/JarvusInnovations/gitsheets)
store. Each folder is a *sheet* declared in [`.gitsheets/`](.gitsheets), with
a JSON Schema that every write is validated against. So
`git log bills/2025/250574.toml` is that bill's history, and the diff of a
weekly refresh shows what moved that week.

### Member IDs

Every sponsor, vote and participant refers to a stable `member_id` from
`members/`, not to the name Legistar prints. Legistar names members by their
*current* title. Kenyatta Johnson is both "Councilmember Johnson" and "Council
President Johnson", and "Councilmember Green" is two different people (Bill
Green, `green_bill`, through 2014; Derek Green, `green_derek`, from 2016).
Joining on display names silently merges or splits people.

## Getting tables

gitsheets suits looking up one bill and seeing what changed. For analysis, you
want long tables:

```bash
python scripts/build_csv.py        # Python 3.11+, no dependencies -> csv/*.csv
```

That writes `legislation`, `sponsors`, `votes`, `actions`, `index_terms`,
`code_sections`, `members`, `committee_hearings`, `committee_participation`,
`bill_text`, `bill_attachments`, `meetings` and `agenda_items` CSVs. Read them with DuckDB, R, pandas or a spreadsheet.

To query the records directly:

```bash
npx -y gitsheets-axi query bills --filter prime_sponsor=gauthier --filter year=2025
npx -y gitsheets-axi read bills 2025/250574
```

## Who legislates with whom

The scripts in [`analysis/`](analysis) read `csv/`. Run `scripts/build_csv.py`
first; `pip install numpy` for `nullmodel.py`.

| Script | Question |
|---|---|
| `network.py` | Who co-sponsors whose bills more (or less) than their own signing habits predict? And, separately, which pairs vote the same way on *divided* decisions? |
| `nullmodel.py` | Which pairs co-sign, vote alike on contested roll calls, vote No together, or are recorded as opposed together in committee more often *or less often* than chance, once each member's volume, each event's size and who was in office are held fixed? |
| `rollcalls.py` | Who votes No, how often, and with whom? Every divided decision, listed. |
| `divided.py` | The same questions as tables for reuse, counted directly with no model: every divided decision and how each member voted, how often each pair votes the same way, and per-member and per-year summaries. |

```bash
python analysis/network.py --since 2024     # current Council
python analysis/nullmodel.py --since 2024 --csv pairs.csv
python analysis/rollcalls.py --since 2020
python analysis/divided.py                  # writes build/votes/*.csv
```

In Philadelphia, raw co-sponsorship counts mostly show how freely a member
signs things. Read [`docs/DATA_NOTES.md`](docs/DATA_NOTES.md) before drawing
conclusions from any of this. The rules behind `work_kind` (ceremonial or
substantive), which every measure above depends on, are in
[`pipeline/classify.py`](pipeline/classify.py).

### Divided votes, counted directly (`divided.py`)

These tables involve no model. Each one is a count you can check against the
records.

| File | One row per | What it holds |
|---|---|---|
| `divided_decisions.csv` | divided decision | date, Council term, file numbers and their kinds, Yes and No counts, and the roll calls it stands for |
| `divided_votes.csv` | decision x member | the vote recorded (Ayes, Nays, Absent, Excused, Abstain, Present) |
| `pair_agreement.csv` | term x pair | `n` decisions on which both voted Yes or No, `same` (voted the same way), `agree_rate`, `both_no` |
| `member_terms.csv` | term x member | divided votes cast, No votes, votes on the losing side, the member(s) they voted the same way as most often, co-sponsorship count and most frequent co-signer(s) |
| `member_years.csv` | year x member | the same counts by calendar year |

A **divided decision** is a full-Council roll call (not a committee's) with at
least one Yes and one No among the votes cast, ceremonial items left out. The definition lives in one place,
`analysis/decisions.py`, and every script that counts divided votes uses it. Roll calls with the same
vote-by-vote split on the same day, or on the same file, count as one decision.
`nullmodel.py` uses the same definition. Every row carries `as_of`, the date of
the newest record read.

Reading them:

- **Divided votes are lopsided.** Most roll calls are unanimous and are not
  here, and a divided one usually has a small minority. So most pairs vote the
  same way on most decisions. Compare pairs with each other, not with 50%.
- **A few roll calls record far fewer than 17 votes.** Check `ayes` + `nays`.
- **The losing side** is the side with fewer Yes-or-No votes cast. A tie has
  none. This is not the same as whether a bill passed, which takes a majority
  of the whole Council.
- **Co-sponsorship counts** include courtesy signatures, and some members sign
  far more than others. A raw count mostly shows how freely a member signs.
  The pair scores below adjust for that.
- **Small counts.** Check `n` before reading a rate. The "voted the same way as
  most often" partner is named only when the two shared at least 10 decisions.
  Ties are common, and every tied partner is listed.
- **Council terms** run four years from the first Monday of January in a year
  divisible by four.

### Pair scores against chance (`nullmodel.py`)

For each pair of members, `nullmodel.py` compares what they did with a
randomised record that keeps every member's number of marks (signatures, No
votes, recorded objections) and every event's number of marks exactly as they
were. It scores six measures separately and never combines them:

| `signal` | A pair counts when both members... |
|---|---|
| `cosponsor` | sign the same substantive item (two or more sponsors; the Council President's own items left out) |
| `ceremonial` | sign the same ceremonial resolution (for contrast) |
| `floor_agreement` | cast the same vote on a full-Council roll call where both Yes and No were cast |
| `floor_joint_dissent` | both vote No on such a roll call |
| `committee_co_dissent` | are both recorded as opposed to a committee motion |
| `committee_mover_second` | one moves a committee motion and the other seconds it |

`z` is signed. A positive `z` means the pair does this more often than chance.
A negative `z` means less often than chance. Both are the same measure, and the
CSV carries every pair. Each row also has `observed`, `expected`, `sd`,
`opportunities` (events on which both could have acted; for
`committee_co_dissent` the events are only motions with recorded opposition), `rate`, `n_eras`, and
`low_expected` (1 when the expected count is under 3, too few for `z` to mean
much).

**Who could have acted.** A member counts only on events where they could have
acted: in office on an item's filing date, casting Yes or No on a roll call,
or in the room for a committee motion. Committee votes are voice votes, so a
member recorded as `present` was in the room. That is not a recorded Yes, and
committees therefore get no agreement measure.

**Roster eras.** Members who joined or left Council together share a narrow
window of service, and one null over a span that covers their arrivals or
departures scores them as signing together far more than chance. On 2019–2023,
for example, the four members who left in January 2020 and the four who
arrived in late 2022 topped the old single-null ranking. So
`nullmodel.py` cuts the span into eras at every roster change, from
`council_terms` in `members.csv`. It runs the null inside each era and sums each
pair's observed count, expected count and variance across the eras both served.
`--single-null` runs the earlier randomization (one null over the whole span,
everyone eligible for everything) for comparison. It is meaningful only for the
co-signing measures. On the current Council, where the roster barely changes,
the co-signing scores come out nearly the same either way.

**Package votes.** Contested roll calls with identical vote-by-vote splits
count as one decision when they fall on the same day or concern the same file.

**Movers and seconders.** The committee record names a seconder on a minority
of motions, so `committee_mover_second` is thin, and the script prints how
many motions it rests on. A chair often moves a run of motions in one hearing
that one colleague seconds, which is one choice rather than one per motion.
So one mover's motions in one hearing count as a single draw of seconder,
and each member's expected rate leaves out the motions of the mover being
scored. A pair's score pools both directions (A moves and B seconds, or
B moves and A seconds), so it does not say which way the seconds ran. The notes at the top of the script give the details.

Seeds are fixed, so a rerun reproduces the CSV byte for byte.

### Weekly snapshots (`release.py`)

The tables above are rebuilt after every records refresh that passes the
repository's checks, and published as a dated snapshot on this repository's
[Releases](https://github.com/phila-urban-future/phl-council-data/releases) page.
They are not committed to the repository.

Each snapshot is tagged `votes-<as_of>-<fingerprint>-<sequence>`:
- `as_of` is the date of the newest record read;
- the fingerprint is the first eight characters of a hash of the records, the
  analysis code and its settings;
- the sequence numbers snapshots in order.

So a refresh that adds late votes or transcripts without moving `as_of` still
gets its own snapshot, and so does a change to the analysis code. When nothing
has changed, nothing is published. Each release holds:

| File | What it is |
|---|---|
| `divided_decisions.csv`, `divided_votes.csv`, `pair_agreement.csv`, `member_terms.csv`, `member_years.csv` | the counted layers above, with no model |
| `pair_signals.csv` | the pair scores against chance for every Council term, with `z_noise` |
| `pair_signals_history.csv` | every snapshot's pair scores so far, one block per `snapshot` |
| `changes.csv` | what changed since the previous snapshot: new divided decisions, decisions regrouped by a correction or backfill, decisions no longer in the record, and pair scores that moved by more than noise |
| `coverage_years.csv` | how complete the record is, by year |
| `manifest.json`, `NOTES.md` | the snapshot id, record fingerprint, previous snapshot, code commit and settings; and a short summary |

**`z_noise`** is how much `z` would wobble from the randomization alone. Each
term is run three times with different seeds; `z` is their mean and `z_noise`
its standard error. It is not a margin of error for new records, and with only
three runs it is itself a rough estimate.

**A score is listed as moved** in `changes.csv` only when all three hold:
- new events reached the pair, in the same term;
- neither snapshot has `low_expected`;
- `z` changed by more than 1, and by more than three times the two snapshots'
  noise combined.

A pair with only a few shared events moves from week to week for no reason
worth reporting. These rules keep such pairs out of the list. The fixed floor
of 1 does most of that work.

**`coverage_years.csv` comes before any trend.** A drop in a pair score can be
a drop in the record. For example, committee transcripts name a seconder on
most of the motions that name a mover only in 2020–2023 (see
`seconder_share_of_moved`). The mover/seconder score is therefore mostly a
measure of those years. Committee motions are counted once even when a joint
hearing published them twice.

To build a snapshot yourself:

```bash
python scripts/build_csv.py
python analysis/release.py --out build/snapshot --previous <folder with the last release's files>
```

Seeds are fixed, so a snapshot rebuilds the same from its commit. If the
previous snapshot's history file is missing, the build stops rather than
starting the history over.

## License

- **Data** (`bills/`, `members/`, `committee_hearings/`, `bill_text/`, `meetings/`, and
  CSVs built from them) is licensed under
  [Creative Commons Attribution 4.0](LICENSE-DATA) (CC BY 4.0). Credit
  *"Center for Philadelphia's Urban Future, Philadelphia City Council
  legislative record"* and link to this repository.
- **Code** (`scripts/`, `analysis/`, `.gitsheets/`) is licensed under the
  [Apache License 2.0](LICENSE).

The license covers what this project adds: the compilation, cleaning, record
structure, member identifiers, classifications and markup. It does not claim
the underlying public records. The text of legislation and the official
record of Council's actions are government records, and the law itself is
not subject to copyright. Those you may use however the law allows. Hearing
transcripts are not republished here, only facts derived from them, with a
link to each transcript.

## Cite it, and report errors

To cite this data, use [`CITATION.cff`](CITATION.cff) (GitHub's "Cite this repository" button reads it).

Found a mistake? Open an issue with the "Data error" form. Most files here are generated, so we
fix errors at the source rather than editing records by hand.

## How it's built

[`collect/`](collect) fetches the records from the sources above. It is open and says so in its User-Agent. It
hands them to [`pipeline/`](pipeline), which builds, classifies and checks them
and exports flat CSVs into [`data/`](data) (the full feed, with first-seen and
last-changed times, the older issue bucket, committee votes, events and the
roster). [`scripts/import_legistar.py`](scripts/import_legistar.py)
reshapes those into one JSON record per bill, hearing, member and bill text.
[`scripts/load.py`](scripts/load.py) loads them with the [gitsheets](https://github.com/JarvusInnovations/gitsheets)
Python binding (`pip install -r requirements.txt`), making one commit per
sheet that changed and none for the rest. A full load takes about 20 seconds.
It validates every record and works out what to delete before writing
anything, and stops if any record is invalid or a sheet would lose more than
25 records, because a short export is far likelier to be a broken harvest
than a real mass deletion.
