#!/usr/bin/env bash
# Commit this run's outputs on top of the latest main, rebuild events.csv there, update the records, check, push.
#
# usage: scripts/publish.sh <watch|record|committee> "<commit message>" <path>...
#
# Three workflows publish, and all three change data/processed/events.csv: the hourly agenda watch (kind
# "watch": meetings, agenda items, watch_log) and the weekly harvest and daily pending refresh (kind "record":
# everything else), plus the weekly committee-transcript refresh (kind "committee": the committee_* files only).
# A rebase would conflict on events.csv whenever two of them overlap. So each attempt starts
# from the latest main instead:
#
#   1. reset HEAD and the index to origin/main, keeping this run's outputs in the working tree;
#   2. take the OTHER kind's files, and the last events.csv (for first_seen), from origin/main, so this commit
#      cannot roll back what another run published meanwhile;
#   3. rebuild events.csv from both and commit the given paths plus events.csv (the flat feed);
#   4. turn the feed into the records and load them (one commit per sheet that changed);
#   5. run the same checks the repository's own `check` job runs, then push.
#
# Files outside the given paths (code merged during a long harvest, say) are never added, so a stale
# working-tree copy of them is never committed.
#
# DRY_RUN=1 does everything except push, and prints what would have been pushed.
# main is protected: the push must be made with the publish bot's token (the workflows check main out with it).
set -euo pipefail

kind=${1:?kind: watch or record}
msg=${2:?commit message}
shift 2
[ "$#" -gt 0 ] || { echo "publish.sh: no paths to publish" >&2; exit 2; }

# A record run publishes all of data/processed, so the committee run's two files are foreign to it too: without
# them here, a harvest that started before a committee refresh would publish its stale copies over it.
committee_files=(data/processed/committee_hearings.csv data/processed/committee_votes.csv)
case "$kind" in
  watch)     foreign=(data/processed/actions.csv) ;;
  record)    foreign=(data/watch_log.csv data/processed/meetings.csv data/processed/agenda_items.csv "${committee_files[@]}") ;;
  # Set per attempt below: every feed file on main except the ones this run publishes.
  committee) foreign=() ;;
  *) echo "publish.sh: kind must be watch, record or committee, got $kind" >&2; exit 2 ;;
esac

git config user.name "cpuf-publish-bot"
git config user.email "noreply@users.noreply.github.com"

work=${RUNNER_TEMP:-/tmp}

for attempt in 1 2 3 4 5; do
  git fetch -q origin main
  git reset -q origin/main
  if [ "$kind" = committee ]; then
    # The records are built from the whole working tree (import_legistar.py reads data/ and export/), and this
    # run's checkout of everything but its own files may be older than main by now. Take all of it from main.
    foreign=()
    while IFS= read -r f; do foreign+=("$f"); done \
      < <(git ls-tree -r --name-only origin/main -- data export | grep -vxF -f <(printf '%s\n' "$@"))
  fi
  for f in "${foreign[@]}" data/processed/events.csv; do
    if git cat-file -e "origin/main:$f" 2>/dev/null; then
      git checkout origin/main -- "$f"
    fi
  done
  "${PYTHON:-python}" pipeline/events.py
  git add -- "$@" data/processed/events.csv
  if git diff --cached --quiet; then
    echo "No changes."
    exit 0
  fi
  git commit -q -m "$msg"

  rm -rf build/ndjson
  python scripts/import_legistar.py --src . --out build/ndjson
  python scripts/load.py build/ndjson --message "$msg"

  # The repository's own checks, before anything is pushed (a direct push skips pull-request CI).
  scripts/check.sh "$work/check"
  python scripts/build_csv.py
  ACTIONS_CSV="$PWD/csv/actions.csv" python -m unittest discover -s pipeline/tests
  python scripts/zoning_remaps.py check
  python -m unittest discover -s collect/tests
  python -m unittest discover -s tests

  if [ -n "${DRY_RUN:-}" ]; then
    echo "DRY RUN: would push these commits to main:"
    git log --oneline origin/main..HEAD
    git diff --stat origin/main..HEAD | tail -5
    exit 0
  fi
  if git push origin HEAD:main; then
    exit 0
  fi
  echo "push rejected (attempt $attempt); starting again from the new main"
  sleep $((attempt * 10))
done
echo "::error::could not publish after 5 attempts"
exit 1
