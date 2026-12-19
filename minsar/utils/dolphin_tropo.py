#!/usr/bin/env python3
"""Tropospheric corrections for a dolphin time series: one line-of-sight GeoTIFF per date.

The corrections are relative to the first date and in the convention of the dolphin
displacement (positive toward the satellite); dolphin2he5.py --tropo-dir subtracts them.
Method opera uses the OPERA L4 TROPO-ZENITH product (ECMWF HRES). Method era5 computes the zenith
delay cubes from ERA5 with RAiDER (raider conda env). Both are put on the DEM and into the line of
sight by opera_utils.tropo.apply_tropo.
--missing says what happens to dates without model data: era5 fills OPERA gaps with ERA5, skip leaves
them uncorrected, stop raises. tropo.log lists era5_dates and uncorrected_dates for dolphin2he5.py.
Runs in the sweets environment (rioxarray), so it does not import the MintPy-based he5 helpers.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

OPERA_TROPO_COLLECTIONS = ["C3717139408-ASF", "C1273910987-ASF"]
OPERA_MODEL_INTERVAL = timedelta(hours=6)
TIME_FORMAT = "%Y%m%dT%H%M%S"
# RAiDER serves ERA5 only for dates older than 3 months; ERA5T is the preliminary release of the same reanalysis.
ERA5_LAG_DAYS = 95
HEIGHT_MAX = 10000.0
AOI_MARGIN_DEG = 0.3
MISSING_CHOICES = ("era5", "skip", "stop")
CROP_ATTEMPTS = 4
CROP_RETRY_WAIT_S = 120

EXAMPLES = """Examples:
  dolphin_tropo.py dolphin --method opera
  dolphin_tropo.py dolphin --method era5
  dolphin_tropo.py dolphin --method opera --missing skip
  dolphin_tropo.py dolphin_fine --method opera --num-workers 16
  dolphin_tropo.py $SCRATCHDIR/qqd2GalapagosSAFESenD128/dolphin_complete --method opera
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dolphin_dir", metavar="DOLPHIN_DIR", type=Path, help="dolphin work directory with timeseries/")
    parser.add_argument("--method", required=True, choices=["opera", "era5"], help="opera: OPERA TROPO (ECMWF HRES); era5: ERA5 through RAiDER")
    parser.add_argument("--missing", choices=MISSING_CHOICES, default=None, help="dates without model data: era5 (fill with ERA5, method opera), skip (no correction) or stop (default: era5 for opera, skip for era5)")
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
    """UTC acquisition time per date: mean burst start of the GSLCs, else the SAFE or NISAR GSLC file name."""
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
            for product in sorted(dataset_dir.glob(f"data/S1*_{date}T*")) + sorted(dataset_dir.glob(f"data/NISAR_L2_*_GSLC_*_{date}T*.h5"))[:1]:
                match = re.search(rf"_({date}T\d{{6}})_", product.name)
                if match:
                    starts.append(datetime.strptime(match.group(1), TIME_FORMAT))
        if not starts:
            missing.append(date)
            continue
        mean_offset = sum(((s - starts[0]).total_seconds() for s in starts)) / len(starts)
        times[date] = (starts[0] + timedelta(seconds=mean_offset)).replace(microsecond=0)
    if missing:
        raise FileNotFoundError(f"No acquisition time (gslcs/*/DATE/*.h5, data/S1* or data/NISAR_L2_*_GSLC_*) in {dataset_dir} for: {' '.join(missing)}")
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
    # the search also returns the file before the bracketing pair; keep only the files that are read
    needed = set()
    for acq in times.values():
        earlier = acq.replace(hour=acq.hour - acq.hour % 6, minute=0, second=0, microsecond=0)
        needed |= {earlier.strftime(TIME_FORMAT), (earlier + OPERA_MODEL_INTERVAL).strftime(TIME_FORMAT)}
    return [by_model_time[key] for key in sorted(by_model_time) if key in needed]


def crop_with_retries(urls_file: Path, acquisition_times: list[datetime], height_tif: Path, cropped_dir: Path, num_workers: int) -> None:
    """crop_tropo, tried again after a failure; cropped files already there are skipped.

    A server error at the ASF (e.g. 502 Bad Gateway) reaches here as "can't pickle CIMultiDictProxy": the worker cannot send the aiohttp error back.
    """
    from opera_utils.tropo import crop_tropo

    for attempt in range(1, CROP_ATTEMPTS + 1):
        try:
            crop_tropo(urls_file, acquisition_times, file_bounds=height_tif, output_dir=cropped_dir, num_workers=num_workers)
            return
        except Exception as exc:
            if attempt == CROP_ATTEMPTS:
                raise
            print(f"OPERA TROPO crop failed ({type(exc).__name__}: {exc}). Retry {attempt}/{CROP_ATTEMPTS - 1} in {CROP_RETRY_WAIT_S // 60} min", file=sys.stderr, flush=True)
            time.sleep(CROP_RETRY_WAIT_S)


def run_opera(times: dict[str, datetime], height_tif: Path, incidence_tif: Path, out_dir: Path, num_workers: int, missing: str) -> tuple[list[str], list[str], list[str]]:
    """Crop the OPERA TROPO cubes to the AOI at the acquisition times and write the LOS corrections.

    Returns the model files, the dates filled with ERA5 and the dates without model data.
    """
    from opera_utils.tropo import crop_tropo

    urls = search_opera_tropo_urls(times)
    urls_file = out_dir / "opera_tropo_urls.txt"
    urls_file.write_text("\n".join(urls) + "\n")
    print(f"OPERA TROPO files: {len(urls)} ({urls_file})")

    cropped_dir = out_dir / "cropped"
    if urls:
        crop_with_retries(urls_file, list(times.values()), height_tif, cropped_dir, num_workers)
    cropped = {date: cropped_dir / f"tropo_cropped_{acq.strftime(TIME_FORMAT)}.nc" for date, acq in times.items()}
    absent = [date for date, path in cropped.items() if not path.is_file()]
    model_files, era5_dates = list(urls), []
    if absent:
        if missing == "stop":
            raise FileNotFoundError(f"No OPERA TROPO data for: {' '.join(absent)}")
        print(f"No OPERA TROPO data for: {' '.join(absent)}")
    if absent and missing == "era5":
        # own directory: an ERA5 fill must not pass for an OPERA crop on a later run
        era5_dir = out_dir / "cropped_era5"
        cubes = raider_cubes({date: times[date] for date in absent}, height_tif, out_dir, num_workers)
        for date, cube in cubes.items():
            cropped[date] = write_cropped_from_raider(cube, era5_dir / f"tropo_cropped_{times[date].strftime(TIME_FORMAT)}.nc")
            model_files.append(cube.name)
        era5_dates = sorted(cubes)
        if era5_dates:
            print(f"ERA5 for: {' '.join(era5_dates)}")
    available = {d: p for d, p in cropped.items() if p.is_file()}
    apply_corrections(available, min(times), height_tif, incidence_tif, out_dir, num_workers)
    return model_files, era5_dates, [d for d in sorted(times) if d not in available]


def raider_bin_dir() -> Path:
    """bin of the raider conda env ($RAIDER_ENV or $MINSAR_HOME/tools/miniforge3/envs/raider)."""
    prefix = os.environ.get("RAIDER_ENV") or str(Path(os.environ["MINSAR_HOME"]) / "tools/miniforge3/envs/raider")
    bin_dir = Path(prefix) / "bin"
    if not (bin_dir / "calcDelays.py").is_file():
        raise FileNotFoundError(f"Missing {bin_dir / 'calcDelays.py'} (run setup/install_raider_env.bash)")
    return bin_dir


def era5_model_name(acq: datetime) -> str:
    return "ERA5" if acq < datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=ERA5_LAG_DAYS) else "ERA5T"


def run_raider_date(date: str, acq: datetime, snwe: tuple[float, float, float, float], work_dir: Path, weather_dir: Path) -> Path:
    """Zenith delay cube of one date from RAiDER; returns the cube NetCDF."""
    model = era5_model_name(acq)
    date_dir = work_dir / date
    date_dir.mkdir(parents=True, exist_ok=True)
    cube = date_dir / f"{model}_tropo_{acq.strftime(TIME_FORMAT)}_ztd.nc"
    if cube.is_file():
        return cube
    config = date_dir / "raider.yaml"
    config.write_text(
        f"weather_model: {model}\nlook_dir: right\n"
        f"date_group:\n  date_list: [{date}]\n"
        f"time_group:\n  time: \"{acq.strftime('%H:%M:%S')}\"\n  interpolate_time: center_time\n"
        f"aoi_group:\n  bounding_box: {snwe[0]:.4f} {snwe[1]:.4f} {snwe[2]:.4f} {snwe[3]:.4f}\n"
        f"runtime_group:\n  output_directory: {date_dir}\n  weather_model_directory: {weather_dir}\n"
    )
    bin_dir = raider_bin_dir()
    # the sweets GDAL/PROJ paths of this process do not fit the raider env
    env = {k: v for k, v in os.environ.items() if k not in ("GDAL_DRIVER_PATH", "GDAL_DATA", "PROJ_LIB", "PROJ_DATA", "PYTHONPATH")}
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    with open(date_dir / "raider.log", "w") as log:
        subprocess.run([str(bin_dir / "calcDelays.py"), str(config)], cwd=date_dir, env=env, stdout=log, stderr=subprocess.STDOUT, check=False)
    if not cube.is_file():
        raise FileNotFoundError(f"RAiDER wrote no {model} cube for {date} (see {date_dir / 'raider.log'})")
    return cube


def raider_cubes(times: dict[str, datetime], height_tif: Path, out_dir: Path, num_workers: int) -> dict[str, Path]:
    """RAiDER ERA5 zenith delay cubes of the dates RAiDER can deliver; a failed date is printed and left out."""
    import rasterio
    from rasterio.warp import transform_bounds

    with rasterio.open(height_tif) as src:
        west, south, east, north = transform_bounds(src.crs, "epsg:4326", *src.bounds)
    snwe = (south - AOI_MARGIN_DEG, north + AOI_MARGIN_DEG, west - AOI_MARGIN_DEG, east + AOI_MARGIN_DEG)
    weather_dir = Path(os.environ["WEATHER_DIR"]) / "RAiDER" if os.environ.get("WEATHER_DIR") else out_dir / "weather"
    weather_dir.mkdir(parents=True, exist_ok=True)
    print(f"RAiDER weather model files: {weather_dir}")

    # CDS limits the requests of one user that run at once
    with ThreadPoolExecutor(max_workers=max(1, min(num_workers, 4))) as pool:
        futures = {date: pool.submit(run_raider_date, date, times[date], snwe, out_dir / "raider", weather_dir) for date in sorted(times)}
    cubes = {}
    for date, future in futures.items():
        if future.exception():
            print(f"{future.exception()}")
        else:
            cubes[date] = future.result()
    return cubes


def write_cropped_from_raider(cube: Path, path: Path) -> Path:
    """RAiDER cube as a cropped TROPO NetCDF (total_delay on height, latitude, longitude) for apply_tropo."""
    import xarray as xr

    path.parent.mkdir(parents=True, exist_ok=True)
    with xr.open_dataset(cube) as ds:
        total = (ds.wet + ds.hydro).sel(z=slice(None, HEIGHT_MAX)).astype("float32")
        total = total.rename(z="height", y="latitude", x="longitude").rename("total_delay")
        total.to_dataset().to_netcdf(path, engine="h5netcdf")
    return path


def run_era5(times: dict[str, datetime], height_tif: Path, incidence_tif: Path, out_dir: Path, num_workers: int, missing: str) -> tuple[list[str], list[str]]:
    """ERA5 zenith delay cubes from RAiDER at the acquisition times, then the LOS corrections.

    Returns the model files and the dates without model data.
    """
    cubes = raider_cubes(times, height_tif, out_dir, num_workers)
    absent = [date for date in sorted(times) if date not in cubes]
    if absent and missing == "stop":
        raise FileNotFoundError(f"No ERA5 data for: {' '.join(absent)}")
    cropped_dir = out_dir / "cropped"
    cropped = {date: write_cropped_from_raider(cube, cropped_dir / f"tropo_cropped_{times[date].strftime(TIME_FORMAT)}.nc") for date, cube in cubes.items()}
    apply_corrections(cropped, min(times), height_tif, incidence_tif, out_dir, num_workers)
    return [cubes[date].name for date in sorted(cubes)], absent


def apply_corrections(cropped: dict[str, Path], reference_date: str, height_tif: Path, incidence_tif: Path, out_dir: Path, num_workers: int) -> None:
    """LOS corrections relative to the reference date; without its model data, relative to the mean of the other dates.

    The mean leaves only the reference date's own delay in the time series, not its stratified part.
    """
    from opera_utils.tropo import apply_tropo

    if not cropped:
        return
    paths = [cropped[date] for date in sorted(cropped)]
    if reference_date in cropped:
        apply_tropo(paths, dem_path=height_tif, incidence_angle_path=incidence_tif, output_dir=out_dir, subtract_first_date=True, num_workers=num_workers)
        return
    apply_tropo(paths, dem_path=height_tif, incidence_angle_path=incidence_tif, output_dir=out_dir, subtract_first_date=False, num_workers=num_workers)
    subtract_mean_delay(sorted(out_dir.glob("tropo_correction_*.tif")))


def subtract_mean_delay(files: list[Path]) -> None:
    """Subtract the mean of the LOS delays from each file, in place."""
    import rasterio

    if not files:
        return
    total, count = None, None
    for path in files:
        with rasterio.open(path) as src:
            delay = src.read(1).astype(np.float64)
        valid = np.isfinite(delay)
        total = np.where(valid, delay, 0.0) if total is None else total + np.where(valid, delay, 0.0)
        count = valid.astype(np.int32) if count is None else count + valid
    mean = np.where(count > 0, total / np.maximum(count, 1), np.nan)
    for path in files:
        with rasterio.open(path, "r+") as dst:
            dst.write((dst.read(1) - mean).astype(np.float32), 1)


def check_corrections(times: dict[str, datetime], out_dir: Path, uncorrected: list[str]) -> None:
    """Every date after the first, other than the uncorrected ones, needs its correction file."""
    dates = sorted(times)
    missing = [d for d in dates[1:] if d not in uncorrected and not (out_dir / f"tropo_correction_{times[d].strftime(TIME_FORMAT)}.tif").is_file()]
    if missing:
        raise FileNotFoundError(f"No correction written in {out_dir} for: {' '.join(missing)}")


def missing_policy(method: str, missing: str | None) -> str:
    """--missing default per method; era5 only fills OPERA gaps."""
    if missing is None:
        return "era5" if method == "opera" else "skip"
    if missing == "era5" and method != "opera":
        raise ValueError("--missing era5 is for --method opera")
    return missing


def run(inps) -> Path:
    missing = missing_policy(inps.method, inps.missing)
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
    era5_dates: list[str] = []
    if inps.method == "opera":
        model_files, era5_dates, uncorrected = run_opera(times, height_tif, incidence_tif, out_dir, inps.num_workers, missing)
        weather_model = "HRES (OPERA L4 TROPO-ZENITH)"
    else:
        model_files, uncorrected = run_era5(times, height_tif, incidence_tif, out_dir, inps.num_workers, missing)
        weather_model = "ERA5 (RAiDER)"
    check_corrections(times, out_dir, uncorrected)
    if uncorrected:
        print(f"No tropospheric correction for: {' '.join(uncorrected)}")

    lines = [f"method: {inps.method}", f"weather_model: {weather_model}", f"reference_date: {dates[0]}"]
    lines += [f"era5_dates: {' '.join(era5_dates)}", f"uncorrected_dates: {' '.join(uncorrected)}"]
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
