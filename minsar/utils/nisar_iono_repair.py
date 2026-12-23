#!/usr/bin/env python3
"""Repair the ionosphere screens of NISAR GUNW pairs from a P05023 to a P05036 image.

Their error depends only on slant range. Adds its negative to these pairs in MINTPY_DIR/inputs/ionStack.h5,
for the pairs of mintpy.ionosphericDelay.repairDate12. dolphin_iono.py --repair-date12 uses the same curve.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import h5py
import numpy as np
from scipy.interpolate import RegularGridInterpolator

VERSIONS = ("P05023", "P05036")
CURVE_FILE = Path(__file__).resolve().parents[1] / "defaults/nisar_iono_repair_P05023_P05036.txt"
CURVE_HEIGHT = 300.0
KEY = "mintpy.ionosphericDelay.repairDate12"
EXCLUDE_KEY = "mintpy.ionosphericDelay.excludeDate12"
DONE_ATTRIBUTE = "MINSAR_IONO_REPAIR"

EXAMPLES = """Examples:
  nisar_iono_repair.py mintpy_gunw_202606-202612 --template $TE/AppalachiaF19NisarA47.template
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mintpy_dir", metavar="MINTPY_DIR", type=Path, help="MintPy directory with inputs/ionStack.h5")
    parser.add_argument("--template", required=True, type=Path, help="template with mintpy.load.unwFile and the pairs")
    return parser


def screen_repair(gunw: Path, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Phase to add to the ionosphere screen of a pair across the version change, at map coordinates x, y."""
    with h5py.File(gunw) as f:
        root = f["science/LSAR/GUNW/metadata"]
        inputs = root["processingInformation/inputs"]
        granules = [inputs[name][()].ravel()[0].decode() for name in ("l1ReferenceSlcGranules", "l1SecondarySlcGranules")]
        if not all(f"_{version}_" in granule for version, granule in zip(VERSIONS, granules)):
            raise ValueError(f"The screen repair is for pairs from {VERSIONS[0]} to {VERSIONS[1]}, not {' '.join(granules)}")
        grid = root["radarGrid"]
        level = int(np.abs(grid["heightAboveEllipsoid"][:] - CURVE_HEIGHT).argmin())
        slant_range = grid["referenceSlantRange"][level] / 1000
        grid_x, grid_y = grid["xCoordinates"][:], grid["yCoordinates"][:]
    interpolate = RegularGridInterpolator((grid_y[::-1], grid_x), slant_range[::-1], bounds_error=False, fill_value=None)
    ranges, phase = np.loadtxt(CURVE_FILE, unpack=True)
    repair = np.empty((y.size, x.size), dtype=np.float32)
    for row, northing in enumerate(y):
        repair[row] = np.interp(interpolate(np.column_stack([np.full(x.size, northing), x])), ranges, phase)
    return repair


def template_pairs(content: str, key: str) -> list[str]:
    """Pairs of a template key (comma or space separated); empty when left out, auto or no."""
    from minsar.utils.ssaraopt_to_mintpy_plot import read_template_option

    pairs = (read_template_option(content, key) or "").replace(",", " ").split()
    if [pair.lower() for pair in pairs] in ([], ["auto"], ["no"]):
        return []
    wrong = [pair for pair in pairs if not re.fullmatch(r"\d{8}_\d{8}", pair)]
    if wrong:
        raise ValueError(f"{key} requires YYYYMMDD_YYYYMMDD, got {' '.join(wrong)}")
    return pairs


def find_gunws(mintpy_dir: Path, unw_file: str) -> dict[str, Path]:
    """GUNW products of mintpy.load.unwFile, by date pair."""
    pattern = Path(unw_file)
    folder = pattern.parent if pattern.is_absolute() else mintpy_dir / pattern.parent
    gunws = {}
    for path in sorted(folder.glob(pattern.name)):
        times = re.findall(r"_(\d{8})T\d{6}", path.name)
        gunws[f"{times[0]}_{times[2]}"] = path
    return gunws


def repair_stack(mintpy_dir: Path, template: Path) -> list[str]:
    """Repair the pairs of the template in inputs/ionStack.h5; the pairs repaired."""
    from minsar.utils.ssaraopt_to_mintpy_plot import read_template_option

    content = template.read_text()
    pairs = template_pairs(content, KEY)
    both = sorted(set(pairs) & set(template_pairs(content, EXCLUDE_KEY)))
    if both:
        raise ValueError(f"In both {KEY} and {EXCLUDE_KEY}: {' '.join(both)}")
    if not pairs:
        return []
    gunws = find_gunws(mintpy_dir, read_template_option(content, "mintpy.load.unwFile") or "")
    with h5py.File(mintpy_dir / "inputs/ionStack.h5", "r+") as f:
        done = f.attrs.get(DONE_ATTRIBUTE)
        if done:
            if done.split() != pairs:
                raise ValueError(f"ionStack.h5 already has other pairs repaired: {done}")
            return pairs
        stack = ["_".join(day.decode() for day in days) for days in f["date"][:]]
        missing = [pair for pair in pairs if pair not in stack or pair not in gunws]
        if missing:
            raise ValueError(f"Not a pair of {f.filename}: {' '.join(missing)}")
        axes = [float(f.attrs[f"{axis}_FIRST"]) + (np.arange(int(f.attrs[size])) + 0.5) * float(f.attrs[f"{axis}_STEP"]) for axis, size in (("X", "WIDTH"), ("Y", "LENGTH"))]
        repairs = {pair: screen_repair(gunws[pair], *axes) for pair in pairs}
        for pair, repair in repairs.items():
            index = stack.index(pair)
            screen = f["unwrapPhase"][index]
            valid = np.isfinite(screen) & (screen != 0)
            screen[valid] += repair[valid]
            f["unwrapPhase"][index] = screen
        f.attrs[DONE_ATTRIBUTE] = " ".join(pairs)
    return pairs


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    try:
        pairs = repair_stack(inps.mintpy_dir, inps.template)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Repaired ionosphere screens: {' '.join(pairs) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
