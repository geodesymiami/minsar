#!/usr/bin/env python3
"""Backscatter image per acquisition of the processed area, with an HTML viewer that plays and steps through them."""

from __future__ import annotations

import argparse
import math
import multiprocessing
import os
import sys
from pathlib import Path

import numpy as np

from minsar.objects.dataset_template import Template
from minsar.utils import backscatter_utils as bs
from minsar.utils.convert_bbox import _input_to_bounds

EXAMPLES = """Examples:
  create_backscatter_viewer.py $TE/AgungSenD32.template
  create_backscatter_viewer.py $TE/AgungSenD32.template --aoi -8.40:-8.30,115.45:115.55 --max-size 800
  create_backscatter_viewer.py $TE/MiamiTsxSMD36.template --start-date 20200101 --end-date 20221231
  create_backscatter_viewer.py $TE/AgamSenyarAlos2D37.template --num-workers 8
  create_backscatter_viewer.py CerroAzulSenD128/qqCerroAzulSenD128.template --project-dir CerroAzulSenD128
  create_backscatter_viewer.py $TE/AppalachiaF70NisarD127.template --db-range 20 60 --outdir backscatter_test
"""

DESCRIPTION = """Writes <project>/backscatter/YYYYMMDD.jpg (multilooked intensity in dB, one gray scale for all dates), mean.jpg and index.html,
and flat/ with the same images terrain-flattened when the stack has a local incidence angle file.
The area is miaplpy.subset.lalo, else mintpy.subset.lalo, else minsar.aoi, else stripmapStack.boundingBox; for NISAR GSLC dolphin.subset.lalo, else minsar.aoi.
Reads merged/SLC (Sentinel-1, TerraSAR-X, COSMO-SkyMed), merged*/SLC of prep_alos2_slc_for_miaplpy.py (ALOS-2) or data/ (NISAR GSLC)."""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("template_file", type=Path, help="template file")
    parser.add_argument("--aoi", metavar="AOI", help="AOI instead of the template's: S:N,W:E or WKT POLYGON((lon lat,...))")
    parser.add_argument("--start-date", metavar="YYYYMMDD", help="first date")
    parser.add_argument("--end-date", metavar="YYYYMMDD", help="last date")
    parser.add_argument("--max-size", metavar="PIXELS", type=int, default=1200, help="longest image side (default: %(default)s)")
    parser.add_argument("--db-range", metavar=("MIN", "MAX"), nargs=2, type=float, help="gray scale limits in dB of the intensity images (default: 2-98 percentile of 10 dates)")
    parser.add_argument("--project-dir", metavar="DIR", type=Path, help="project directory (default: $SCRATCHDIR/<template name>)")
    parser.add_argument("--outdir", metavar="DIR", type=Path, help="output directory (default: <project>/backscatter)")
    parser.add_argument("--num-workers", metavar="N", type=int, default=4, help="dates processed in parallel (default: %(default)s)")
    return parser


def join_aoi_value(argv: list[str]) -> list[str]:
    """--aoi VALUE as --aoi=VALUE, so a negative latitude is not taken for an option."""
    fixed, i = [], 0
    while i < len(argv):
        if argv[i] == "--aoi" and i + 1 < len(argv):
            fixed.append(f"--aoi={argv[i + 1]}")
            i += 2
        else:
            fixed.append(argv[i])
            i += 1
    return fixed


def platform_label(options: dict) -> str:
    for key in ("asf.platform", "ssaraopt.platform"):
        value = str(options.get(key, "")).strip()
        if value and value.lower() != "none":
            return value
    return ""


def make_viewer(stack: bs.Stack, snwe, area_source: str, title: str, platform: str, project_dir: Path, outdir: Path, inps) -> None:
    """Write the frames and index.html of one stack."""
    south, north, west, east = snwe
    if stack.geocoded:
        window = bs.geocoded_window(next(iter(stack.files.values())), snwe)
    else:
        window = bs.radar_window(stack.lat_file, stack.lon_file, snwe)
    y_looks, x_looks = bs.choose_looks(window, inps.max_size)

    dates = [date for date in sorted(stack.files) if (inps.start_date or "") <= date <= (inps.end_date or "99999999")]
    readable = []
    for date in dates:
        error = bs.is_readable(stack.files[date], window)
        if error:
            print(f"{date} skipped: {error}")
        else:
            readable.append(date)
    if not readable:
        raise RuntimeError(f"No readable SLC from {inps.start_date or 'the first date'} to {inps.end_date or 'the last date'}")

    inc_local_file = stack.inc_local_file
    if inc_local_file and bs.is_readable(inc_local_file, window):
        inc_local_file = None
    # image sets: name -> subdirectory of outdir
    subdirs = {"intensity": "", "flat": "flat/"} if inc_local_file else {"intensity": ""}
    for subdir in subdirs.values():
        (outdir / subdir).mkdir(parents=True, exist_ok=True)
    print(f"{len(readable)} dates, window {window.xsize} x {window.ysize} pixels, looks {x_looks} x {y_looks} (x by y), image {window.xsize // x_looks} x {window.ysize // y_looks}" + ("" if inc_local_file or stack.geocoded else ", no local incidence angle: no terrain-flattened set"))

    tasks = {date: (date, stack.files[date], window, y_looks, x_looks, inc_local_file) for date in readable}
    shape = (window.ysize // y_looks, window.xsize // x_looks)
    cell = bs.grid_cell(shape)
    limits = {}
    medians, cells = {name: {} for name in subdirs}, {name: {} for name in subdirs}
    db_sum, db_count = {name: np.zeros(shape, dtype=np.float64) for name in subdirs}, {name: np.zeros(shape, dtype=np.int32) for name in subdirs}

    def finish(date, frames):
        for name, subdir in subdirs.items():
            frame = frames[name]
            bs.write_jpeg(frame, *limits[name], outdir / subdir / f"{date}.jpg")
            valid = np.isfinite(frame)
            medians[name][date] = round(float(np.median(frame[valid])), 2) if valid.any() else None
            cells[name][date] = bs.block_means(frame, cell)
            db_sum[name][valid] += frame[valid]
            db_count[name] += valid

    with multiprocessing.Pool(inps.num_workers) as pool:
        sample = sorted({readable[round(i * (len(readable) - 1) / max(bs.STRETCH_DATES - 1, 1))] for i in range(bs.STRETCH_DATES)})
        sampled = {date: frames for date, frames, error in pool.imap_unordered(bs.render_frame, [tasks[date] for date in sample]) if frames is not None}
        if not sampled:
            raise RuntimeError("None of the dates sampled for the gray scale could be read")
        for name in subdirs:
            limits[name] = bs.db_range([frames[name] for frames in sampled.values()])
        if inps.db_range:
            limits["intensity"] = tuple(inps.db_range)
        for date, frames in sampled.items():
            finish(date, frames)
        for date, frames, error in pool.imap_unordered(bs.render_frame, [tasks[date] for date in readable if date not in sample]):
            if error:
                print(f"{date} skipped: {error}")
            else:
                finish(date, frames)

    done = sorted(medians["intensity"])
    sets = {}
    for name, subdir in subdirs.items():
        with np.errstate(invalid="ignore"):
            bs.write_jpeg((db_sum[name] / db_count[name]).astype(np.float32), *limits[name], outdir / subdir / "mean.jpg")
        sets[name] = {"dir": subdir, "limits": [round(limits[name][0], 2), round(limits[name][1], 2)], "median": [medians[name][date] for date in done], "cells": [cells[name][date] for date in done]}
    calibration = None if stack.geocoded else bs.sentinel1_calibration_db(project_dir, done)
    stats = {"cell": cell, "grid": [math.ceil(shape[0] / cell), math.ceil(shape[1] / cell)], "calibration": calibration, "sets": sets}

    looks = f"{x_looks} x {y_looks} looks" + ("" if stack.geocoded else " (range x azimuth), radar coordinates")
    gray = f"gray scale {limits['intensity'][0]:.1f} to {limits['intensity'][1]:.1f} dB" + (f", terrain-flattened {limits['flat'][0]:.1f} to {limits['flat'][1]:.1f} dB" if "flat" in limits else "")
    meta = [item for item in (platform, stack.name, f"{len(done)} dates {done[0]} - {done[-1]}", f"{south:g}:{north:g},{west:g}:{east:g} ({area_source})", looks, gray) if item]
    index = bs.write_viewer(outdir, done, title, meta, (shape[1], shape[0]), stats)
    size_mb = sum((outdir / subdir / f"{date}.jpg").stat().st_size for date in done for subdir in subdirs.values()) / 1e6
    print(f"{index}  ({len(done)} dates, {len(subdirs)} image set{'s' if len(subdirs) > 1 else ''}, {size_mb:.0f} MB" + (", calibration constants found" if calibration else "") + ")")


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=join_aoi_value(list(sys.argv[1:] if iargs is None else iargs)))
    try:
        if not inps.template_file.is_file():
            raise RuntimeError(f"Template file not found: {inps.template_file}")
        if not inps.project_dir and "SCRATCHDIR" not in os.environ:
            raise RuntimeError("SCRATCHDIR is not set")
        options = Template(str(inps.template_file)).get_options()
        project_dir = (inps.project_dir or Path(os.environ["SCRATCHDIR"]) / inps.template_file.stem).absolute()
        title = project_dir.name
        stacks = bs.find_stacks(project_dir, options)
        if inps.aoi:
            snwe, area_source = _input_to_bounds(inps.aoi), "--aoi"
        else:
            snwe, area_source = bs.processing_subset(options, stacks[0].geocoded)
        outdir = (inps.outdir or project_dir / "backscatter").absolute()
        for stack in stacks:
            stack_outdir = outdir.with_name(f"{outdir.name}_{stack.name}") if stack.name else outdir
            make_viewer(stack, snwe, area_source, title, platform_label(options), project_dir, stack_outdir, inps)
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
