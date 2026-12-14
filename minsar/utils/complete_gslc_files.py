#!/usr/bin/env python3
"""List the GSLC files of the dates that have every burst, for dolphin config --slc-files.

A date with only part of the bursts gives interferograms that exist in some bursts only, and
dolphin's inversion then leaves no pixel with a value (all-zero time series).
A burst found on fewer than half of the dates is left out instead (a burst that only touches the
AOI is downloaded on a few dates), so it does not remove most of the dates.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

EXAMPLE = """Examples:
  complete_gslc_files.py gslcs
  complete_gslc_files.py gslcs --bursts t128_273866_iw1 t128_273867_iw1 --start-date 20230101 --end-date 20261231
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Print the GSLCs of the dates covered by all bursts; dropped dates and bursts go to stderr.", epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("gslc_dir", type=Path, help="directory with <burst>/<YYYYMMDD>/t*.h5")
    parser.add_argument("--bursts", nargs="+", metavar="BURST", help="use only these bursts (Default: bursts on at least half of the dates)")
    parser.add_argument("--start-date", default="00000000", metavar="YYYYMMDD", help="first date")
    parser.add_argument("--end-date", default="99999999", metavar="YYYYMMDD", help="last date")
    return parser


MIN_DATE_FRACTION_OF_BURST = 0.5


def complete_gslc_files(gslc_dir: Path, bursts: list[str] | None, start: str, end: str) -> tuple[list[Path], dict[str, int], int, dict[str, int]]:
    """GSLCs of the dates with all bursts, the burst count of each dropped date, the number of bursts, and the date count of each dropped burst."""
    files_by_date: dict[str, dict[str, Path]] = {}
    burst_names: set[str] = set()
    for path in sorted(gslc_dir.glob("t*/*/t*.h5")):
        burst, date = path.parent.parent.name, path.parent.name
        if (bursts and burst not in bursts) or not start <= date <= end:
            continue
        burst_names.add(burst)
        files_by_date.setdefault(date, {})[burst] = path
    missing = sorted(set(bursts or []) - burst_names)
    if missing:
        raise ValueError(f"No GSLCs of bursts {' '.join(missing)} in {gslc_dir}")
    rare_bursts: dict[str, int] = {}
    if not bursts:
        dates_of_burst = {burst: sum(burst in found for found in files_by_date.values()) for burst in burst_names}
        rare_bursts = {burst: count for burst, count in sorted(dates_of_burst.items()) if count < MIN_DATE_FRACTION_OF_BURST * len(files_by_date)}
        burst_names -= set(rare_bursts)
        for found in files_by_date.values():
            for burst in rare_bursts:
                found.pop(burst, None)
        files_by_date = {date: found for date, found in files_by_date.items() if found}
    kept = [path for date in sorted(files_by_date) if len(files_by_date[date]) == len(burst_names) for path in files_by_date[date].values()]
    dropped = {date: len(found) for date, found in sorted(files_by_date.items()) if len(found) < len(burst_names)}
    return sorted(kept), dropped, len(burst_names), rare_bursts


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    try:
        kept, dropped, n_bursts, rare_bursts = complete_gslc_files(inps.gslc_dir, inps.bursts, inps.start_date, inps.end_date)
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for burst, count in rare_bursts.items():
        print(f"Burst left out, on {count} dates only: {burst}", file=sys.stderr)
    for date, count in dropped.items():
        print(f"Date left out, {count} of {n_bursts} bursts: {date}", file=sys.stderr)
    if len(kept) < 2 * max(n_bursts, 1):
        print(f"Error: fewer than 2 dates with all {n_bursts} bursts in {inps.gslc_dir}", file=sys.stderr)
        return 1
    print(" ".join(str(path) for path in kept))
    return 0


if __name__ == "__main__":
    sys.exit(main())
