"""Split NDJSON into per-partition batches and list records to delete.

Used by check.sh, which still runs on gitsheets-axi: the Python binding's
record_list can't read the markdown bill_text sheet yet. Loading uses
load.py, which needs none of this.

    python scripts/plan_load.py build/ndjson build/plan

gitsheets-axi upserts get slower than linearly with batch size (27K bills in one
batch: ~10 min; the same bills a year at a time: ~3 min), so each sheet is
loaded one partition at a time. That rules out `upsert --delete-missing`,
which would treat every other partition as missing, so this script works out
deletions itself: record paths in HEAD's tree that the input no longer has.

Writes, per sheet:
    build/plan/<sheet>/<partition>.ndjson   one upsert batch each
    build/plan/<sheet>.delete               record paths to delete, one per line
"""
from __future__ import annotations

import collections
import json
import os
import subprocess
import sys

# sheet -> (root, extension, record -> (partition, record path))
SHEETS = {
    "members": ("members", "toml", lambda r: ("all", r["member_id"])),
    "bills": ("bills", "toml",
              lambda r: (r["file_year"], f'{r["file_year"]}/{r["file_number"]}')),
    "committee_hearings": ("committee_hearings", "toml",
                           lambda r: (r["hearing_date"][:4],
                                      f'{r["hearing_date"][:4]}/{r["transcript_key"]}')),
    "bill_text": ("bill_text", "md",
                  lambda r: (r["file_year"], f'{r["file_year"]}/{r["file_number"]}')),
    "meetings": ("meetings", "toml",
                 lambda r: (r["meeting_date"][:4], f'{r["meeting_date"][:4]}/{r["meeting_id"]}')),
}


def committed_paths(root: str, ext: str) -> set[str]:
    out = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD", "--", root + "/"],
                         capture_output=True, text=True, check=True).stdout
    return {p[len(root) + 1:-len(ext) - 1] for p in out.split() if p.endswith("." + ext)}


def main(src: str, out: str):
    for sheet, (root, ext, key) in SHEETS.items():
        parts, seen = collections.defaultdict(list), set()
        with open(os.path.join(src, f"{sheet}.ndjson"), encoding="utf-8") as fh:
            for line in fh:
                part, path = key(json.loads(line))
                if path in seen:
                    sys.exit(f"{sheet}: two input records render to {path}")
                seen.add(path)
                parts[part].append(line)
        d = os.path.join(out, sheet)
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
        for part, lines in parts.items():
            with open(os.path.join(d, f"{part}.ndjson"), "w", encoding="utf-8") as fh:
                fh.writelines(lines)
        stale = sorted(committed_paths(root, ext) - seen)
        with open(os.path.join(out, f"{sheet}.delete"), "w", encoding="utf-8") as fh:
            fh.writelines(p + "\n" for p in stale)
        print(f"{sheet:20s} {len(seen):>6,} records in {len(parts):>2} batches, "
              f"{len(stale):>4} to delete", file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:3])
