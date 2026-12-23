"""Download the King County Metro snow reroute layer as RFC 7946 GeoJSON.

Run from the repo root:
    uv run --no-project scripts/fetch_reroutes.py
"""

import json
import urllib.parse
import urllib.request
from pathlib import Path

LAYER_URL = (
    "https://services.arcgis.com/Ej0PsM5Aw677QF1W/arcgis/rest/services/"
    "TRANSIT_REROUTES_LINE_646/FeatureServer/0/query"
)
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "reroutes.geojson"
PAGE_SIZE = 1000  # ArcGIS caps how many features one request returns
USER_AGENT = "snow-route-map-fetch/0.1"


def fetch_page(offset: int) -> dict:
    params = {
        "where": "1=1",
        "outFields": "*",
        "outSR": "4326",  # WGS84 lon/lat, which RFC 7946 requires
        "f": "geojson",
        "resultOffset": str(offset),
        "resultRecordCount": str(PAGE_SIZE),
    }
    url = f"{LAYER_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def main() -> None:
    features = []
    offset = 0
    while True:
        page = fetch_page(offset)
        if "error" in page:
            raise SystemExit(f"ArcGIS error: {page['error']}")
        batch = page.get("features", [])
        features.extend(batch)
        print(f"fetched {len(batch)} features (total {len(features)})")
        # ArcGIS says "exceededTransferLimit" when more pages remain
        if not page.get("exceededTransferLimit") or not batch:
            break
        offset += len(batch)

    collection = {"type": "FeatureCollection", "features": features}
    # RFC 7946: no top-level "crs" member. ArcGIS may add one; drop it.
    collection.pop("crs", None)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(collection, ensure_ascii=False) + "\n")
    print(f"wrote {len(features)} features to {OUT_PATH}")


if __name__ == "__main__":
    main()
