#!/usr/bin/env python3
"""Ionospheric corrections for a NISAR dolphin time series: one line-of-sight GeoTIFF per date.

Method gunw inverts the ionospherePhaseScreen layers of the NISAR GUNW products in interferograms/
(the project's split-spectrum estimate) to one screen per date with disp-nisar. The corrections are
relative to the first date and in the convention of the dolphin displacement (positive toward the
satellite); dolphin2he5.py --iono-dir subtracts them.
Runs in the sweets environment.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from minsar.utils import nisar_gslc

GUNW_GLOB = "NISAR_L2_*_GUNW_*.h5"

EXAMPLES = """Examples:
  dolphin_iono.py dolphin --method gunw
  dolphin_iono.py $SCRATCHDIR/HawaiiKilaueaNisarA151/dolphin --method gunw --num-workers 8
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dolphin_dir", metavar="DOLPHIN_DIR", type=Path, help="dolphin work directory with timeseries/")
    parser.add_argument("--method", required=True, choices=["gunw"], help="gunw: ionosphere phase screens of the NISAR GUNW products")
    parser.add_argument("--num-workers", type=int, default=4, help="parallel reads and warps (default: %(default)s)")
    return parser


def timeseries_rasters(ts_dir: Path) -> list[Path]:
    """Displacement GeoTIFFs <reference>_<date>.tif, in date order."""
    rasters = sorted(path for path in ts_dir.glob("*.tif") if re.fullmatch(r"\d{8}_\d{8}", path.stem))
    if not rasters:
        raise FileNotFoundError(f"No time-series GeoTIFFs in {ts_dir}")
    if len({path.stem.split("_")[0] for path in rasters}) > 1:
        raise ValueError(f"Time series in {ts_dir} has more than one reference date")
    return rasters


def gunw_pairs(gunw_dir: Path, dates: set[str]) -> list[Path]:
    """GUNW products whose two dates are both in the time series."""
    pairs = []
    for path in sorted(gunw_dir.glob(GUNW_GLOB)):
        times = re.findall(r"_(\d{8})T\d{6}", path.name)
        if len(times) >= 4 and {times[0], times[2]} <= dates:
            pairs.append(path)
    if not pairs:
        raise FileNotFoundError(f"No {GUNW_GLOB} for the time-series dates in {gunw_dir}")
    return pairs


def gunw_corrections(dolphin_dir: Path, num_workers: int) -> Path:
    """Write DOLPHIN_DIR/iono_gunw/iono_correction_<date>.tif and iono.log."""
    disp_nisar_src = Path(os.environ["MINSAR_HOME"]) / "tools/disp-nisar/src"
    if not disp_nisar_src.is_dir():
        raise FileNotFoundError(f"Missing {disp_nisar_src}")
    sys.path.insert(0, str(disp_nisar_src))
    from disp_nisar.ionosphere.gunw import get_ionosphere_phase_screen

    dolphin_dir = dolphin_dir.resolve()
    dataset_dir = dolphin_dir.parent
    rasters = timeseries_rasters(dolphin_dir / "timeseries")
    reference_date = rasters[0].stem.split("_")[0]
    dates = {reference_date} | {path.stem.split("_")[1] for path in rasters}
    pairs = gunw_pairs(dataset_dir / "interferograms", dates)
    gslcs = nisar_gslc.gslc_files(dataset_dir / "data")
    if not gslcs:
        raise FileNotFoundError(f"No {nisar_gslc.GSLC_GLOB} in {dataset_dir / 'data'}")

    out_dir = dolphin_dir / "iono_gunw"
    out_dir.mkdir(exist_ok=True)
    for stale in out_dir.glob("*.tif"):
        stale.unlink()
    screens = get_ionosphere_phase_screen(
        gunw_files=pairs,
        output_timeseries_files=rasters,
        output_dir=out_dir,
        frequency=f"frequency{nisar_gslc.FREQUENCY}",
        polarization=nisar_gslc.POLARIZATION,
        wavelength=nisar_gslc.wavelength(gslcs[0]),
        n_workers=num_workers,
    )
    if not screens or len(screens) != len(rasters):
        raise RuntimeError(f"Ionosphere screens for {len(screens or [])} of {len(rasters)} dates from {len(pairs)} GUNW pairs")
    for raster in rasters:
        (out_dir / f"{raster.stem}_ionosphere.tif").rename(out_dir / f"iono_correction_{raster.stem.split('_')[1]}.tif")
    (out_dir / "iono.log").write_text(f"method: gunw\nreference_date: {reference_date}\ngunw_pairs: {len(pairs)}\n")
    return out_dir


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    try:
        print(gunw_corrections(inps.dolphin_dir, inps.num_workers))
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
