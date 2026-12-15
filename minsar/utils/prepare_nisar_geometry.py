#!/usr/bin/env python3
"""Geometry rasters of a NISAR dolphin run: height, incidence angle and line of sight on the time-series grid.

Writes DOLPHIN_DIR/geometry/{height,local_incidence_angle,los_east,los_north}.tif from the radarGrid
cube of the first GSLC in data/ with the most merged frames and dem.tif. The incidence angle is that of the radarGrid at the DEM
height, not corrected for the terrain slope.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from minsar.utils import nisar_gslc

EXAMPLES = """Examples:
  prepare_nisar_geometry.py dolphin
  prepare_nisar_geometry.py $SCRATCHDIR/HawaiiKilaueaNisarA151/dolphin --num-workers 16
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dolphin_dir", metavar="DOLPHIN_DIR", type=Path, help="dolphin work directory with timeseries/")
    parser.add_argument("--num-workers", type=int, default=8, help="parallel processes (default: %(default)s)")
    return parser


def reference_raster(dolphin_dir: Path) -> Path:
    """One time-series GeoTIFF; it defines the grid of the geometry rasters."""
    rasters = sorted(path for path in (dolphin_dir / "timeseries").glob("*.tif") if re.fullmatch(r"\d{8}(_\d{8})?", path.stem))
    if not rasters:
        raise FileNotFoundError(f"No time-series GeoTIFFs in {dolphin_dir / 'timeseries'}")
    return rasters[0]


def geometry_gslc(gslcs: list[Path]) -> Path:
    """The first GSLC with the most merged frames: its radarGrid cubes cover the whole merged area."""
    import h5py

    def n_frames(path: Path) -> int:
        with h5py.File(path, "r") as hf:
            return len(str(hf.attrs.get("merged_frames", "x")).split(","))

    counts = [n_frames(path) for path in gslcs]
    return gslcs[counts.index(max(counts))]


def prepare(dolphin_dir: Path, num_workers: int) -> Path:
    import rasterio
    import rioxarray
    from opera_utils.nisar._geometry import prepare_incidence_angle
    from rasterio.enums import Resampling

    dolphin_dir = dolphin_dir.resolve()
    dataset_dir = dolphin_dir.parent
    gslcs = nisar_gslc.gslc_files(dataset_dir / "data")
    if not gslcs:
        raise FileNotFoundError(f"No {nisar_gslc.GSLC_GLOB} in {dataset_dir / 'data'}")
    dem = dataset_dir / "dem.tif"
    if not dem.is_file():
        raise FileNotFoundError(f"Missing {dem}")
    reference = reference_raster(dolphin_dir)
    geometry_dir = dolphin_dir / "geometry"
    geometry_dir.mkdir(exist_ok=True)

    los = geometry_dir / "los_unit_vector.tif"
    prepare_incidence_angle(geometry_gslc(gslcs), dem, reference, output_path=geometry_dir / "local_incidence_angle.tif", los_output_path=los, n_workers=num_workers)
    with rasterio.open(los) as src:
        profile = {**src.profile, "count": 1}
        for band, name in ((1, "los_east"), (2, "los_north")):
            with rasterio.open(geometry_dir / f"{name}.tif", "w", **profile) as dst:
                dst.write(src.read(band), 1)
    los.unlink()

    grid = rioxarray.open_rasterio(reference, masked=True).squeeze()
    height = rioxarray.open_rasterio(dem, masked=True).squeeze().rio.reproject_match(grid, resampling=Resampling.bilinear)
    height.rio.to_raster(geometry_dir / "height.tif", compress="deflate", dtype="float32")
    return geometry_dir


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    try:
        print(prepare(inps.dolphin_dir, inps.num_workers))
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
