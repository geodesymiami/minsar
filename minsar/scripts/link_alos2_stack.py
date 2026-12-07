#!/usr/bin/env python3
"""Link the processed alosStack of another project when its swaths cover miaplpy.subset.lalo.

MiaplPy on ALOS-2 needs only SLC/, dates_resampled/, baseline/ and alosStack.xml of a processed
stack (prep_alos2_slc_for_miaplpy.py writes merged/ from them), so a new AOI inside the processed
swaths of a project runs MiaplPy without its own ISCE run.
"""

import argparse
import os
import re
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, box

from minsar.scripts.check_alos2_swath_aoi import rough_percent
from minsar.scripts.prep_alos2_slc_for_miaplpy import image_size, subset_snwe, xml_value

LINKED_NAMES = ("SLC", "dates_resampled", "baseline", "alosStack.xml")
MINIMUM_COVER = 0.4                # of the AOI inside the processed swaths (--force: any part)
OUTLINE_ROWS = 200                 # rows sampled for the footprint outline

EPILOG = """
Examples:
  link_alos2_stack.py $ATE/BoulderCreek2Alos2D169.template GrahamAlos2D169
  link_alos2_stack.py $ATE/BoulderCreek2Alos2D169.template GrahamAlos2D169 --check-only
  link_alos2_stack.py $ATE/BoulderCreek2Alos2D169.template GrahamAlos2D169 --force
  link_alos2_stack.py $ATE/BoulderCreek2Alos2D169.template $SCRATCHDIR/GrahamAlos2D169 --work-dir $SCRATCHDIR/BoulderCreek2Alos2D169
"""


def create_parser():
    parser = argparse.ArgumentParser(description="Link SLC, dates_resampled, baseline and alosStack.xml of a processed ALOS-2 project into the work directory "
                                                 f"when its swaths cover at least {MINIMUM_COVER:.0%} of miaplpy.subset.lalo.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    parser.add_argument("template", metavar="TEMPLATE", type=Path, help="template with miaplpy.subset.lalo")
    parser.add_argument("project", metavar="PROJECT", help="processed project: name in $SCRATCHDIR or directory")
    parser.add_argument("--work-dir", type=Path, default=Path.cwd(), help="project directory to link into (default: current directory)")
    parser.add_argument("--check-only", action="store_true", help="print the coverage, link nothing")
    parser.add_argument("--force", action="store_true", help=f"link also when the swaths cover less than {MINIMUM_COVER * 100:.0f}%% of the AOI")
    return parser


def project_dir(project):
    """Directory of PROJECT: a path, or a name in $SCRATCHDIR."""
    if "/" in project:
        return Path(project).resolve()
    if not os.environ.get("SCRATCHDIR"):
        raise ValueError(f"SCRATCHDIR is not set: give {project} as a directory")
    return Path(os.environ["SCRATCHDIR"]) / project


def orbit_of(name):
    """Flight direction and relative orbit at the end of a project name (e.g. D169), or None."""
    match = re.search(r"([AD]\d+)$", name)
    return match.group(1) if match else None


def footprint(lat_file, lon_file):
    """Outline of the processed swaths: first and last valid column of sampled rows, as a polygon."""
    length, width = image_size(lat_file)
    lat = np.memmap(lat_file, dtype=np.float64, mode="r", shape=(length, width))
    lon = np.memmap(lon_file, dtype=np.float64, mode="r", shape=(length, width))
    left, right = [], []
    for row in np.unique(np.linspace(0, length - 1, OUTLINE_ROWS).astype(int)):
        valid = np.nonzero((lat[row] != 0) | (lon[row] != 0))[0]
        if valid.size:
            left.append((lon[row, valid[0]], lat[row, valid[0]]))
            right.append((lon[row, valid[-1]], lat[row, valid[-1]]))
    polygon = Polygon(left + right[::-1])
    return polygon if polygon.is_valid else polygon.buffer(0)


def not_available(path, template):
    print(f"Processed stack not available: {path}")
    print(f"Process this area fully: minsarApp.bash {template}")
    return 1


def link(work, stack):
    """Symlink LINKED_NAMES of the stack into work; an existing link to the same target is kept."""
    for name in LINKED_NAMES:
        target, path = stack / name, work / name
        if path.is_symlink():
            if Path(os.readlink(path)) == target:
                continue
            raise ValueError(f"{path} links to {os.readlink(path)}, not {target}")
        if path.exists():
            raise ValueError(f"{path} exists and is not a link")
        path.symlink_to(target)


def main(argv=None):
    args = create_parser().parse_args(argv)
    work = args.work_dir.resolve()
    try:
        stack = project_dir(args.project)
        snwe = subset_snwe(args.template.read_text())
        stack_orbit, work_orbit = orbit_of(stack.name), orbit_of(work.name)
        if stack_orbit and work_orbit and stack_orbit != work_orbit:
            raise ValueError(f"orbit {work_orbit} of {work.name} differs from {stack_orbit} of {stack.name}")
        for name in LINKED_NAMES:
            if not (stack / name).exists():
                return not_available(stack / name, args.template)
        ref = xml_value(stack / "alosStack.xml", "reference date of the stack")
        geom_dir = stack / "dates_resampled" / ref / "insar"
        lat_file = next(iter(sorted(geom_dir.glob(f"{ref}_1rlks_*alks.lat"))), None)
        if lat_file is None:
            return not_available(geom_dir / f"{ref}_1rlks_*alks.lat", args.template)
        swaths = sorted(path.name.lstrip("s") for path in (stack / "dates_resampled" / ref).glob("f*_*/s*") if path.is_dir())

        south, north, west, east = snwe
        aoi = box(west, south, east, north)
        share = footprint(lat_file, lat_file.with_suffix(".lon")).intersection(aoi).area / aoi.area
        print(f"AOI {south:g}:{north:g},{west:g}:{east:g}: about {rough_percent(share)}% inside the processed swaths of {stack.name} "
              f"(swath {', '.join(swaths)})")
        if share == 0 or (share < MINIMUM_COVER and not args.force):
            print(f"Process this area fully: minsarApp.bash {args.template}")
            return 1
        if args.check_only:
            return 0
        link(work, stack)
    except (ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if share < 0.9999:
        print(f"MiaplPy covers about {rough_percent(share)}% of the AOI")
    return 0


if __name__ == "__main__":
    sys.exit(main())
