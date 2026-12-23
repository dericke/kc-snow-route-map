import csv
import json
from collections import defaultdict
from pathlib import Path

source = Path("/tmp/kcm_gtfs/unzipped")

with (source / "routes.txt").open(newline="") as fp:
    # getting just the 131 for now
    routereader = csv.DictReader(
        fp,
        delimiter=",",
    )
    route = next(
        route for route in routereader if str(route["route_short_name"]) == "131"
    )

with (source / "trips.txt").open(newline="") as fp:
    tripreader = csv.DictReader(
        fp,
        delimiter=",",
    )
    trips = [trip for trip in tripreader if trip["route_id"] == route["route_id"]]

shape_ids = {trip["shape_id"] for trip in trips}

with (source / "shapes.txt").open(newline="") as fp:
    shapereader = csv.DictReader(
        fp,
        delimiter=",",
    )
    shapes = [shape for shape in shapereader if shape["shape_id"] in shape_ids]

shapes_collected = defaultdict(list)

for shape in shapes:
    shapes_collected[shape["shape_id"]].append(
        (shape["shape_pt_lon"], shape["shape_pt_lat"], shape["shape_pt_sequence"])
    )

shapes_collected = {
    shape_id: sorted(pts, key=lambda pt: int(pt[2]))
    for shape_id, pts in shapes_collected.items()
}

features = []
for shape_id, pts in shapes_collected.items():
    geometry = {
        "type": "LineString",
        "coordinates": [
            (float(shape_lon), float(shape_lat))
            for (shape_lon, shape_lat, shape_seq) in pts
        ],
    }
    features.append(
        {
            "type": "Feature",
            "id": shape_id,
            "geometry": geometry,
        }
    )

fc = {
    "type": "FeatureCollection",
    "features": features,
}

with Path("../data/routes.geojson").open("w", encoding="utf-8") as fp:
    json.dump(fc, fp)
