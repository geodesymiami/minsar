#!/usr/bin/env python3
"""NISAR: an end date of auto is the last date with a GUNW."""

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[5]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from minsar.utils import nisar_download

SPEC = importlib.util.spec_from_file_location("create_isce3_runfiles", REPO / "minsar/src/minsar/cli/create_isce3_runfiles.py")
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)

DATES = ["20260622", "20260704", "20260716"]
CHAIN = [("20260622", "20260704"), ("20260704", "20260716")]


def network(dates, pairs):
    """gunw_network of an ASF with these dates and pairs, cut to the end date of the search as the real one."""
    def search(bbox, start, end, track, frames):
        last = f"{end:%Y%m%d}"
        return [20], [d for d in dates if d <= last], [p for p in pairs if max(p) <= last]
    return mock.patch.object(nisar_download, "gunw_network", search)


def context():
    return {"template": "P.template", "project": "P", "aoi": "35:38,-83:-80", "track": "119", "frame": "20", "start_date": "20260601", "end_date": "20261222"}


class TestResolve(unittest.TestCase):
    def resolve(self, dates, pairs, on_disk=()):
        ctx, out = context(), io.StringIO()
        with tempfile.TemporaryDirectory() as td, network(dates, pairs), contextlib.redirect_stdout(out):
            (Path(td) / "data").mkdir()
            for day in on_disk:
                (Path(td) / f"data/NISAR_L2_PR_GSLC_001_119_A_020_4005_DHDH_A_{day}T000000_{day}T000030_X_N_F_J_001.h5").touch()
            MOD._resolve_auto_nisar_end_date(ctx, Path(td))
            iono = MOD._resolve_auto_iono_method(ctx)
        return ctx, iono, out.getvalue()

    def test_newest_date_without_gunw_is_left_out(self):
        ctx, iono, out = self.resolve(DATES + ["20261219"], CHAIN)
        self.assertEqual(ctx["end_date"], "20260716")
        self.assertIn("no GUNW yet: 20261219", ctx["end_date_note"])
        self.assertEqual(iono[0], "gunw")
        self.assertEqual(out, "")

    def test_all_dates_linked(self):
        ctx, iono, _ = self.resolve(DATES, CHAIN)
        self.assertEqual((ctx["end_date"], ctx["end_date_note"], iono[0]), ("20260716", "auto: last date with a GUNW", "gunw"))

    def test_gap_still_gives_split_and_the_periods(self):
        ctx, iono, _ = self.resolve(["20260601", "20260610"] + DATES, [("20260601", "20260610")] + CHAIN)
        self.assertEqual((ctx["end_date"], iono[0]), ("20260716", "split"))
        self.assertEqual(ctx["gunw_periods"][0][:3], ("20260622", "20260716", 3))

    def test_no_pairs_keeps_today(self):
        ctx, iono, _ = self.resolve(DATES, [])
        self.assertEqual((ctx["end_date"], iono[0]), ("20261222", "split"))
        self.assertNotIn("end_date_note", ctx)

    def test_newer_gslc_on_disk_is_named(self):
        _, _, out = self.resolve(DATES + ["20261219"], CHAIN, on_disk=["20260622", "20261219"])
        self.assertIn("WARNING", out)
        self.assertTrue(out.strip().endswith(": 20261219"))


class TestEndDateIsAuto(unittest.TestCase):
    def test_sources(self):
        for cli, template, expected in ((None, "auto", True), (None, None, True), ("auto", "20260716", True), (None, "20260716", False), ("20260716", "auto", False), ("2026-07-16", None, False)):
            options = {"asf.endDate": template} if template else {}
            self.assertEqual(MOD._end_date_is_auto(Namespace(end_date=cli), options), expected, (cli, template))


class TestReport(unittest.TestCase):
    def test_end_auto(self):
        for end_auto, linked in ((True, True), (False, False)):
            out = io.StringIO()
            with network(DATES + ["20261219"], CHAIN), contextlib.redirect_stdout(out):
                self.assertEqual(nisar_download.report_gunw_network((0, 0, 1, 1), date(2026, 6, 1), date(2026, 12, 22), 119, [20], end_auto=end_auto), linked)
            self.assertEqual("No GUNW yet: 20261219" in out.getvalue(), end_auto)


if __name__ == "__main__":
    unittest.main()
