# collect: from the sources to raw records

The code that fetches the Council record: `phila.legistar.com` (grid and detail pages), the City
Council's Transcript Room (committee transcripts and agendas) and the City's zoning map service. It
writes raw records (`details.jsonl`, `rollcalls.jsonl`, the grid manifest). [`pipeline/`](../pipeline)
turns those into the published data in this repository.

Please use the published data instead of collecting it yourself. Legistar's JSON API refuses
Philadelphia, so this reads the public pages. Every request, including the browser-driven searches,
carries the User-Agent `CPUF-civic-record/1.0`. The searches run one at a time; detail, text,
roll-call and zoning-map fetches use a small pool of parallel workers (at most eight by default), with retries
and backoff.

| Script | What it fetches |
|---|---|
| `harvest_grid.py`, `legistar_search.py` | the search grid: which bills exist (Playwright) |
| `harvest_details.py`, `harvest_text.py` | each bill's detail page and full text |
| `rollcalls.py` | roll-call votes |
| `agendas.py` | Council meeting agendas (the agenda watch) |
| `transcripts_enumerate.py`, `committee_votes.py` | committee transcripts and the votes parsed from them |
| `remap_*.py` | the zoning map service: bills' pending remaps |
| `pending_refresh.py` | which bills to re-fetch between weekly runs |
| `verify.py` | checks a harvest against Legistar's own counts |

Tests: `python -m unittest discover -s collect/tests` (they import `pipeline/build_db.py`, so run them
from a full checkout). Dependencies: `pip install -r collect/requirements.txt`.
