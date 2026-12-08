# Site

A static website for the records in this repository: an overview, a
searchable list of every item, and a page for every bill, resolution,
communication and member. It is published to GitHub Pages by
`.github/workflows/site.yml` on every push to `main` that changes the
records or the site.

It shares its look and layout with the Pennsylvania General Assembly site in
[`phila-urban-future/pa-legislature-data`](https://github.com/phila-urban-future/pa-legislature-data/tree/main/site).
The overview charts, the bill filters and the "how to read this" notes follow
Bob Murken's [PHL-viz](https://github.com/rmurken/PHL-viz).

Everything on it comes from the sheets. The only values computed here are
counts and the grouping of `work_kind` and `outcome` into the few kinds and
outcomes the charts show (`src/lib/data.ts`).

## Run it

```bash
cd site
npm ci
npm run dev        # http://localhost:4321/phl-council-data/
npm run build      # writes dist/
```

`PHL_DATA_DIR` points the build at another checkout of the records. It
defaults to the parent folder.

## Layout

| Path | What it is |
|---|---|
| `src/lib/data.ts` | Reads every sheet once and builds the indexes the pages share |
| `src/lib/charts.ts` | Stacked bar charts, drawn as SVG at build time |
| `src/pages/index.astro` | Overview: totals, what gets filed each year and what happens to it |
| `src/pages/bills/index.astro` | Search and filters over every item, with a chart of the matches |
| `src/pages/bills/index.json.ts` | The compact index the bills page loads |
| `src/pages/bills/[fn].astro` | Item page: status, sponsors, agendas, roll calls, history |
| `src/pages/members/[id].astro` | Member page: sponsorship by year and recent substantive items |

## Next

- Member voting: No rate and "votes most with" on divided roll calls, from `analysis/divided.py`
- Who co-sponsors with whom, from `analysis/network.py`
- Subject area pages with trend lines
- Agendas: what Council and its committees take up next
- The voting-bloc heatmap from PHL-viz
