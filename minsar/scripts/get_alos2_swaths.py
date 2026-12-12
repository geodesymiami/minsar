#!/usr/bin/env python3
"""Find the ALOS-2 swaths to process: those that cover the AOI, or alos2Stack.subswath."""

from __future__ import annotations

import argparse
import datetime
import math
import os
import re
import sys
import tempfile
from pathlib import Path

from shapely.geometry import Polygon, box

EPILOG = """
Examples:
  get_alos2_swaths.py 4.107,4.33,9.054,9.36 /scratch/05861/tg851601/CameroonAlos2D89/SLC/
  get_alos2_swaths.py 4.107,4.33,9.054,9.36 /scratch/05861/tg851601/CameroonAlos2D89/SLC/ $TE/CameroonAlos2D89.template
  get_alos2_swaths.py 4.107,4.33,9.054,9.36 /scratch/05861/tg851601/CameroonAlos2D89/SLC/ $TE/CameroonAlos2D89.template --dem-snwe
  get_alos2_swaths.py 4.107,4.33,9.054,9.36 /scratch/05861/tg851601/CameroonAlos2D89/SLC/ $TE/CameroonAlos2D89.template --footprint
"""

_SNWE_TOKEN = re.compile(r"^-?\d+(\.\d+)?(,-?\d+(\.\d+)?){3}$")
_FRAME_FILE = re.compile(r"-F(\d+)$")
DEM_MARGIN = 0.1                   # degrees around the swath footprints
SCANSAR_BURST_CYCLE_LINES = (2086.26, 2597.80, 1886.18, 1779.60, 2211.17)   # ISCE2 MultiMode/ALOS2.py, ScanSAR mode 08, swaths 1-5


def fix_argv(argv: list[str]) -> list[str]:
    """Keep a leading-minus SNWE token from being parsed as an option. Flags go first: everything after -- is positional."""
    flags = [token for token in argv if token.startswith("-") and not _SNWE_TOKEN.match(token) and token != "--"]
    fixed = flags
    for token in (token for token in argv if token not in flags):
        if _SNWE_TOKEN.match(token) and token.startswith("-") and (not fixed or fixed[-1] != "--"):
            fixed.append("--")
        fixed.append(token)
    return fixed


def parse_snwe(text: str) -> tuple[float, float, float, float]:
    """Parse south,north,west,east."""
    if not _SNWE_TOKEN.match(text):
        raise SystemExit(f"SNWE must be south,north,west,east, got {text!r}")
    south, north, west, east = (float(part) for part in text.split(","))
    if south >= north:
        raise SystemExit(f"south must be less than north, got {text}")
    if west == east:
        raise SystemExit(f"west and east must differ, got {text}")
    return south, north, west, east


def template_options(template: Path) -> dict[str, str]:
    from minsar.objects.dataset_template import Template

    return Template(str(template)).get_options()


def reference_date(options: dict[str, str], date_dirs: list[str]) -> str:
    value = options.get("alos2Stack.referenceDate", "").strip()
    if value.lower() in ("", "auto", "none"):
        return date_dirs[0]
    if len(value) == 8 and value.isdigit():
        value = value[2:]
    if value not in date_dirs:
        raise SystemExit(f"alos2Stack.referenceDate {value} is not a directory under SLC")
    return value


def polarization(options: dict[str, str]) -> str:
    value = options.get("alos2Stack.polarization", "HH").strip()
    if value.lower() in ("", "auto", "none"):
        return "HH"
    return value.upper()


def product_id(path: Path) -> str:
    """Scene id shared by a leader file and its IMG-*-Fn beams."""
    name = re.sub(r"^IMG-[HV]{2}-", "", path.name)
    name = re.sub(r"^LED-", "", name)
    return re.sub(r"-F\d+$", "", name)


def _meta_int(record, key: str) -> int:
    return int(record.metadata[key])


def _sensing_start(image_data) -> datetime.datetime:
    year = _meta_int(image_data, "Sensor acquisition year")
    day_of_year = _meta_int(image_data, "Sensor acquisition day of year")
    microseconds = image_data.metadata["Sensor acquisition micro-seconds of day"]
    return datetime.datetime(year, 1, 1) + datetime.timedelta(days=day_of_year - 1, seconds=microseconds * 1e-6)


def _look_side(scene_header) -> int:
    clock = float(scene_header.metadata["Sensor clock angle"])
    if clock == 90.0:
        return -1
    if clock == -90.0:
        return 1
    raise SystemExit(f"unknown look side, sensor clock angle {clock}")


def read_scene(image_path: Path, leader_path: Path) -> dict:
    """Read one beam's CEOS headers and orbit. The image body is not copied."""
    import isceobj.Sensor.MultiMode as MultiMode
    from isceobj.Planet.AstronomicalHandbook import Const

    with tempfile.TemporaryDirectory() as temporary:
        sensor = MultiMode.createSensor(sensor="ALOS2")
        sensor.configure()
        sensor.leaderFile = str(leader_path)
        sensor.imageFile = str(image_path)
        sensor.outputFile = os.path.join(temporary, "beam.slc")
        sensor.useVirtualFile = True
        image_fdr, image_data = sensor.readImage()
        _leader_fdr, scene_header, platform_position, _facility = sensor.readLeader()
        orbit = sensor.readOrbit(platform_position)

    mode = scene_header.metadata["Sensor ID and mode of operation for this channel"][10:12]
    if mode in ("08", "09"):
        prf = float(image_data.metadata["PRF"]) * 1.0e-3
        swath = _meta_int(image_data, "Scan ID")
    else:
        prf = float(scene_header.metadata["Pulse Repetition Frequency in mHz"]) * 1.0e-3
        swath = 1
    if swath < 1:
        match = _FRAME_FILE.search(image_path.name)
        swath = int(match.group(1)) if match else 1

    rate_mhz = int(scene_header.metadata["Range sampling rate in MHz"])
    range_pixel_size = Const.c / (2.0 * sensor.fsampConst[rate_mhz])
    number_of_samples = _meta_int(image_fdr, "Number of pixels per line per SAR channel")
    number_of_lines = _meta_int(image_fdr, "Number of SAR DATA records")
    starting_range = float(image_data.metadata["Slant range to 1st data sample"])
    return {
        "swath": swath,
        "starting_range": starting_range,
        "ending_range": starting_range + range_pixel_size * (number_of_samples - 1),
        "sensing_start": _sensing_start(image_data),
        "number_of_lines": number_of_lines,
        "prf": prf,
        "burst_cycle": SCANSAR_BURST_CYCLE_LINES[swath - 1] / prf if mode == "08" and swath <= len(SCANSAR_BURST_CYCLE_LINES) else 0.0,
        "orbit": orbit,
        "side": _look_side(scene_header),
    }


def beam_outline(scene: dict) -> list[tuple[float, float]]:
    """Lon/lat samples along the near and far edges. Zero Doppler, ellipsoid height 0."""
    start = scene["sensing_start"]
    line_count = scene["number_of_lines"]
    times = [
        start + datetime.timedelta(seconds=line / scene["prf"])
        for line in (0, (line_count - 1) / 2.0, line_count - 1)
    ]
    ranges = (scene["starting_range"], scene["ending_range"])
    near = []
    far = []
    for azimuth_time in times:
        for index, slant_range in enumerate(ranges):
            llh = scene["orbit"].rdr2geo(azimuth_time, slant_range, height=0.0, side=scene["side"])
            if llh is None:
                raise SystemExit(f"swath {scene['swath']} could not be geolocated")
            point = (float(llh[1]), float(llh[0]))
            (near if index == 0 else far).append(point)
    return near + list(reversed(far))


def footprint_bounds(outline: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    lons = [point[0] for point in outline]
    lats = [point[1] for point in outline]
    return min(lats), max(lats), min(lons), max(lons)


def covers_aoi(outline: list[tuple[float, float]], south: float, north: float, west: float, east: float) -> bool:
    swath = Polygon(outline + [outline[0]])
    if not swath.is_valid:
        swath = swath.buffer(0)
    return swath.intersects(box(min(west, east), south, max(west, east), north))


def collect_scenes(date_dir: Path, pol: str) -> list[dict]:
    images = sorted(path for path in date_dir.glob(f"IMG-{pol}-ALOS2*-F*") if path.is_file())
    if not images:
        raise SystemExit(f"no IMG-{pol}-ALOS2*-F* files in {date_dir}")
    leaders = {product_id(path): path for path in date_dir.glob("LED-ALOS2*") if path.is_file()}
    scenes = []
    for image in images:
        leader = leaders.get(product_id(image))
        if leader is None:
            raise SystemExit(f"no leader file for {image.name}")
        scenes.append(read_scene(image, leader))
    return sorted(scenes, key=lambda scene: scene["swath"])


def print_table(rows: list[dict]) -> None:
    header = f"{'swath':>5}  {'near_km':>8}  {'far_km':>8}  {'S':>8}  {'N':>8}  {'W':>9}  {'E':>9}  covers"
    print(header)
    for row in rows:
        south, north, west, east = row["bounds"]
        print(
            f"{row['swath']:5d}  {row['starting_range'] / 1000:8.1f}  {row['ending_range'] / 1000:8.1f}  "
            f"{south:8.3f}  {north:8.3f}  {west:9.3f}  {east:9.3f}  {'yes' if row['covers'] else 'no'}"
        )


def subswath_list(options: dict[str, str]) -> list[int] | None:
    """alos2Stack.subswath as sorted swath numbers, or None for auto (the swaths that cover the AOI)."""
    value = str(options.get("alos2Stack.subswath", "auto")).strip().strip("'\"")
    if value.lower() in ("", "auto", "none"):
        return None
    tokens = [token for token in re.split(r"[,\s]+", value) if token]
    if not all(token.isdigit() for token in tokens):
        raise SystemExit(f"alos2Stack.subswath must be auto or swath numbers, got {value!r}")
    swaths = sorted({int(token) for token in tokens})
    if swaths != list(range(swaths[0], swaths[-1] + 1)):
        raise SystemExit(f"alos2Stack.subswath must be contiguous (ISCE2 takes a starting and ending swath), got {value!r}")
    return swaths


def swath_rows(snwe: tuple[float, float, float, float], slc_dir: Path, options: dict[str, str]) -> tuple[str, str, list[dict]]:
    """Reference date, polarization and one row per swath (footprint bounds, AOI coverage)."""
    if not slc_dir.is_dir():
        raise SystemExit(f"SLC directory not found: {slc_dir}")
    date_dirs = sorted(path.name for path in slc_dir.iterdir() if path.is_dir() and re.fullmatch(r"\d{6}", path.name))
    if not date_dirs:
        raise SystemExit(f"no YYMMDD acquisition directories in {slc_dir}")
    date = reference_date(options, date_dirs)
    pol = polarization(options)
    rows = []
    for scene in collect_scenes(slc_dir / date, pol):
        outline = beam_outline(scene)
        rows.append({**scene, "bounds": footprint_bounds(outline), "covers": covers_aoi(outline, *snwe)})
    return date, pol, rows


def selected_swaths(rows: list[dict], options: dict[str, str]) -> tuple[int, int]:
    """First and last swath to process."""
    listed = subswath_list(options)
    if listed is None:
        swaths = [row["swath"] for row in rows if row["covers"]]
        if not swaths:
            raise SystemExit("no swath covers the AOI")
        return min(swaths), max(swaths)
    present = {row["swath"] for row in rows}
    missing = [swath for swath in listed if swath not in present]
    if missing:
        raise SystemExit(f"alos2Stack.subswath: swath {' '.join(map(str, missing))} not in the scene (swaths {' '.join(map(str, sorted(present)))})")
    return listed[0], listed[-1]


def dem_snwe(rows: list[dict], starting: int, ending: int) -> str:
    """Whole-degree S,N,W,E around the footprints of the selected swaths."""
    bounds = [row["bounds"] for row in rows if starting <= row["swath"] <= ending]
    south = math.floor(min(b[0] for b in bounds) - DEM_MARGIN)
    north = math.ceil(max(b[1] for b in bounds) + DEM_MARGIN)
    west = math.floor(min(b[2] for b in bounds) - DEM_MARGIN)
    east = math.ceil(max(b[3] for b in bounds) + DEM_MARGIN)
    return f"{south},{north},{west},{east}"


def cropped_footprint_snwe(rows: list[dict], starting: int, ending: int, snwe: tuple[float, float, float, float]) -> str:
    """S N W E of the selected swaths after crop_alos2_dates.py: the AOI zero-Doppler window plus its margin, rounded outward to 0.001 deg."""
    from minsar.scripts.crop_alos2_dates import MARGIN_CYCLES, azimuth_window

    south, north, west, east = snwe
    points = []
    for row in rows:
        if not starting <= row["swath"] <= ending:
            continue
        scene_start = row["sensing_start"]
        scene_stop = scene_start + datetime.timedelta(seconds=(row["number_of_lines"] - 1) / row["prf"])
        aoi_start, aoi_stop = azimuth_window(row["orbit"], (south, north, west, east))
        margin = datetime.timedelta(seconds=MARGIN_CYCLES * row["burst_cycle"])
        start, stop = max(aoi_start - margin, scene_start), min(aoi_stop + margin, scene_stop)
        if start >= stop:
            continue
        for azimuth_time in (start, start + (stop - start) / 2, stop):
            for slant_range in (row["starting_range"], row["ending_range"]):
                llh = row["orbit"].rdr2geo(azimuth_time, slant_range, height=0.0, side=row["side"])
                points.append((float(llh[0]), float(llh[1])))
    if not points:
        raise SystemExit("no selected swath reaches the AOI")
    lats = [point[0] for point in points]
    lons = [point[1] for point in points]
    south, north = math.floor(min(lats) * 1000) / 1000, math.ceil(max(lats) * 1000) / 1000
    west, east = math.floor(min(lons) * 1000) / 1000, math.ceil(max(lons) * 1000) / 1000
    return f"{south} {north} {west} {east}"


def footprint_snwe(rows: list[dict], starting: int, ending: int) -> str:
    """S N W E around the footprints of the selected swaths, rounded outward to 0.001 deg."""
    bounds = [row["bounds"] for row in rows if starting <= row["swath"] <= ending]
    south = math.floor(min(b[0] for b in bounds) * 1000) / 1000
    north = math.ceil(max(b[1] for b in bounds) * 1000) / 1000
    west = math.floor(min(b[2] for b in bounds) * 1000) / 1000
    east = math.ceil(max(b[3] for b in bounds) * 1000) / 1000
    return f"{south} {north} {west} {east}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Find the ALOS-2 swaths to process: those that cover the AOI, or alos2Stack.subswath of TEMPLATE.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EPILOG,
    )
    parser.add_argument("snwe", metavar="SNWE", help="south,north,west,east")
    parser.add_argument("slc_dir", metavar="SLC_DIR", help="project SLC directory")
    parser.add_argument("template", nargs="?", metavar="TEMPLATE", help="template with alos2Stack.subswath, referenceDate and polarization")
    parser.add_argument("--dem-snwe", action="store_true", help="print only the whole-degree S,N,W,E around the selected swaths")
    parser.add_argument("--footprint", action="store_true", help="print only S N W E of the footprint of the selected swaths")
    args = parser.parse_args(fix_argv(sys.argv[1:] if argv is None else list(argv)))

    template = Path(args.template) if args.template else None
    if template is not None and not template.is_file():
        raise SystemExit(f"template not found: {template}")
    options = template_options(template) if template is not None else {}
    date, pol, rows = swath_rows(parse_snwe(args.snwe), Path(args.slc_dir), options)
    if args.dem_snwe:
        print(dem_snwe(rows, *selected_swaths(rows, options)))
        return 0
    if args.footprint:
        print(footprint_snwe(rows, *selected_swaths(rows, options)))
        return 0
    print(f"date {date}  polarization {pol}")
    print_table(rows)
    starting, ending = selected_swaths(rows, options)
    print(f"swaths to process: {' '.join(str(swath) for swath in range(starting, ending + 1))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
