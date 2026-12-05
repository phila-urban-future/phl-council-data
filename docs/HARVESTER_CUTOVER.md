# Cutover: the scheduled harvest moves into this repository

**Status (2026-12-05): switched.** The old repository's weekly harvest, daily pending refresh and agenda watch are
disabled, and the schedules below are on here. Dry runs passed first: agenda watch (run 47423905067), weekly harvest
(run 47464771364) and daily refresh (run 47433474294, which stopped only at the since-fixed `HELD` mapping). The
daily refresh's first restore uses `harvest-2026-11-30-46523457882`, copied from the old repository (raw scrape only,
no SQLite). Still to do: step 4 below (the IE project), and archiving the old repositories after a good week.

The collection code (`collect/`), the build (`pipeline/`) and the records (`bills/`, `members/` and the rest) are
all here. What is still elsewhere is the **schedule**: the weekly harvest, the daily pending refresh and the hourly
agenda watch run from the private repository `jongeeting/phl_council_legistar`, and the published data here is a
snapshot from when it was copied. This is the runbook for moving the schedule.

`.github/workflows/harvest.yml`, `pending.yml` and `watch.yml` are ported from that repository. **They are inert**:
the schedule is commented out, and a hand-started run does not push (`dry_run` defaults to true). Nothing here can
double the load on Legistar until someone turns a schedule on.

## What a run does

Fetch (`collect/`), build the flat feed (`pipeline/`, into `data/`, `export/`, `remap_pending/`), then
`scripts/publish.sh`: commit the feed on top of the latest `main`, turn it into the records and load them with
`scripts/load.py` (one commit per sheet that changed), run the repository's own checks, and push. `main` is
protected, so the push is made with the **cpuf-publish-bot** App token (the only bypass). The weekly harvest also
archives its raw scrape as a `harvest-*` release, and the daily refresh restores the latest one.

## Before the first run (needs an org owner)

1. The App `cpuf-legistar-publish-bot` exists (Contents: write, installed on this repository only) and is the
   ruleset's only bypass actor. Confirm in Settings.
2. Add two **repository secrets** here: `PUBLIC_APP_ID` and `PUBLIC_APP_PRIVATE_KEY` (the same values as in
   `phila-urban-future/phl-council-collector`). The push credential is the one thing the workflows need that this
   repository does not hold.
3. Actions are enabled for the repository.

## Dry run, in this order

Each is started by hand from the Actions tab with `dry_run` left true. A dry run does everything except push and
prints the commits and diff it would have pushed. A dry run of the harvest also skips the release, so it cannot
leave a `harvest-*` release for the daily refresh to restore.

1. **Agenda watch** (seconds). Check the log: the feed commit, the records commit, the checks, "DRY RUN".
2. **Weekly harvest** (about 45 minutes). Compare its diff with what the old repository published the same day:
   row counts by table, and that `verify_history.py` passed.
3. **Daily pending refresh**, which needs a `harvest-*` release to restore. The old repository's latest release can
   be copied here once, so the first dry run has something to restore.

The push path itself (the App token pushing to a protected `main`) has never run. The first real run is the test of
it; keep an eye on it.

## The switch (one sitting, never both at once, no gap longer than a day)

1. Disable the old repository's four workflows (Actions tab, "Disable workflow").
2. Uncomment the `schedule:` blocks here (a pull request), merge, and start the harvest once with `dry_run` false.
3. Run the weekly harvest first, then watch the next Tuesday-to-Thursday refreshes and the hourly watch.
4. Point the IE project at a checkout of this repository: set `LEGISTAR_HOME`, merge the one-line re-key of
   `R/66_legistar_member_overrides.csv` (`qui_ones_s_nchez` to `quinones_sanchez`), and rerun R/10, R/66 and the
   council scripts.

## Rollback

Re-enable the old repository's workflows and comment out the schedules here. The old repository's data and
releases are untouched until the end of the first good week.

## After a good week

Archive `phl-council-collector` and `jongeeting/phl_council_legistar` (archive, do not delete), keeping the old
repository's analysis scripts on the personal account.

## Not part of the cutover

- **The weekly committee-transcript refresh** (`committees.yml`) is live already. It reads transcriptroom.org, not
  Legistar, and never had a schedule in the old repository, so nothing is doubled. It publishes with
  `scripts/publish.sh committee`; the `record` kind treats its two `data/processed/committee_*` files as foreign, so a
  harvest or daily refresh cannot roll them back.

## Not ported, on purpose or not yet

- **The monthly code-refresh worklist** (`code_refresh.yml`) serves a separate, non-open-data job, so it does not belong
  in this repository. It stays where it is until someone decides otherwise.
- `scripts/parity_check.py` compared the old feed with these records during the move; it is no longer needed.
- `tests.yml` is covered by this repository's `check.yml`.
- `TRANSCRIPT_ROOM.md` (notes on another project's internals) is still left out.
