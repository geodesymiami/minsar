#!/usr/bin/env python3
"""Convert Dolphin/sweets or OPERA DISP stack to MintPy HDF-EOS5 (.he5).

Writes the same HDFEOS tree as MintPy/MiaplPy ``save_hdfeos5.py`` so
``view.py`` and ``ingest_insarmaps.bash`` work. Projected rasters are
resampled onto a regular lat/lon grid so MintPy's Y_FIRST/X_STEP geocoding
matches the pixels. Default mask matches OPERA DISP-S1 recommended_mask
(TC 0.6 / similarity 0.4) and drops pixels that are 0.0 on every date
(Dolphin unwrap nodata).

``--reverse`` converts an HDF-EOS5 file back to an opera-utils ``*-stack.nc``.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np

try:
    from minsar.utils.dolphin_presets import METHOD_STRING_HELP, OPERA_DISP_METHOD_STRING, normalize_method_string
    from minsar.utils.dolphin_he5_utils import (
        DOLPHIN2HE5_EXAMPLES,
        DERAMP_CHOICES,
        add_mask_arguments,
        apply_mask_suffix,
        build_mask,
        build_metadata,
        collect_timeseries,
        create_hdfeos_output,
        detect_input_kind,
        find_opera_stack_nc,
        he5_output_filename,
        latlon_grids,
        load_opera_stack,
        load_quality_layers,
        mask_filename_suffix,
        read_reference_point,
        refresh_geo_metadata,
        regrid_to_geographic,
        resolve_mask_thresholds,
        resolve_required_files,
        remove_ramp,
        resolve_run_paths,
        same_shape,
        stack_nc_output_path,
        subtract_corrections,
        read_correction_log,
        write_opera_stack_nc,
    )
except ImportError:
    from dolphin_presets import METHOD_STRING_HELP, OPERA_DISP_METHOD_STRING, normalize_method_string
    from dolphin_he5_utils import (
        DOLPHIN2HE5_EXAMPLES,
        DERAMP_CHOICES,
        add_mask_arguments,
        apply_mask_suffix,
        build_mask,
        build_metadata,
        collect_timeseries,
        create_hdfeos_output,
        detect_input_kind,
        find_opera_stack_nc,
        he5_output_filename,
        latlon_grids,
        load_opera_stack,
        load_quality_layers,
        mask_filename_suffix,
        read_reference_point,
        refresh_geo_metadata,
        regrid_to_geographic,
        resolve_mask_thresholds,
        resolve_required_files,
        remove_ramp,
        resolve_run_paths,
        same_shape,
        stack_nc_output_path,
        subtract_corrections,
        read_correction_log,
        write_opera_stack_nc,
    )

DESCRIPTION = (
    "Convert Dolphin GeoTIFF or OPERA DISP *-stack.nc into HDF-EOS5 "
    "(default -m recommended). Projected rasters are resampled to a regular "
    "lat/lon grid. --reverse writes *-stack.nc from a .he5"
)


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=DESCRIPTION,
        formatter_class=argparse.RawTextHelpFormatter,
        epilog=DOLPHIN2HE5_EXAMPLES,
    )
    parser.add_argument(
        "input_path",
        help="dolphin dir, OPERA run dir, *-stack.nc, or .he5 with --reverse",
    )
    parser.add_argument(
        "--reverse",
        action="store_true",
        help="Convert .he5 to opera-utils *-stack.nc (mask options are ignored)",
    )
    parser.add_argument(
        "-o",
        "--output",
        dest="outfile",
        default=None,
        help="Output .he5, or *-stack.nc with --reverse (default: next to the input)",
    )
    parser.add_argument(
        "--no-update",
        dest="update",
        action="store_false",
        default=True,
        help="Use real last date in filename (default: DATE2=XXXXXXXX if within 31 days)",
    )
    parser.add_argument(
        "--method-string",
        type=normalize_method_string,
        default=None,
        metavar="LABEL",
        help=METHOD_STRING_HELP,
    )
    parser.add_argument("--tropo-dir", type=Path, default=None, metavar="DIR", help="subtract the corrections of dolphin_tropo.py in DIR (dolphin input only)")
    parser.add_argument("--iono-dir", type=Path, default=None, metavar="DIR", help="subtract the corrections of dolphin_iono.py in DIR (dolphin input only)")
    parser.add_argument("--start-date", metavar="YYYYMMDD", default=None, help="leave out earlier dates; the time series is re-referenced to the first date kept (dolphin input only)")
    parser.add_argument("--end-date", metavar="YYYYMMDD", default=None, help="leave out later dates (dolphin input only)")
    parser.add_argument("--deramp", choices=DERAMP_CHOICES, default="no", help="remove a ramp fitted over the mask from each date (dolphin input only, default: %(default)s)")
    parser.add_argument(
        "--watermask",
        default=None,
        metavar="PATH",
        help="Water mask GeoTIFF or NetCDF water_mask (default: auto for dolphin; water_mask from input stack for opera)",
    )
    add_mask_arguments(parser)
    return parser


def _print_dolphin_files(files: dict):
    temp_paths = files["temporal_coherence"]
    temp_label = str(temp_paths[0]) if len(temp_paths) == 1 else f"{len(temp_paths)} interferogram files"
    print(f"Timeseries:         {len(files['timeseries'])} GeoTIFFs")
    print(f"Temporal coherence: {temp_label}")
    print(f"Watermask:          {files['watermask']}")
    print(f"Conncomp:           {files['conncomp']}")
    print(f"Height:             {files['height']}")
    print(f"Incidence:          {files['incidence']}")
    print(f"LOS east/north:     {files['los_east']}")
    print(f"                    {files['los_north']}")
    if files.get("shadow"):
        print(f"Shadow mask:        {files['shadow']}")
    if files.get("similarity"):
        print(f"Phase similarity:   {files['similarity'][0]}")
    if files.get("avg_spatial"):
        print(f"Avg spatial coh:    {len(files['avg_spatial'])} interferogram files")
    if files.get("reference_point"):
        print(f"Reference point:    {files['reference_point']}")
    else:
        print("Reference point:    (none; using fallback pixel)")


def _pick_ref(shape, mask, quality, ts_dir=None, stack=None):
    """Pick REF_Y/REF_X: prefer reference_point.txt when it is finite and in mask."""

    def _best_from_mask() -> tuple[int, int]:
        temp_coh = quality.get("temporal_coherence")
        if temp_coh is not None:
            valid = np.where(mask & np.isfinite(temp_coh), temp_coh, -np.inf)
            if np.isfinite(valid).any() and np.nanmax(valid) > -np.inf:
                return np.unravel_index(int(np.argmax(valid)), shape)
        ys, xs = np.where(mask)
        if len(ys):
            return int(ys[len(ys) // 2]), int(xs[len(xs) // 2])
        return shape[0] // 2, shape[1] // 2

    def _is_ok(row: int, col: int) -> bool:
        if not (0 <= row < shape[0] and 0 <= col < shape[1]):
            return False
        if mask is not None and not bool(mask[row, col]):
            return False
        if stack is not None:
            pix = np.asarray(stack[:, row, col])
            if not np.isfinite(pix).all() or np.all(pix == 0):
                return False
        return True

    if ts_dir is not None:
        ref = read_reference_point(ts_dir, shape)
        if ref is not None:
            if _is_ok(*ref):
                print(f"Reference point from reference_point.txt: row={ref[0]} col={ref[1]}")
                return ref
            print(
                f"Warning: reference_point.txt ({ref[0]},{ref[1]}) is masked or non-finite; "
                "picking a valid pixel from the mask"
            )
    ref_y, ref_x = _best_from_mask()
    print(f"Using REF_Y={ref_y} REF_X={ref_x}")
    return ref_y, ref_x


def _until(stack: np.ndarray, date_list, end_date: str):
    """Dates up to end_date."""
    keep = np.array([str(d) <= end_date for d in date_list])
    if keep.sum() < 2:
        raise ValueError(f"Fewer than two dates up to --end-date {end_date}")
    return stack[keep], date_list[keep]


def _from(stack: np.ndarray, date_list, start_date: str):
    """Dates from start_date on, relative to the first of them; zero (dolphin nodata) stays zero."""
    keep = np.array([str(d) >= start_date for d in date_list])
    if keep.sum() < 2:
        raise ValueError(f"Fewer than two dates from --start-date {start_date}")
    first = int(np.argmax(keep))
    if first == 0:
        return stack, date_list
    reference = stack[first].copy()
    kept = stack[keep] - reference
    kept[:, reference == 0] = 0
    kept[stack[keep] == 0] = 0
    return kept, date_list[keep]


def run_dolphin(inps, vmin, vmin_sim, suffix: str) -> Path:
    dataset_dir, dolphin_dir, ts_dir = resolve_run_paths(Path(inps.input_path))
    watermask_path = Path(inps.watermask).expanduser() if inps.watermask else None
    print(f"Kind:       dolphin")
    print(f"Dataset:    {dataset_dir}")
    print(f"Dolphin:    {dolphin_dir}")
    print(f"Timeseries: {ts_dir}")

    files = resolve_required_files(
        dataset_dir, dolphin_dir, ts_dir, watermask_path=watermask_path
    )
    _print_dolphin_files(files)

    stack, date_list, grid = collect_timeseries(ts_dir)
    if inps.end_date:
        stack, date_list = _until(stack, date_list, inps.end_date)
    shape = (int(grid["LENGTH"]), int(grid["WIDTH"]))
    quality = load_quality_layers(dataset_dir, dolphin_dir, ts_dir, shape, files=files)
    mask = build_mask(shape, stack, quality, source=inps.mask_source, vmin=vmin, vmin_sim=vmin_sim)
    print(f"Mask:       -m {inps.mask_source} --vmin {vmin}" + (f" --vmin-sim {vmin_sim}" if vmin_sim is not None else ""))

    latitude, longitude = latlon_grids(grid)
    ref_y, ref_x = _pick_ref(shape, mask, quality, ts_dir=ts_dir, stack=stack)
    tropo_method, weather_model, era5_dates, uncorrected_dates = "no", None, [], []
    if inps.tropo_dir:
        tropo_dir = Path(inps.tropo_dir).expanduser().resolve()
        tropo_ref = read_reference_point(ts_dir, shape) or (ref_y, ref_x)
        stack, uncorrected = subtract_corrections(stack, date_list, tropo_dir, tropo_ref, "tropo")
        mask = mask & ~uncorrected
        tropo_info = read_correction_log(tropo_dir, "tropo")
        tropo_method, weather_model = tropo_info.get("method", "unknown"), tropo_info.get("weather_model")
        era5_dates, uncorrected_dates = tropo_info.get("era5_dates", "").split(), tropo_info.get("uncorrected_dates", "").split()
        if era5_dates:
            weather_model = f"{weather_model}; ERA5 (RAiDER) for {len(era5_dates)} dates"
        print(f"Tropo:      {tropo_method} ({weather_model}) from {tropo_dir}, referenced at row={tropo_ref[0]} col={tropo_ref[1]}, {int(uncorrected.sum())} pixels without correction masked")
        if era5_dates:
            print(f"Tropo ERA5: {' '.join(era5_dates)}")
        if uncorrected_dates:
            print(f"Tropo none: {' '.join(uncorrected_dates)}")
    iono_method = "no"
    if inps.iono_dir:
        iono_dir = Path(inps.iono_dir).expanduser().resolve()
        iono_ref = read_reference_point(ts_dir, shape) or (ref_y, ref_x)
        stack, uncorrected = subtract_corrections(stack, date_list, iono_dir, iono_ref, "iono")
        mask = mask & ~uncorrected
        iono_method = read_correction_log(iono_dir, "iono").get("method", "unknown")
        print(f"Iono:       {iono_method} from {iono_dir}, referenced at row={iono_ref[0]} col={iono_ref[1]}, {int(uncorrected.sum())} pixels without correction masked")
    if inps.start_date:
        stack, date_list = _from(stack, date_list, inps.start_date)
    kept = {str(d) for d in date_list}
    era5_dates = [d for d in era5_dates if d in kept]
    uncorrected_dates = [d for d in uncorrected_dates if d in kept]
    if inps.start_date or inps.end_date:
        print(f"Dates:      {len(date_list)} ({date_list[0]} - {date_list[-1]})")
    stack = remove_ramp(stack, mask, (ref_y, ref_x), inps.deramp)
    print(f"Deramp:     {inps.deramp}")
    method_name = inps.method_string or "dolphin"
    print(f"HE5 name:   {method_name}")
    metadata = build_metadata(
        dataset_dir,
        dolphin_dir,
        ts_dir,
        date_list,
        latitude,
        longitude,
        ref_y,
        ref_x,
        processor="dolphin",
        post_processing_method=method_name,
    )
    metadata["mintpy.troposphericDelay.method"] = tropo_method
    metadata["mintpy.ionosphericDelay.method"] = iono_method
    metadata["mintpy.deramp"] = inps.deramp
    if weather_model:
        metadata["mintpy.troposphericDelay.weatherModel"] = weather_model
    if era5_dates:
        metadata["mintpy.troposphericDelay.era5Dates"] = ",".join(era5_dates)
    if uncorrected_dates:
        metadata["mintpy.troposphericDelay.uncorrectedDates"] = ",".join(uncorrected_dates)
    # Write .he5 next to the GeoTIFF timeseries inputs (dolphin/timeseries/).
    return _write_he5(
        inps, ts_dir, stack, date_list, grid, quality, mask, latitude, longitude, metadata, suffix, vmin, vmin_sim, bperp=None
    )


def run_opera(inps, vmin, vmin_sim, suffix: str) -> Path:
    input_path = Path(inps.input_path).expanduser().resolve()
    stack_nc = find_opera_stack_nc(input_path)
    run_dir = stack_nc.parent if stack_nc.parent.is_dir() else input_path
    watermask_path = Path(inps.watermask).expanduser() if inps.watermask else None
    print(f"Kind:       opera-disp")
    print(f"Run dir:    {run_dir}")
    print(f"Stack NC:   {stack_nc}")

    stack, date_list, grid, quality, bperp = load_opera_stack(
        stack_nc, run_dir, watermask_path=watermask_path
    )
    shape = (int(grid["LENGTH"]), int(grid["WIDTH"]))
    print(f"Timeseries: {stack.shape[0]} dates, {shape[0]}x{shape[1]}")
    print(f"Temp coh:   average_temporal_coherence / mean(temporal_coherence)")
    print(f"Similarity: nanmean(phase_similarity)")
    if quality.get("watermask") is not None:
        wm_label = watermask_path if watermask_path is not None else stack_nc
        print(f"Watermask:          {wm_label}")
    else:
        print(f"Watermask:          (none)")
    if quality.get("recommended_density") is not None:
        print(f"Rec dens:   from recommended_mask (for -m recommendedDensity)")
    if quality.get("persistent_scatterer_density") is not None:
        print(f"PS dens:    from persistent_scatterer_mask (for -m psDensity)")
    mask = build_mask(shape, stack, quality, source=inps.mask_source, vmin=vmin, vmin_sim=vmin_sim)
    print(f"Mask:       -m {inps.mask_source} --vmin {vmin}" + (f" --vmin-sim {vmin_sim}" if vmin_sim is not None else ""))

    latitude, longitude = latlon_grids(grid)
    ref_y, ref_x = _pick_ref(shape, mask, quality, stack=stack)
    method_name = inps.method_string or OPERA_DISP_METHOD_STRING
    print(f"HE5 name:   {method_name}")
    metadata = build_metadata(
        run_dir,
        run_dir,
        run_dir,
        date_list,
        latitude,
        longitude,
        ref_y,
        ref_x,
        processor="opera-disp",
        post_processing_method=method_name,
        require_orbit=False,
    )
    out_dir = run_dir
    return _write_he5(
        inps, out_dir, stack, date_list, grid, quality, mask, latitude, longitude, metadata, suffix, vmin, vmin_sim, bperp=bperp
    )


def _write_he5(inps, out_dir, stack, date_list, grid, quality, mask, latitude, longitude, metadata, suffix, vmin, vmin_sim, bperp):
    ref_y = int(float(metadata["REF_Y"]))
    ref_x = int(float(metadata["REF_X"]))
    stack, mask, quality, latitude, longitude, grid, ref_y, ref_x = regrid_to_geographic(
        stack, mask, quality, latitude, longitude, grid, ref_y, ref_x
    )
    refresh_geo_metadata(metadata, latitude, longitude, ref_y, ref_x)
    shape = (int(grid["LENGTH"]), int(grid["WIDTH"]))
    if inps.outfile:
        out_path = Path(inps.outfile).expanduser().resolve()
        if out_path.suffix.lower() != ".he5":
            out_path = out_path.with_suffix(".he5")
        out_path = apply_mask_suffix(out_path, suffix)
    else:
        out_name = he5_output_filename(
            metadata, update_mode=inps.update, subset_mode=True, suffix=suffix
        )
        out_path = Path(out_dir) / out_name
    out_path.parent.mkdir(parents=True, exist_ok=True)
    metadata["FILE_PATH"] = str(out_path)

    create_hdfeos_output(
        ts_data=stack,
        mask=mask,
        latitude=latitude,
        longitude=longitude,
        date_list=date_list,
        output_path=str(out_path),
        temporal_coherence=quality.get("temporal_coherence"),
        height=quality.get("height"),
        azimuth=quality.get("azimuth"),
        incidence=quality.get("incidence"),
        shadow_mask=same_shape(quality.get("shadow"), shape),
        avg_spatial_coherence=same_shape(quality.get("avg_spatial_coherence"), shape),
        watermask=same_shape(quality.get("watermask"), shape),
        conncomp=same_shape(quality.get("conncomp"), shape),
        phase_similarity=same_shape(quality.get("phase_similarity"), shape),
        recommended_density=same_shape(quality.get("recommended_density"), shape),
        persistent_scatterer_density=same_shape(quality.get("persistent_scatterer_density"), shape),
        dem_err=same_shape(quality.get("dem_err"), shape),
        bperp=bperp,
        metadata=metadata,
        mask_source=inps.mask_source,
        mask_vmin=vmin,
        mask_vmin_sim=vmin_sim,
    )
    print(f"\nIngest with:\n  ingest_insarmaps.bash \"{out_path}\"")
    return out_path


def run_reverse(inps) -> Path:
    """Write an opera-utils *-stack.nc from an HDF-EOS5 file."""
    in_path = Path(inps.input_path).expanduser().resolve()
    if in_path.suffix.lower() != ".he5":
        raise ValueError(f"--reverse expects a .he5 file, got: {in_path}")
    if not in_path.is_file():
        raise FileNotFoundError(f"HE5 not found: {in_path}")
    out_path = stack_nc_output_path(in_path, inps.outfile)
    print(f"Input:  {in_path}")
    print(f"Output: {out_path}")
    return write_opera_stack_nc(in_path, out_path)


def run(inps) -> Path:
    if inps.reverse:
        return run_reverse(inps)
    vmin, vmin_sim = resolve_mask_thresholds(inps.mask_source, inps.vmin, inps.vmin_sim)
    suffix = mask_filename_suffix(inps.mask_source, vmin, vmin_sim)
    kind = detect_input_kind(Path(inps.input_path))
    if kind == "dolphin":
        return run_dolphin(inps, vmin, vmin_sim, suffix)
    return run_opera(inps, vmin, vmin_sim, suffix)


def _clear_sweets_gdal_proj_env() -> None:
    """Drop sweets pixi GDAL/PROJ vars so minsar pyproj uses its own proj.db."""
    for key in ("GDAL_DRIVER_PATH", "GDAL_DATA", "PROJ_LIB", "PROJ_DATA"):
        os.environ.pop(key, None)


def main(iargs=None):
    _clear_sweets_gdal_proj_env()
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    try:
        run(inps)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
