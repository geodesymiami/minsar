#!/usr/bin/env python3
"""Set the number of looks and the MiaplPy window, or for NISAR the dolphin strides and half-window, in a template file (minsarApp.bash, minsarIsce3App.bash)."""

import argparse
import sys
from pathlib import Path

from minsar.utils.template_looks import add_looks_arguments, check_option_spellings, is_nisar, resolution_preset, set_looks_in_template_text, set_nisar_resolution_in_template_text, set_window_in_template_text, stack_prefix

EXAMPLE = """
Examples:
    set_template_looks.py $TE/GalapagosSenD128.template --rangeLooks 20 --azimuthLooks 5
    set_template_looks.py $TE/GalapagosSenD128.template --range-looks 20
    set_template_looks.py $TE/TamboraAlos2D25.template --alos2Stack.rangeLooks 2 --alos2Stack.azimuthLooks 14
    set_template_looks.py $TE/TamboraAlos2D25.template --resolution fine
    set_template_looks.py $TE/TamboraAlos2D25.template --resolution vfine --window-only
    set_template_looks.py $TE/OsborneRoadSlideNisarD143.template --resolution coarse
"""


def create_parser():
    parser = argparse.ArgumentParser(description="Set topsStack or alos2Stack rangeLooks / azimuthLooks and the MiaplPy window, or NISAR dolphin.strides and dolphin.halfWindow, in a template file.",
                                     epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter, allow_abbrev=False)
    parser.add_argument("template", metavar="TEMPLATE", help="template file, edited in place")
    add_looks_arguments(parser)
    parser.add_argument("--resolution", metavar="NAME", default=None, help="ALOS-2: vfine, fine or coarse (looks, MiaplPy window); NISAR: vvfine, vfine, fine, coarse or vcoarse (dolphin strides, half-window)")
    parser.add_argument("--window-only", action="store_true", help="with --resolution: write the MiaplPy window, not the looks")
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = create_parser().parse_args(argv)
    path = Path(args.template)
    if not path.is_file():
        print(f"ERROR: template not found: {path}", file=sys.stderr)
        return 1
    text = path.read_text()
    try:
        check_option_spellings(argv, stack_prefix(text))
        if is_nisar(text):
            if not args.resolution or args.window_only or args.range_looks is not None or args.azimuth_looks is not None:
                raise ValueError("NISAR templates take --resolution only (dolphin.strides, dolphin.halfWindow)")
            text, changed = set_nisar_resolution_in_template_text(text, args.resolution)
        else:
            range_looks, azimuth_looks, window_changed = args.range_looks, args.azimuth_looks, {}
            if args.resolution:
                preset = resolution_preset(stack_prefix(text), args.resolution)
                text, window_changed = set_window_in_template_text(text, preset["window"])
                if not args.window_only:
                    range_looks = preset["looks"][0] if range_looks is None else range_looks
                    azimuth_looks = preset["looks"][1] if azimuth_looks is None else azimuth_looks
            text, changed = set_looks_in_template_text(text, range_looks, azimuth_looks)
            changed.update(window_changed)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if changed:
        path.write_text(text)
    for key, value in changed.items():
        print(f"{key} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
