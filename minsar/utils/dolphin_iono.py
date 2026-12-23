#!/usr/bin/env python3
"""Ionospheric corrections for a NISAR dolphin time series: one line-of-sight GeoTIFF per date.

Method gunw inverts the ionospherePhaseScreen layers of the NISAR GUNW products in interferograms/
(the ASF's split-spectrum estimate) to one screen per date with disp-nisar. Method split runs dolphin on
frequency B (5 MHz side band) of the GSLCs into DOLPHIN_DIR/freqB and estimates the ionosphere from the
frequency A and B time series with disp-nisar; it needs no GUNWs. Method parent warps the corrections of
--parent-dir (the --stack parent's whole-frame estimate) onto this time series' grid. The corrections are relative to the
first date and in the convention of the dolphin displacement (positive toward the satellite);
dolphin2he5.py --iono-dir subtracts them.
Runs in the sweets environment.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import shutil
import sys
from pathlib import Path

import h5py
import numpy as np
from scipy.interpolate import RegularGridInterpolator

from minsar.utils import nisar_download, nisar_gslc
from minsar.utils.isce3_dolphin_experiment import config_yaml_name

GUNW_GLOB = "NISAR_L2_*_GUNW_*.h5"
FREQ_B = "B"
FREQ_B_DIR = "freqB"
# disp-nisar's smoothing of the split-spectrum estimate, in pixels of the frequency A grid
SPLIT_SMOOTH_SIGMA = 5.0
# GUNW pairs across this change of the product version have a screen error that depends only on slant range
REPAIR_VERSIONS = ("P05023", "P05036")
REPAIR_FILE = Path(__file__).resolve().parents[1] / "defaults/nisar_iono_repair_P05023_P05036.txt"
REPAIR_HEIGHT = 300.0

EXAMPLES = """Examples:
  dolphin_iono.py dolphin --method gunw
  dolphin_iono.py $SCRATCHDIR/HawaiiKilaueaNisarA151/dolphin --method gunw --num-workers 8
  dolphin_iono.py dolphin --method gunw --exclude-date12 20261021_20261102
  dolphin_iono.py dolphin --method gunw --repair-date12 20261021_20261102
  dolphin_iono.py dolphin --method split
  dolphin_iono.py dolphin_fine --method parent --parent-dir $SCRATCHDIR/AppalachiaF20NisarA119/dolphin_coarse_ms15/iono_split
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dolphin_dir", metavar="DOLPHIN_DIR", type=Path, help="dolphin work directory with timeseries/")
    parser.add_argument("--method", required=True, choices=["gunw", "split", "parent"], help="gunw: phase screens of the NISAR GUNW products; split: split-spectrum from frequency A and B; parent: the corrections of --parent-dir")
    parser.add_argument("--parent-dir", type=Path, metavar="DIR", help="iono_gunw or iono_split directory of the --stack parent (with --method parent)")
    parser.add_argument("--exclude-date12", nargs="+", default=[], metavar="YYYYMMDD_YYYYMMDD", help="GUNW pairs whose phase screen is not used (with --method gunw); no ionosphere change across a pair that alone links its dates")
    parser.add_argument("--repair-date12", nargs="+", default=[], metavar="YYYYMMDD_YYYYMMDD", help="GUNW pairs from a P05023 to a P05036 image, whose phase screen is used with its error along slant range removed (with --method gunw)")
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


def gunw_dates(gunw: Path) -> tuple[str, str]:
    """Reference and secondary date of a GUNW file name."""
    times = re.findall(r"_(\d{8})T\d{6}", gunw.name)
    return times[0], times[2]


def split_excluded(pairs: list[Path], exclude_date12: list[str]) -> tuple[list[Path], list[Path]]:
    """The pairs to invert, and those among them to invert as zero: excluded pairs that alone link their dates."""
    excluded = [path for path in pairs if "_".join(gunw_dates(path)) in exclude_date12]
    used = [path for path in pairs if path not in excluded]
    zero = []
    for path in excluded:
        first, second = gunw_dates(path)
        if nisar_download.missing_gunw_links([first, second], [gunw_dates(other) for other in used]):
            used.append(path)
            zero.append(path)
    return sorted(used), zero


def screen_repair(gunw: Path) -> np.ndarray:
    """Phase to add to the ionosphere screen of a P05023 to P05036 pair, on the grid of the GUNW."""
    with h5py.File(gunw) as f:
        root = f["science/LSAR/GUNW/metadata"]
        inputs = root["processingInformation/inputs"]
        granules = [inputs[name][()].ravel()[0].decode() for name in ("l1ReferenceSlcGranules", "l1SecondarySlcGranules")]
        if not all(f"_{version}_" in granule for version, granule in zip(REPAIR_VERSIONS, granules)):
            raise ValueError(f"--repair-date12 is for pairs from {REPAIR_VERSIONS[0]} to {REPAIR_VERSIONS[1]}, not {' '.join(granules)}")
        grid = root["radarGrid"]
        level = int(np.abs(grid["heightAboveEllipsoid"][:] - REPAIR_HEIGHT).argmin())
        slant_range = grid["referenceSlantRange"][level] / 1000
        grid_x, grid_y = grid["xCoordinates"][:], grid["yCoordinates"][:]
        layers = f[f"science/LSAR/GUNW/grids/frequency{nisar_gslc.FREQUENCY}/unwrappedInterferogram/{nisar_gslc.POLARIZATION}"]
        x, y = layers["xCoordinates"][:], layers["yCoordinates"][:]
    interpolate = RegularGridInterpolator((grid_y[::-1], grid_x), slant_range[::-1], bounds_error=False, fill_value=None)
    ranges, phase = np.loadtxt(REPAIR_FILE, unpack=True)
    repair = np.empty((y.size, x.size), dtype=np.float32)
    for row, northing in enumerate(y):
        repair[row] = np.interp(interpolate(np.column_stack([np.full(x.size, northing), x])), ranges, phase)
    return repair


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


def gunw_corrections(dolphin_dir: Path, num_workers: int, exclude_date12: list[str], repair_date12: list[str]) -> Path:
    """Write DOLPHIN_DIR/iono_gunw/iono_correction_<date>.tif and iono.log."""
    _import_disp_nisar()
    from disp_nisar.ionosphere import gunw as disp_gunw

    dolphin_dir = dolphin_dir.resolve()
    dataset_dir = dolphin_dir.parent
    rasters = timeseries_rasters(dolphin_dir / "timeseries")
    reference_date = rasters[0].stem.split("_")[0]
    dates = {reference_date} | {path.stem.split("_")[1] for path in rasters}
    all_pairs = gunw_pairs(dataset_dir / "interferograms", dates)
    pairs, zero_pairs = split_excluded(all_pairs, exclude_date12)
    excluded = [date12 for date12 in ("_".join(gunw_dates(path)) for path in all_pairs) if date12 in exclude_date12]
    repairs = {path: screen_repair(path) for path in all_pairs if "_".join(gunw_dates(path)) in repair_date12}
    repaired = ["_".join(gunw_dates(path)) for path in repairs]
    unknown = sorted(set(exclude_date12 + repair_date12) - set(excluded + repaired))
    if unknown:
        print(f"Not a GUNW pair of this time series: {' '.join(unknown)}")
    gslcs = nisar_gslc.gslc_files(dataset_dir / "data")
    if not gslcs:
        raise FileNotFoundError(f"No {nisar_gslc.GSLC_GLOB} in {dataset_dir / 'data'}")

    out_dir = dolphin_dir / "iono_gunw"
    out_dir.mkdir(exist_ok=True)
    for stale in out_dir.glob("*.tif"):
        stale.unlink()
    read_screen = disp_gunw.read_ionosphere_from_gunw

    def read_adjusted(gunw_file, frequency="frequencyA", polarization="HH", row_slice=None):
        """disp-nisar has no option to leave out or repair a pair, and without the pair the chain would break."""
        screen = read_screen(gunw_file, frequency, polarization, row_slice)
        if screen is None:
            return None
        if Path(gunw_file) in zero_pairs:
            return screen * 0
        if Path(gunw_file) in repairs:
            return screen + repairs[Path(gunw_file)][row_slice if row_slice is not None else slice(None)]
        return screen

    disp_gunw.read_ionosphere_from_gunw = read_adjusted
    screens = disp_gunw.get_ionosphere_phase_screen(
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
    (out_dir / "iono.log").write_text(f"method: gunw\nreference_date: {reference_date}\ngunw_pairs: {len(all_pairs) - len(excluded)}\nexcluded_pairs: {' '.join(excluded) or 'none'}\nrepaired_pairs: {' '.join(repaired) or 'none'}\n")
    return out_dir


def _import_disp_nisar() -> None:
    disp_nisar_src = Path(os.environ["MINSAR_HOME"]) / "tools/disp-nisar/src"
    if not disp_nisar_src.is_dir():
        raise FileNotFoundError(f"Missing {disp_nisar_src}")
    sys.path.insert(0, str(disp_nisar_src))


def freq_b_looks(posting_a: tuple[float, float], posting_b: tuple[float, float], strides_a: tuple[int, int], half_window_a: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]]:
    """Strides (y, x) giving square frequency B pixels at least as large as the frequency A pixels, and a half-window of about the same size in m.

    Postings are (|dy|, dx) in m; frequency B is 40 m x 5 m, so its pixel is a multiple of 40 m.
    """
    pixel_a = strides_a[1] * posting_a[1]
    stride_x = max(1, math.ceil(pixel_a / posting_b[1] - 1e-9))
    pixel_b = stride_x * posting_b[1]
    stride_y = round(pixel_b / posting_b[0])
    if abs(stride_y * posting_b[0] - pixel_b) > 1e-6:
        raise ValueError(f"Frequency B posting {posting_b[0]:g} m (Y) x {posting_b[1]:g} m (X) gives no square {pixel_b:g} m pixel")
    half_y = max(1, round(half_window_a[0] * posting_a[0] / posting_b[0]))
    half_x = max(1, round(half_window_a[1] * posting_a[1] / posting_b[1]))
    return (stride_y, stride_x), (half_y, half_x)


def _postings(gslc: Path) -> tuple[tuple[float, float], tuple[float, float]]:
    import h5py

    with h5py.File(gslc, "r") as hf:
        grids = [nisar_gslc.grid_info(hf, frequency) for frequency in (nisar_gslc.FREQUENCY, FREQ_B)]
    return tuple((abs(grid["dy"]), abs(grid["dx"])) for grid in grids)


def run_freq_b_dolphin(dolphin_dir: Path, gslcs: list[Path]) -> Path:
    """Run dolphin (phase linking, unwrapping, time series) on the frequency B VRTs with the frequency A config; return its timeseries/."""
    from minsar.utils.dolphin_stage_run import load_displacement_workflow, with_hidden_argv
    from minsar.utils.nisar_gslc_files import stack_vrts

    config_a = dolphin_dir.parent / config_yaml_name(dolphin_dir.name)
    if not config_a.is_file():
        raise FileNotFoundError(f"Missing {config_a}")
    rasters_a = timeseries_rasters(dolphin_dir / "timeseries")
    first_a, last_a = rasters_a[0].stem.split("_")[0], max(path.stem.split("_")[1] for path in rasters_a)
    vrts_b = stack_vrts(dolphin_dir.parent / "data", FREQ_B, first_a, last_a)
    posting_a, posting_b = _postings(gslcs[0])
    work_b = dolphin_dir / FREQ_B_DIR
    if work_b.exists():
        shutil.rmtree(work_b)
    work_b.mkdir()

    def run() -> None:
        from dolphin.workflows.config import DisplacementWorkflow
        from dolphin.workflows.displacement import run as run_displacement

        cfg_a = load_displacement_workflow(config_a)
        strides_a = (cfg_a.output_options.strides.y, cfg_a.output_options.strides.x)
        half_window_a = (cfg_a.phase_linking.half_window.y, cfg_a.phase_linking.half_window.x)
        strides_b, half_window_b = freq_b_looks(posting_a, posting_b, strides_a, half_window_a)
        print(f"Frequency B: strides {strides_b[0]} {strides_b[1]} (pixel {strides_b[1] * posting_b[1]:g} m), half-window {half_window_b[0]} {half_window_b[1]}")
        values = cfg_a.model_dump(mode="json")
        values["cslc_file_list"] = [str(vrt) for vrt in vrts_b]
        values["work_directory"] = str(work_b)
        values["input_options"]["wavelength"] = nisar_gslc.wavelength(gslcs[0], FREQ_B)
        values["output_options"]["strides"] = {"y": strides_b[0], "x": strides_b[1]}
        values["phase_linking"]["half_window"] = {"y": half_window_b[0], "x": half_window_b[1]}
        values["unwrap_options"]["run_unwrap"] = True
        values["timeseries_options"]["run_inversion"] = True
        values["timeseries_options"]["run_velocity"] = False
        # frequency A's reference pixel is on another grid; the estimate re-references B to it geographically
        values["timeseries_options"]["reference_point"] = None
        cfg_b = DisplacementWorkflow(**values)
        cfg_b.to_yaml(work_b / "dolphin_config.yaml")
        run_displacement(cfg_b)

    with_hidden_argv(run)
    return work_b / "timeseries"


def fill_gaps(src: Path, dst: Path) -> None:
    """Copy src to dst with each pixel without estimate set to the nearest estimate.

    The estimate is empty where frequency A or B is masked, and at frequency A's reference pixel, which is 0
    and so taken as no data; the ionosphere is smooth, so the nearest value stands in for those pixels.
    """
    import numpy as np
    import rasterio
    from scipy.ndimage import distance_transform_edt

    with rasterio.open(src) as ds:
        data = ds.read(1)
        profile = ds.profile
    empty = ~np.isfinite(data)
    if empty.all():
        raise RuntimeError(f"No split-spectrum estimate in {src}")
    if empty.any():
        _, (rows, cols) = distance_transform_edt(empty, return_indices=True)
        data = data[rows, cols]
    with rasterio.open(dst, "w", **profile) as out:
        out.write(data, 1)


def split_corrections(dolphin_dir: Path) -> Path:
    """Write DOLPHIN_DIR/iono_split/iono_correction_<date>.tif and iono.log from frequency A and B time series."""
    _import_disp_nisar()
    from disp_nisar.ionosphere import get_center_frequencies, run_ionosphere_estimation

    dolphin_dir = dolphin_dir.resolve()
    rasters = timeseries_rasters(dolphin_dir / "timeseries")
    reference_date = rasters[0].stem.split("_")[0]
    gslcs = nisar_gslc.gslc_files(dolphin_dir.parent / "data")
    if not gslcs:
        raise FileNotFoundError(f"No {nisar_gslc.GSLC_GLOB} in {dolphin_dir.parent / 'data'}")
    ts_b = run_freq_b_dolphin(dolphin_dir, gslcs)

    out_dir = dolphin_dir / "iono_split"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir()
    f_a, f_b = get_center_frequencies(gslcs[0])
    results = run_ionosphere_estimation(
        ts_dir_A=dolphin_dir / "timeseries",
        ts_dir_B=ts_b,
        out_dir=out_dir,
        output_timeseries_paths=rasters,
        f_A=f_a,
        f_B=f_b,
        smooth_sigma=SPLIT_SMOOTH_SIGMA,
        apply_correction=False,
    )
    if len(results) != len(rasters):
        missing = sorted({path.stem for path in rasters} - {pair for pair, _, _ in results})
        raise RuntimeError(f"Split-spectrum ionosphere for {len(results)} of {len(rasters)} dates; no frequency B time series for: {' '.join(missing)}")
    for pair, iono_path, _ in results:
        fill_gaps(iono_path, out_dir / f"iono_correction_{pair.split('_')[1]}.tif")
        iono_path.unlink()
    for subdir in ("ionosphere", "iono_corrected", "non_dispersive"):
        if (out_dir / subdir).is_dir() and not any((out_dir / subdir).iterdir()):
            (out_dir / subdir).rmdir()
    (out_dir / "iono.log").write_text(
        f"method: split\nreference_date: {reference_date}\nfrequency_A_Hz: {f_a:.0f}\nfrequency_B_Hz: {f_b:.0f}\nsmooth_sigma_px: {SPLIT_SMOOTH_SIGMA:g}\n"
    )
    return out_dir


def parent_corrections(dolphin_dir: Path, parent_dir: Path) -> Path:
    """Write DOLPHIN_DIR/iono_parent/iono_correction_<date>.tif and iono.log: the corrections of parent_dir on this time series' grid.

    The parent's corrections are relative to its first date; a later first date here is subtracted from each date.
    """
    import numpy as np
    import rasterio
    from rasterio.warp import Resampling, reproject

    dolphin_dir = dolphin_dir.resolve()
    parent_dir = parent_dir.expanduser().resolve()
    log = parent_dir / "iono.log"
    if not log.is_file():
        raise FileNotFoundError(f"Missing {log}")
    # dolphin_he5_utils.read_correction_log needs mintpy, which the sweets environment lacks
    info = {key: value.strip() for key, _, value in (line.partition(":") for line in log.read_text().splitlines())}
    rasters = timeseries_rasters(dolphin_dir / "timeseries")
    reference_date = rasters[0].stem.split("_")[0]
    dates = [path.stem.split("_")[1] for path in rasters]
    parent_files = {date: parent_dir / f"iono_correction_{date}.tif" for date in [reference_date, *dates]}
    # the parent's own first date has no file: its correction is zero
    missing = sorted(date for date, path in parent_files.items() if not path.is_file() and date != info.get("reference_date"))
    if missing:
        raise FileNotFoundError(f"No ionosphere correction in {parent_dir} for: {' '.join(missing)}")

    with rasterio.open(rasters[0]) as grid:
        profile = grid.profile
        shape, transform, crs = (grid.height, grid.width), grid.transform, grid.crs
    profile.update(dtype="float32", count=1, nodata=np.nan, compress="deflate")

    def on_grid(date: str) -> np.ndarray:
        if not parent_files[date].is_file():
            return np.zeros(shape, dtype=np.float32)
        warped = np.full(shape, np.nan, dtype=np.float32)
        with rasterio.open(parent_files[date]) as src:
            reproject(rasterio.band(src, 1), warped, dst_transform=transform, dst_crs=crs, dst_nodata=np.nan, resampling=Resampling.bilinear)
        if not np.isfinite(warped).any():
            raise ValueError(f"{parent_files[date]} does not cover this time series")
        return warped

    out_dir = dolphin_dir / "iono_parent"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir()
    at_reference = on_grid(reference_date)
    for date in dates:
        with rasterio.open(out_dir / f"iono_correction_{date}.tif", "w", **profile) as out:
            out.write(on_grid(date) - at_reference, 1)
    (out_dir / "iono.log").write_text(f"method: {info.get('method', 'unknown')}\nreference_date: {reference_date}\nparent: {parent_dir}\n")
    return out_dir


def main(iargs: list[str] | None = None) -> int:
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    if (inps.method == "parent") != (inps.parent_dir is not None):
        parser.error("--method parent and --parent-dir go together")
    if (inps.exclude_date12 or inps.repair_date12) and inps.method != "gunw":
        parser.error("--exclude-date12 and --repair-date12 need --method gunw")
    both = sorted(set(inps.exclude_date12) & set(inps.repair_date12))
    if both:
        parser.error(f"in both --exclude-date12 and --repair-date12: {' '.join(both)}")
    wrong = [date12 for date12 in inps.exclude_date12 + inps.repair_date12 if not re.fullmatch(r"\d{8}_\d{8}", date12)]
    if wrong:
        parser.error(f"--exclude-date12 and --repair-date12 require YYYYMMDD_YYYYMMDD, got {' '.join(wrong)}")
    try:
        if inps.method == "parent":
            print(parent_corrections(inps.dolphin_dir, inps.parent_dir))
        elif inps.method == "split":
            print(split_corrections(inps.dolphin_dir))
        else:
            print(gunw_corrections(inps.dolphin_dir, inps.num_workers, inps.exclude_date12, inps.repair_date12))
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
