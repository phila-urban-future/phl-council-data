# pipeline: from raw records to the published data

Everything between "records collected from the sources" and the published data in this repo. It
builds the store, says what each bill **does** and what it is **about**, derives the typed event
feed, derives the Council roster and member terms, and checks that nothing regressed. It contains no
code that talks to the sources; that is in [`collect/`](../collect).

```
sources  ->  collect/  ->  raw records  ->  pipeline/build_db.py
                                                            ->  data/processed/*.csv
                                                            ->  scripts/import_legistar.py
                                                            ->  the records in this repo
```

The records are collected from the Clerk's public Legistar site and the Transcript Room by
[`collect/`](../collect), maintained by CPUF. The data is published here so that nobody has to
collect it again: please use it instead of collecting it yourself.

## What is here

| File | What it does |
|---|---|
| `build_db.py` | Builds the store from the raw records and writes the flat tables. Merges into what was published before, never overwrites it |
| `classify.py` | `work_kind` (what an item does) and the issue bucket (what it is about, rolled up from the Clerk's index terms) |
| `events.py` | Typed change events (introduced, referred, hearing noticed, passed, signed and so on) with a first-seen time and a baseline marker |
| `verify_history.py` | Fails the run if genuine history regressed: a bill lost rows, or a first-seen date moved |
| `member_terms.py`, `build_roster.py` | Council seats and terms, and the roster derived from sponsorship and votes |
| `analyze.py` | Summary tables over the classified record |
| `pending_schema.py` | Table definitions for the pending-remap snapshots (published as [`zoning_remaps/`](../zoning_remaps)) |
| `data/action_event_map.csv` | Action string to event type. **Edit this, not code**, then run `python events.py --retype` |
| `data/council_members.csv` | Hand-curated seats and terms, from public sources. Edit it, then run `python member_terms.py` |

## A note on `issue_bucket`

`classify.py` also derives `issue_bucket`, an older 18-way rollup of the Clerk's subject tags. It is
kept for continuity. To sort bills by subject, use the areas and topics in
[`taxonomy/`](../taxonomy). They are version 1 and rule-based, and we will keep refining them.

## Running it

The scripts read and write relative to the working directory, which must be a git checkout whose
`data/processed/` holds the last published tables: `verify_history.py` compares the new build with
what is committed at `HEAD`.

```bash
python /path/to/pipeline/build_db.py --skip-pending   # build and export
python /path/to/pipeline/verify_history.py            # fail if history regressed
python /path/to/pipeline/events.py                    # rebuild data/processed/events.csv
```

Inputs, read from the working directory: the raw files from `collect/` (`details.jsonl`,
`rollcalls.jsonl` and the like), `data/watch_log.csv` and `data/council_members.csv`. `build_db.load_all()` is the contract.

## Tests

```bash
python -m unittest discover -s pipeline/tests
```

CI runs them after building the CSVs from the published records and sets `ACTIONS_CSV` to the
flattened `actions.csv`. That makes `test_published_record_is_fully_mapped` check **every action
string in the open data** against the action map, so a new kind of action from the Clerk fails CI
until someone maps it. Setting `ACTIONS_CSV` to a missing file is an error, not a skip.
