#!/usr/bin/env python3
"""Take looks on the input files that MintPy's load_data wrote, for loaders that ignore mintpy.multilook.* (NISAR GUNW)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DESCRIPTION = (
    "Multilook the loaded MintPy inputs of MINTPY_DIR in place: inputs/ifgramStack.h5, ionStack.h5, tropoStack.h5, setStack.h5, geometryGeo.h5 "
    "and waterMask.h5. Connected components and masks take the first pixel of each block, whatever the method. "
    "Without --ystep/--xstep/--method the looks are mintpy.multilook.* of --template (auto: 1, 1, nearest). Files that have their looks are left alone."
)
EXAMPLES = """Examples:
  multilook_mintpy_inputs.py mintpy_gunw_202510-202612 --template $TE/NorthCalifF69NisarD143.template
  multilook_mintpy_inputs.py mintpy_gunw_202510-202612 --ystep 2 --xstep 2 --method mean
"""
INPUT_FILES = ("inputs/ifgramStack.h5", "inputs/ionStack.h5", "inputs/tropoStack.h5", "inputs/setStack.h5", "inputs/geometryGeo.h5", "waterMask.h5")
LABEL_DATASETS = ("connectComponent", "waterMask", "mask")
METHODS = ("mean", "median", "nearest")
# set on a multilooked file; load_data writes new files without it
LOOKS_ATTRIBUTE = "MINSAR_INPUT_LOOKS"


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mintpy_dir", metavar="MINTPY_DIR", type=Path, help="MintPy directory after smallbaselineApp.py --dostep load_data")
    parser.add_argument("--template", type=Path, help="template file with mintpy.multilook.ystep, xstep and method")
    parser.add_argument("--ystep", type=int, help="looks in y (default: mintpy.multilook.ystep)")
    parser.add_argument("--xstep", type=int, help="looks in x (default: mintpy.multilook.xstep)")
    parser.add_argument("--method", choices=METHODS, help="mean, median or nearest (default: mintpy.multilook.method)")
    return parser


def template_looks(template: Path | None) -> tuple[int, int, str]:
    """ystep, xstep and method of mintpy.multilook.* in the template; auto or a missing key is 1, 1, nearest as in MintPy."""
    from minsar.utils.ssaraopt_to_mintpy_plot import read_template_option

    text = template.read_text() if template is not None else ""

    def value(key: str, default: str) -> str:
        found = (read_template_option(text, f"mintpy.multilook.{key}") or "auto").lower()
        return default if found == "auto" else found

    method = value("method", "nearest")
    if method not in METHODS:
        raise ValueError(f"mintpy.multilook.method = {method}: expected one of {', '.join(METHODS)}")
    return int(value("ystep", "1")), int(value("xstep", "1")), method


def first_pixel_of_blocks(src_path: Path, dst_path: Path, ystep: int, xstep: int) -> None:
    """Rewrite the label datasets of the multilooked file with the first pixel of each block of the source."""
    import h5py

    with h5py.File(src_path, "r") as src, h5py.File(dst_path, "r+") as dst:
        for name in LABEL_DATASETS:
            if name not in src or name not in dst:
                continue
            length, width = dst[name].shape[-2:]
            if src[name].ndim == 2:
                dst[name][...] = src[name][::ystep, ::xstep][:length, :width]
                continue
            for index in range(src[name].shape[0]):
                dst[name][index] = src[name][index, ::ystep, ::xstep][:length, :width]


def multilook_inputs(mintpy_dir: Path, ystep: int, xstep: int, method: str) -> list[Path]:
    """Replace each loaded input file by its multilooked version; returns the files changed."""
    import h5py
    from mintpy.multilook import multilook_file

    changed = []
    for name in INPUT_FILES:
        path = mintpy_dir / name
        if not path.is_file():
            continue
        with h5py.File(path, "r") as hf:
            if LOOKS_ATTRIBUTE in hf.attrs:
                continue
        looked = path.with_name(f"{path.stem}_looks{path.suffix}")
        looked.unlink(missing_ok=True)
        multilook_file(str(path), ystep, xstep, outfile=str(looked), method=method)
        if method != "nearest":
            first_pixel_of_blocks(path, looked, ystep, xstep)
        with h5py.File(looked, "r+") as hf:
            hf.attrs[LOOKS_ATTRIBUTE] = f"{ystep} {xstep} {method}"
        looked.replace(path)
        changed.append(path)
    return changed


def main(iargs: list[str] | None = None) -> int:
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    if not (inps.mintpy_dir / "inputs").is_dir():
        parser.error(f"no inputs directory in {inps.mintpy_dir}")
    if inps.template is not None and not inps.template.is_file():
        parser.error(f"template not found: {inps.template}")
    try:
        ystep, xstep, method = template_looks(inps.template)
        ystep, xstep, method = inps.ystep or ystep, inps.xstep or xstep, inps.method or method
        if ystep < 1 or xstep < 1:
            raise ValueError(f"looks must be 1 or more: {ystep} {xstep}")
        if ystep * xstep == 1:
            print("MintPy inputs: 1 x 1 looks, files unchanged")
            return 0
        changed = multilook_inputs(inps.mintpy_dir, ystep, xstep, method)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"MintPy inputs: {ystep} x {xstep} looks ({method}) on {len(changed)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
