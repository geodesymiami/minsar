#!/usr/bin/env python3
"""Tropospheric corrections for a dolphin time series: one line-of-sight GeoTIFF per date.

The corrections are relative to the first date and in the convention of the dolphin
displacement (positive toward the satellite); dolphin2he5.py --tropo-dir subtracts them.
Method opera uses the OPERA L4 TROPO-ZENITH product (ECMWF HRES) through opera_utils.tropo.
Runs in the sweets environment (rioxarray), so it does not import the MintPy-based he5 helpers.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

OPERA_TROPO_COLLECTIONS = ["C3717139408-ASF", "C1273910987-ASF"]
OPERA_MODEL_INTERVAL = timedelta(hours=6)
TIME_FORMAT = "%Y%m%dT%H%M%S"

EXAMPLES = """Examples:
  dolphin_tropo.py dolphin --method opera
  dolphin_tropo.py dolphin_fine --method opera --num-workers 16
  dolphin_tropo.py $SCRATCHDIR/qqd2GalapagosSAFESenD128/dolphin_complete --method opera
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dolphin_dir", metavar="DOLPHIN_DIR", type=Path, help="dolphin work directory with timeseries/")
    parser.add_argument("--method", required=True, choices=["opera"], help="weather model product")
    parser.add_argument("--geometry-dir", type=Path, default=None, help="directory with height.tif, los_east.tif, los_north.tif (default: found from DOLPHIN_DIR)")
    parser.add_argument("--num-workers", type=int, default=8, help="parallel dates (default: %(default)s)")
    return parser


def timeseries_dates(ts_dir: Path) -> list[str]:
    """Dates (YYYYMMDD) of the time series, reference date first."""
    names = [p.stem for p in ts_dir.glob("*.tif")]
    single = sorted(n for n in names if re.fullmatch(r"\d{8}", n))
    if single:
        return single
    pairs = [n.split("_") for n in names if re.fullmatch(r"\d{8}_\d{8}", n)]
    if not pairs:
        raise FileNotFoundError(f"No time-series GeoTIFFs in {ts_dir}")
    dates = {d for pair in pairs for d in pair}
    return sorted(dates)


def acquisition_times(dataset_dir: Path, dates: list[str]) -> dict[str, datetime]:
    """UTC acquisition time per date: mean burst start of the GSLCs, else the SAFE file name."""
    import h5py

    times: dict[str, datetime] = {}
    missing = []
    for date in dates:
        starts = []
        for h5_path in sorted(dataset_dir.glob(f"gslcs/*/{date}/*.h5")):
            with h5py.File(h5_path, "r") as h5:
                text = h5["identification/zero_doppler_start_time"][()].decode()
            starts.append(datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S"))
        if not starts:
            for safe in sorted(dataset_dir.glob(f"data/S1*_{date}T*")):
                match = re.search(rf"_({date}T\d{{6}})_", safe.name)
                if match:
                    starts.append(datetime.strptime(match.group(1), TIME_FORMAT))
        if not starts:
            missing.append(date)
            continue
        mean_offset = sum(((s - starts[0]).total_seconds() for s in starts)) / len(starts)
        times[date] = (starts[0] + timedelta(seconds=mean_offset)).replace(microsecond=0)
    if missing:
        raise FileNotFoundError(f"No acquisition time (gslcs/*/DATE/*.h5 or data/S1*) in {dataset_dir} for: {' '.join(missing)}")
    return times


def write_incidence_angle(geometry_dir: Path, out_path: Path) -> Path:
    """Incidence angle of the line of sight from the vertical (degrees), from los_east/los_north.

    local_incidence_angle.tif is relative to the terrain slope and cannot project a zenith delay.
    """
    import rasterio

    with rasterio.open(geometry_dir / "los_east.tif") as src:
        east = src.read(1).astype(np.float64)
        profile = src.profile
    with rasterio.open(geometry_dir / "los_north.tif") as src:
        north = src.read(1).astype(np.float64)
    up = np.sqrt(np.clip(1.0 - east**2 - north**2, 0.0, 1.0))
    incidence = np.degrees(np.arccos(up)).astype(np.float32)
    incidence[(east == 0) & (north == 0)] = np.nan
    profile.update(dtype="float32", count=1, nodata=float("nan"), compress="deflate")
    with rasterio.open(out_path, "w", **profile) as dst:
        dst.write(incidence, 1)
    return out_path


def search_opera_tropo_urls(times: dict[str, datetime]) -> list[str]:
    """URLs of the OPERA TROPO files bracketing each acquisition (newest version per model time)."""
    import asf_search as asf

    by_model_time: dict[str, str] = {}
    for date, acq in sorted(times.items()):
        start = (acq - OPERA_MODEL_INTERVAL).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = (acq + OPERA_MODEL_INTERVAL).strftime("%Y-%m-%dT%H:%M:%SZ")
        results = asf.search(collections=OPERA_TROPO_COLLECTIONS, start=start, end=end, maxResults=50)
        for product in results:
            url = product.properties.get("url") or ""
            match = re.search(r"TROPO-ZENITH_(\d{8}T\d{6})Z_(\d{8}T\d{6})Z", url)
            if not match or not url.endswith(".nc"):
                continue
            model_time = match.group(1)
            if model_time not in by_model_time or url > by_model_time[model_time]:
                by_model_time[model_time] = url
    return [by_model_time[key] for key in sorted(by_model_time)]


def run_opera(times: dict[str, datetime], height_tif: Path, incidence_tif: Path, out_dir: Path, num_workers: int) -> list[str]:
    """Crop the OPERA TROPO cubes to the AOI at the acquisition times and write the LOS corrections."""
    from opera_utils.tropo import apply_tropo, crop_tropo

    urls = search_opera_tropo_urls(times)
    urls_file = out_dir / "opera_tropo_urls.txt"
    urls_file.write_text("\n".join(urls) + "\n")
    print(f"OPERA TROPO files: {len(urls)} ({urls_file})")

    cropped_dir = out_dir / "cropped"
    crop_tropo(urls_file, list(times.values()), file_bounds=height_tif, output_dir=cropped_dir, num_workers=num_workers)
    cropped = {date: cropped_dir / f"tropo_cropped_{acq.strftime(TIME_FORMAT)}.nc" for date, acq in times.items()}
    missing = [date for date, path in cropped.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"No OPERA TROPO data for: {' '.join(missing)}")

    apply_tropo(list(cropped.values()), dem_path=height_tif, incidence_angle_path=incidence_tif, output_dir=out_dir, subtract_first_date=True, num_workers=num_workers)
    return urls


def check_corrections(times: dict[str, datetime], out_dir: Path) -> None:
    """Every date after the first needs its correction file."""
    dates = sorted(times)
    missing = [d for d in dates[1:] if not (out_dir / f"tropo_correction_{times[d].strftime(TIME_FORMAT)}.tif").is_file()]
    if missing:
        raise FileNotFoundError(f"No correction written in {out_dir} for: {' '.join(missing)}")


def run(inps) -> Path:
    dolphin_dir = inps.dolphin_dir.expanduser().resolve()
    ts_dir = dolphin_dir / "timeseries"
    if not ts_dir.is_dir():
        raise FileNotFoundError(f"No timeseries/ directory in {dolphin_dir}")
    dataset_dir = dolphin_dir.parent
    candidates = [inps.geometry_dir] if inps.geometry_dir else [dolphin_dir / "geometry", dataset_dir / "geometry"]
    geometry_dir = next((c for c in candidates if c.is_dir()), None)
    if geometry_dir is None:
        raise FileNotFoundError(f"No geometry directory: {' '.join(str(c) for c in candidates)}")
    height_tif = Path(geometry_dir) / "height.tif"
    for name in ("height.tif", "los_east.tif", "los_north.tif"):
        if not (Path(geometry_dir) / name).is_file():
            raise FileNotFoundError(f"Missing {Path(geometry_dir) / name}")

    dates = timeseries_dates(ts_dir)
    times = acquisition_times(dataset_dir, dates)
    out_dir = dolphin_dir / f"tropo_{inps.method}"
    out_dir.mkdir(exist_ok=True)
    # The corrections depend on the first date; the cropped cubes do not.
    for stale in list(out_dir.glob("tropo_correction_*.tif")) + list(out_dir.glob("reference_tropo_correction_*.tif")):
        stale.unlink()
    print(f"Dates: {len(dates)} ({dates[0]} - {dates[-1]}), acquisition {times[dates[0]].strftime('%H:%M:%S')} UTC")
    print(f"Output: {out_dir}")

    incidence_tif = write_incidence_angle(Path(geometry_dir), out_dir / "incidence_angle.tif")
    model_files = run_opera(times, height_tif, incidence_tif, out_dir, inps.num_workers)
    check_corrections(times, out_dir)

    lines = [f"method: {inps.method}", "weather_model: HRES (OPERA L4 TROPO-ZENITH)", f"reference_date: {dates[0]}"]
    lines += [f"date: {d} {times[d].strftime(TIME_FORMAT)}" for d in dates]
    lines += [f"model_file: {Path(u).name}" for u in model_files]
    (out_dir / "tropo.log").write_text("\n".join(lines) + "\n")
    return out_dir


def main(iargs=None) -> int:
    inps = create_parser().parse_args(args=iargs)
    try:
        run(inps)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
