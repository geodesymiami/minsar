#!/usr/bin/env python3
"""Download the line-of-sight vectors of an OPERA DISP-S1 frame and crop them to the downloaded products.

Writes geometry/los_enu.tif next to DOWNLOAD_DIR, from which dolphin2he5.py takes the incidence and azimuth angles.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

DESCRIPTION = "Download the line-of-sight vectors of a DISP-S1 frame (DISP-S1-STATIC) and crop them to the OPERA*.nc in DOWNLOAD_DIR. Writes geometry/los_enu.tif next to DOWNLOAD_DIR."

EXAMPLES = """Examples:
  download_disp_s1_static.py subsets --frame-id 33038
"""


def create_parser() -> argparse.ArgumentParser:
    """Command line parser."""
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("download_dir", metavar="DOWNLOAD_DIR", type=Path, help="directory of downloaded OPERA*.nc files")
    parser.add_argument("--frame-id", type=int, required=True, metavar="ID", help="DISP-S1 frame ID")
    return parser


def los_url(frame_id: int) -> str:
    """URL of the newest line-of-sight layer of the frame at the ASF."""
    import asf_search as asf

    pattern = re.compile(rf'https://[^"\s]+/OPERA_L3_DISP-S1-STATIC_F{frame_id:05d}_[^"/\s]+_line_of_sight_enu\.tif')
    results = asf.search(dataset="OPERA-S1", processingLevel="DISP-S1-STATIC", asfFrame=frame_id)
    urls = sorted({url for product in results for url in pattern.findall(json.dumps(product.umm))})
    if not urls:
        raise RuntimeError(f"No DISP-S1-STATIC line-of-sight layer for frame {frame_id} at the ASF")
    return urls[-1]


def crop_to_product(layer: Path, product: Path, output: Path) -> None:
    """Write the window of layer that has the grid of a DISP-S1 product."""
    import h5py
    import rasterio
    from rasterio.windows import Window

    with h5py.File(product, "r") as f:
        x, y = f["x"][:], f["y"][:]
    with rasterio.open(layer) as src:
        col, row = ~src.transform * (x[0], y[0])
        last_col, last_row = ~src.transform * (x[-1], y[-1])
        window = Window(round(col - 0.5), round(row - 0.5), x.size, y.size)
        aligned = all(abs(value - 0.5 - round(value - 0.5)) < 0.01 for value in (col, row))
        same_posting = abs(last_col - col - (x.size - 1)) < 0.01 and abs(last_row - row - (y.size - 1)) < 0.01
        inside = window.col_off >= 0 and window.row_off >= 0 and window.col_off + x.size <= src.width and window.row_off + y.size <= src.height
        if not (aligned and same_posting and inside):
            raise RuntimeError(f"The grid of {product.name} is not a window of {layer.name}")
        profile = src.profile | {"width": x.size, "height": y.size, "transform": src.window_transform(window), "driver": "GTiff"}
        data = src.read(window=window)
    output.parent.mkdir(exist_ok=True)
    with rasterio.open(output, "w", **profile) as dst:
        dst.write(data)


def run(download_dir: Path, frame_id: int) -> Path:
    """Download and crop the line-of-sight layer; the file written."""
    import asf_search as asf

    products = sorted(download_dir.glob("OPERA*.nc"))
    if not products:
        raise RuntimeError(f"No OPERA*.nc in {download_dir}")
    work_dir = download_dir.parent
    output = work_dir / "geometry" / "los_enu.tif"
    url = los_url(frame_id)
    with tempfile.TemporaryDirectory(prefix="tmp_disp_s1_static_", dir=work_dir) as temp_dir:
        name = url.rsplit("/", 1)[-1]
        asf.download_url(url, temp_dir, filename=name, session=asf.ASFSession())
        crop_to_product(Path(temp_dir) / name, products[0], output)
    return output


def main(iargs: list[str] | None = None) -> int:
    """Command line entry point."""
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    download_dir = inps.download_dir.expanduser().resolve()
    if not download_dir.is_dir():
        parser.error(f"download directory not found: {download_dir}")
    try:
        output = run(download_dir, inps.frame_id)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Line-of-sight vectors: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
