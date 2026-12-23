"""Build data/routes.geojson (normal route paths) from Metro's static GTFS.

Usage:
    uv run --no-project scripts/gtfs_convert.py              # download current feed
    uv run --no-project scripts/gtfs_convert.py feed.zip     # use a saved feed

Writes one LineString per route, direction and path variant. Properties:
    route         public name, e.g. "131" or "C Line"
    RTE_NUM       integer matching RTE_NUM in reroutes.geojson, or null
    direction_id  GTFS direction, 0 or 1
    headsign      most common headsign on this variant
    trips         trips in the feed using this variant
    main          true for the most used variant in its route and direction
"""

import csv
import io
import json
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

FEED_URL = "https://metro.kingcounty.gov/GTFS/google_transit.zip"
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "routes.geojson"

# The reroute layer numbers RapidRide lines 671 (A) to 676 (F). Inferred from
# the sequence; only the C Line has been checked against its geometry.
RAPIDRIDE = {f"{letter} Line": 671 + i for i, letter in enumerate("ABCDEF")}


def open_feed() -> zipfile.ZipFile:
    if len(sys.argv) > 1:
        return zipfile.ZipFile(sys.argv[1])
    with urllib.request.urlopen(FEED_URL, timeout=120) as response:
        return zipfile.ZipFile(io.BytesIO(response.read()))


def read_table(feed: zipfile.ZipFile, name: str):
    with feed.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig", newline=""))


def reroute_number(route: str) -> int | None:
    return int(route) if route.isdigit() else RAPIDRIDE.get(route)


def main() -> None:
    with open_feed() as feed:
        names = {
            r["route_id"]: r["route_short_name"] for r in read_table(feed, "routes.txt")
        }

        # (route_id, direction_id, shape_id) -> how often each headsign is used
        variants = defaultdict(Counter)
        for trip in read_table(feed, "trips.txt"):
            if trip["shape_id"]:
                key = (trip["route_id"], trip["direction_id"], trip["shape_id"])
                variants[key][trip["trip_headsign"]] += 1

        points = defaultdict(list)
        for p in read_table(feed, "shapes.txt"):
            lon = round(float(p["shape_pt_lon"]), 6)
            lat = round(float(p["shape_pt_lat"]), 6)
            points[p["shape_id"]].append((int(p["shape_pt_sequence"]), lon, lat))

    features = []
    seen = set()
    # Most used variant first, so the first one seen per direction is the main one
    for (route_id, direction, shape_id), headsigns in sorted(
        variants.items(), key=lambda item: (item[0][:2], -item[1].total(), item[0][2])
    ):
        route = names[route_id]
        coordinates = [[lon, lat] for _, lon, lat in sorted(points[shape_id])]
        if len(coordinates) < 2:
            raise SystemExit(f"shape {shape_id} (route {route}) has no usable line")
        features.append(
            {
                "type": "Feature",
                "id": int(shape_id),
                "properties": {
                    "route": route,
                    "RTE_NUM": reroute_number(route),
                    "direction_id": int(direction),
                    "headsign": headsigns.most_common(1)[0][0],
                    "trips": headsigns.total(),
                    "main": (route_id, direction) not in seen,
                },
                "geometry": {"type": "LineString", "coordinates": coordinates},
            }
        )
        seen.add((route_id, direction))

    collection = {"type": "FeatureCollection", "features": features}
    with OUT_PATH.open("w", encoding="utf-8") as fp:
        json.dump(collection, fp, ensure_ascii=False, separators=(",", ":"))
        fp.write("\n")
    print(f"wrote {len(features)} lines to {OUT_PATH}")


if __name__ == "__main__":
    main()
