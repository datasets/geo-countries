#!/usr/bin/env python3
"""Fail closed: check data/countries.geojson before the workflow commits it.

Checks:
  - the file parses as a GeoJSON FeatureCollection (an error page will not)
  - the feature count is at least MIN_FEATURES and at least FLOOR of the
    count in the baseline git ref (default HEAD, the last committed data)
  - no more than MAX_REMOVED of the baseline's feature names have gone
  - every feature has a name and a non-empty Polygon or MultiPolygon
  - ISO3166-1-Alpha-2 is two capital letters and ISO3166-1-Alpha-3 three,
    or both are -99 (Natural Earth's "no code" value)
  - -99 appears only on the known areas with no ISO code (NO_CODE below),
    so a real country such as France or Norway can never lose its code again
  - codes other than -99 are unique

Exits non-zero on any failure, so the workflow step goes red and nothing
is committed.

usage: python3 scripts/validate.py [--root DIR] [--baseline-ref REF]
"""
import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

PATH = "data/countries.geojson"
MIN_FEATURES = 250
FLOOR = 0.9  # new feature count must be >= 90% of the baseline's
MAX_REMOVED = 0.05  # at most 5% of the baseline's names may disappear
A2, A3 = "ISO3166-1-Alpha-2", "ISO3166-1-Alpha-3"
NONE = "-99"

# Features with no ISO 3166-1 code of their own: disputed areas, sovereign
# base areas and small territories. Some (for example Clipperton Island) have
# their sovereign's code in ISO_A3_EH; the build does not copy it, so each
# code stays on one feature. If Natural Earth adds a feature with -99, check
# whether it is a real country (like France and Norway) before adding it here.
NO_CODE = {
    "Akrotiri Sovereign Base Area",
    "Ashmore and Cartier Islands",
    "Bajo Nuevo Bank (Petrel Is.)",
    "Baykonur Cosmodrome",
    "Bir Tawil",
    "Brazilian Island",
    "Clipperton Island",
    "Coral Sea Islands",
    "Cyprus No Mans Area",
    "Dhekelia Sovereign Base Area",
    "Indian Ocean Territories",
    "Kosovo",
    "Northern Cyprus",
    "Scarborough Reef",
    "Serranilla Bank",
    "Siachen Glacier",
    "Somaliland",
    "Southern Patagonian Ice Field",
    "Spratly Islands",
    "US Naval Base Guantanamo Bay",
}


# Known values that do not fit the patterns. Natural Earth gives Taiwan the
# ISO 3166-2 code CN-TW in ISO_A2 (ISO 3166-1 has TW).
KNOWN = {("Taiwan", A2): "CN-TW"}


def load(text):
    doc = json.loads(text)
    if doc.get("type") != "FeatureCollection" or not isinstance(doc.get("features"), list):
        raise ValueError("not a GeoJSON FeatureCollection")
    return doc["features"]


def valid_polygon(rings):
    """A polygon is a non-empty list of rings of at least 4 [lon, lat] points."""
    return isinstance(rings, list) and len(rings) > 0 and all(
        isinstance(ring, list) and len(ring) >= 4 and all(
            isinstance(pt, list) and len(pt) >= 2
            and all(isinstance(c, (int, float)) for c in pt[:2])
            for pt in ring
        )
        for ring in rings
    )


def valid_geometry(g):
    c = g.get("coordinates")
    if g.get("type") == "Polygon":
        return valid_polygon(c)
    if g.get("type") == "MultiPolygon":
        return isinstance(c, list) and len(c) > 0 and all(valid_polygon(p) for p in c)
    return False


def baseline_features(ref, root):
    try:
        text = subprocess.run(
            ["git", "show", f"{ref}:{PATH}"],
            capture_output=True, text=True, check=True, cwd=root,
        ).stdout
        return load(text)
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return None


def check(root, ref):
    file = root / PATH
    if not file.is_file():
        return [f"{PATH}: missing"]
    try:
        features = load(file.read_text(encoding="utf-8"))
    except ValueError as e:  # includes json.JSONDecodeError
        return [f"{PATH}: does not parse as GeoJSON ({e})"]

    errors = []
    for i, f in enumerate(features):
        p = f.get("properties") or {}
        name, a2, a3 = p.get("name"), p.get(A2), p.get(A3)
        where = f"{PATH}: feature {i} ({name!r})"
        if not name:
            errors.append(f"{where}: no name")
        if f.get("type") != "Feature":
            errors.append(f"{where}: type is {f.get('type')!r}, not 'Feature'")
        g = f.get("geometry") or {}
        if not valid_geometry(g):
            errors.append(f"{where}: geometry is {g.get('type')!r} with missing or malformed coordinates")
        if (a2 == NONE) != (a3 == NONE):
            errors.append(f"{where}: only one code is -99 ({a2!r}, {a3!r})")
        elif a2 == NONE:
            if name not in NO_CODE:
                errors.append(f"{where}: ISO codes are -99 (use ISO_A2_EH / ISO_A3_EH?)")
        else:
            if (name, A2) in KNOWN and KNOWN[(name, A2)] == a2:
                pass
            elif not (isinstance(a2, str) and re.fullmatch(r"[A-Z]{2}", a2)):
                errors.append(f"{where}: {A2}={a2!r} is not 2 capital letters")
            if not (isinstance(a3, str) and re.fullmatch(r"[A-Z]{3}", a3)):
                errors.append(f"{where}: {A3}={a3!r} is not 3 capital letters")
        if len(errors) > 20:
            errors.append(f"{PATH}: too many errors, stopping")
            return errors

    for field in (A2, A3):
        counts = Counter((f.get("properties") or {}).get(field) for f in features)
        dups = sorted(k for k, v in counts.items() if v > 1 and k != NONE)
        if dups:
            errors.append(f"{PATH}: duplicate {field}: {dups[:10]}")

    n = len(features)
    if n < MIN_FEATURES:
        errors.append(f"{PATH}: {n} features, minimum is {MIN_FEATURES}")
    base = baseline_features(ref, root) if ref else None
    if ref and base is None:
        errors.append(f"{PATH}: cannot read baseline {ref}:{PATH} (use --baseline-ref '' to skip)")
    if base is not None:
        b = len(base)
        if n < FLOOR * b:
            errors.append(f"{PATH}: {n} features, below {FLOOR:.0%} of {b} in {ref}")
        old = {(f.get("properties") or {}).get("name") for f in base}
        new = {(f.get("properties") or {}).get("name") for f in features}
        removed = sorted(x for x in old - new if x)
        if removed:
            print(f"     {PATH}: {len(removed)} names removed since {ref}: {removed[:10]}")
        if old and len(removed) > MAX_REMOVED * len(old):
            errors.append(f"{PATH}: {len(removed)} of {len(old)} names removed since {ref}")
    else:
        b = "n/a"

    print(f"{'FAIL' if errors else 'ok  '} {PATH}: {n} features (baseline {b})")
    return errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="directory holding data/")
    ap.add_argument("--baseline-ref", default="HEAD", help="git ref to compare counts against ('' to skip)")
    args = ap.parse_args()
    errors = check(Path(args.root), args.baseline_ref)
    if errors:
        print("\nValidation FAILED, not committing:", file=sys.stderr)
        for e in errors:
            print(f"  {e}", file=sys.stderr)
        return 1
    print("Validation passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
