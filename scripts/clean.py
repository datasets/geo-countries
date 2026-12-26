"""Tidy the GeoJSON that ogr2ogr writes: polygons only, one feature per line.

-makevalid can turn a shape into a GeometryCollection with stray lines (the US and Sudan at 1:110m),
which many map tools refuse. Only the polygons are kept.
"""
import json
import re
import sys


def polygons(geometry):
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return geometry["coordinates"]
    return [p for g in geometry.get("geometries", []) for p in polygons(g)]


for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    for i, line in enumerate(lines):
        if '"GeometryCollection"' not in line:
            continue
        comma = line.endswith(",")
        feature = json.loads(line.rstrip(","))
        parts = polygons(feature["geometry"])
        feature["geometry"] = ({"type": "Polygon", "coordinates": parts[0]} if len(parts) == 1
                               else {"type": "MultiPolygon", "coordinates": parts})
        lines[i] = json.dumps(feature, ensure_ascii=False) + ("," if comma else "")
    text = "\n".join(lines)
    assert "GeometryCollection" not in text, path
    codes = re.findall(r'"ISO3166-1-Alpha-2": *"([^"]*)"', text)
    assert codes and all(c == "-99" or len(c) == 2 for c in codes), [c for c in codes if len(c) != 2]
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(path, len(codes), "features")
