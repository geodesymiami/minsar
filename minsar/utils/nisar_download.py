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
from pathlib import Path

import numpy as np

from minsar.objects import message_rsmas
from minsar.utils import nisar_gslc

DESCRIPTION = "Download NISAR GSLCs into data/ (one per date), write the dolphin VRTs, and with --gunw the GUNW pairs into interferograms/."
EXAMPLE = """Examples:
  nisar_download.py --config sweets_config.yaml
  nisar_download.py --config sweets_config.yaml --extent frame
  nisar_download.py --config sweets_config.yaml --gunw
"""
GUNW_DIR = "interferograms"
REMOTE_BLOCK_SIZE = 4 * 1024 * 1024
REMOTE_CACHE_BLOCKS = 128
EARTHDATA_HOST = "urs.earthdata.nasa.gov"
RADAR_GRID_CUBES = ("incidenceAngle", "losUnitVectorX", "losUnitVectorY")
RADAR_GRID_MARGIN = 3
DEFAULT_PARALLEL = 32
# (seconds since the first failure, wait before the next try): 1 min for 2 h, 5 min until 6 h, 15 min until 2 days
RETRY_SCHEDULE = ((2 * 3600, 60), (6 * 3600, 300), (48 * 3600, 900))


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=Path("sweets_config.yaml"), help="sweets config YAML (default: sweets_config.yaml)")
    parser.add_argument("--extent", choices=("aoi", "frame"), default="aoi", help="download the AOI rows and columns only, or the whole frame (default: aoi)")
    parser.add_argument("--gunw", action="store_true", help="also download the GUNW pairs of these dates (ionosphere phase screens)")
    parser.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL, metavar="N", help=f"downloads at once (default: {DEFAULT_PARALLEL})")
    return parser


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


def search_products(level: str, bbox: tuple[float, float, float, float], start, end, track: int | None, frame: int | None) -> list:
    """One ASF product per date (GSLC) or date pair (GUNW) for the AOI, track and frame."""
    import asf_search as asf

    from minsar.src.minsar.cli.asf_search_args import _filter_results_by_frame, _keep_one_nisar_version

    west, south, east, north = bbox
    wkt = f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"
    results = with_retries(
        f"ASF search {level}",
        lambda: asf.search(
            dataset=asf.DATASET.NISAR,
            processingLevel=level,
            intersectsWith=wkt,
            start=f"{start:%Y-%m-%d}T00:00:00Z",
            end=f"{end:%Y-%m-%d}T23:59:59Z",
            relativeOrbit=track,
        ),
    )
    products = _keep_one_nisar_version(list(results))
    if frame is not None:
        products = _filter_results_by_frame(products, [int(frame)])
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


def _copy_subset(src, dst, bbox: tuple[float, float, float, float]) -> None:
    """Copy identification, metadata, the AOI part of three radarGrid cubes and the AOI window of frequency A / HH from an open GSLC."""
    _copy_tree(src[nisar_gslc.IDENTIFICATION], dst.require_group("/science/LSAR"), "identification")
    _copy_tree(src[nisar_gslc.METADATA], dst.require_group("/science/LSAR/GSLC"), "metadata", skip=("radarGrid",))
    group = nisar_gslc.frequency_group(src)
    grid = nisar_gslc.grid_info(src)
    rows, cols = nisar_gslc.aoi_window(grid, bbox)
    window = (grid["x"][cols.start], grid["x"][cols.stop - 1], grid["y"][rows.stop - 1], grid["y"][rows.start])
    _copy_radar_grid(src[f"{nisar_gslc.METADATA}/radarGrid"], dst[nisar_gslc.METADATA], window)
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
    dst.attrs["subset_rows"] = f"{rows.start}:{rows.stop}"
    dst.attrs["subset_cols"] = f"{cols.start}:{cols.stop}"


def download_subset(url: str, out_dir: Path, bbox: tuple[float, float, float, float]) -> Path:
    """Read the AOI window from the file at the ASF unless a readable GSLC (subset or whole) is there."""
    import netrc

    import aiohttp
    import fsspec
    import h5py

    path = out_dir / url.rsplit("/", 1)[-1]
    if path.is_file() and _opens(path, f"{nisar_gslc.GRIDS}/frequency{nisar_gslc.FREQUENCY}/{nisar_gslc.POLARIZATION}"):
        return path
    login = netrc.netrc().authenticators(EARTHDATA_HOST)
    if not login:
        raise RuntimeError(f"No {EARTHDATA_HOST} login in ~/.netrc")
    username, _, password = login
    partial = path.with_suffix(".h5.partial")

    def fetch() -> Path:
        # a new filesystem per try: fsspec caches instances, and a failed one keeps its broken session
        fs = fsspec.filesystem("https", skip_instance_cache=True, client_kwargs={"auth": aiohttp.BasicAuth(username, password)})
        with fs.open(url, "rb", block_size=REMOTE_BLOCK_SIZE, cache_type="blockcache", cache_options={"maxblocks": REMOTE_CACHE_BLOCKS}) as remote, h5py.File(remote, "r") as src, h5py.File(partial, "w") as dst:
            _copy_subset(src, dst, bbox)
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
    if dropped:
        dates = sorted(nisar_gslc.gslc_date(Path(product.properties["fileName"])) for product in dropped)
        print(f"No frequency A, left out: {' '.join(dates)}")
    return kept


def aoi_cover_by_frame(products: list, bbox: tuple[float, float, float, float]) -> dict[int, float]:
    """Part of the AOI (0-1) under the footprints of each frame."""
    from shapely.geometry import box, shape
    from shapely.ops import unary_union

    aoi = box(*bbox)
    footprints: dict[int, list] = {}
    for product in products:
        footprints.setdefault(int(product.properties["frameNumber"]), []).append(shape(product.geometry))
    return {frame: unary_union(geoms).intersection(aoi).area / aoi.area for frame, geoms in footprints.items()}


def download(work_dir: Path, config: Path, extent: str, gunw: bool, parallel: int) -> None:
    """Download GSLCs (and GUNWs), write the VRTs, and stop when a date or pair is missing."""
    from minsar.utils.sweets_import import hide_argv_from_pyre

    with hide_argv_from_pyre():
        from sweets.core import Workflow

    workflow = Workflow.from_yaml(work_dir / config)
    search = workflow.search
    bbox = tuple(workflow.bbox)
    data_dir = Path(search.out_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    products = search_products("GSLC", bbox, search.start, search.end, search.track, search.frame)
    if not products:
        raise RuntimeError(f"No NISAR GSLC at the ASF for track {search.track} frame {search.frame}, {search.start:%Y%m%d}-{search.end:%Y%m%d}")
    products = with_frequency_a(products, search.track)
    frames = sorted({int(product.properties["frameNumber"]) for product in products})
    if len(frames) > 1:
        cover = aoi_cover_by_frame(products, bbox)
        frames = [max(frames, key=lambda frame: cover[frame])]
        print(f"The AOI touches frames {', '.join(f'{frame} ({round(100 * cover[frame])}%)' for frame in sorted(cover))} of track {search.track}; using frame {frames[0]}")
        products = [product for product in products if int(product.properties["frameNumber"]) == frames[0]]
    print(f"NISAR GSLC: {len(products)} dates, frame {frames[0]}, --extent {extent}")
    if extent == "frame":
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            paths = list(pool.map(lambda product: download_whole(product, data_dir), products))
    else:
        # processes: h5py lets one thread at a time read, so threads would wait on each other's requests
        urls = [product.properties["url"] for product in products]
        with ProcessPoolExecutor(max_workers=parallel, mp_context=multiprocessing.get_context("spawn")) as pool:
            paths = list(pool.map(download_subset, urls, [data_dir] * len(urls), [bbox] * len(urls)))
    for path in paths:
        nisar_gslc.write_vrt(path, bbox)
    gslc_dates = sorted(nisar_gslc.gslc_date(path) for path in paths)
    print(f"GSLC dates: {' '.join(gslc_dates)}")

    if not gunw:
        return
    gunw_dir = work_dir / GUNW_DIR
    gunw_dir.mkdir(exist_ok=True)
    pairs = [
        product
        for product in search_products("GUNW", bbox, search.start, search.end, search.track, frames[0])
        if set(gunw_pair_dates(product.properties["fileName"])) <= set(gslc_dates)
    ]
    unconnected = missing_gunw_links(gslc_dates, [gunw_pair_dates(product.properties["fileName"]) for product in pairs])
    if unconnected:
        raise RuntimeError(f"No GUNW pair connects these GSLC dates to {gslc_dates[0]}: {' '.join(unconnected)}")
    print(f"NISAR GUNW: {len(pairs)} pairs")
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        list(pool.map(lambda product: download_whole(product, gunw_dir), pairs))


def main(iargs: list[str] | None = None) -> int:
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    work_dir = Path.cwd().resolve()
    if not (work_dir / inps.config).is_file():
        parser.error(f"sweets config not found: {inps.config}")
    message_rsmas.log(str(work_dir), os.path.basename(__file__) + " " + " ".join(iargs if iargs is not None else sys.argv[1:]))
    try:
        download(work_dir, inps.config, inps.extent, inps.gunw, inps.parallel)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
