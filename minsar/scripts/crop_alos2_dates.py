#!/usr/bin/env python3
"""Crop the alosStack SLCs of dates/ in azimuth to the latitude range of the AOI (--crop-azimuth).

read_data.py -virtual writes, for each date, frame and swath, a VRT into the CEOS image and the swath
timing in YYMMDD.frame.xml. Cropping moves the VRT start line and sets the number of lines, the sensing
start and the burst start time (moved by whole burst cycles, so burst synchronization is unchanged).
No pixels are copied. Each date gets the azimuth window of the AOI from its own orbit, so all dates
cover the same ground. Runs after step 1 (read_data.py, compute_baseline.py, compute_burst_sync.py).
"""

import argparse
import contextlib
import ctypes
import datetime
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MARGIN_CYCLES = 3                  # burst cycles (~5 km each) added before and after the AOI

EPILOG = """
Examples:
  crop_alos2_dates.py $ATE/TamboraAlos2D25.template
  crop_alos2_dates.py $ATE/TamboraAlos2D25.template --work-dir $SCRATCHDIR/TamboraAlos2D25 --dry-run
  crop_alos2_dates.py $ATE/TamboraAlos2D25.template --margin-cycles 5
"""


def create_parser():
    parser = argparse.ArgumentParser(description="Crop the alosStack dates/ SLCs (VRT and metadata, no pixels copied) in azimuth to the AOI latitude range.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    parser.add_argument("template", metavar="TEMPLATE", type=Path, help="template with mintpy.subset.lalo, miaplpy.subset.lalo or alos2Stack.boundingBox")
    parser.add_argument("--work-dir", type=Path, default=Path.cwd(), help="project directory with dates/ (default: current directory)")
    parser.add_argument("--margin-cycles", type=float, default=MARGIN_CYCLES, help=f"burst cycles kept before and after the AOI (default: {MARGIN_CYCLES})")
    parser.add_argument("--dry-run", action="store_true", help="print the crop of each swath, change nothing")
    return parser


def _snwe(value, key):
    """(S, N, W, E) of S:N,W:E (subset.lalo) or S N W E (boundingBox), or None when unset."""
    text = (value or "").strip()
    if text.lower() in ("", "auto", "no", "none"):
        return None
    numbers = [float(number) for number in re.split(r"[:,\s]+", text) if number]
    if len(numbers) != 4:
        raise ValueError(f"{key} must have 4 numbers, got {value}")
    south, north, west, east = numbers
    if south == north == west == east == 0:
        return None
    return south, north, west, east


def processing_area(options):
    """(S, N, W, E) around mintpy.subset.lalo, miaplpy.subset.lalo and alos2Stack.boundingBox."""
    boxes = [box for box in (_snwe(options.get(key), key) for key in ("mintpy.subset.lalo", "miaplpy.subset.lalo", "alos2Stack.boundingBox")) if box]
    if not boxes:
        raise ValueError("--crop-azimuth needs mintpy.subset.lalo, miaplpy.subset.lalo or alos2Stack.boundingBox")
    return min(b[0] for b in boxes), max(b[1] for b in boxes), min(b[2] for b in boxes), max(b[3] for b in boxes)


def azimuth_window(orbit, snwe):
    """Earliest and latest zero-Doppler time of the AOI corners."""
    south, north, west, east = snwe
    with _quiet_stdout():   # geo2rdr prints its zero-Doppler polynomial from C
        times = [orbit.geo2rdr([lat, lon, 0.0])[0] for lat in (south, north) for lon in (west, east)]
    return min(times), max(times)


@contextlib.contextmanager
def _quiet_stdout():
    sys.stdout.flush()
    saved = os.dup(1)
    with open(os.devnull, "w") as devnull:
        os.dup2(devnull.fileno(), 1)
    try:
        yield
    finally:
        ctypes.CDLL(None).fflush(None)
        os.dup2(saved, 1)
        os.close(saved)


def line_range(swath, start, stop, margin_cycles):
    """First line and number of lines of the swath inside [start, stop] plus the margin."""
    margin = margin_cycles * swath.burstCycleLength
    first = math.floor((start - swath.sensingStart).total_seconds() * swath.prf - margin)
    last = math.ceil((stop - swath.sensingStart).total_seconds() * swath.prf + margin)
    first, last = max(first, 0), min(last, swath.numberOfLines)
    return first, last - first


def crop_swath(swath, first, count):
    """Move sensing start and burst start time (by whole burst cycles) to the first kept line."""
    swath.sensingStart += datetime.timedelta(seconds=first / swath.prf)
    cycle = swath.burstCycleLength / swath.prf
    cycles = math.ceil((swath.sensingStart - swath.burstStartTime).total_seconds() / cycle)
    swath.burstStartTime += datetime.timedelta(seconds=cycles * cycle)
    swath.numberOfLines = count


def crop_vrt(vrt_path, first, count):
    """Start the VRT at line first and give it count lines."""
    tree = ET.parse(vrt_path)
    root = tree.getroot()
    band = root.find("VRTRasterBand")
    offset, line_offset = band.find("ImageOffset"), band.find("LineOffset")
    offset.text = str(int(offset.text) + first * int(line_offset.text))
    root.set("rasterYSize", str(count))
    tree.write(vrt_path)


def crop_image_xml(xml_path, count):
    """Set the length of an ISCE image xml."""
    tree = ET.parse(xml_path)
    root = tree.getroot()
    _set_property(root, "length", count)
    coordinate2 = next(node for node in root.findall("component") if node.get("name") == "coordinate2")
    _set_property(coordinate2, "size", count)
    _set_property(coordinate2, "endingvalue", count)
    tree.write(xml_path)


def _set_property(node, name, value):
    prop = next(item for item in node.findall("property") if item.get("name") == name)
    prop.find("value").text = str(value)


def crop_date(date_dir, snwe, margin_cycles, dry_run):
    """Crop every frame and swath of one date. Returns the lines before and after."""
    from StackPulic import loadProduct, saveProduct

    date = date_dir.name
    track = loadProduct(str(date_dir / f"{date}.track.xml"))
    start, stop = azimuth_window(track.orbit, snwe)
    before = after = 0
    for frame_xml in sorted(date_dir.glob(f"f*_*/{date}.frame.xml")):
        frame = loadProduct(str(frame_xml))
        for swath in frame.swaths:
            first, count = line_range(swath, start, stop, margin_cycles)
            if count <= 0:
                raise ValueError(f"{frame_xml.parent.name} s{swath.swathNumber} of {date} does not reach the AOI: set alos2Stack.frames")
            before += swath.numberOfLines
            after += count
            if dry_run or (first == 0 and count == swath.numberOfLines):
                continue
            slc = frame_xml.parent / f"s{swath.swathNumber}" / f"{date}.slc"
            crop_vrt(slc.with_name(slc.name + ".vrt"), first, count)
            crop_image_xml(slc.with_name(slc.name + ".xml"), count)
            crop_swath(swath, first, count)
        if not dry_run:
            saveProduct(frame, str(frame_xml))
    return before, after


def main(argv=None):
    args = create_parser().parse_args(argv)
    sys.path.insert(0, os.path.join(os.environ.get("ISCE_STACK", ""), "alosStack"))
    from minsar.objects.dataset_template import Template

    try:
        snwe = processing_area(Template(str(args.template)).get_options())
        date_dirs = sorted(path for path in (args.work_dir / "dates").glob("[0-9]" * 6) if path.is_dir())
        if not date_dirs:
            raise ValueError(f"no YYMMDD directories in {args.work_dir / 'dates'}")
        print(f"AOI {snwe[0]:g}:{snwe[1]:g},{snwe[2]:g}:{snwe[3]:g}, margin {args.margin_cycles:g} burst cycles")
        for date_dir in date_dirs:
            before, after = crop_date(date_dir, snwe, args.margin_cycles, args.dry_run)
            print(f"{date_dir.name}: {before} -> {after} lines ({after / before:.0%})")
    except (ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
