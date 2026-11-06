#!/usr/bin/env bash
# Check that every committed record validates against its sheet's schema and
# is already in canonical form.
#
#     scripts/check.sh [workdir]
#
# Exports each sheet with `query`, splits the export by partition (year) with
# plan_load.py, and round-trips each partition through `upsert --dry-run`. A
# dry run over all ~27K bills in one batch is slow and memory-hungry enough to
# kill a CI runner; a year at a time is not. plan_load.py also confirms the
# export has no record a reload would delete.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
work="${1:-build/check}"
axi="npx -y gitsheets-axi@2.11.0"
sheets="members bills committee_hearings bill_text meetings"

rm -rf "$work"
mkdir -p "$work/ndjson"
for sheet in $sheets; do
  $axi query "$sheet" --ndjson-out="$work/ndjson/$sheet.ndjson" > /dev/null
  echo "$sheet: $(wc -l < "$work/ndjson/$sheet.ndjson") records"
done

python3 scripts/plan_load.py "$work/ndjson" "$work/plan" > /dev/null

fail=0
for sheet in $sheets; do
  if [ -s "$work/plan/$sheet.delete" ]; then
    echo "::error::$sheet: export is missing records that are committed"
    head "$work/plan/$sheet.delete"
    fail=1
  fi
  for batch in "$work/plan/$sheet"/*.ndjson; do
    out=$($axi upsert "$sheet" --dry-run < "$batch")
    if ! grep -q '^invalid: 0$' <<<"$out" || ! grep -q '^willChange: 0$' <<<"$out"; then
      echo "::error::$sheet $(basename "$batch" .ndjson): invalid or non-canonical records"
      echo "$out" | head -40
      fail=1
    fi
  done
  echo "$sheet: ok"
done
exit $fail
