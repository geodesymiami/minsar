#!/usr/bin/env python3
"""In-memory reference-point update for MintPy HDFEOS5 (.he5) files.

Resolves lat/lon from in-file geometry latitude/longitude when present.
Y_FIRST/X_FIRST is a fallback (inexact on UTM-derived DISP grids). MintPy
geo2radar + geometryRadar.h5 is the radar fallback. Subtracts the
reference time series from the displacement cube when the pixel changes.
Chunks stored uncompressed are updated in place in the file by several
threads, the others through h5py. Default is in-place (same basename).
Use --output to write a different path.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import h5py
import numpy as np

DISP_PATH = "HDFEOS/GRIDS/timeseries/observation/displacement"
OBS_GROUP = "HDFEOS/GRIDS/timeseries/observation"
TS_GROUP = "HDFEOS/GRIDS/timeseries"
LAT_PATH = "HDFEOS/GRIDS/timeseries/geometry/latitude"
LON_PATH = "HDFEOS/GRIDS/timeseries/geometry/longitude"
NUM_THREADS = 8
MAX_RUN_BYTES = 16 * 1024**2
SEARCH_HALF_WIDTH = 100  # pixels

DESCRIPTION = """\
Change the spatial reference point of an HDFEOS5 timeseries in place (or to --output).
Looks up the pixel in geometry latitude/longitude when those datasets exist.
Falls back to Y_FIRST/X_FIRST, then geometryRadar.h5.
Prints current and new reference; quits if the pixel is unchanged.
"""

EXAMPLE = """Examples:
reference_point_hdfeos5.py S1_....he5 --ref-lalo -0.81 -91.190
reference_point_hdfeos5.py S1_....he5 --ref-lalo -0.81,-91.190 --output out.he5
reference_point_hdfeos5.py geo_S1_....he5 --ref-lalo 36.4 25.47
"""


def _log(msg):
    print(msg, flush=True)


def create_parser():
    parser = argparse.ArgumentParser(
        description=DESCRIPTION,
        epilog=EXAMPLE,
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument("infile", help="Input HDFEOS5 (.he5) file")
    parser.add_argument(
        "--ref-lalo",
        nargs="+",
        metavar="LAT LON",
        required=True,
        help="Reference point as LAT LON or LAT,LON",
    )
    parser.add_argument(
        "--output",
        "-o",
        dest="outfile",
        default=None,
        help="Output .he5 path (default: update input in place)",
    )
    parser.add_argument(
        "--lookup",
        "-l",
        dest="lookup",
        default=None,
        help="geometryRadar.h5 for RADAR coordinate lookup (optional)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-reference even if REF_Y/REF_X already match the target pixel",
    )
    return parser


def parse_ref_lalo(tokens):
    """Return (lat, lon) floats from ['lat,lon'] or ['lat', 'lon']."""
    if len(tokens) == 1 and "," in tokens[0]:
        parts = tokens[0].split(",")
        if len(parts) != 2:
            raise ValueError(f"Invalid --ref-lalo: {tokens[0]!r}")
        return float(parts[0]), float(parts[1])
    if len(tokens) == 2:
        return float(tokens[0]), float(tokens[1])
    raise ValueError(
        f"--ref-lalo expects LAT LON or LAT,LON; got {tokens!r}"
    )


def _attrs_to_dict(attrs):
    """Decode h5py attribute mapping to a plain str→str dict."""
    out = {}
    for key, val in attrs.items():
        if isinstance(val, bytes):
            val = val.decode("utf-8", errors="replace")
        elif isinstance(val, np.ndarray) and val.shape == ():
            val = val.item()
            if isinstance(val, bytes):
                val = val.decode("utf-8", errors="replace")
        out[str(key)] = str(val) if not isinstance(val, str) else val
    return out


def read_he5_metadata(he5_path):
    """Collect metadata from root and observation group (MintPy-style)."""
    meta = {}
    with h5py.File(he5_path, "r") as f:
        meta.update(_attrs_to_dict(f.attrs))
        if OBS_GROUP in f:
            meta.update(_attrs_to_dict(f[OBS_GROUP].attrs))
        if TS_GROUP in f:
            meta.update(_attrs_to_dict(f[TS_GROUP].attrs))
        if DISP_PATH not in f:
            raise KeyError(f"Missing dataset {DISP_PATH} in {he5_path}")
        meta.update(_attrs_to_dict(f[DISP_PATH].attrs))
        shape = f[DISP_PATH].shape
    meta.setdefault("LENGTH", str(shape[-2]))
    meta.setdefault("WIDTH", str(shape[-1]))
    return meta


def is_geo_coords(meta):
    """True when HE5 is geocoded (has Y_FIRST)."""
    return "Y_FIRST" in meta


def lalo_to_yx_geo(meta, lat, lon):
    """Convert lat/lon to pixel y/x for GEO metadata."""
    y_first = float(meta["Y_FIRST"])
    x_first = float(meta["X_FIRST"])
    y_step = float(meta["Y_STEP"])
    x_step = float(meta["X_STEP"])
    ref_y = int(np.rint((lat - y_first) / y_step))
    ref_x = int(np.rint((lon - x_first) / x_step))
    length = int(float(meta["LENGTH"]))
    width = int(float(meta["WIDTH"]))
    if not (0 <= ref_y < length and 0 <= ref_x < width):
        raise ValueError(
            f"Reference pixel ({ref_y}, {ref_x}) outside grid "
            f"{length}x{width} for lat={lat}, lon={lon}"
        )
    return ref_y, ref_x


def lalo_to_yx_from_arrays(lat2d, lon2d, lat, lon):
    """Nearest valid pixel to (lat, lon) in 2D latitude/longitude arrays."""
    d2 = (lat2d.astype(np.float64) - lat) ** 2 + (lon2d.astype(np.float64) - lon) ** 2
    d2 = np.where(np.isfinite(d2), d2, np.inf)
    if not np.isfinite(d2).any():
        raise ValueError("No valid lat/lon pixels for reference search")
    ref_y, ref_x = np.unravel_index(int(np.argmin(d2)), d2.shape)
    return int(ref_y), int(ref_x)


def _as_latlon_grids(lat, lon):
    """Return 2D lat/lon grids, or (None, None) if the arrays cannot be paired."""
    lat = np.asarray(lat)
    lon = np.asarray(lon)
    if lat.ndim == 2 and lon.ndim == 2 and lat.shape == lon.shape:
        return lat, lon
    if lat.ndim == 1 and lon.ndim == 1 and lat.size and lon.size:
        lon2d, lat2d = np.meshgrid(lon, lat)
        return lat2d, lon2d
    return None, None


def lalo_to_yx_local_search(lat_ds, lon_ds, lat, lon, start_yx):
    """Nearest pixel from windows of a geocoded grid, moved until the nearest pixel is not on their edge.

    None if a window has invalid coordinates or the search does not converge.
    """
    length, width = lat_ds.shape
    y = min(max(start_yx[0], 0), length - 1)
    x = min(max(start_yx[1], 0), width - 1)
    for _ in range(100):
        y0, y1 = max(y - SEARCH_HALF_WIDTH, 0), min(y + SEARCH_HALF_WIDTH + 1, length)
        x0, x1 = max(x - SEARCH_HALF_WIDTH, 0), min(x + SEARCH_HALF_WIDTH + 1, width)
        lat2d, lon2d = lat_ds[y0:y1, x0:x1], lon_ds[y0:y1, x0:x1]
        if not (np.isfinite(lat2d).all() and np.isfinite(lon2d).all()):
            return None
        dy, dx = lalo_to_yx_from_arrays(lat2d, lon2d, lat, lon)
        y, x = y0 + dy, x0 + dx
        if (y > y0 or y0 == 0) and (y < y1 - 1 or y1 == length) and (x > x0 or x0 == 0) and (x < x1 - 1 or x1 == width):
            return y, x
    return None


def lalo_to_yx_he5_geometry(he5_path, lat, lon, start_yx=None):
    """Return (y, x) from in-file geometry lat/lon, or None if unusable. start_yx: estimate for a geocoded grid."""
    with h5py.File(he5_path, "r") as f:
        if LAT_PATH not in f or LON_PATH not in f:
            return None
        if start_yx is not None and f[LAT_PATH].ndim == 2 and f[LAT_PATH].shape == f[LON_PATH].shape:
            yx = lalo_to_yx_local_search(f[LAT_PATH], f[LON_PATH], lat, lon, start_yx)
            if yx is not None:
                return yx
        lat2d, lon2d = _as_latlon_grids(f[LAT_PATH][()], f[LON_PATH][()])
    if lat2d is None:
        return None
    if not np.isfinite(lat2d).any() or not np.isfinite(lon2d).any():
        return None
    return lalo_to_yx_from_arrays(lat2d, lon2d, lat, lon)


def lalo_to_yx_radar(meta, lat, lon, lookup_path):
    """Convert lat/lon to radar y/x via MintPy coordinate.geo2radar + lookup."""
    from mintpy.utils import utils as ut

    atr = dict(meta)
    atr["FILE_TYPE"] = atr.get("FILE_TYPE", "timeseries")
    coord = ut.coordinate(atr, lookup_file=lookup_path)
    # geo2radar (not lalo2yx): lalo2yx is for geocoded files only.
    ref_y, ref_x = coord.geo2radar(np.array(lat), np.array(lon))[0:2]
    ref_y, ref_x = int(np.asarray(ref_y).item()), int(np.asarray(ref_x).item())
    length = int(float(meta["LENGTH"]))
    width = int(float(meta["WIDTH"]))
    if not (0 <= ref_y < length and 0 <= ref_x < width):
        raise ValueError(
            f"Reference pixel ({ref_y}, {ref_x}) outside radar grid "
            f"{length}x{width} for lat={lat}, lon={lon}"
        )
    return ref_y, ref_x


def ensure_radar_lookup(he5_path, lookup_pre=None):
    """Return path to geometryRadar.h5 for RADAR HE5."""
    if lookup_pre and os.path.isfile(lookup_pre):
        return os.path.abspath(lookup_pre)

    he5_dir = os.path.dirname(os.path.abspath(he5_path))
    for candidate in (
        os.path.join(he5_dir, "geometryRadar.h5"),
        os.path.join(he5_dir, "inputs", "geometryRadar.h5"),
        os.path.join(he5_dir, "geo", "geo_geometryRadar.h5"),
    ):
        if os.path.isfile(candidate):
            return candidate

    # Extract geometry only into a temp dir (same idea as hdfeos5_geocode_helper._ensure_lookup).
    extract = shutil.which("extract_hdfeos5.py")
    if not extract:
        raise FileNotFoundError(
            "geometryRadar.h5 not found beside HE5 and extract_hdfeos5.py not on PATH. "
            "Pass --lookup /path/to/geometryRadar.h5."
        )
    with tempfile.TemporaryDirectory(prefix=".ref_he5_lut_", dir=he5_dir) as tmpdir:
        he5_in_tmp = os.path.join(tmpdir, os.path.basename(he5_path))
        os.symlink(os.path.abspath(he5_path), he5_in_tmp)
        result = subprocess.run([extract, he5_in_tmp], check=False)
        if result.returncode != 0:
            raise RuntimeError(f"extract_hdfeos5.py failed for lookup from {he5_path}")
        lut = os.path.join(tmpdir, "geometryRadar.h5")
        if not os.path.isfile(lut):
            lut = os.path.join(tmpdir, "inputs", "geometryRadar.h5")
        if not os.path.isfile(lut):
            raise FileNotFoundError(
                "Lookup not found after extract. Pass --lookup geometryRadar.h5."
            )
        out_lut = os.path.join(he5_dir, ".ref_he5_lut_geometryRadar.h5")
        shutil.copy(lut, out_lut)
    return out_lut


def resolve_ref_yx(he5_path, lat, lon, lookup=None):
    """Return (ref_y, ref_x, meta, coords) for lat/lon on HE5.

    In-file latitude/longitude win over Y_FIRST/X_FIRST. DISP-S1 HE5 files keep
    the native UTM 30 m grid, so a single degree step is only exact at the
    upper-left pixel.
    """
    meta = read_he5_metadata(he5_path)
    geo = is_geo_coords(meta)
    start_yx = None
    if geo:
        start_yx = (
            int(np.rint((lat - float(meta["Y_FIRST"])) / float(meta["Y_STEP"]))),
            int(np.rint((lon - float(meta["X_FIRST"])) / float(meta["X_STEP"]))),
        )
    yx = lalo_to_yx_he5_geometry(he5_path, lat, lon, start_yx)
    if yx is not None:
        _log("Resolving reference pixel from in-file latitude/longitude ...")
        return yx[0], yx[1], meta, "GEO" if geo else "RADAR"
    if geo:
        ref_y, ref_x = lalo_to_yx_geo(meta, lat, lon)
        return ref_y, ref_x, meta, "GEO"
    _log("In-file lat/lon not found; using geometryRadar.h5 lookup ...")
    lookup_path = ensure_radar_lookup(he5_path, lookup_pre=lookup)
    ref_y, ref_x = lalo_to_yx_radar(meta, lat, lon, lookup_path)
    return ref_y, ref_x, meta, "RADAR"


def _parse_current_ref(meta):
    """Return (y, x, lat, lon); y/x are None if missing or unparsable."""
    try:
        cur_y = int(float(meta["REF_Y"]))
        cur_x = int(float(meta["REF_X"]))
    except (KeyError, TypeError, ValueError):
        cur_y, cur_x = None, None
    try:
        cur_lat = float(meta["REF_LAT"])
        cur_lon = float(meta["REF_LON"])
    except (KeyError, TypeError, ValueError):
        cur_lat, cur_lon = None, None
    return cur_y, cur_x, cur_lat, cur_lon


def _fmt_ref(y, x, lat, lon):
    """Format a reference point for logging."""
    yx = f"y={y}, x={x}" if y is not None and x is not None else "y=?, x=?"
    if lat is None or lon is None:
        return f"{yx} (lat=?, lon=?)"
    return f"{yx} (lat={lat}, lon={lon})"


def _set_ref_attrs(h5obj, ref_y, ref_x, lat, lon):
    """Write REF_* attributes onto an h5py File or Group."""
    h5obj.attrs["REF_Y"] = str(ref_y)
    h5obj.attrs["REF_X"] = str(ref_x)
    h5obj.attrs["REF_LAT"] = str(lat)
    h5obj.attrs["REF_LON"] = str(lon)


def _apply_ref_attrs(f, ref_y, ref_x, lat, lon):
    """Write REF_* on root, observation, and timeseries groups if present."""
    _set_ref_attrs(f, ref_y, ref_x, lat, lon)
    if OBS_GROUP in f:
        _set_ref_attrs(f[OBS_GROUP], ref_y, ref_x, lat, lon)
    if TS_GROUP in f:
        _set_ref_attrs(f[TS_GROUP], ref_y, ref_x, lat, lon)


def _check_ref_series(ref, ref_y, ref_x):
    """Raise if any date is NaN at the reference pixel."""
    if np.isnan(ref).any():
        bad = int(np.flatnonzero(np.isnan(ref))[0])
        raise ValueError(
            f"NaN at reference pixel (y={ref_y}, x={ref_x}) on date index {bad}"
        )


def _split_chunks(ds):
    """Return ([(byte offset, chunk offset), ...] stored uncompressed, [chunk offset, ...] of all other chunks)."""
    raw = []
    if ds.dtype.isnative and ds.file.userblock_size == 0:
        num_filters = ds.id.get_create_plist().get_nfilters()
        no_filter_mask = (1 << num_filters) - 1  # HDF5 skips LZF for a chunk that does not get smaller

        def add(info):
            if info.filter_mask & no_filter_mask == no_filter_mask:
                raw.append((info.byte_offset, info.chunk_offset))

        ds.id.chunk_iter(add)
    raw.sort()
    raw_offsets = {offset for _, offset in raw}
    grid = np.ndindex(*(-(-n // c) for n, c in zip(ds.shape, ds.chunks)))
    offsets = (tuple(i * c for i, c in zip(index, ds.chunks)) for index in grid)
    return raw, [offset for offset in offsets if offset not in raw_offsets]


def _subtract_from_raw_chunks(path, raw, chunks, dtype, ref):
    """Subtract ref (one value per date) from chunks stored uncompressed, directly in the file, which must be closed."""
    chunk_bytes = int(np.prod(chunks)) * dtype.itemsize
    runs = []  # neighbors in the file are read and written together
    for byte_offset, offset in raw:
        if runs and byte_offset == runs[-1][0] + len(runs[-1][1]) * chunk_bytes and (len(runs[-1][1]) + 1) * chunk_bytes <= MAX_RUN_BYTES:
            runs[-1][1].append(offset[0])
        else:
            runs.append((byte_offset, [offset[0]]))
    # Edge chunks are stored in full size, beyond the last date too
    ref = np.concatenate([ref, np.zeros(chunks[0], dtype)])

    fd = os.open(path, os.O_RDWR)

    def subtract(run):
        start, dates = run
        buffer = memoryview(bytearray(len(dates) * chunk_bytes))
        done = 0
        while done < len(buffer):
            n = os.preadv(fd, [buffer[done:]], start + done)
            if n == 0:
                raise OSError(f"Unexpected end of file: {path}")
            done += n
        data = np.frombuffer(buffer, dtype).reshape(len(dates), *chunks)
        data -= np.stack([ref[i : i + chunks[0]] for i in dates])[:, :, None, None]
        done = 0
        while done < len(buffer):
            done += os.pwrite(fd, buffer[done:], start + done)

    try:
        with ThreadPoolExecutor(NUM_THREADS) as pool:
            for _ in pool.map(subtract, runs):
                pass
    finally:
        os.close(fd)


def update_displacement(he5_path, ref_y, ref_x):
    """Subtract displacement at (ref_y, ref_x) from every date."""
    with h5py.File(he5_path, "r") as f:
        ds = f[DISP_PATH]
        shape, chunks, dtype = ds.shape, ds.chunks, ds.dtype
        ref = np.asarray(ds[:, ref_y, ref_x])
        _check_ref_series(ref, ref_y, ref_x)
        if chunks:
            raw, others = _split_chunks(ds)
        else:
            chunks = (1, *shape[1:])
            raw, others = [], [(i, 0, 0) for i in range(shape[0])]

    _log(
        f"Updating displacement ({shape[0]} dates, {shape[1]}x{shape[2]}, "
        f"{len(raw)} uncompressed chunks, {len(others)} other) ..."
    )
    if raw:
        _subtract_from_raw_chunks(he5_path, raw, chunks, dtype, ref)
    if others:
        with h5py.File(he5_path, "r+") as f:
            ds = f[DISP_PATH]
            for offset in others:
                block = tuple(slice(o, min(o + c, n)) for o, c, n in zip(offset, chunks, shape))
                ds[block] = ds[block] - ref[block[0], None, None]


def reference_point_hdfeos5(he5_path, lat, lon, outfile=None, lookup=None, force=False):
    """Subtract displacement at (lat, lon) from every date; update REF_* attrs.

    Returns path to the updated HE5 file, or the input path if the reference
    pixel is unchanged (no write).
    """
    he5_path = os.path.abspath(he5_path)
    if not os.path.isfile(he5_path):
        raise FileNotFoundError(he5_path)

    _log(f"Reading {he5_path} ...")
    ref_y, ref_x, meta, coords = resolve_ref_yx(he5_path, lat, lon, lookup=lookup)
    cur_y, cur_x, cur_lat, cur_lon = _parse_current_ref(meta)

    _log(f"Coordinate system: {coords}")
    _log(f"Current reference: {_fmt_ref(cur_y, cur_x, cur_lat, cur_lon)}")
    _log(f"New reference:     {_fmt_ref(ref_y, ref_x, lat, lon)}")

    if not force and cur_y is not None and cur_y == ref_y and cur_x == ref_x:
        _log("Current and new reference point are the same; nothing to do.")
        return he5_path

    if outfile:
        outfile = os.path.abspath(outfile)
        if outfile != he5_path:
            _log(f"Copying to {outfile} ...")
            shutil.copy2(he5_path, outfile)
            work_path = outfile
        else:
            work_path = he5_path
    else:
        work_path = he5_path

    update_displacement(work_path, ref_y, ref_x)
    with h5py.File(work_path, "r+") as f:
        _apply_ref_attrs(f, ref_y, ref_x, lat, lon)

    _log(f"Updated reference point in: {work_path}")
    return work_path


def main(iargs=None):
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    try:
        lat, lon = parse_ref_lalo(inps.ref_lalo)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    try:
        out = reference_point_hdfeos5(
            inps.infile,
            lat,
            lon,
            outfile=inps.outfile,
            lookup=inps.lookup,
            force=inps.force,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Done: {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
