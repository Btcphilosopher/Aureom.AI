"""Cuts simplified country outlines for the offline maps out of Natural Earth (public domain).

    python database/reference/build_outlines.py ne_50m_admin_0_countries.geojson

Source: https://www.naturalearthdata.com. The result is copied to every client that draws a map.
"""

import json
import sys
from pathlib import Path

from shapely import coverage_simplify
from shapely.geometry import box, mapping, shape

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
TARGETS = [
    HERE / "europe.geojson",
    ROOT / "backend/api/tracking/europe.geojson",
    ROOT / "android/maps/src/commonMain/composeResources/files/europe.geojson",
]
FRAME = box(-12, 35, 42, 71)


def rounded(value):
    return [rounded(v) for v in value] if isinstance(value, (list, tuple)) else round(value, 2)


countries = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["features"]
# Simplified together, so that neighbours keep one common border.
areas = coverage_simplify([shape(c["geometry"]) for c in countries], 0.05)
features = []
for country, area in zip(countries, areas, strict=True):
    area = area.intersection(FRAME)
    parts = [p for p in getattr(area, "geoms", [area]) if p.geom_type == "Polygon" and p.area > 0.01]
    if parts:
        outline = {"type": "MultiPolygon", "coordinates": [rounded(mapping(p)["coordinates"]) for p in parts]}
        code = country["properties"]["ISO_A2_EH"]
        features.append({"type": "Feature", "properties": {"code": code}, "geometry": outline})

text = json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":"))
for target in TARGETS:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
print(f"{len(features)} countries, {len(text) // 1024} KiB")
