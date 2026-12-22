#!/usr/bin/env python3
"""HDF-EOS5 from a MintPy run on a UTM grid (NISAR GUNWs).

Resamples the final time series, temporal and spatial coherence, mask and geometry to EPSG:4326
into MINTPY_DIR/geo/geo_*.h5, adds the attributes save_hdfeos5.py needs (from the GUNW file names;
the looks token of the he5 name comes from MINSAR_INPUT_LOOKS), then runs save_hdfeos5.py with the arguments of MintPy's hdfeos5 step.
"""

import argparse
import os
import re
import sys
from pathlib import Path

import h5py
import numpy as np
from affine import Affine
from pyproj import CRS
from rasterio.warp import Resampling, transform as warp_transform

from mintpy.smallbaselineApp import TimeSeriesAnalysis
from mintpy.utils import readfile, utils as ut, writefile

from minsar.utils.dolphin_he5_utils import (
    _ref_on_degree_grid,
    _rasterio_crs,
    _warp_array,
    _warp_nearest,
    corner_attrs,
    geographic_grid,
    snwe_wkt,
)

EXAMPLE = """Examples:
  mintpy_utm2he5.py mintpy_gunw_202608-202612 --template $TE/NorthCalifF69NisarD143.template
  mintpy_utm2he5.py mintpy_gunw_202608-202612 --template $TE/NorthCalifF69NisarD143.template --gunw-dir interferograms
"""

GUNW_NAME_RE = re.compile(r"NISAR_L2_\w\w_GUNW_\d{3}_(?P<track>\d{3})_(?P<direction>[AD])_(?P<frame>\d{3})_")
LABEL_DATASETS = ("mask", "waterMask", "connectComponent", "shadowMask")
UTM_ATTRIBUTES = ("EPSG", "UTM_ZONE")


def create_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("mintpy_dir", metavar="MINTPY_DIR", type=Path, help="MintPy directory of a run on a UTM grid")
    parser.add_argument("--template", required=True, type=Path, help="custom template of the run (as given to smallbaselineApp.py)")
    parser.add_argument("--gunw-dir", type=Path, help="directory with the GUNW files (default: MINTPY_DIR/../interferograms)")
    return parser


def gunw_attributes(gunw_dir):
    """relative_orbit, first_frame, last_frame from the GUNW file names; beam and look side of NISAR."""
    gunw_files = sorted(gunw_dir.glob("NISAR_L2_*GUNW*.h5"))
    matches = [m for m in (GUNW_NAME_RE.match(p.name) for p in gunw_files) if m]
    if not matches:
        raise SystemExit(f"No NISAR GUNW files in {gunw_dir}")
    with h5py.File(gunw_files[0], "r") as f:
        look_direction = f["science/LSAR/identification/lookDirection"][()].decode()
    tracks = {m["track"] for m in matches}
    if len(tracks) > 1:
        raise SystemExit(f"GUNW files of several tracks in {gunw_dir}: {' '.join(sorted(tracks))}")
    frames = sorted(int(m["frame"]) for m in matches)
    return {
        "mission": "NISAR",
        "beam_mode": "SM",
        "beam_swath": "0",
        "relative_orbit": str(int(tracks.pop())),
        "first_frame": str(frames[0]),
        "last_frame": str(frames[-1]),
        "ANTENNA_SIDE": "1" if look_direction.lower() == "left" else "-1",
    }


def input_looks(mintpy_dir):
    """'<az>-<rg>' of the looks taken by multilook_mintpy_inputs.py, 1-1 without."""
    atr = readfile.read_attribute(str(mintpy_dir / "inputs" / "ifgramStack.h5"))
    looks = atr.get("MINSAR_INPUT_LOOKS", "1 1").split()
    return f"{looks[0]}-{looks[1]}"


class DegreeGrid:
    """EPSG:4326 grid for the UTM grid of a MintPy file."""

    def __init__(self, atr):
        self.src_crs = _rasterio_crs(CRS.from_epsg(int(atr["EPSG"])))
        self.src_transform = Affine(float(atr["X_STEP"]), 0.0, float(atr["X_FIRST"]), 0.0, float(atr["Y_STEP"]), float(atr["Y_FIRST"]))
        self.src_shape = (int(atr["LENGTH"]), int(atr["WIDTH"]))
        self.dst_crs, self.dst_transform, self.dst_shape = geographic_grid(self.src_transform, self.src_crs, *self.src_shape)
        n_row, n_col = self.dst_shape
        west, north, dlon, dlat = self.dst_transform.c, self.dst_transform.f, self.dst_transform.a, -self.dst_transform.e
        self.latitude = np.broadcast_to((north - (np.arange(n_row) + 0.5) * dlat)[:, np.newaxis], self.dst_shape)
        self.longitude = np.broadcast_to(west + (np.arange(n_col) + 0.5) * dlon, self.dst_shape)

    def warp(self, name, data):
        """Bilinear for continuous data; nearest for masks and labels."""
        args = (self.src_transform, self.src_crs, self.dst_transform, self.dst_crs, self.dst_shape)
        if data.dtype == bool:
            return _warp_nearest(data.astype(np.uint8), *args).astype(bool)
        if name in LABEL_DATASETS or not np.issubdtype(data.dtype, np.floating):
            return _warp_nearest(data, *args)
        return _warp_array(data, *args, Resampling.bilinear, np.nan, np.nan).astype(data.dtype)

    def ref_pixel(self, atr, valid):
        """Output pixel of the source reference point (nearest valid pixel)."""
        ref_y, ref_x = int(atr["REF_Y"]), int(atr["REF_X"])
        x, y = self.src_transform * (ref_x + 0.5, ref_y + 0.5)
        lon, lat = warp_transform(self.src_crs, self.dst_crs, [x], [y])
        t = self.dst_transform
        return _ref_on_degree_grid(lat[0], lon[0], t.c, t.f, t.a, -t.e, *self.dst_shape, valid)

    def metadata(self, atr, ref_yx, extra):
        """Source attributes with the degree grid, corners, footprint and reference point."""
        meta = {k: v for k, v in atr.items() if k not in UTM_ATTRIBUTES}
        lat, lon = self.latitude, self.longitude
        t = self.dst_transform
        meta.update({"X_FIRST": str(t.c), "Y_FIRST": str(t.f), "X_STEP": str(t.a), "Y_STEP": str(t.e), "X_UNIT": "degrees", "Y_UNIT": "degrees"})
        meta.update(corner_attrs(lat, lon))
        meta["LENGTH"], meta["WIDTH"] = str(self.dst_shape[0]), str(self.dst_shape[1])
        footprint = snwe_wkt(float(lat[-1, 0]), float(lat[0, 0]), float(lon[0, 0]), float(lon[0, -1]))
        meta["data_footprint"] = meta["scene_footprint"] = footprint
        if ref_yx is not None and "REF_Y" in atr:
            meta["REF_Y"], meta["REF_X"] = str(ref_yx[0]), str(ref_yx[1])
            meta["REF_LAT"], meta["REF_LON"] = str(lat[ref_yx]), str(lon[ref_yx])
        meta.update(extra)
        return meta


def regrid_file(grid, src_file, out_file, ref_yx, extra):
    """Write src_file on the degree grid; time series are re-referenced to ref_yx."""
    atr = readfile.read_attribute(str(src_file))
    datasets = {}
    with h5py.File(src_file, "r") as f:
        for name, dset in f.items():
            data = dset[()]
            if data.shape[-2:] == grid.src_shape:
                data = grid.warp(name, data)
            datasets[name] = data
    if atr["FILE_TYPE"] == "timeseries":
        ts = datasets["timeseries"]
        ts -= np.nan_to_num(ts[:, ref_yx[0], ref_yx[1]])[:, np.newaxis, np.newaxis]
    writefile.write(datasets, out_file=str(out_file), metadata=grid.metadata(atr, ref_yx, extra))


def main(iargs=None):
    inps = create_parser().parse_args(iargs)
    mintpy_dir = inps.mintpy_dir.resolve()
    template = inps.template.resolve()
    gunw_dir = (inps.gunw_dir or mintpy_dir.parent / "interferograms").resolve()

    app = TimeSeriesAnalysis(str(template), str(mintpy_dir))
    app.open()
    ts_file = Path(app.get_timeseries_filename(app.template, str(mintpy_dir))["hdfeos5"]["input"])
    ut.add_attribute(str(ts_file), app.customTemplate)
    geom_file = Path(ut.check_loaded_dataset(str(mintpy_dir), print_msg=False)[1])
    sources = [ts_file, mintpy_dir / "temporalCoherence.h5", mintpy_dir / "avgSpatialCoh.h5", mintpy_dir / "maskTempCoh.h5", geom_file]
    dem_err_file = mintpy_dir / "demErr.h5"

    ts_atr = readfile.read_attribute(str(ts_file))
    if "EPSG" not in ts_atr:
        raise SystemExit(f"Not on a UTM grid (no EPSG attribute): {ts_file}")
    grid = DegreeGrid(ts_atr)
    extra = gunw_attributes(gunw_dir)
    extra["post_processing_looks"] = input_looks(mintpy_dir)
    extra["PROJECT_NAME"] = template.stem    # MintPy's NISAR loader does not set it; insarmaps needs it

    ref_yx = grid.ref_pixel(ts_atr, grid.warp("mask", readfile.read(str(mintpy_dir / "maskTempCoh.h5"))[0]))

    geo_dir = mintpy_dir / "geo"
    geo_dir.mkdir(exist_ok=True)
    geo_files = [geo_dir / f"geo_{src.name}" for src in sources]
    for src, out in zip(sources, geo_files):
        regrid_file(grid, src, out, ref_yx, extra)
    if dem_err_file.is_file():
        regrid_file(grid, dem_err_file, geo_dir / "geo_demErr.h5", ref_yx, extra)

    geo_ts, geo_tcoh, geo_scoh, geo_mask, geo_geom = (str(p) for p in geo_files)
    iargs = [geo_ts, "--tc", geo_tcoh, "--asc", geo_scoh, "-m", geo_mask, "-g", geo_geom, "-t", app.templateFile]
    print("save_hdfeos5.py", " ".join(iargs))
    import mintpy.cli.save_hdfeos5
    mintpy.cli.save_hdfeos5.main(iargs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
