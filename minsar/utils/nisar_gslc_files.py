#!/usr/bin/env python3
"""Print the dolphin input of a NISAR GSLC stack: the HH VRTs of one frequency, its wavelength, or a strides check."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from minsar.utils import nisar_gslc

EXAMPLES = """Examples:
  nisar_gslc_files.py data
  nisar_gslc_files.py data --wavelength
  nisar_gslc_files.py data --end-date 20261015
  nisar_gslc_files.py data --check-strides 6 6
  nisar_gslc_files.py data --frequency B
  nisar_gslc_files.py data --frequency B --wavelength
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Prints the HH VRTs of the NISAR GSLCs in DATA_DIR, one per date, for dolphin --slc-files.", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data_dir", metavar="DATA_DIR", type=Path, help="directory with NISAR_L2_*_GSLC_*.h5 and their VRTs")
    parser.add_argument("--frequency", choices=("A", "B"), default="A", help="frequency A (main band) or B (5 MHz side band) (default: %(default)s)")
    parser.add_argument("--wavelength", action="store_true", help="print the radar wavelength in m instead")
    parser.add_argument("--start-date", metavar="YYYYMMDD", help="leave out GSLCs before this date")
    parser.add_argument("--end-date", metavar="YYYYMMDD", help="leave out GSLCs after this date")
    parser.add_argument("--check-strides", nargs=2, type=int, metavar=("SY", "SX"), help="fail when these strides do not give square output pixels")
    return parser


def stack_files(data_dir: Path, start_date: str | None = None, end_date: str | None = None) -> list[Path]:
    """GSLCs in data_dir from start_date to end_date (YYYYMMDD, both included), in date order."""
    files = [path for path in nisar_gslc.gslc_files(data_dir) if (start_date or "") <= nisar_gslc.gslc_date(path) <= (end_date or "99999999")]
    if not files:
        raise RuntimeError(f"No {nisar_gslc.GSLC_GLOB} in {data_dir} from {start_date or 'the first date'} to {end_date or 'the last date'}")
    return files


def stack_vrts(data_dir: Path, frequency: str = nisar_gslc.FREQUENCY, start_date: str | None = None, end_date: str | None = None) -> list[Path]:
    """One VRT per GSLC from start_date to end_date, in date order; all GSLCs must share one grid."""
    import h5py

    files = stack_files(data_dir, start_date, end_date)
    dates = [nisar_gslc.gslc_date(path) for path in files]
    repeated = sorted({date for date in dates if dates.count(date) > 1})
    if repeated:
        raise RuntimeError(f"More than one GSLC for: {' '.join(repeated)}")
    vrts = [nisar_gslc.vrt_path(path, frequency) for path in files]
    missing = [vrt.name for vrt in vrts if not vrt.is_file()]
    if missing:
        raise RuntimeError(f"VRT missing: {' '.join(missing)}")
    postings = set()
    for path in files:
        with h5py.File(path, "r") as hf:
            grid = nisar_gslc.grid_info(hf, frequency)
        postings.add((grid["dx"], grid["dy"], grid["epsg"]))
    if len(postings) > 1:
        raise RuntimeError(f"GSLCs differ in posting or projection (dx, dy, EPSG): {sorted(postings)}")
    return vrts


def check_strides(h5_path: Path, strides_y: int, strides_x: int, frequency: str = nisar_gslc.FREQUENCY) -> None:
    """Stop when the strides do not give square pixels for the posting of the GSLC."""
    import h5py

    with h5py.File(h5_path, "r") as hf:
        grid = nisar_gslc.grid_info(hf, frequency)
    pixel_y, pixel_x = abs(grid["dy"]) * strides_y, abs(grid["dx"]) * strides_x
    if abs(pixel_y - pixel_x) > 1e-6:
        raise RuntimeError(f"GSLC posting is {abs(grid['dy']):g} m (Y) x {grid['dx']:g} m (X): strides {strides_y},{strides_x} give {pixel_y:g} x {pixel_x:g} m pixels")


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    try:
        vrts = stack_vrts(inps.data_dir, inps.frequency, inps.start_date, inps.end_date)
        first = stack_files(inps.data_dir, inps.start_date, inps.end_date)[0]
        if inps.check_strides:
            check_strides(first, *inps.check_strides, frequency=inps.frequency)
        elif inps.wavelength:
            print(f"{nisar_gslc.wavelength(first, inps.frequency):.6f}")
        else:
            print(" ".join(str(vrt) for vrt in vrts))
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
