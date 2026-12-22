#!/usr/bin/env python3
"""Unit tests for the no-data check of download_weather_data.py and the job line that acts on it."""

import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import h5py
import numpy as np

MINSAR_DIR = Path(__file__).resolve().parents[2]


def _load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DWD = _load(MINSAR_DIR / "scripts/download_weather_data.py")
JOB = _load(MINSAR_DIR / "src/minsar/cli/create_mintpy_jobfile.py")


class TestPyapsStatus(unittest.TestCase):
    DATES = ["20251027", "20251108"]

    def run_pyaps(self, weather_dir, downloaded):
        def get_grib_info(inps):
            inps.grib_files = [f"{weather_dir}/ERA5/{d}.grb" for d in self.DATES]
            inps.snwe = None

        fake = types.ModuleType("mintpy.tropo_pyaps3")
        fake.closest_weather_model_hour = lambda *a, **k: "03"
        fake.get_grib_info = get_grib_info
        fake.dload_grib_files = lambda files, **k: downloaded
        package = types.ModuleType("mintpy")
        package.tropo_pyaps3 = fake
        template = {"mintpy.troposphericDelay.weatherModel": "era5", "mintpy.troposphericDelay.weatherDir": str(weather_dir)}
        out = io.StringIO()
        with mock.patch.dict(sys.modules, {"mintpy": package, "mintpy.tropo_pyaps3": fake}), contextlib.redirect_stdout(out):
            status = DWD.download_pyaps(template, self.DATES, "11082", "geom.h5")
        return status, out.getvalue()

    def test_no_file_gives_status_3(self):
        with tempfile.TemporaryDirectory() as td, contextlib.chdir(td):
            (Path(td) / "ERA5").mkdir()
            status, out = self.run_pyaps(td, [])
        self.assertEqual(status, 3)
        self.assertIn("Error: no ERA5 weather files for any of 2 dates", out)
        self.assertIn("download failed", out)

    def test_directory_that_cannot_be_written_is_named(self):
        with tempfile.TemporaryDirectory() as td, contextlib.chdir(td):
            status, out = self.run_pyaps(Path(td) / "missing", [])
        self.assertEqual(status, 3)
        self.assertIn("cannot write there: No such file", out)

    def test_some_files_continue(self):
        with tempfile.TemporaryDirectory() as td, contextlib.chdir(td):
            self.assertEqual(self.run_pyaps(td, ["a.grb"])[0], 0)

    def test_delay_file_of_earlier_run(self):
        with tempfile.TemporaryDirectory() as td, contextlib.chdir(td):
            Path("inputs").mkdir()
            for dates, expected in ((self.DATES, 0), ([], 3)):
                with h5py.File("inputs/ERA5.h5", "w") as f:
                    f["date"] = np.array(dates, dtype="S8")
                self.assertEqual(self.run_pyaps(td, [])[0], expected)


class TestJobLine(unittest.TestCase):
    def run_line(self, status):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "m").mkdir()
            template = Path(td) / "P.template"
            template.write_text("mintpy.load.processor = nisar\n")
            wait_line = next(line for line in JOB.build_job_commands(str(template), "m") if "wait $!" in line)
            script = f"{{ (echo 'Error: no files'; exit {status}) > m/download_weather_data.log 2>&1 & }} &&\ntrue &&\n{wait_line}\necho NEXT\n"
            return subprocess.run(["bash", "-c", script], cwd=td, capture_output=True, text=True)

    def test_status_3_stops_with_the_message(self):
        run = self.run_line(3)
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("NEXT", run.stdout)
        self.assertIn("Error: no files", run.stderr)

    def test_other_statuses_continue(self):
        for status in (0, 1):
            self.assertIn("NEXT", self.run_line(status).stdout)


if __name__ == "__main__":
    unittest.main()
