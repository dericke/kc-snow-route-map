# /// script
# requires-python = ">=3.11"
# dependencies = ["shapely>=2.1"]
# ///
"""Split normal routes where snow detours replace them.

Usage (after gtfs_convert.py and fetch_reroutes.py):
    uv run scripts/split_routes.py

Reads data/routes.geojson and data/reroutes.geojson, writes data/segments.geojson.
Each feature has a "kind":
    common   normal path that is used on regular days and snow days
    regular  normal path that a snow detour replaces
    snow     the snow detour, drawn in the direction of travel, trimmed where it
             shares a street with the normal path and joined to it exactly
Regular day = common + regular. Snow day = common + snow.

Only each direction's main path is used. Detours that don't meet the normal path
at both ends can't be placed, so they are left out and listed when the script runs.
"""

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from shapely import LineString, Point
from shapely.geometry import shape
from shapely.ops import linemerge, substring, unary_union

DATA = Path(__file__).resolve().parent.parent / "data"
SNAP = 40  # metres a detour's end may be from the normal path
SAME_STREET = 15  # metres within which two lines count as the same street
MIN_SHARED = 100  # shorter overlaps are treated as crossings, not shared street
TAPER = 4  # metres of easing per metre of gap where a detour joins the normal path

# Local flat projection in metres; accurate enough across one county
M_PER_LAT = 111_195
M_PER_LON = M_PER_LAT * math.cos(math.radians(47.55))
HEADING = {
    "NORTHBOUND": (0, 1),
    "SOUTHBOUND": (0, -1),
    "EASTBOUND": (1, 0),
    "WESTBOUND": (-1, 0),
}


def to_metres(coordinates) -> LineString:
    return LineString([(c[0] * M_PER_LON, c[1] * M_PER_LAT) for c in coordinates])


def to_degrees(line: LineString) -> list:
    return [[round(x / M_PER_LON, 6), round(y / M_PER_LAT, 6)] for x, y in line.coords]


def lines_in(geometry) -> list[LineString]:
    parts = getattr(geometry, "geoms", [geometry])
    return [g for g in parts if g.geom_type == "LineString" and g.length > 0]


def detour_lines(feature) -> list[LineString]:
    g = feature["geometry"]
    parts = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
    lines = [to_metres(p) for p in parts]
    return lines if len(lines) == 1 else lines_in(linemerge(lines))


def pick_direction(bases: dict, dir_name: str | None):
    """The base direction whose overall heading best fits the detour's DIR_NAME."""
    if dir_name not in HEADING:
        return None
    hx, hy = HEADING[dir_name]

    def fit(direction):
        (x0, y0), (x1, y1) = (bases[direction].coords[i] for i in (0, -1))
        return (x1 - x0) * hx + (y1 - y0) * hy

    best = max(bases, key=fit)
    return best if fit(best) > 0 else None


def place(base: LineString, detour: LineString):
    """Return (start, end, detour in travel direction), or None if it doesn't fit."""
    ends = [Point(detour.coords[i]) for i in (0, -1)]
    if any(base.distance(p) > SNAP for p in ends):
        return None
    start, end = (base.project(p) for p in ends)
    if start > end:
        return end, start, detour.reverse()
    return start, end, detour


def replaced_spans(base: LineString, start: float, end: float, detour: LineString):
    """Parts of base[start:end] that aren't on the same street as the detour."""
    near = detour.buffer(SAME_STREET)
    steps = max(1, round((end - start) / 5))  # check about every 5 m
    marks = [start + (end - start) * i / steps for i in range(steps + 1)]
    runs = []  # [is_shared, from, to]
    for a, b in zip(marks, marks[1:]):
        shared = near.covers(base.interpolate((a + b) / 2))
        if runs and runs[-1][0] == shared:
            runs[-1][2] = b
        else:
            runs.append([shared, a, b])
    for shared, a, b in runs:
        if not shared or b - a < MIN_SHARED:
            yield a, b


def snap_detour(base: LineString, spans: list, detour: LineString):
    """Trim the detour to the spans it replaces and join its ends to the base.

    Returns (lines, trimmed). If trimming would lose part of the detour that is
    off the normal path, keeps it whole and only joins its two ends.
    """

    def join(line, a, b):
        first, last = (base.interpolate(m) for m in (a, b))
        # The two sources draw a street up to SAME_STREET apart. Ease across that
        # gap over a distance rather than stepping sideways at a right angle.
        lead, tail = (
            min(TAPER * p.distance(Point(line.coords[i])), line.length / 4)
            for p, i in ((first, 0), (last, -1))
        )
        middle = substring(line, lead, line.length - tail)
        return LineString([first.coords[0], *middle.coords, last.coords[0]])

    cuts = [(detour.project(base.interpolate(a)), detour.project(base.interpolate(b))) for a, b in spans]
    flat = [m for cut in cuts for m in cut]
    if flat and flat == sorted(flat) and all(b - a > 1 for a, b in cuts):
        lines = [join(substring(detour, *cut), *span) for cut, span in zip(cuts, spans)]
        kept = unary_union(lines).buffer(1)
        lost = detour.difference(kept).difference(base.buffer(SAME_STREET))
        if lost.length < MIN_SHARED:
            return lines, True
    start, end = (base.project(Point(detour.coords[i])) for i in (0, -1))
    return [join(detour, start, end)], False


def merge(spans):
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1] + 0.01:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def main() -> None:
    routes = json.loads((DATA / "routes.geojson").read_text(encoding="utf-8"))
    reroutes = json.loads((DATA / "reroutes.geojson").read_text(encoding="utf-8"))

    detours = defaultdict(list)
    for f in reroutes["features"]:
        if f["properties"]["SHUTTLE_RTE"] != "Yes":
            detours[f["properties"]["RTE_NUM"]].append(f)

    by_route = defaultdict(dict)
    for f in routes["features"]:
        if f["properties"]["main"]:
            by_route[f["properties"]["route"]][f["properties"]["direction_id"]] = f

    out, skipped, untrimmed = [], defaultdict(list), defaultdict(list)
    for route, directions in by_route.items():
        number = next(iter(directions.values()))["properties"]["RTE_NUM"]
        bases = {d: to_metres(f["geometry"]["coordinates"]) for d, f in directions.items()}
        spans, snow, seen = defaultdict(list), defaultdict(list), set()

        for f in detours.get(number, []) if number is not None else []:
            p = f["properties"]
            direction = pick_direction(bases, p["DIR_NAME"])
            for line in detour_lines(f):
                placed = place(bases[direction], line) if direction is not None else None
                if placed is None:
                    skipped[route].append(p["OBJECTID"])
                    continue
                start, end, line = placed
                key = (direction, tuple((round(x), round(y)) for x, y in line.coords))
                if key in seen:  # the layer holds many exact duplicates
                    continue
                seen.add(key)
                replaced = list(replaced_spans(bases[direction], start, end, line))
                replaced = [span for span in merge(replaced) if span[1] - span[0] > 1]
                lines, trimmed = snap_detour(bases[direction], replaced, line)
                if not trimmed:
                    untrimmed[route].append(p["OBJECTID"])
                spans[direction] += replaced
                snow[direction] += [(snapped, p) for snapped in lines]

        for d, f in directions.items():
            base = bases[d]
            shared = {k: f["properties"][k] for k in ("route", "RTE_NUM", "direction_id", "headsign")}

            def add(kind, line, **extra):
                out.append(
                    {
                        "type": "Feature",
                        "properties": {"kind": kind, **shared, **extra},
                        "geometry": {"type": "LineString", "coordinates": to_degrees(line)},
                    }
                )

            position = 0.0
            for a, b in merge(spans[d]):
                if a - position > 1:
                    add("common", substring(base, position, a))
                if b - a > 1:
                    add("regular", substring(base, a, b))
                position = b
            if base.length - position > 1:
                add("common", substring(base, position, base.length))
            for line, p in snow[d]:
                add("snow", line, STATUS=p["STATUS"], reroute_id=p["OBJECTID"])

    path = DATA / "segments.geojson"
    with path.open("w", encoding="utf-8") as fp:
        json.dump({"type": "FeatureCollection", "features": out}, fp, ensure_ascii=False, separators=(",", ":"))
        fp.write("\n")
    print(f"wrote {len(out)} segments to {path}: {dict(Counter(f['properties']['kind'] for f in out))}")
    for label, group in (("left out", skipped), ("joined but not trimmed", untrimmed)):
        print(f"detours {label}, as route: reroute OBJECTIDs")
        for route, ids in sorted(group.items()):
            print(f"  {route}: {sorted(set(ids))}")


if __name__ == "__main__":
    main()
