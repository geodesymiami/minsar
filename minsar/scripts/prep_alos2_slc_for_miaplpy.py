#!/usr/bin/env python3
"""Prepare the co-registered ALOS-2 SLCs of an alosStack project for MiaplPy.

alosStack keeps the resampled SLCs in dates_resampled/<date>/f*/s*/<date>.slc with the flat-earth and
topographic phase still in them (diff_interferogram.py removes it per pair), and the geometry only at
looks 1 (e.g. 1 x 14). MiaplPy needs flattened SLCs and geometry on the SLC grid. For the area of
miaplpy.subset.lalo this writes:

  merged/SLC/<YYYYMMDD>/<YYYYMMDD>.slc         SLC * exp(j 4 pi rangePixelSize / wavelength * rg_rect.off)
  merged/geom_reference/<ref>_1rlks_1alks.*    hgt, lat, lon, los interpolated to the SLC lines
  merged/geom_reference/waterMask.rdr          1 land, 0 water
  merged/reference/<ref>.track.xml             track metadata with start range / time of the cropped area
  merged/baselines/<ref>_<date>.txt            perpendicular baselines of baseline/baseline_center.txt, stripmapStack format

One frame and one swath only.
"""

import argparse
import datetime
import re
import shutil
import sys
from pathlib import Path

import numpy as np

from minsar.utils.template_looks import _active_value

MARGIN_ROWS, MARGIN_COLS = 2, 20   # looks 1 pixels around the area

EXAMPLE = """
Examples:
    prep_alos2_slc_for_miaplpy.py $TE/TamboraAlos2D25.template
    prep_alos2_slc_for_miaplpy.py $TE/TamboraAlos2D25.template --work-dir $SCRATCHDIR/TamboraAlos2D25
"""


def create_parser():
    parser = argparse.ArgumentParser(description="Write flattened ALOS-2 SLCs and full-resolution geometry of miaplpy.subset.lalo into merged/ for MiaplPy.",
                                     epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("template", metavar="TEMPLATE", help="template file with miaplpy.subset.lalo")
    parser.add_argument("--work-dir", type=Path, default=Path.cwd(), help="project directory (default: current directory)")
    return parser


def xml_value(xml_file, name):
    """Value of a property in an ISCE xml file (first match, case-insensitive name)."""
    match = re.search(rf'(?is)<property name="{name}">(?:.*?<value>(.*?)</value>|([^<]+)</property>)', Path(xml_file).read_text())
    if not match:
        raise ValueError(f"no property {name} in {xml_file}")
    return (match.group(1) or match.group(2)).strip()


def image_size(data_file):
    """(length, width) from the ISCE xml of a data file."""
    xml_file = f"{data_file}.xml"
    return int(xml_value(xml_file, "length")), int(xml_value(xml_file, "width"))


def subset_snwe(text):
    """(S, N, W, E) of miaplpy.subset.lalo."""
    value = _active_value(text, "miaplpy.subset.lalo")
    match = re.fullmatch(r"(-?[\d.]+):(-?[\d.]+),(-?[\d.]+):(-?[\d.]+)", value or "")
    if not match:
        raise ValueError(f"miaplpy.subset.lalo is needed as S:N,W:E, got {value}")
    return tuple(float(number) for number in match.groups())


def looks1_box(lat, lon, snwe):
    """(row0, row1, col0, col1) of the area in the looks 1 grid, with a margin; row1 / col1 exclusive."""
    south, north, west, east = snwe
    inside = (lat >= south) & (lat <= north) & (lon >= west) & (lon <= east)
    rows, cols = np.nonzero(inside.any(axis=1))[0], np.nonzero(inside.any(axis=0))[0]
    if rows.size == 0:
        raise ValueError(f"miaplpy.subset.lalo {snwe} is outside the swath")
    length, width = lat.shape
    return (max(rows[0] - MARGIN_ROWS, 0), min(rows[-1] + 1 + MARGIN_ROWS, length),
            max(cols[0] - MARGIN_COLS, 0), min(cols[-1] + 1 + MARGIN_COLS, width))


def to_slc_lines(looks1_data, row0, row1, azimuth_looks, nearest=False, zero_is_invalid=False):
    """Interpolate rows [row0, row1) of a looks 1 array (rows, cols) to the SLC lines they were averaged from.

    Looks 1 row r is the mean of SLC lines r * azimuth_looks ... (r + 1) * azimuth_looks - 1.
    """
    lines = np.arange(row0 * azimuth_looks, row1 * azimuth_looks)
    position = np.clip((lines - (azimuth_looks - 1) / 2) / azimuth_looks, 0, looks1_data.shape[0] - 1)
    if nearest:
        return np.asarray(looks1_data[np.rint(position).astype(int)])
    lower = np.minimum(np.floor(position).astype(int), looks1_data.shape[0] - 2)
    weight = (position - lower)[:, None]
    first, last = lower.min(), lower.max() + 2
    rows = np.asarray(looks1_data[first:last], dtype=np.float64)
    below, above = rows[lower - first], rows[lower - first + 1]
    out = below * (1 - weight) + above * weight
    if zero_is_invalid:
        out[(below == 0) | (above == 0)] = 0
    return out


def write_image(path, data, kind):
    """Write a binary file with ISCE xml and vrt. kind: slc, DOUBLE, FLOAT (2 bands, BIL) or BYTE."""
    import isce  # noqa: F401
    import isceobj

    path.parent.mkdir(parents=True, exist_ok=True)
    data.tofile(path)
    if kind == "slc":
        image = isceobj.createSlcImage()
    else:
        image = isceobj.createImage()
        image.dataType = kind
        image.bands = 2 if data.ndim == 3 else 1
        image.scheme = "BIL" if data.ndim == 3 else "BIP"
    image.setFilename(str(path))
    image.setWidth(data.shape[-1])
    image.setLength(data.shape[0])
    image.setAccessMode("READ")
    image.renderHdr()


def write_cropped_track(track_xml, out_xml, first_line, first_col):
    """Copy the track xml with start range and sensing start of the cropped area. Text edit keeps the comments."""
    text = track_xml.read_text()
    line_interval = float(xml_value(track_xml, "azimuthlineinterval"))
    range_pixel_size = float(xml_value(track_xml, "rangepixelsize"))
    start = datetime.datetime.strptime(xml_value(track_xml, "sensingstart"), "%Y-%m-%d %H:%M:%S.%f")
    new = {"startingrange": float(xml_value(track_xml, "startingrange")) + first_col * range_pixel_size,
           "sensingstart": (start + datetime.timedelta(seconds=first_line * line_interval)).strftime("%Y-%m-%d %H:%M:%S.%f")}
    for name, value in new.items():
        text = re.sub(rf'(?is)(<property name="{name}">.*?<value>).*?(</value>)', rf"\g<1>{value}\g<2>", text, count=1)
    out_xml.parent.mkdir(parents=True, exist_ok=True)
    out_xml.write_text(text)
    return range_pixel_size


def write_baseline_files(baseline_center, out_dir):
    """Write one stripmapStack baseline file per secondary date; MiaplPy reads only that format."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for line in baseline_center.read_text().splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[0].isdigit():
            ref, date, bperp = fields[0], fields[1], fields[3]
            (out_dir / f"20{ref}_20{date}.txt").write_text(f"PERP_BASELINE_BOTTOM {bperp}\nPERP_BASELINE_TOP {bperp}\n")


def main(argv=None):
    args = create_parser().parse_args(argv)
    work = args.work_dir.resolve()
    try:
        snwe = subset_snwe(Path(args.template).read_text())
        ref = xml_value(work / "alosStack.xml", "reference date of the stack")
        resampled = work / "dates_resampled"
        slc_files = {path.parent.parent.parent.name: path for path in sorted(resampled.glob("*/f*_*/s*/*.slc"))}
        if len(list(resampled.glob("*/f*_*/s*/*.slc"))) != len(slc_files) or ref not in slc_files:
            raise ValueError(f"need one frame and one swath per date, with reference date {ref}, in {resampled}")
        geom_dir = resampled / ref / "insar"
        lat_file = next(iter(sorted(geom_dir.glob(f"{ref}_1rlks_*alks.lat"))), None)
        if lat_file is None:
            raise ValueError(f"no {ref}_1rlks_*alks.lat in {geom_dir}")
        looks1 = re.search(r"_(1rlks_(\d+)alks)\.lat$", lat_file.name)
        suffix, azimuth_looks = looks1.group(1), int(looks1.group(2))
        length1, width = image_size(lat_file)
        slc_length = image_size(slc_files[ref])[0]

        def looks1_map(name, dtype, bands=1):
            shape = (length1, bands, width) if bands > 1 else (length1, width)
            return np.memmap(name, dtype=dtype, mode="r", shape=shape)

        lat = looks1_map(lat_file, np.float64)
        lon = looks1_map(geom_dir / f"{ref}_{suffix}.lon", np.float64)
        row0, row1, col0, col1 = looks1_box(lat, lon, snwe)
    except (ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    line0, line1 = row0 * azimuth_looks, row1 * azimuth_looks
    print(f"SLC lines {line0}:{line1}, samples {col0}:{col1} of {slc_length} x {width}; {len(slc_files)} dates")

    merged = work / "merged"
    for name in ("SLC", "geom_reference", "reference", "baselines"):
        shutil.rmtree(merged / name, ignore_errors=True)
    write_baseline_files(work / "baseline" / "baseline_center.txt", merged / "baselines")

    track_xml = resampled / ref / f"{ref}.track.xml"
    range_pixel_size = write_cropped_track(track_xml, merged / "reference" / track_xml.name, line0, col0)
    for frame_xml in (resampled / ref).glob(f"f*_*/{ref}.frame.xml"):
        (merged / "reference" / frame_xml.parent.name).mkdir()
        shutil.copy(frame_xml, merged / "reference" / frame_xml.parent.name)
    phase_per_pixel = 4 * np.pi * range_pixel_size / float(xml_value(track_xml, "radarwavelength"))

    out_geom = merged / "geom_reference"
    columns = slice(col0, col1)
    for ext in ("hgt", "lat", "lon"):
        data = to_slc_lines(looks1_map(geom_dir / f"{ref}_{suffix}.{ext}", np.float64)[:, columns], row0, row1, azimuth_looks)
        write_image(out_geom / f"{ref}_1rlks_1alks.{ext}", data, "DOUBLE")
    los = looks1_map(geom_dir / f"{ref}_{suffix}.los", np.float32, bands=2)
    data = np.stack([to_slc_lines(los[:, band, columns], row0, row1, azimuth_looks) for band in (0, 1)], axis=1)
    write_image(out_geom / f"{ref}_1rlks_1alks.los", data.astype(np.float32), "FLOAT")
    water_body = to_slc_lines(looks1_map(geom_dir / f"{ref}_{suffix}.wbd", np.int8)[:, columns], row0, row1, azimuth_looks, nearest=True)
    write_image(out_geom / "waterMask.rdr", (water_body == 0).astype(np.uint8), "BYTE")

    for date, slc_file in slc_files.items():
        slc = np.memmap(slc_file, dtype=np.complex64, mode="r", shape=(slc_length, width))[line0:line1, columns]
        if date == ref:
            flat = np.array(slc)
        else:
            offset_file = resampled / date / "insar" / f"{date}_{suffix}_rg_rect.off"
            offset = to_slc_lines(looks1_map(offset_file, np.float32)[:, columns], row0, row1, azimuth_looks, zero_is_invalid=True)
            flat = (slc * np.exp(1j * phase_per_pixel * offset) * (offset != 0)).astype(np.complex64)
        write_image(merged / "SLC" / f"20{date}" / f"20{date}.slc", flat, "slc")
    print(f"wrote {len(slc_files)} SLCs to {merged / 'SLC'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
