#!/usr/bin/env python3
"""Download the NISAR GSLCs of a sweets config, as AOI subsets or whole frames, and optionally the GUNWs."""

from __future__ import annotations

import argparse
import multiprocessing
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path

import numpy as np

from minsar.objects import message_rsmas
from minsar.utils import nisar_gslc

DESCRIPTION = (
    "Download NISAR GSLCs into data/ (one per date) and write the dolphin VRTs; with --whole-frame they point to ZSTD GeoTIFF copies of the AOI window, read faster than the gzip HDF5. --iono-method gunw also downloads the GUNW pairs into interferograms/; "
    "split keeps frequency B (HH) next to frequency A for the split-spectrum ionosphere estimate. "
    "When the AOI spans several frames of the track, each frame goes to frames/ and the frames of a date (pair) are merged; "
    "frames in different UTM zones are not merged (that would resample the complex SLC) and stop the run. "
    "--stack PARENT links the whole-frame GSLCs and GUNWs of an earlier frame download instead of downloading them. "
    "--gunw-check only lists the GSLC dates at the ASF that no GUNW pair links to the first date, and the connected periods (exit 1 if any); check_gunw_network.py does it from a template or AOI."
)
EXAMPLE = """Examples:
  nisar_download.py --config sweets_config.yaml
  nisar_download.py --config sweets_config.yaml --whole-frame
  nisar_download.py --config sweets_config.yaml --iono-method gunw
  nisar_download.py --config sweets_config.yaml --iono-method split
  nisar_download.py --config sweets_config.yaml --whole-frame --frames 70,71 --iono-method gunw
  nisar_download.py --config sweets_config.yaml --whole-frame --iono-method gunw --stack $SCRATCHDIR/NorthCalifF69NisarD143
  nisar_download.py --config sweets_config.yaml --gunw-check
"""
GUNW_DIR = "interferograms"
FRAMES_DIR = "frames"
GUNW_GROUP = "/science/LSAR/GUNW/grids/frequencyA/unwrappedInterferogram"
GUNW_IONO = f"{GUNW_GROUP}/HH/ionospherePhaseScreen"
GUNW_IONO_MARGIN = 4
MERGE_PARALLEL = 8
# written by h5py's dimension-scale calls; copied, they would point into the source file
DIMENSION_SCALE_ATTRS = ("CLASS", "NAME", "REFERENCE_LIST", "DIMENSION_LIST")
REMOTE_BLOCK_SIZE = 4 * 1024 * 1024
REMOTE_CACHE_BLOCKS = 128
EARTHDATA_HOST = "urs.earthdata.nasa.gov"
RADAR_GRID_CUBES = ("incidenceAngle", "losUnitVectorX", "losUnitVectorY")
RADAR_GRID_MARGIN = 3
DEFAULT_PARALLEL = 32
IONO_METHODS = ("gunw", "split", "no")
# (seconds since the first failure, wait before the next try): 1 min for 2 h, 5 min until 6 h, 15 min until 2 days
RETRY_SCHEDULE = ((2 * 3600, 60), (6 * 3600, 300), (48 * 3600, 900))


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=Path("sweets_config.yaml"), help="sweets config YAML (default: sweets_config.yaml)")
    parser.add_argument("--whole-frame", action="store_true", help="download the whole frames (default: the AOI rows and columns only)")
    parser.add_argument("--iono-method", choices=IONO_METHODS, default="no", help="gunw: also download the GUNW pairs; split: also keep frequency B (default: %(default)s)")
    parser.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL, metavar="N", help=f"downloads at once (default: {DEFAULT_PARALLEL})")
    parser.add_argument("--frames", type=_frame_list, metavar="LIST", help="frames of the track to use, e.g. 70,71 (default: the frame of the config, else every frame touching the AOI)")
    parser.add_argument("--stack", type=Path, metavar="PARENT", help="link the GSLCs and GUNWs of PARENT (a project downloaded with --whole-frame) instead of downloading; needs --whole-frame")
    parser.add_argument("--gunw-check", action="store_true", help="only check at the ASF that the GUNW pairs link all GSLC dates; download nothing")
    return parser


def _frame_list(value: str) -> list[int]:
    """Comma list of frame numbers."""
    try:
        frames = [int(token) for token in value.split(",") if token.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f"frames must be numbers separated by commas, got {value!r}") from None
    if not frames:
        raise argparse.ArgumentTypeError("frames is empty")
    return frames


def _transient(exc: BaseException) -> bool:
    """Network, server or Earthdata login failures that may go away; not missing files, bad logins or bugs."""
    import aiohttp
    from asf_search.exceptions import ASFDownloadError, ASFSearch5xxError

    if isinstance(exc, (FileNotFoundError, PermissionError)):
        return False
    if isinstance(exc, aiohttp.ClientResponseError):
        return exc.status >= 500 or exc.status == 429
    return isinstance(exc, (OSError, aiohttp.ClientError, ASFSearch5xxError, ASFDownloadError))


def with_retries(what: str, func, *args):
    """Call func(*args); after a transient failure say so and try again on RETRY_SCHEDULE, then give up."""
    first_failure = None
    while True:
        try:
            return func(*args)
        except Exception as exc:
            if not _transient(exc):
                raise
            now = time.monotonic()
            first_failure = first_failure or now
            elapsed = now - first_failure
            wait = next((wait for until, wait in RETRY_SCHEDULE if elapsed < until), None)
            if wait is None:
                raise RuntimeError(f"{what}: still failing after {RETRY_SCHEDULE[-1][0] // 3600} h: {exc}") from exc
            print(f"{time.strftime('%Y%m%d-%H:%M')} {what}: {exc}. Retry in {wait // 60} min", file=sys.stderr, flush=True)
            time.sleep(wait)


def link_from_parent(product, out_dir: Path, parent_dir: Path) -> Path:
    """Symlink the product of the ASF search from PARENT, where it is complete (the ASF's size)."""
    name = product.properties["fileName"]
    matches = [match for match in parent_dir.rglob(name) if match.is_file()]
    if not matches:
        raise FileNotFoundError(f"--stack: {parent_dir.name} has no {name}")
    source = matches[0].resolve()
    if source.stat().st_size != _remote_size(product):
        raise OSError(f"--stack: {source} is incomplete (not the ASF's size)")
    path = out_dir / name
    if path.is_symlink() or path.exists():
        path.unlink()
    path.symlink_to(source)
    return path


def write_vertex_files(work_dir: Path, data_dir: Path, bbox: tuple[float, float, float, float], search) -> None:
    """Write the ASF Vertex URL of the GSLC search to vertex.txt in the work and download directories, as the other download commands do."""
    from minsar.utils.convert_bbox import _asf_vertex_url

    west, south, east, north = bbox
    polygon = f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"
    params = ["processingLevel=GSLC", "prodConfig=PR", "sciProducts=GSLC"]
    if search.track is not None:
        params += [f"relativeOrbit={search.track}", f"path={search.track}-"]
    url = _asf_vertex_url(polygon, south, north, west, east, f"{search.start:%Y-%m-%d}", f"{search.end:%Y-%m-%d}", "NISAR", extra_params=params)
    for directory in (work_dir, data_dir):
        (directory / "vertex.txt").write_text(url + "\n")


def search_products(level: str, bbox: tuple[float, float, float, float] | None, start, end, track: int | None, frames: list[int] | None) -> list:
    """One ASF product per date (GSLC) or date pair (GUNW) for the AOI, track and frame; without bbox the frames select, without start or end every date."""
    import asf_search as asf

    from minsar.src.minsar.cli.asf_search_args import _filter_results_by_frame, _keep_one_nisar_version

    where: dict = {"frame": frames}
    if bbox is not None:
        west, south, east, north = bbox
        where = {"intersectsWith": f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"}
    if start is not None:
        where["start"] = f"{start:%Y-%m-%d}T00:00:00Z"
    if end is not None:
        where["end"] = f"{end:%Y-%m-%d}T23:59:59Z"
    results = with_retries(
        f"ASF search {level}",
        lambda: asf.search(dataset=asf.DATASET.NISAR, processingLevel=level, relativeOrbit=track, **where),
    )
    products = _keep_one_nisar_version(list(results))
    if frames:
        products = _filter_results_by_frame(products, frames)
    return sorted(products, key=lambda product: product.properties["fileName"])


def _remote_size(product) -> int:
    name = product.properties["fileName"]
    return int(product.properties["bytes"][name]["bytes"])


def _opens(path: Path, group: str) -> bool:
    import h5py

    try:
        with h5py.File(path, "r") as hf:
            return group in hf
    except OSError:
        return False


def download_whole(product, out_dir: Path) -> Path:
    """Download the whole product unless a file of the ASF's size is there."""
    import asf_search as asf

    path = out_dir / product.properties["fileName"]
    if path.is_file() and path.stat().st_size == _remote_size(product):
        return path
    def fetch() -> Path:
        path.unlink(missing_ok=True)
        product.download(path=str(out_dir), session=asf.ASFSession())
        if path.stat().st_size != _remote_size(product):
            raise OSError(f"Incomplete download: {path}")
        return path

    return with_retries(path.name, fetch)


def _copy_attrs(src_item, dst_item) -> None:
    """Copy attributes; HDF5 references (dimension scales) point into the source file and are left out."""
    import h5py

    for key, value in src_item.attrs.items():
        if key in DIMENSION_SCALE_ATTRS:
            continue
        dtype = src_item.attrs.get_id(key).dtype
        if h5py.check_ref_dtype(dtype) or h5py.check_vlen_dtype(dtype) not in (None, str, bytes):
            continue
        dst_item.attrs[key] = value


def _copy_tree(src_item, dst_parent, name: str, skip: tuple[str, ...] = ()) -> None:
    """Copy a group or dataset by reading it; h5py's own copy crashes on a file opened over HTTPS."""
    import h5py

    if isinstance(src_item, h5py.Dataset):
        dst_item = dst_parent.create_dataset(name, data=src_item[()])
    else:
        dst_item = dst_parent.require_group(name)
        for child_name, child in src_item.items():
            if child_name not in skip:
                _copy_tree(child, dst_item, child_name)
    _copy_attrs(src_item, dst_item)


def _copy_radar_grid(src_group, dst_parent, window: tuple[float, float, float, float]) -> None:
    """Copy the incidence-angle and line-of-sight cubes over the AOI; the whole radarGrid is 450 MB."""
    x, y = src_group["xCoordinates"][:], src_group["yCoordinates"][:]
    x_min, x_max, y_min, y_max = window
    cols = np.flatnonzero((x >= x_min) & (x <= x_max))
    rows = np.flatnonzero((y >= y_min) & (y <= y_max))
    col_slice = slice(max(cols[0] - RADAR_GRID_MARGIN, 0), cols[-1] + RADAR_GRID_MARGIN + 1)
    row_slice = slice(max(rows[0] - RADAR_GRID_MARGIN, 0), rows[-1] + RADAR_GRID_MARGIN + 1)
    out = dst_parent.require_group("radarGrid")
    _copy_attrs(src_group, out)
    for name, item in src_group.items():
        if name == "xCoordinates":
            out.create_dataset(name, data=x[col_slice])
        elif name == "yCoordinates":
            out.create_dataset(name, data=y[row_slice])
        elif getattr(item, "ndim", 0) == 3:
            if name not in RADAR_GRID_CUBES:
                continue
            out.create_dataset(name, data=item[:, row_slice, col_slice], compression="gzip", compression_opts=4)
        else:
            _copy_tree(item, out, name)
            continue
        _copy_attrs(item, out[name])


def _copy_subset(src, dst, bbox: tuple[float, float, float, float], frequencies: tuple[str, ...] = (nisar_gslc.FREQUENCY,)) -> None:
    """Copy identification, metadata, the AOI part of three radarGrid cubes and the AOI window of HH of each frequency from an open GSLC."""
    _copy_tree(src[nisar_gslc.IDENTIFICATION], dst.require_group("/science/LSAR"), "identification")
    _copy_tree(src[nisar_gslc.METADATA], dst.require_group("/science/LSAR/GSLC"), "metadata", skip=("radarGrid",))
    grid = nisar_gslc.grid_info(src)
    rows, cols = nisar_gslc.aoi_window(grid, bbox)
    window = (grid["x"][cols.start], grid["x"][cols.stop - 1], grid["y"][rows.stop - 1], grid["y"][rows.start])
    _copy_radar_grid(src[f"{nisar_gslc.METADATA}/radarGrid"], dst[nisar_gslc.METADATA], window)
    for frequency in frequencies:
        _copy_frequency_window(src, dst, frequency, bbox)
    dst.attrs["subset_rows"] = f"{rows.start}:{rows.stop}"
    dst.attrs["subset_cols"] = f"{cols.start}:{cols.stop}"


def _copy_frequency_window(src, dst, frequency: str, bbox: tuple[float, float, float, float]) -> None:
    """Copy the AOI window of HH and mask of one frequency group, with its other items whole."""
    group = nisar_gslc.frequency_group(src, frequency)
    rows, cols = nisar_gslc.aoi_window(nisar_gslc.grid_info(src, frequency), bbox)
    full_shape = (len(group["yCoordinates"]), len(group["xCoordinates"]))
    out = dst.require_group(group.name)
    for name, item in group.items():
        if name == "xCoordinates":
            out.create_dataset(name, data=item[cols])
        elif name == "yCoordinates":
            out.create_dataset(name, data=item[rows])
        elif getattr(item, "shape", None) == full_shape:
            if name not in (nisar_gslc.POLARIZATION, "mask"):
                continue
            data = item[rows, cols]
            out.create_dataset(name, data=data, chunks=(min(512, data.shape[0]), min(512, data.shape[1])), compression="gzip", compression_opts=4)
        else:
            _copy_tree(item, out, name)
            continue
        _copy_attrs(item, out[name])


def _remote_filesystem():
    """HTTPS filesystem with the Earthdata login of ~/.netrc; a new one per call, because fsspec caches instances and a failed one keeps its broken session."""
    import netrc

    import aiohttp
    import fsspec

    login = netrc.netrc().authenticators(EARTHDATA_HOST)
    if not login:
        raise RuntimeError(f"No {EARTHDATA_HOST} login in ~/.netrc")
    username, _, password = login
    return fsspec.filesystem("https", skip_instance_cache=True, client_kwargs={"auth": aiohttp.BasicAuth(username, password)})


def remote_grid(url: str) -> tuple[int, float, float, float, float]:
    """EPSG, spacing and lattice offset (x0 mod dx, y0 mod dy) of the frequency-A grid of a GSLC at the ASF."""
    import h5py

    def read():
        with _remote_filesystem().open(url, "rb", block_size=REMOTE_BLOCK_SIZE, cache_type="blockcache") as remote, h5py.File(remote, "r") as src:
            grid = nisar_gslc.grid_info(src)
        return grid["epsg"], grid["dx"], grid["dy"], float(grid["x"][0] % grid["dx"]), float(grid["y"][0] % abs(grid["dy"]))

    return with_retries(url.rsplit("/", 1)[-1], read)


def check_frames_mergeable(products: list, track) -> None:
    """Stop unless all frames share UTM zone, spacing and lattice: merging is then a copy, without resampling the complex SLC."""
    first = {}
    for product in products:
        first.setdefault(int(product.properties["frameNumber"]), product.properties["url"])
    grids = {frame: remote_grid(url) for frame, url in sorted(first.items())}
    if len({grid[0] for grid in grids.values()}) > 1:
        zones = ", ".join(f"{frame} (EPSG {grid[0]})" for frame, grid in grids.items())
        raise RuntimeError(f"The AOI spans frames {zones} of track {track}; frames in different UTM zones cannot be merged without resampling the complex SLC. Set asf.frame to one frame, or change the AOI")
    if len(set(grids.values())) > 1:
        lattices = ", ".join(f"{frame}: dx {grid[1]} dy {grid[2]} offset {grid[3]} {grid[4]}" for frame, grid in grids.items())
        raise RuntimeError(f"Frames of track {track} are not on one pixel lattice ({lattices}); set asf.frame to one frame")


def merged_name(name: str, frames: list[int]) -> str:
    """File name with the frame field replaced by the merged frames, e.g. _151_A_011-012_."""
    return re.sub(r"(_\d{3}_[AD]_)\d{3}(_)", lambda match: match.group(1) + "-".join(f"{frame:03d}" for frame in frames) + match.group(2), name, count=1)


def _aoi_bounds(epsg: int, bbox: tuple[float, float, float, float], margin: float) -> tuple[float, float, float, float]:
    """x_min, x_max, y_min, y_max of the AOI in EPSG, widened by margin (m)."""
    from pyproj import Transformer

    west, south, east, north = bbox
    to_grid = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    xs, ys = to_grid.transform([west, west, east, east], [south, north, south, north])
    return min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin


def _lattice(x_ref: float, y_ref: float, dx: float, dy: float, bounds: tuple[float, float, float, float]) -> tuple[np.ndarray, np.ndarray]:
    """Pixel-center coordinates on the lattice of (x_ref, y_ref) inside bounds; the same for every date or pair."""
    x_min, x_max, y_min, y_max = bounds
    x_first = x_ref + dx * np.ceil((x_min - x_ref) / dx)
    y_first = y_ref + dy * np.ceil((y_max - y_ref) / dy)
    x = x_first + dx * np.arange(int(np.floor((x_max - x_first) / dx)) + 1)
    y = y_first + dy * np.arange(int(np.floor((y_min - y_first) / dy)) + 1)
    return x, y


def _overlap(src_x: np.ndarray, src_y: np.ndarray, out_x: np.ndarray, out_y: np.ndarray) -> tuple[slice, slice, slice, slice] | None:
    """(source rows, source cols, output rows, output cols) where a source grid overlaps the output grid of the same lattice."""
    dx, dy = float(out_x[1] - out_x[0]), float(out_y[1] - out_y[0])
    col0 = int(round((float(src_x[0]) - float(out_x[0])) / dx))
    row0 = int(round((float(src_y[0]) - float(out_y[0])) / dy))
    out_cols = slice(max(col0, 0), min(col0 + len(src_x), len(out_x)))
    out_rows = slice(max(row0, 0), min(row0 + len(src_y), len(out_y)))
    if out_cols.start >= out_cols.stop or out_rows.start >= out_rows.stop:
        return None
    src_cols = slice(out_cols.start - col0, out_cols.stop - col0)
    src_rows = slice(out_rows.start - row0, out_rows.stop - row0)
    return src_rows, src_cols, out_rows, out_cols


def _fill(target: np.ndarray, block: np.ndarray, empty) -> None:
    """Copy block into the empty pixels of target (a view); pixels already set by earlier frames are kept."""
    take = empty(target) & ~empty(block)
    target[take] = block[take]


def _is_nan(array: np.ndarray) -> np.ndarray:
    return np.isnan(array)


def _empty_test(fill):
    return _is_nan if np.isnan(fill) else (lambda array: array == fill)


def _merge_radar_grid(sources: list, dst_metadata, bounds: tuple[float, float, float, float]) -> None:
    """radarGrid of the first source with its cubes merged over bounds (x_min, x_max, y_min, y_max) plus a margin."""
    groups = [src[f"{nisar_gslc.METADATA}/radarGrid"] for src in sources]
    first = groups[0]
    fx, fy = first["xCoordinates"][:], first["yCoordinates"][:]
    dx, dy = float(fx[1] - fx[0]), float(fy[1] - fy[0])
    margin = RADAR_GRID_MARGIN * abs(dx)
    x, y = _lattice(float(fx[0]), float(fy[0]), dx, dy, (bounds[0] - margin, bounds[1] + margin, bounds[2] - margin, bounds[3] + margin))
    out = dst_metadata.require_group("radarGrid")
    _copy_attrs(first, out)
    for name, item in first.items():
        if name == "xCoordinates":
            out.create_dataset(name, data=x)
        elif name == "yCoordinates":
            out.create_dataset(name, data=y)
        elif getattr(item, "ndim", 0) == 3:
            if name not in RADAR_GRID_CUBES:
                continue
            cube = np.full((item.shape[0], len(y), len(x)), np.nan, dtype=item.dtype)
            for group in groups:
                overlap = _overlap(group["xCoordinates"][:], group["yCoordinates"][:], x, y)
                if overlap:
                    src_rows, src_cols, out_rows, out_cols = overlap
                    _fill(cube[:, out_rows, out_cols], group[name][:, src_rows, src_cols], _is_nan)
            out.create_dataset(name, data=cube, compression="gzip", compression_opts=4)
        else:
            _copy_tree(item, out, name)
            continue
        _copy_attrs(item, out[name])


def _hh_paths(frequencies: tuple[str, ...]) -> list[str]:
    return [f"{nisar_gslc.GRIDS}/frequency{frequency}/{nisar_gslc.POLARIZATION}" for frequency in frequencies]


def _has_all(path: Path, frequencies: tuple[str, ...]) -> bool:
    return all(_opens(path, group) for group in _hh_paths(frequencies))


def _merge_frequency(files: list, dst, frequency: str, bbox: tuple[float, float, float, float]) -> tuple[np.ndarray, np.ndarray]:
    """Merge HH and mask of one frequency of the frames onto the AOI grid of the first frame's lattice; returns its x and y."""
    grids = [nisar_gslc.grid_info(src, frequency) for src in files]
    ref = grids[0]
    x, y = _lattice(float(ref["x"][0]), float(ref["y"][0]), ref["dx"], ref["dy"], _aoi_bounds(ref["epsg"], bbox, abs(ref["dx"])))
    overlaps = [_overlap(grid["x"], grid["y"], x, y) for grid in grids]
    groups = [nisar_gslc.frequency_group(src, frequency) for src in files]
    first = groups[0]
    full_shape = (len(first["yCoordinates"]), len(first["xCoordinates"]))
    out_group = dst.require_group(first.name)
    for name, item in first.items():
        if name == "xCoordinates":
            out_group.create_dataset(name, data=x)
        elif name == "yCoordinates":
            out_group.create_dataset(name, data=y)
        elif getattr(item, "shape", None) == full_shape:
            if name not in (nisar_gslc.POLARIZATION, "mask"):
                continue
            fill = item.attrs.get("_FillValue", np.nan)
            merged = np.full((len(y), len(x)), fill, dtype=item.dtype)
            for group, overlap in zip(groups, overlaps):
                if overlap:
                    src_rows, src_cols, out_rows, out_cols = overlap
                    _fill(merged[out_rows, out_cols], group[name][src_rows, src_cols], _empty_test(fill))
            out_group.create_dataset(name, data=merged, chunks=(min(512, len(y)), min(512, len(x))), compression="gzip", compression_opts=4)
        else:
            _copy_tree(item, out_group, name)
            continue
        _copy_attrs(item, out_group[name])
    return x, y


def merge_gslcs(sources: list[Path], out: Path, bbox: tuple[float, float, float, float], frequencies: tuple[str, ...] = (nisar_gslc.FREQUENCY,)) -> Path:
    """One GSLC on the AOI grid of the frames' common lattice from the frames of one date; where frames overlap the first one's pixels are kept."""
    import h5py

    if out.is_file() and _has_all(out, frequencies):
        return out
    partial = out.with_suffix(".h5.partial")
    files = [h5py.File(path, "r") for path in sources]
    try:
        with h5py.File(partial, "w") as dst:
            _copy_tree(files[0][nisar_gslc.IDENTIFICATION], dst.require_group("/science/LSAR"), "identification")
            _copy_tree(files[0][nisar_gslc.METADATA], dst.require_group("/science/LSAR/GSLC"), "metadata", skip=("radarGrid",))
            x, y = _merge_frequency(files, dst, frequencies[0], bbox)
            _merge_radar_grid(files, dst[nisar_gslc.METADATA], (float(x[0]), float(x[-1]), float(y[-1]), float(y[0])))
            for frequency in frequencies[1:]:
                _merge_frequency(files, dst, frequency, bbox)
            dst.attrs["merged_frames"] = ",".join(path.name for path in sources)
    finally:
        for src in files:
            src.close()
    partial.replace(out)
    return out


def merge_gunws(sources: list[Path], out: Path, bbox: tuple[float, float, float, float]) -> Path:
    """GUNW with the identification and the frequency-A HH ionosphere phase screen of the frames of one pair, on the AOI grid of their lattice."""
    import h5py

    if out.is_file() and _opens(out, GUNW_IONO):
        return out
    partial = out.with_suffix(".h5.partial")
    files = [h5py.File(path, "r") for path in sources]
    try:
        groups = [src[GUNW_GROUP] for src in files]
        coords = [(group["xCoordinates"][:], group["yCoordinates"][:]) for group in groups]
        rx, ry = coords[0]
        dx, dy = float(rx[1] - rx[0]), float(ry[1] - ry[0])
        x, y = _lattice(float(rx[0]), float(ry[0]), dx, dy, _aoi_bounds(int(groups[0]["projection"][()]), bbox, GUNW_IONO_MARGIN * abs(dx)))
        iono = groups[0]["HH/ionospherePhaseScreen"]
        fill = iono.attrs.get("_FillValue", np.nan)
        merged = np.full((len(y), len(x)), fill, dtype=iono.dtype)
        offsets = []
        for i, (group, (gx, gy)) in enumerate(zip(groups, coords)):
            overlap = _overlap(gx, gy, x, y)
            if not overlap:
                continue
            src_rows, src_cols, out_rows, out_cols = overlap
            block = group["HH/ionospherePhaseScreen"][src_rows, src_cols]
            region = merged[out_rows, out_cols]
            # each frame's screen has its own arbitrary offset (about 80 rad between frames 11 and 12 of track 151): match the frames merged so far
            both = np.isfinite(region) & np.isfinite(block)
            if i > 0:
                if not both.any():
                    raise RuntimeError(f"No overlap between the ionosphere screens of {sources[i].name} and the frames before it")
                offset = float(np.median(region[both] - block[both]))
                block = block + offset
                offsets.append(f"{offset:.3f}")
            _fill(region, block, _empty_test(fill))
        with h5py.File(partial, "w") as dst:
            _copy_tree(files[0]["/science/LSAR/identification"], dst.require_group("/science/LSAR"), "identification")
            out_group = dst.require_group(GUNW_GROUP)
            _copy_tree(groups[0]["projection"], out_group, "projection")
            # as in the product: the coordinate scales sit next to the layer, where GDAL's netCDF driver looks for them
            hh_group = out_group.require_group("HH")
            x_dset = hh_group.create_dataset("xCoordinates", data=x)
            y_dset = hh_group.create_dataset("yCoordinates", data=y)
            _copy_attrs(groups[0]["xCoordinates"], x_dset)
            _copy_attrs(groups[0]["yCoordinates"], y_dset)
            iono_dset = hh_group.create_dataset("ionospherePhaseScreen", data=merged, compression="gzip", compression_opts=4)
            _copy_attrs(iono, iono_dset)
            x_dset.make_scale("xCoordinates")
            y_dset.make_scale("yCoordinates")
            iono_dset.dims[0].attach_scale(y_dset)
            iono_dset.dims[1].attach_scale(x_dset)
            dst.attrs["merged_frames"] = ",".join(path.name for path in sources)
            dst.attrs["ionosphere_frame_offsets_rad"] = ",".join(offsets)
    finally:
        for src in files:
            src.close()
    partial.replace(out)
    return out


def merge_by_key(paths: list[Path], key, merge, out_dir: Path, bbox, frames: list[int], parallel: int) -> list[Path]:
    """Merge the frame files that share key(path) (date or date pair) into out_dir, frames in the order given."""
    groups: dict = {}
    for path in paths:
        groups.setdefault(key(path), []).append(path)
    order = {frame: i for i, frame in enumerate(frames)}
    jobs = []
    for value, members in sorted(groups.items()):
        members.sort(key=lambda path: order[frame_of(path)])
        jobs.append((members, out_dir / merged_name(members[0].name, sorted(frames)), bbox))
    with ProcessPoolExecutor(max_workers=max(1, min(parallel, MERGE_PARALLEL)), mp_context=multiprocessing.get_context("spawn")) as pool:
        return list(pool.map(merge, *zip(*jobs)))


def frame_of(path: Path) -> int:
    """Frame number from a NISAR file name (_TTT_A_FFF_)."""
    match = re.search(r"_\d{3}_[AD]_(\d{3})_", Path(path).name)
    if not match:
        raise ValueError(f"No frame in NISAR file name: {Path(path).name}")
    return int(match.group(1))


def download_subset(url: str, out_dir: Path, bbox: tuple[float, float, float, float], frequencies: tuple[str, ...] = (nisar_gslc.FREQUENCY,)) -> Path:
    """Read the AOI window from the file at the ASF unless a readable GSLC (subset or whole) with these frequencies is there."""
    import h5py

    path = out_dir / url.rsplit("/", 1)[-1]
    if path.is_file() and _has_all(path, frequencies):
        return path
    partial = path.with_suffix(".h5.partial")

    def fetch() -> Path:
        with _remote_filesystem().open(url, "rb", block_size=REMOTE_BLOCK_SIZE, cache_type="blockcache", cache_options={"maxblocks": REMOTE_CACHE_BLOCKS}) as remote, h5py.File(remote, "r") as src, h5py.File(partial, "w") as dst:
            _copy_subset(src, dst, bbox, frequencies)
        partial.replace(path)
        return path

    return with_retries(path.name, fetch)


def gunw_pair_dates(name: str) -> tuple[str, str]:
    """Reference and secondary date YYYYMMDD from a GUNW file name (four times: reference start, end, secondary start, end)."""
    times = re.findall(r"_(\d{8})T\d{6}", name)
    if len(times) < 4:
        raise ValueError(f"No date pair in NISAR GUNW file name: {name}")
    return times[0], times[2]


def missing_gunw_links(gslc_dates: list[str], gunw_pairs: list[tuple[str, str]]) -> list[str]:
    """GSLC dates that the GUNW pairs do not connect to the first date."""
    reached = {gslc_dates[0]} if gslc_dates else set()
    changed = True
    while changed:
        changed = False
        for first, second in gunw_pairs:
            if (first in reached) != (second in reached):
                reached |= {first, second}
                changed = True
    return [date for date in gslc_dates if date not in reached]


def gunw_gaps(gslc_dates: list[str], gunw_pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Neighbouring GSLC dates that no chain of GUNW pairs connects: the GUNW between them is missing."""
    dates = sorted(gslc_dates)
    return [(first, second) for first, second in zip(dates, dates[1:]) if second in missing_gunw_links([first, *(date for date in dates if date != first)], gunw_pairs)]


def last_gunw_date(gunw_pairs: list[tuple[str, str]]) -> str | None:
    """Latest date in a GUNW pair: what an end date of auto means for NISAR, since a GSLC can come out days before its GUNW."""
    return max((date for pair in gunw_pairs for date in pair), default=None)


def linked_periods(dates: list[str], pairs: list[tuple[str, str]]) -> list[tuple[str, str, int, int]]:
    """Longest periods in which the pairs link all dates: (first, last, number of dates, number of pairs), most dates first."""
    dates = sorted(dates)
    periods, last_end = [], 0
    for i in range(len(dates)):
        end = i
        for j in range(len(dates) - 1, i, -1):
            window = dates[i:j + 1]
            if not missing_gunw_links(window, [pair for pair in pairs if set(pair) <= set(window)]):
                end = j
                break
        # a period inside an earlier one is not reported
        if end > i and end > last_end:
            inside = [pair for pair in pairs if dates[i] <= min(pair) and max(pair) <= dates[end]]
            periods.append((dates[i], dates[end], end - i + 1, len(inside)))
            last_end = end
    return sorted(periods, key=lambda period: -period[2])


def mode_and_polarization(product) -> tuple[str, str]:
    """Bandwidth mode (e.g. 4005: 40 MHz frequency A, 5 MHz frequency B) and polarization code (e.g. DHDH) of a GSLC file name."""
    match = re.search(r"_(\d{4})_([A-Z]{4})_[A-Z]_\d{8}T", product.properties["fileName"])
    return (match.group(1), match.group(2)) if match else ("", "")


def with_frequency_a(products: list, track) -> list:
    """The products that have frequency A; polarization code NA.. means frequency B only."""
    kept = [product for product in products if not mode_and_polarization(product)[1].startswith("NA")]
    dropped = [product for product in products if product not in kept]
    if not kept:
        modes = sorted({" ".join(mode_and_polarization(product)) for product in dropped})
        raise RuntimeError(f"No NISAR GSLC with frequency A on track {track} (mode, polarization: {', '.join(modes)}); choose another track")
    def frame_date(product):
        return product.properties["frameNumber"], nisar_gslc.gslc_date(Path(product.properties["fileName"]))

    # a frame split into granules of two modes keeps its date through the frequency-A granule
    lost = sorted({frame_date(product) for product in dropped} - {frame_date(product) for product in kept})
    if lost:
        print(f"No frequency A, left out (frame date): {', '.join(f'{frame} {date}' for frame, date in lost)}")
    return kept


def one_mode_per_acquisition(products: list, key) -> list:
    """One product per frame and key(product) (date or date pair): where a frame has granules of two modes for it
    (track 135 frame 22 on 20260717: 4005_DHDH and 4005_SHSH), the mode most of the stack has."""
    from collections import Counter

    from minsar.src.minsar.cli.asf_search_args import _nisar_mode

    def mode(product):
        return _nisar_mode(product.properties["fileName"])

    counts = Counter(mode(product) for product in products)
    best = {}
    for product in products:
        slot = (product.properties["frameNumber"], key(product))
        if slot not in best or counts[mode(product)] > counts[mode(best[slot])]:
            best[slot] = product
    kept = {id(product) for product in best.values()}
    dropped = sorted(product.properties["fileName"] for product in products if id(product) not in kept)
    if dropped:
        print(f"Another mode on the same date, left out: {' '.join(dropped)}")
    return [product for product in products if id(product) in kept]


def without_frequency_b(products: list) -> list[str]:
    """Dates of products whose mode has no frequency B (mode AABB: AA MHz frequency A, BB MHz frequency B)."""
    return sorted({nisar_gslc.gslc_date(Path(product.properties["fileName"])) for product in products if mode_and_polarization(product)[0][2:] in ("", "00")})


def gslc_products(bbox: tuple[float, float, float, float], start, end, track, frames_wanted: list[int] | None) -> list:
    """GSLCs to use: with frequency A, one mode per frame and date."""
    products = search_products("GSLC", bbox, start, end, track, frames_wanted)
    if not products:
        frames_text = ",".join(map(str, frames_wanted)) if frames_wanted else "any"
        raise RuntimeError(f"No NISAR GSLC at the ASF for track {track} frame {frames_text}, {start:%Y%m%d}-{end:%Y%m%d}")
    products = with_frequency_a(products, track)
    return one_mode_per_acquisition(products, lambda product: nisar_gslc.gslc_date(Path(product.properties["fileName"])))


def gunw_products(bbox: tuple[float, float, float, float], start, end, track, frames: list[int], gslc_dates: list[str]) -> list:
    """GUNW pairs of the frames whose two dates are GSLC dates, one mode per frame and pair."""
    pairs = [
        product
        for product in search_products("GUNW", bbox, start, end, track, frames)
        if set(gunw_pair_dates(product.properties["fileName"])) <= set(gslc_dates) and int(product.properties["frameNumber"]) in frames
    ]
    return one_mode_per_acquisition(pairs, lambda product: gunw_pair_dates(product.properties["fileName"]))


def frame_aoi(track: int, frames: list[int], start=None, end=None) -> tuple[str, str]:
    """AOI (S:N,W:E) that holds the GSLC footprints of the frames of a track at the ASF, and their flight direction (asc / desc)."""
    import math

    from shapely.geometry import shape
    from shapely.ops import unary_union

    products = search_products("GSLC", None, start, end, track, frames)
    if not products:
        raise RuntimeError(f"No NISAR GSLC at the ASF for track {track} frame {','.join(map(str, frames))}")
    products = with_frequency_a(products, track)
    west, south, east, north = unary_union([shape(product.geometry) for product in products]).bounds
    directions = {str(product.properties["flightDirection"]).upper() for product in products}
    if len(directions) != 1:
        raise RuntimeError(f"Track {track} frame {','.join(map(str, frames))}: flight directions {', '.join(sorted(directions))}")
    down, up = (lambda value: math.floor(value * 1000) / 1000), (lambda value: math.ceil(value * 1000) / 1000)
    return f"{down(south):.3f}:{up(north):.3f},{down(west):.3f}:{up(east):.3f}", "asc" if directions.pop().startswith("ASC") else "desc"


def frame_part_in_aoi(bbox: tuple[float, float, float, float], start, end, track, frames_wanted: list[int] | None) -> dict[int, float]:
    """Part (0-1) of each frame's footprint inside the AOI, for the frames of the GSLCs used."""
    from shapely.geometry import box, shape
    from shapely.ops import unary_union

    products = gslc_products(bbox, start, end, track, frames_wanted)
    footprints: dict[int, list] = {}
    for product in products:
        footprints.setdefault(int(product.properties["frameNumber"]), []).append(shape(product.geometry))
    aoi = box(*bbox)
    return {frame: (union := unary_union(geoms)).intersection(aoi).area / union.area for frame, geoms in footprints.items()}


def gunw_network(bbox: tuple[float, float, float, float], start, end, track, frames_wanted: list[int] | None) -> tuple[list[int], list[str], list[tuple[str, str]]]:
    """Frames, GSLC dates and GUNW pairs at the ASF."""
    products = gslc_products(bbox, start, end, track, frames_wanted)
    frames = sorted({int(product.properties["frameNumber"]) for product in products})
    dates = sorted({nisar_gslc.gslc_date(Path(product.properties["fileName"])) for product in products})
    pairs = {gunw_pair_dates(product.properties["fileName"]) for product in gunw_products(bbox, start, end, track, frames, dates)}
    return frames, dates, sorted(pairs)


def report_gunw_network(bbox: tuple[float, float, float, float], start, end, track, frames_wanted: list[int] | None, end_auto: bool = False) -> bool:
    """Print whether the GUNW pairs at the ASF link all GSLC dates, else the periods in which they do; True when linked.
    With end_auto the dates end at the last one with a GUNW, as in minsarIsce3App.bash."""
    frames, dates, pairs = gunw_network(bbox, start, end, track, frames_wanted)
    last = last_gunw_date(pairs) if end_auto else None
    if last:
        newer = [date for date in dates if date > last]
        dates = [date for date in dates if date <= last]
        end = datetime.strptime(last, "%Y%m%d")
        if newer:
            print(f"No GUNW yet: {' '.join(newer)}")
    print(f"Track {track} frame {'+'.join(map(str, frames))}, {start:%Y%m%d}-{end:%Y%m%d}: {len(dates)} GSLC dates, {len(pairs)} GUNW pairs")
    print(f"GUNW pairs: {' '.join(f'{first}-{second}' for first, second in pairs)}")
    unlinked = missing_gunw_links(dates, pairs)
    if not unlinked:
        print("Connected: yes")
        return True
    print(f"Connected: no, dates without a GUNW link to {dates[0]}: {' '.join(unlinked)}")
    periods = linked_periods(dates, pairs)
    print("Connected periods:" if periods else "Connected periods: none")
    for first, last, n_dates, n_pairs in periods:
        print(f"  --start-date {first} --end-date {last}   ({n_dates} dates, {n_pairs} pairs)")
    return False


def aoi_cover_by_frame(products: list, bbox: tuple[float, float, float, float]) -> dict[int, float]:
    """Part of the AOI (0-1) under the footprints of each frame."""
    from shapely.geometry import box, shape
    from shapely.ops import unary_union

    aoi = box(*bbox)
    footprints: dict[int, list] = {}
    for product in products:
        footprints.setdefault(int(product.properties["frameNumber"]), []).append(shape(product.geometry))
    return {frame: unary_union(geoms).intersection(aoi).area / aoi.area for frame, geoms in footprints.items()}


def _write_input(path: Path, bbox: tuple[float, float, float, float], frequency: str, as_tif: bool) -> Path:
    write = nisar_gslc.write_tif if as_tif else nisar_gslc.write_vrt
    return write(path, bbox, frequency=frequency)


def write_dolphin_inputs(paths: list[Path], bbox: tuple[float, float, float, float], frequencies: tuple[str, ...], as_tif: bool, parallel: int) -> None:
    """The dolphin VRT of each GSLC and frequency; with as_tif over a GeoTIFF copy of the AOI window (whole frames: the gzip HDF5 reads one thread at a time)."""
    jobs = [(path, frequency) for path in paths for frequency in frequencies]
    if not as_tif:
        for path, frequency in jobs:
            _write_input(path, bbox, frequency, False)
        return
    # processes: the HDF5 library serializes reads within one process
    with ProcessPoolExecutor(max_workers=max(1, min(parallel, len(jobs))), mp_context=multiprocessing.get_context("spawn")) as pool:
        list(pool.map(_write_input, [path for path, _ in jobs], [bbox] * len(jobs), [frequency for _, frequency in jobs], [True] * len(jobs)))
    print(f"GeoTIFF copies of the AOI window: {len(jobs)}")


def gunw_check(work_dir: Path, config: Path, frames_wanted: list[int] | None = None) -> bool:
    """report_gunw_network for the search of a sweets config."""
    from minsar.utils.sweets_import import hide_argv_from_pyre

    with hide_argv_from_pyre():
        from sweets.core import Workflow

    workflow = Workflow.from_yaml(work_dir / config)
    search = workflow.search
    frames_wanted = frames_wanted or ([int(search.frame)] if search.frame is not None else None)
    return report_gunw_network(tuple(workflow.bbox), search.start, search.end, search.track, frames_wanted)


def download(work_dir: Path, config: Path, whole_frame: bool, iono_method: str, parallel: int, frames_wanted: list[int] | None = None, stack: Path | None = None) -> None:
    """Download GSLCs (and GUNWs), or link them from the --stack parent, write the VRTs, and stop when a date or pair is missing."""
    from minsar.utils.sweets_import import hide_argv_from_pyre

    with hide_argv_from_pyre():
        from sweets.core import Workflow

    workflow = Workflow.from_yaml(work_dir / config)
    search = workflow.search
    bbox = tuple(workflow.bbox)
    data_dir = Path(search.out_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    write_vertex_files(work_dir, data_dir, bbox, search)

    frames_wanted = frames_wanted or ([int(search.frame)] if search.frame is not None else None)
    products = gslc_products(bbox, search.start, search.end, search.track, frames_wanted)
    frequencies = (nisar_gslc.FREQUENCY,)
    if iono_method == "split":
        no_b = without_frequency_b(products)
        if no_b:
            raise RuntimeError(f"No frequency B for the split-spectrum ionosphere estimate on: {' '.join(no_b)}")
        frequencies = (nisar_gslc.FREQUENCY, "B")
    cover = aoi_cover_by_frame(products, bbox)
    # the frame covering most of the AOI first: where frames overlap its pixels are kept
    frames = sorted(cover, key=lambda frame: (-cover[frame], frame))
    frame_dir = data_dir
    if len(frames) > 1:
        check_frames_mergeable(products, search.track)
        frame_dir = data_dir / FRAMES_DIR
        frame_dir.mkdir(exist_ok=True)
        print(f"The AOI spans frames {', '.join(map(str, frames))} of track {search.track}: merged per date")
    dates = sorted({nisar_gslc.gslc_date(Path(product.properties["fileName"])) for product in products})
    print(f"NISAR GSLC: {len(dates)} dates, frame {'+'.join(map(str, frames))}, {'whole frame' if whole_frame else 'AOI'}")
    if stack is not None:
        paths = [link_from_parent(product, frame_dir, stack) for product in products]
    elif whole_frame:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            paths = list(pool.map(lambda product: download_whole(product, frame_dir), products))
    else:
        # processes: h5py lets one thread at a time read, so threads would wait on each other's requests
        urls = [product.properties["url"] for product in products]
        with ProcessPoolExecutor(max_workers=parallel, mp_context=multiprocessing.get_context("spawn")) as pool:
            paths = list(pool.map(download_subset, urls, [frame_dir] * len(urls), [bbox] * len(urls), [frequencies] * len(urls)))
    if len(frames) > 1:
        by_date: dict[str, set[int]] = {}
        for path in paths:
            by_date.setdefault(nisar_gslc.gslc_date(path), set()).add(frame_of(path))
        partial_dates = [date for date, have in sorted(by_date.items()) if have != set(frames)]
        if partial_dates:
            print(f"Dates without all frames (part of the AOI empty): {' '.join(partial_dates)}")
        paths = merge_by_key(paths, nisar_gslc.gslc_date, partial(merge_gslcs, frequencies=frequencies), data_dir, bbox, frames, parallel)
    write_dolphin_inputs(paths, bbox, frequencies, as_tif=whole_frame, parallel=parallel)
    gslc_dates = sorted(nisar_gslc.gslc_date(path) for path in paths)
    print(f"GSLC dates: {' '.join(gslc_dates)}")

    if iono_method != "gunw":
        return
    gunw_dir = work_dir / GUNW_DIR
    gunw_dir.mkdir(exist_ok=True)
    pairs = gunw_products(bbox, search.start, search.end, search.track, frames, gslc_dates)
    unconnected = missing_gunw_links(gslc_dates, [gunw_pair_dates(product.properties["fileName"]) for product in pairs])
    if unconnected:
        raise RuntimeError(f"No GUNW pair connects these GSLC dates to {gslc_dates[0]}: {' '.join(unconnected)}. Use --iono-method split")
    print(f"NISAR GUNW: {len({gunw_pair_dates(product.properties['fileName']) for product in pairs})} pairs")
    gunw_frame_dir = gunw_dir / FRAMES_DIR if len(frames) > 1 else gunw_dir
    gunw_frame_dir.mkdir(exist_ok=True)
    if stack is not None:
        gunw_paths = [link_from_parent(product, gunw_frame_dir, stack) for product in pairs]
    else:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            gunw_paths = list(pool.map(lambda product: download_whole(product, gunw_frame_dir), pairs))
    if len(frames) > 1:
        merge_by_key(gunw_paths, lambda path: gunw_pair_dates(path.name), merge_gunws, gunw_dir, bbox, frames, parallel)


def main(iargs: list[str] | None = None) -> int:
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    work_dir = Path.cwd().resolve()
    if not (work_dir / inps.config).is_file():
        parser.error(f"sweets config not found: {inps.config}")
    message_rsmas.log(str(work_dir), os.path.basename(__file__) + " " + " ".join(iargs if iargs is not None else sys.argv[1:]))
    if inps.stack is not None and not inps.whole_frame:
        parser.error("--stack needs --whole-frame")
    stack = inps.stack.expanduser().resolve() if inps.stack is not None else None
    if stack is not None and stack == work_dir:
        parser.error("--stack PARENT is this project")
    try:
        if inps.gunw_check:
            return 0 if gunw_check(work_dir, inps.config, inps.frames) else 1
        download(work_dir, inps.config, inps.whole_frame, inps.iono_method, inps.parallel, inps.frames, stack)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
