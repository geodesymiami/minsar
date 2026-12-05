#!/usr/bin/env python3
"""Check whether an AOI is inside one ALOS-2 ScanSAR swath of a downloaded stack.

MiaplPy needs the AOI in one swath (alosStack merges swaths only at the interferogram level).
Reports the share of the AOI per swath and, when the AOI spans swaths, a box inside the swath
that covers most of it.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from shapely.geometry import Polygon, box

from minsar.scripts.get_alos2_swaths import _SNWE_TOKEN, beam_outline, collect_scenes, polarization, reference_date, template_options
from minsar.utils.bbox_cli_argv import fix_argv_for_negative_bbox_sn_we
from minsar.utils.convert_bbox import _input_to_bounds

EPILOG = """
Examples:
  check_alos2_swath_aoi.py -0.60:0.00,100.00:100.60 $SCRATCHDIR/AgamSenyarAlos2D37/SLC
  check_alos2_swath_aoi.py -0.6,0.0,100.0,100.6 $SCRATCHDIR/AgamSenyarAlos2D37/SLC
  check_alos2_swath_aoi.py -0.60:0.00,100.00:100.60 $SCRATCHDIR/AgamSenyarAlos2D37/SLC --template $ATE/AgamSenyarAlos2D37.template
"""

ARGV_KW = {"consume_one": ("--template",), "consume_two": (), "flags": ()}
# Swath outlines are at height 0 and terrain shifts the edge by kilometers: keep this distance from it.
EDGE_MARGIN_DEG = 5.0 / 111.0
LAT_STEPS = 20


def create_parser():
    parser = argparse.ArgumentParser(description="Check whether an AOI is inside one ALOS-2 swath; else the swath covering most of it and a box inside that swath.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    parser.add_argument("aoi", metavar="AOI", help="S:N,W:E, S,N,W,E or POLYGON((lon lat, ...))")
    parser.add_argument("slc_dir", metavar="SLC_DIR", type=Path, help="project SLC directory with the YYMMDD acquisition directories")
    parser.add_argument("--template", type=Path, metavar="FILE", help="template to read alos2Stack.referenceDate and alos2Stack.polarization from")
    return parser


def colon_form(token):
    """S,N,W,E (the form of get_alos2_swaths.py) as S:N,W:E; other tokens unchanged."""
    if _SNWE_TOKEN.match(token):
        south, north, west, east = token.split(",")
        return f"{south}:{north},{west}:{east}"
    return token


def _input_to_bounds_or_exit(aoi):
    """(south, north, west, east) of the AOI."""
    try:
        return _input_to_bounds(aoi)
    except ValueError as error:
        raise SystemExit(f"AOI not understood: {aoi} ({error})")


def swath_polygon(scene):
    """Outline of a swath as a valid polygon."""
    outline = beam_outline(scene)
    polygon = Polygon(outline + [outline[0]])
    return polygon if polygon.is_valid else polygon.buffer(0)


def rough_percent(share):
    """Share as a percentage rounded to 5; a partial cover is never shown as 0 or 100."""
    if share >= 0.9999:
        return 100
    return min(95, max(5, int(round(share * 20)) * 5)) if share > 0 else 0


def lon_range_inside(polygon, south, north, west, east):
    """Widest (west, east) such that the box south..north is inside the polygon and the AOI longitudes, or None."""
    lows, highs = [west], [east]
    for lat in (south, north):
        crossing = polygon.intersection(box(-180.0, lat - 1e-9, 180.0, lat + 1e-9))
        if crossing.is_empty:
            return None
        lon_min, _, lon_max, _ = crossing.bounds
        lows.append(lon_min)
        highs.append(lon_max)
    low, high = max(lows), min(highs)
    if low >= high or not polygon.contains(box(low, south, high, north).buffer(-1e-6)):
        return None
    return low, high


def box_inside(polygon, south, north, west, east):
    """Largest lat/lon box of the AOI inside the polygon: full latitude range when it fits, else the best part of it."""
    full = lon_range_inside(polygon, south, north, west, east)
    if full:
        return south, north, full[0], full[1]
    lats = [south + (north - south) * step / LAT_STEPS for step in range(LAT_STEPS + 1)]
    best, best_area = None, 0.0
    for low_index, lat_low in enumerate(lats):
        for lat_high in lats[low_index + 1:]:
            lons = lon_range_inside(polygon, lat_low, lat_high, west, east)
            if lons and (lat_high - lat_low) * (lons[1] - lons[0]) > best_area:
                best, best_area = (lat_low, lat_high, lons[0], lons[1]), (lat_high - lat_low) * (lons[1] - lons[0])
    return best


def subset_lalo(bounds):
    """S:N,W:E with 2 decimals, rounded towards the inside of the box."""
    south, north, west, east = bounds
    inward = [-(-south * 100 // 1) / 100, north * 100 // 1 / 100, -(-west * 100 // 1) / 100, east * 100 // 1 / 100]
    return "{:.2f}:{:.2f},{:.2f}:{:.2f}".format(*inward), inward


def main(argv=None):
    parser = create_parser()
    raw = [colon_form(token) for token in (sys.argv[1:] if argv is None else argv)]
    args = parser.parse_args(fix_argv_for_negative_bbox_sn_we(raw, **ARGV_KW, multiple_initial_positionals=True))
    south, north, west, east = _input_to_bounds_or_exit(args.aoi)
    if not args.slc_dir.is_dir():
        raise SystemExit(f"SLC directory not found: {args.slc_dir}")
    date_dirs = sorted(path.name for path in args.slc_dir.iterdir() if path.is_dir() and re.fullmatch(r"\d{6}", path.name))
    if not date_dirs:
        raise SystemExit(f"no YYMMDD acquisition directories in {args.slc_dir}")
    if args.template is not None and not args.template.is_file():
        raise SystemExit(f"template not found: {args.template}")
    options = template_options(args.template) if args.template is not None else {}
    date, pol = reference_date(options, date_dirs), polarization(options)

    aoi = box(west, south, east, north)
    polygons = {scene["swath"]: swath_polygon(scene) for scene in collect_scenes(args.slc_dir / date, pol)}
    shares = {swath: polygon.intersection(aoi).area / aoi.area for swath, polygon in polygons.items()}
    touched = {swath: share for swath, share in shares.items() if share > 0}
    print(f"AOI {south:g}:{north:g},{west:g}:{east:g}   date {date}  polarization {pol}")
    if not touched:
        raise SystemExit("no swath covers the AOI")
    print("   ".join(f"swath {swath}: {rough_percent(share)}%" for swath, share in sorted(touched.items())))

    # inside: with the margin to the swath edge; in a swath overlap the swath with more room
    safe = {swath: polygons[swath].buffer(-EDGE_MARGIN_DEG) for swath in touched}
    inside = [swath for swath in touched if safe[swath].contains(aoi)]
    if inside:
        swath = max(inside, key=lambda name: polygons[name].exterior.distance(aoi))
        print(f"AOI is inside swath {swath}.")
        return 0

    swath = max(touched, key=touched.get)
    print(f"AOI is not inside one swath. Swath {swath} covers most: about {rough_percent(touched[swath])}%.")
    bounds = box_inside(safe[swath], south, north, west, east)
    if bounds is None:
        print(f"No lat/lon box of the AOI fits inside swath {swath}.")
        return 0
    text, (box_south, box_north, box_west, box_east) = subset_lalo(bounds)
    share = (box_north - box_south) * (box_east - box_west) / aoi.area
    print(f"Inside swath {swath}: miaplpy.subset.lalo = {text}   (about {rough_percent(share)}% of the AOI)")
    separate = [str(name) for name in sorted(touched, key=touched.get, reverse=True) if touched[name] > 0.10]
    if len(separate) > 1:
        print(f"With the full AOI, MiaplPy runs swaths {' and '.join(separate)} separately.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
