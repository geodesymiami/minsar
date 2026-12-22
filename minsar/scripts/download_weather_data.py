#!/usr/bin/env python3
"""Download the weather model data the MintPy tropospheric correction will need.

Runs after load_data, so the files are there when smallbaselineApp.py reaches
correct_troposphere. Uses MintPy's own download functions, so file names and
directories are the ones that step looks for.
"""

import argparse
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

EXAMPLE = """Examples:
  download_weather_data.py mintpy
  download_weather_data.py mintpy_5-15_201606-201608
"""

DOWNLOAD_METHODS = ("pyaps", "opera")
NO_DATA_STATUS = 3  # smallbaseline_wrapper.job stops on this status only


def create_parser():
    """Command line parser."""
    parser = argparse.ArgumentParser(description="Download ERA5 (pyaps) or OPERA weather data for a loaded MintPy directory.",
                                     epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("mintpy_dir", help="MintPy directory with smallbaselineApp.cfg and inputs/ifgramStack.h5")
    return parser


def read_dates_and_utc(stack_file):
    """Return (dates as YYYYMMDD, CENTER_LINE_UTC in seconds as str) of all acquisitions in ifgramStack.h5."""
    from mintpy.objects import ifgramStack
    from mintpy.utils import readfile

    date_list = ifgramStack(stack_file).get_date_list(dropIfgram=False)
    return date_list, readfile.read_attribute(stack_file)["CENTER_LINE_UTC"]


def delay_file_has_dates(delay_file, date_list):
    """True when the delay time series of an earlier run holds all dates; MintPy then needs no weather files."""
    import h5py

    try:
        with h5py.File(delay_file, "r") as f:
            return set(date_list) <= {date.decode() for date in f["date"][:]}
    except (OSError, KeyError):
        return False


def report_no_data(model, weather_dir, num_date):
    """Print why no weather file is there (a directory that cannot be written, e.g. quota, else the download); return the exit status."""
    try:
        with tempfile.TemporaryFile(dir=weather_dir) as f:
            f.write(b"0" * 1024)
        reason = "the download failed, see download_weather_data.log"
    except OSError as exc:
        reason = f"cannot write there: {exc.strerror}"
    print(f"Error: no {model} weather files for any of {num_date} dates in {weather_dir}: {reason}", flush=True)
    return NO_DATA_STATUS


def download_pyaps(template, date_list, utc_sec, geom_file):
    """Download the grib files tropo_pyaps3.py will use."""
    from mintpy import tropo_pyaps3

    tropo_model = template["mintpy.troposphericDelay.weatherModel"].upper()
    weather_dir = os.path.expandvars(os.path.expanduser(template["mintpy.troposphericDelay.weatherDir"]))
    if weather_dir == "${WEATHER_DIR}":
        weather_dir = "./"

    inps = SimpleNamespace(tropo_model=tropo_model, weather_dir=os.path.abspath(weather_dir), dis_file=None, geom_file=geom_file,
                           date_list=date_list, hour=tropo_pyaps3.closest_weather_model_hour(utc_sec, grib_source=tropo_model))
    tropo_pyaps3.get_grib_info(inps)
    grib_files = tropo_pyaps3.dload_grib_files(inps.grib_files, tropo_model=tropo_model, snwe=inps.snwe)
    if not grib_files and not delay_file_has_dates(f"inputs/{tropo_model}.h5", date_list):
        return report_no_data(tropo_model, os.path.dirname(inps.grib_files[0]), len(date_list))
    return 0


def download_opera(template, date_list, utc_sec, geom_file):
    """Download the OPERA TROPO-ZENITH files tropo_opera.py will use."""
    import numpy as np
    from mintpy import tropo_opera
    from mintpy.utils import readfile

    opera_dir = os.path.abspath(template["mintpy.troposphericDelay.operaDir"])
    date_list = [d for d in date_list if d >= tropo_opera.OPERA_MIN_ACQ_DATE]
    if not date_list:
        return 0

    opera_dates, opera_hours = tropo_opera.get_opera_date_time_list(date_list, float(utc_sec))
    missing = tropo_opera.get_opera_file_status(opera_dates, opera_hours, opera_dir)[2]
    print(f"OPERA files missing: {len(missing)} of {len(set(zip(opera_dates, opera_hours)))}")
    if not missing:
        return 0

    dem = readfile.read(geom_file, datasetName="height")[0]
    dem = dem[np.isfinite(dem)]
    dem_range = (float(dem.min()), float(dem.max())) if dem.size else None
    tropo_opera.dload_opera_files(missing, opera_dir, geom_file=geom_file, dem_range=dem_range)
    still_missing = tropo_opera.get_opera_file_status(opera_dates, opera_hours, opera_dir)[2]
    if len(still_missing) == len(set(zip(opera_dates, opera_hours))) and not delay_file_has_dates("inputs/OPERA.h5", date_list):
        return report_no_data("OPERA", opera_dir, len(date_list))
    return 0


def main(iargs=None):
    """Download the weather data for the tropospheric correction method in smallbaselineApp.cfg."""
    inps = create_parser().parse_args(args=iargs)

    from mintpy.utils import readfile, utils as ut

    # smallbaselineApp.py runs inside the MintPy dir, relative paths like ./OPERA are meant from there.
    os.chdir(Path(inps.mintpy_dir))
    template = ut.check_template_auto_value(readfile.read_template("smallbaselineApp.cfg"))
    method = template["mintpy.troposphericDelay.method"] or "no"
    if method not in DOWNLOAD_METHODS:
        print(f"mintpy.troposphericDelay.method = {method}: no weather data to download")
        return 0

    stack_file, geom_file = ut.check_loaded_dataset("./", print_msg=False)[:2]
    date_list, utc_sec = read_dates_and_utc(stack_file)
    print(f"mintpy.troposphericDelay.method = {method}: {len(date_list)} acquisitions")

    if method == "pyaps":
        return download_pyaps(template, date_list, utc_sec, geom_file)
    return download_opera(template, date_list, utc_sec, geom_file)


if __name__ == "__main__":
    sys.exit(main())
