#!/usr/bin/env python3
"""Check at the ASF whether the NISAR GUNW pairs link all GSLC dates, before downloading anything."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

DESCRIPTION = (
    "Check at the ASF whether the NISAR GUNW pairs link all GSLC dates of a template or AOI. If not, print the "
    "--start-date and --end-date of the periods in which they do, most dates first. Downloads nothing. "
    "Exit status: 0 connected, 1 not connected, 2 error."
)
EXAMPLES = """Examples:
  check_gunw_network.py $TE/ChilesTestMintpyNisarD11.template
  check_gunw_network.py $TE/ChilesTestMintpyNisarD11.template --start-date 20260626
  check_gunw_network.py 0.456:0.937,-78.092:-77.660 --track 11
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("area", metavar="TEMPLATE|AOI", help="template file, or AOI as S:N,W:E or POLYGON (needs --track)")
    parser.add_argument("--track", type=int, metavar="N", help="relative orbit (default: asf.relativeOrbit)")
    parser.add_argument("--start-date", metavar="DATE", help="YYYYMMDD, YYYY-MM-DD or auto (default: asf.startDate)")
    parser.add_argument("--end-date", metavar="DATE", help="YYYYMMDD, YYYY-MM-DD or auto, the last date with a GUNW (default: asf.endDate)")
    return parser


def end_is_auto(inps: argparse.Namespace) -> bool:
    """True when neither --end-date nor asf.endDate of the template gives a date."""
    from minsar.objects.dataset_template import Template
    from minsar.utils.ssaraopt_to_mintpy_plot import parse_ssaraopt_date

    value = inps.end_date
    if not value and Path(inps.area).is_file():
        value = Template(inps.area).get_options().get("asf.endDate")
    return parse_ssaraopt_date(value, allow_auto=False) is None


def search_args(inps: argparse.Namespace) -> tuple:
    """(bbox, start, end, track, frames) of the ASF searches."""
    from minsar.objects.dataset_template import Template
    from minsar.utils.convert_bbox import _input_to_bounds
    from minsar.utils.generate_sweets_config import NISAR_START_DEFAULT, iso_date, subset_lalo_from_options

    options = {}
    aoi = inps.area
    if Path(inps.area).is_file():
        options = Template(inps.area).get_options()
        aoi = subset_lalo_from_options(options)
    elif inps.area.endswith(".template"):
        raise FileNotFoundError(f"no template {inps.area}")
    track = inps.track or options.get("asf.relativeOrbit")
    if not track:
        raise ValueError("no track: use --track or set asf.relativeOrbit")
    south, north, west, east = (float(value) for value in _input_to_bounds(aoi))
    start = date.fromisoformat(iso_date(inps.start_date or options.get("asf.startDate"), default=NISAR_START_DEFAULT))
    end = date.fromisoformat(iso_date(inps.end_date or options.get("asf.endDate"), default=date.today().isoformat()))
    frames = [int(token) for token in str(options.get("asf.frame") or "").split(",") if token.strip().isdigit()]
    return (west, south, east, north), start, end, int(track), frames or None


def main(iargs: list[str] | None = None) -> int:
    from minsar.utils.bbox_cli_argv import argv_kw_from_parser, fix_argv_for_negative_bbox_sn_we

    parser = create_parser()
    argv = sys.argv[1:] if iargs is None else iargs
    inps = parser.parse_args(fix_argv_for_negative_bbox_sn_we(argv, **argv_kw_from_parser(parser)))
    from minsar.utils.nisar_download import report_gunw_network

    try:
        return 0 if report_gunw_network(*search_args(inps), end_auto=end_is_auto(inps)) else 1
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
