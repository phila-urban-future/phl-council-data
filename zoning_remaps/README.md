# Pending zoning remaps: the before-state

When City Council considers a bill that rezones land, the City's zoning map flags the affected
polygons with that bill's number. The moment the bill passes, the polygons are updated in place and
the flag clears. **The City keeps no history**, and the bills describe the area only in prose and
two images. So the window in which the "before" zoning is machine-readable is exactly the time the
flag is set. This folder is the record of that window.

It is a companion to [`bills/`](../bills): join on the Legistar file number.

## Files

| Path | What it holds |
|---|---|
| `<file_number>.geojson` | One per bill. The polygons as they stood **before** the bill, from the last snapshot in which the City still flagged them |
| `snapshots/<date>.geojson` | Every snapshot: all flagged polygons that day, each tagged with its bill. The history, including bills whose area changed after an amendment |
| `index.csv` | One row per bill |

Each polygon carries `long_code` (the zoning district **before** the bill), `zoninggroup`,
`area_sqft`, the City's `objectid`, and the `snapshot_date` it comes from.

## Reading it correctly

- **`file_number` is the Legistar record.** `city_flag` is what the City wrote. They differ when a
  bill was re-issued as an amendment: the City flagged `260344`, the record is `260344-A`.
- **The flag clearing is not the bill passing.** `pending_flag` is `set` or `cleared`, and
  `flag_cleared_date` is the first snapshot in which the flag was gone. That can lag a vote by weeks,
  and a bill can also die or be amended. The outcome is in the bill's record under `bills/`.
- **This is the before-state only.** The proposed districts are not in this data.
- **Coverage starts on 2026-09-19.** A bill whose flag cleared before then is not here.
- **The area can change.** An amendment can shrink or grow the flagged area. `260343-A` went from six
  polygons to one. `snapshots/` shows each version; the per-bill file shows the last.
- **Polygons are parcel-resolution zoning polygons**, in longitude and latitude (EPSG:4326).

## How it is checked

`python scripts/zoning_remaps.py check` runs in CI. It verifies that every polygon is closed, finite
and inside Philadelphia (a swapped longitude and latitude lands in the ocean), that each bill's file
agrees with the snapshot it came from and with `index.csv`, and that every bill has a record in
`bills/`. The build refuses to drop a bill that was already published.

## Source and license

Polygons come from the City of Philadelphia's zoning base-districts layer
(`Zoning_BaseDistricts`, an ArcGIS feature service published by the City). Snapshotting and
compilation are by the Center for Philadelphia's Urban Future, under
[CC BY 4.0](../LICENSE-DATA). Credit the City of Philadelphia as the source of the underlying geometry.
