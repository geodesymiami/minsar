#!/usr/bin/env python3
"""Link the processed topsStack of another project, so MiaplPy runs for a new AOI without an own download or ISCE run.

MiaplPy on Sentinel-1 reads only reference/, coreg_secondarys/, merged/ and baselines/ of a processed stack
(the reference bursts are VRTs with absolute paths into the SAFE files of that project).
"""

import argparse
import sys
from pathlib import Path

from minsar.objects.dataset_template import Template
from minsar.scripts.check_stack_completeness import stack_options
from minsar.scripts.link_alos2_stack import link, orbit_of, project_dir
from minsar.utils import process_utilities as putils

LINKED_NAMES = ("reference", "coreg_secondarys", "merged", "baselines")

EPILOG = """
Examples:
  link_sentinel1_stack.py $TE/AlcedoSenD128.template GalapagosSenD128
  link_sentinel1_stack.py $TE/AlcedoSenD128.template GalapagosSenD128 --check-only
  link_sentinel1_stack.py $TE/AlcedoSenD128.template GalapagosSenD128 --force
  link_sentinel1_stack.py $TE/AlcedoSenD128.template $SCRATCHDIR/GalapagosSenD128 --work-dir $SCRATCHDIR/AlcedoSenD128
"""


def create_parser():
    parser = argparse.ArgumentParser(description="Link reference, coreg_secondarys, merged and baselines of a processed Sentinel-1 project into the work directory "
                                                 "when its stack bounding box contains miaplpy.subset.lalo.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    parser.add_argument("template", metavar="TEMPLATE", type=Path, help="template with miaplpy.subset.lalo")
    parser.add_argument("project", metavar="PROJECT", help="processed project: name in $SCRATCHDIR or directory")
    parser.add_argument("--work-dir", type=Path, default=Path.cwd(), help="project directory to link into (default: current directory)")
    parser.add_argument("--check-only", action="store_true", help="print what would be linked, link nothing")
    parser.add_argument("--force", action="store_true", help="link the stack also when its bounding box contains only part of the AOI")
    return parser


def subset_snwe(template):
    """(S, N, W, E) of miaplpy.subset.lalo, else of the area of the template."""
    options = Template(str(template)).get_options()
    value, key = options.get("miaplpy.subset.lalo"), "miaplpy.subset.lalo"
    if not putils.is_area_given(value):
        value, key = putils.resolve_minsar_aoi(options)
    if value is None:
        raise ValueError(f"no miaplpy.subset.lalo in {template}")
    return putils.parse_subset_lalo(value, key)


def stack_snwe(stack):
    """(S, N, W, E) of the bounding box the stack was processed for."""
    bbox = stack_options(stack).get("bbox")
    if bbox is None:
        raise ValueError(f"no --bbox in the stackSentinel.py options of {stack}")
    south, north, west, east = (float(number) for number in bbox.split())
    return south, north, west, east


def covered(aoi, bbox):
    """'all', 'part' or 'none' of the AOI inside the bounding box."""
    south, north, west, east = aoi
    b_south, b_north, b_west, b_east = bbox
    if south >= b_south and north <= b_north and west >= b_west and east <= b_east:
        return "all"
    if south < b_north and north > b_south and west < b_east and east > b_west:
        return "part"
    return "none"


def main(argv=None):
    args = create_parser().parse_args(argv)
    work = args.work_dir.resolve()
    try:
        stack = project_dir(args.project)
        if stack == work:
            raise ValueError(f"--stack names the project itself: {stack.name}")
        stack_orbit, work_orbit = orbit_of(stack.name), orbit_of(work.name)
        if stack_orbit and work_orbit and stack_orbit != work_orbit:
            raise ValueError(f"orbit {work_orbit} of {work.name} differs from {stack_orbit} of {stack.name}")
        missing = [name for name in LINKED_NAMES if not (stack / name).is_dir()]
        if missing or not any((stack / "merged" / "SLC").glob("[0-9]*")):
            print(f"Processed stack not available: {stack / (missing[0] if missing else 'merged/SLC')}")
            print(f"Process this area fully: minsarApp.bash {args.template}")
            return 1
        aoi = subset_snwe(args.template)
        south, north, west, east = aoi
        inside = covered(aoi, stack_snwe(stack))
        print(f"AOI {south:g}:{north:g},{west:g}:{east:g}: {inside} inside the stack bounding box of {stack.name}")
        if inside == "none" or (inside == "part" and not args.force):
            print(f"Process this area fully: minsarApp.bash {args.template}")
            return 1
        if not args.check_only:
            link(work, stack, LINKED_NAMES)
    except (ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
