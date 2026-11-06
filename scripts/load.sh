#!/usr/bin/env bash
# Load the NDJSON from import_legistar.py into gitsheets: one commit per sheet,
# and no commit for a sheet whose records did not change.
#
#   scripts/load.sh build/ndjson ["Legistar harvest 2026-11-09"]
#
# Each sheet is first dry-run with --delete-missing. If the upstream export
# dropped more than MAX_DELETES records (default 25) the load stops: a short
# export is far likelier to be a broken harvest than a real mass deletion.
set -euo pipefail
dir=${1:?usage: load.sh <ndjson-dir> [message]}
msg=${2:-"Legistar harvest $(date -u +%Y-%m-%d)"}
max=${MAX_DELETES:-25}
axi="npx -y gitsheets-axi@2.11.0"
for sheet in members bills committee_hearings bill_text; do
  f="$dir/$sheet.ndjson"
  dry=$($axi upsert "$sheet" --delete-missing --dry-run < "$f")
  invalid=$(awk -F': ' '/^invalid:/{print $2; exit}' <<<"$dry")
  deletes=$(awk -F': ' '/^willDelete:/{print $2; exit}' <<<"$dry")
  if [ "${invalid:-0}" != 0 ]; then echo "$dry" | head -30; echo "$sheet: invalid records, stopping" >&2; exit 1; fi
  if [ "${deletes:-0}" -gt "$max" ]; then echo "$dry" | head -30; echo "$sheet: would delete $deletes records (> $max), stopping" >&2; exit 1; fi
  echo "== $sheet"
  $axi upsert "$sheet" --delete-missing --message "$sheet: $msg" < "$f" | grep -v '^help'
done
git checkout HEAD -- .   # gitsheets commits to the ref; put the files on disk
