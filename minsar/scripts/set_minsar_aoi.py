#!/usr/bin/env python3
"""Make sure a Sentinel-1 or ALOS-2 template has minsar.aoi and miaplpy.subset.lalo, and check the area options."""

import argparse
import re
import sys
from pathlib import Path

from minsar.objects.dataset_template import Template
from minsar.utils import process_utilities as putils

EPILOG = """
Examples:
  set_minsar_aoi.py $TE/AlcedoSenA106.template
  set_minsar_aoi.py $TE/CameroonAlos2D89.template --dry-run
"""

COMMENTS = {
    "minsar.aoi": "#[S:N,W:E], area downloaded and processed",
    "miaplpy.subset.lalo": "#[S:N,W:E], auto for mintpy.subset.lalo, else minsar.aoi",
}


def create_parser():
    description = ("Write the missing area options into TEMPLATE: minsar.aoi from mintpy.subset.lalo, else miaplpy.subset.lalo; "
                   "miaplpy.subset.lalo from mintpy.subset.lalo, else minsar.aoi. Stop when no area is given or a subset is outside minsar.aoi.")
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    parser.add_argument("template", metavar="TEMPLATE", type=Path, help="template file")
    parser.add_argument("--dry-run", action="store_true", help="print the lines, write nothing")
    return parser


def uses_minsar_aoi(options):
    """True for Sentinel-1 and ALOS-2; other sensors keep their own area options."""
    if putils.is_nisar_template(options):
        return False
    return putils.is_alos2_template(options) or options.get("acquisition_mode", "tops") == "tops"


def missing_area_options(options):
    """{key: (value, source key)} of the area options to write."""
    aoi, aoi_key = putils.resolve_minsar_aoi(options)
    if aoi is None:
        raise ValueError("no area: set minsar.aoi")
    putils.parse_subset_lalo(aoi, aoi_key)
    missing = {}
    if aoi_key != "minsar.aoi":
        missing["minsar.aoi"] = (aoi, aoi_key)
    if not putils.is_area_given(options.get("miaplpy.subset.lalo")):
        mintpy = options.get("mintpy.subset.lalo")
        missing["miaplpy.subset.lalo"] = (mintpy.strip(), "mintpy.subset.lalo") if putils.is_area_given(mintpy) else (aoi, "minsar.aoi")
    return missing


def set_assignment(text, key, value, before_key):
    """Template text with key = value: the last active line of key is replaced, else a line is added before before_key."""
    lines = text.splitlines(keepends=True)
    new_line = f"{key:<37}= {value}    {COMMENTS[key]}\n"

    def index_of(name):
        return [i for i, line in enumerate(lines) if re.match(rf"^\s*{re.escape(name)}\s*=", line)]

    if index_of(key):
        lines[index_of(key)[-1]] = new_line
    else:
        position = index_of(before_key)[0] if index_of(before_key) else len(lines)
        if position == len(lines) and lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.insert(position, new_line)
    return "".join(lines)


def main(argv=None):
    args = create_parser().parse_args(argv)
    if not args.template.is_file():
        print(f"Template not found: {args.template}", file=sys.stderr)
        return 1
    options = Template(str(args.template)).get_options()
    if not uses_minsar_aoi(options):
        return 0
    try:
        putils.check_removed_keys(options)
        putils.check_area_keys(options)
        missing = missing_area_options(options)
    except ValueError as exc:
        print(f"Error in {args.template}: {exc}", file=sys.stderr)
        return 1
    text = args.template.read_text()
    for key, (value, source_key) in missing.items():
        print(f"{key} = {value} (from {source_key})")
        text = set_assignment(text, key, value, source_key)
    if missing and not args.dry_run:
        args.template.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
