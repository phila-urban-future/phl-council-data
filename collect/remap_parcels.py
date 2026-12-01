"""How well do the 2035 recommendation polygons land on real parcels?

The register (`Remappings`) gives recommendation areas as polygons. Capacity
scoring needs parcels — an OPA/BRT account per row — so the question that decides
whether any of this is usable is how cleanly those polygons resolve to parcels.

This intersects each recommendation area against PWD_PARCELS (547,416 parcels,
carrying `brt_id` = the OPA account) and reports the match, including the share
of the area's acreage that is actually parcel rather than street right-of-way.
"""
from __future__ import annotations
import json, urllib.parse, urllib.request

UA = "Mozilla/5.0 (compatible; CPUF-civic-record/1.0)"
ORG = "https://services.arcgis.com/fLeGjb7u4uXqeF9q/ArcGIS/rest/services"
ACRE = 43560.0


def post(url: str, params: dict):
    body = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


def get(url: str):
    return json.loads(urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": UA}), timeout=180).read())


def areas(where="Origin='District Plan' AND Status='Proposed Only'"):
    u = (f"{ORG}/Remappings/FeatureServer/0/query?f=json&where={urllib.parse.quote(where)}"
         "&outFields=ZID,Remap_Name,District,Ex_Zoning,Pr_Zoning,SUM_Acre&returnGeometry=true"
         "&outSR=2272&resultRecordCount=500")
    return get(u)["features"]


def parcels_in(geom, sr=2272):
    """Parcels intersecting a recommendation polygon. POST — the geometry is large."""
    out, offset = [], 0
    while True:
        r = post(f"{ORG}/PWD_PARCELS/FeatureServer/0/query", {
            "f": "json", "where": "1=1",
            "geometry": json.dumps(geom), "geometryType": "esriGeometryPolygon",
            "inSR": str(sr), "spatialRel": "esriSpatialRelIntersects",
            "outFields": "brt_id,address,gross_area", "returnGeometry": "false",
            "resultOffset": str(offset), "resultRecordCount": "2000",
        })
        f = r.get("features", [])
        out += [x["attributes"] for x in f]
        if len(f) < 2000:
            return out
        offset += 2000


def main(limit=6):
    feats = areas()
    feats.sort(key=lambda f: -(f["attributes"].get("SUM_Acre") or 0))
    print(f"{len(feats)} never-introduced District Plan recommendation areas\n")
    print(f"{'area':<30}{'dist':<6}{'acres':>8}{'parcels':>9}{'w/ OPA':>8}{'parcel ac':>11}{'cover':>7}  change")
    tot_p = tot_o = 0
    for f in feats[:limit]:
        a = f["attributes"]
        try:
            ps = parcels_in(f["geometry"])
        except Exception as e:
            print(f"{str(a['Remap_Name'])[:29]:<30} ERROR {repr(e)[:50]}")
            continue
        withopa = [p for p in ps if p.get("brt_id")]
        pac = sum((p.get("gross_area") or 0) for p in ps) / ACRE
        acres = a.get("SUM_Acre") or 0
        cover = (100 * pac / acres) if acres else 0
        tot_p += len(ps); tot_o += len(withopa)
        chg = f"{str(a.get('Ex_Zoning') or '?')[:12]} -> {str(a.get('Pr_Zoning') or '?')[:14]}"
        print(f"{str(a['Remap_Name'])[:29]:<30}{str(a.get('District')):<6}{acres:>8,.0f}"
              f"{len(ps):>9,}{len(withopa):>8,}{pac:>11,.0f}{cover:>6.0f}%  {chg}")
    print(f"\ntotal parcels matched: {tot_p:,}   carrying an OPA/BRT id: {tot_o:,} "
          f"({100*tot_o/tot_p if tot_p else 0:.1f}%)")


if __name__ == "__main__":
    main()
