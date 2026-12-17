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

One frame. The SLCs exist per swath only: a subset over several swaths is cut along the swath edges, and every
swath with more than 10% of the subset is prepared on its own (--swath N, into merged_swath<N>/).
"""

import argparse
import datetime
import re
import shutil
import sys
from pathlib import Path

import numpy as np

from minsar.scripts.add_alos2_track_number import insert_track_number, template_track_number
from minsar.utils.template_looks import _active_value

MARGIN_ROWS, MARGIN_COLS = 2, 20   # looks 1 pixels around the area
MINIMUM_SWATH_SHARE = 0.10         # of the subset; swaths below it are not prepared
BLOCK_ROWS = 100                   # looks 1 rows of SLC lines read at a time

EXAMPLE = """
Examples:
    prep_alos2_slc_for_miaplpy.py $TE/TamboraAlos2D25.template
    prep_alos2_slc_for_miaplpy.py $TE/TamboraAlos2D25.template --work-dir $SCRATCHDIR/TamboraAlos2D25
    prep_alos2_slc_for_miaplpy.py $TE/AgamSenyarAlos2D37.template --list-swaths
    prep_alos2_slc_for_miaplpy.py $TE/AgamSenyarAlos2D37.template --swath 2
"""


def create_parser():
    parser = argparse.ArgumentParser(description="Write flattened ALOS-2 SLCs and full-resolution geometry of miaplpy.subset.lalo into merged/ for MiaplPy.",
                                     epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("template", metavar="TEMPLATE", help="template file with miaplpy.subset.lalo")
    parser.add_argument("--work-dir", type=Path, default=Path.cwd(), help="project directory (default: current directory)")
    parser.add_argument("--swath", type=int, metavar="N", help="prepare the part of the subset in swath N, into merged_swath<N>/")
    parser.add_argument("--list-swaths", action="store_true", help="print the swaths with more than 10%% of the subset, largest first, and exit")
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


def xml_values(xml_file, name):
    """All values of a property in an ISCE xml file, in file order."""
    return re.findall(rf'(?is)<property name="{name}">\s*<value>(.*?)</value>', Path(xml_file).read_text())


def swath_boxes(frame_xml, track_xml, swath_names):
    """{swath: (first_col, first_line, width, length)} of the resampled swath SLCs in track SLC coordinates.

    frame.xml lists the frame first, then its swaths in swath order. All share the pixel sizes of the track.
    """
    def seconds(text):
        return datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f")

    range_pixel_size = float(xml_value(track_xml, "rangepixelsize"))
    line_interval = float(xml_value(track_xml, "azimuthlineinterval"))
    track_range, track_start = float(xml_value(track_xml, "startingrange")), seconds(xml_value(track_xml, "sensingstart"))
    ranges, starts = xml_values(frame_xml, "startingrange")[1:], xml_values(frame_xml, "sensingstart")[1:]
    widths, lengths = xml_values(frame_xml, "numberofsamples")[1:], xml_values(frame_xml, "numberoflines")[1:]
    if not len(swath_names) == len(ranges) == len(starts) == len(widths) == len(lengths):
        raise ValueError(f"{frame_xml} does not describe the {len(swath_names)} swaths {' '.join(swath_names)}")
    boxes = {}
    for name, start_range, start, width, length in zip(swath_names, ranges, starts, widths, lengths):
        col = (float(start_range) - track_range) / range_pixel_size
        line = (seconds(start) - track_start).total_seconds() / line_interval
        if abs(col - round(col)) > 0.01 or abs(line - round(line)) > 0.01:
            raise ValueError(f"swath {name} is not on the track grid: shift {col:.3f} samples, {line:.3f} lines")
        boxes[name] = (round(col), round(line), int(width), int(length))
    return boxes


def swaths_to_run(boxes, col0, col1, pixels_per_column):
    """Swaths to prepare, largest part of the subset first, and {swath: share of the subset pixels}.

    Subset inside one swath: that swath (in a swath overlap the one with the larger distance to its edge).
    Else every swath with more than MINIMUM_SWATH_SHARE of the subset, at least the one with the largest share.
    """
    inside = {name: min(col0 - first_col, first_col + width - col1) for name, (first_col, _, width, _) in boxes.items()
              if first_col <= col0 and col1 <= first_col + width}
    if inside:
        return [max(inside, key=inside.get)], {name: 1.0 for name in inside}
    total = pixels_per_column.sum()
    shares = {name: pixels_per_column[max(first_col, 0):first_col + width].sum() / total for name, (first_col, _, width, _) in boxes.items()}
    shares = {name: share for name, share in shares.items() if share > 0}
    ranked = sorted(shares, key=shares.get, reverse=True)
    return [name for index, name in enumerate(ranked) if index == 0 or shares[name] > MINIMUM_SWATH_SHARE], shares


def subset_snwe(text):
    """(S, N, W, E) of miaplpy.subset.lalo."""
    value = _active_value(text, "miaplpy.subset.lalo")
    match = re.fullmatch(r"(-?[\d.]+):(-?[\d.]+),(-?[\d.]+):(-?[\d.]+)", value or "")
    if not match:
        raise ValueError(f"miaplpy.subset.lalo is needed as S:N,W:E, got {value}")
    return tuple(float(number) for number in match.groups())


def looks1_box(lat, lon, snwe):
    """(row0, row1, col0, col1) of the area in the looks 1 grid, with a margin; row1 / col1 exclusive. Also the area pixels per column."""
    south, north, west, east = snwe
    inside = (lat >= south) & (lat <= north) & (lon >= west) & (lon <= east)
    rows, cols = np.nonzero(inside.any(axis=1))[0], np.nonzero(inside.any(axis=0))[0]
    if rows.size == 0:
        raise ValueError(f"miaplpy.subset.lalo {snwe} is outside the swath")
    length, width = lat.shape
    return (max(rows[0] - MARGIN_ROWS, 0), min(rows[-1] + 1 + MARGIN_ROWS, length),
            max(cols[0] - MARGIN_COLS, 0), min(cols[-1] + 1 + MARGIN_COLS, width), inside.sum(axis=0))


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
    path.parent.mkdir(parents=True, exist_ok=True)
    data.tofile(path)
    write_image_header(path, data.shape[0], data.shape[-1], kind, bands=2 if data.ndim == 3 else 1)


def write_image_header(path, length, width, kind, bands=1):
    """ISCE xml and vrt of a binary file."""
    import isce  # noqa: F401
    import isceobj

    if kind == "slc":
        image = isceobj.createSlcImage()
    else:
        image = isceobj.createImage()
        image.dataType = kind
        image.bands = bands
        image.scheme = "BIL" if bands == 2 else "BIP"
    image.setFilename(str(path))
    image.setWidth(width)
    image.setLength(length)
    image.setAccessMode("READ")
    image.renderHdr()


def write_cropped_track(track_xml, out_xml, first_line, first_col, track_number):
    """Copy the track xml with start range and sensing start of the cropped area, and the track number (needed by save_hdfeos5)."""
    text = insert_track_number(track_xml.read_text(), track_number, track_xml)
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
    track_number = template_track_number(args.template)
    try:
        snwe = subset_snwe(Path(args.template).read_text())
        ref = xml_value(work / "alosStack.xml", "reference date of the stack")
        resampled = work / "dates_resampled"
        frame_dirs = sorted((resampled / ref).glob("f*_*"))
        if len(frame_dirs) != 1:
            raise ValueError(f"need one frame, found {len(frame_dirs)} in {resampled / ref}")
        frame = frame_dirs[0].name
        swath_names = sorted(path.name for path in frame_dirs[0].glob("s*") if path.is_dir())
        geom_dir = resampled / ref / "insar"
        lat_file = next(iter(sorted(geom_dir.glob(f"{ref}_1rlks_*alks.lat"))), None)
        if lat_file is None:
            raise ValueError(f"no {ref}_1rlks_*alks.lat in {geom_dir}")
        looks1 = re.search(r"_(1rlks_(\d+)alks)\.lat$", lat_file.name)
        suffix, azimuth_looks = looks1.group(1), int(looks1.group(2))
        length1, width = image_size(lat_file)

        def looks1_map(name, dtype, bands=1):
            shape = (length1, bands, width) if bands > 1 else (length1, width)
            return np.memmap(name, dtype=dtype, mode="r", shape=shape)

        lat = looks1_map(lat_file, np.float64)
        lon = looks1_map(geom_dir / f"{ref}_{suffix}.lon", np.float64)
        row0, row1, col0, col1, pixels_per_column = looks1_box(lat, lon, snwe)

        track_xml = resampled / ref / f"{ref}.track.xml"
        boxes = swath_boxes(frame_dirs[0] / f"{ref}.frame.xml", track_xml, swath_names)
        swaths, shares = swaths_to_run(boxes, col0, col1, pixels_per_column)
        if args.list_swaths:
            print(" ".join(name.lstrip("s") for name in swaths))
            return 0
        if args.swath is None and len(swaths) > 1:
            raise ValueError(f"miaplpy.subset.lalo covers swaths {' '.join(name.lstrip('s') for name in swaths)}: use --swath")
        swath = f"s{args.swath}" if args.swath is not None else swaths[0]
        if swath not in shares:
            raise ValueError(f"miaplpy.subset.lalo {snwe} is outside swath {swath}")
        swath_col, swath_line, swath_width, swath_length = boxes[swath]
        if shares[swath] < 1:
            percent = min(95, max(5, int(round(shares[swath] * 20)) * 5))
            print(f"miaplpy.subset.lalo spans swaths {', '.join(sorted(shares))}: swath {swath.lstrip('s')} has about {percent}% of the area")
            col0, col1 = max(col0, swath_col), min(col1, swath_col + swath_width)
        # looks 1 rows whose SLC lines are all inside the swath
        row0 = max(row0, -(-swath_line // azimuth_looks))
        row1 = min(row1, (swath_line + swath_length) // azimuth_looks)
        if row0 >= row1:
            raise ValueError(f"miaplpy.subset.lalo {snwe} is outside swath {swath}")
        dates = sorted(path.name for path in resampled.iterdir() if (path / frame).is_dir())
        slc_files = {date: resampled / date / frame / swath / f"{date}.slc" for date in dates}
        missing = [date for date, path in slc_files.items() if not path.is_file()]
        if missing or ref not in slc_files:
            raise ValueError(f"no swath {swath} SLC for {' '.join(missing) or ref} in {resampled}")
    except (ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    line0, line1 = row0 * azimuth_looks, row1 * azimuth_looks
    swath_lines, swath_columns = slice(line0 - swath_line, line1 - swath_line), slice(col0 - swath_col, col1 - swath_col)
    print(f"swath {swath}, SLC lines {swath_lines.start}:{swath_lines.stop}, samples {swath_columns.start}:{swath_columns.stop} "
          f"of {swath_length} x {swath_width}; {len(slc_files)} dates")

    merged = work / ("merged" if args.swath is None else f"merged_swath{args.swath}")
    for name in ("SLC", "geom_reference", "reference", "baselines"):
        shutil.rmtree(merged / name, ignore_errors=True)
    write_baseline_files(work / "baseline" / "baseline_center.txt", merged / "baselines")

    range_pixel_size = write_cropped_track(track_xml, merged / "reference" / track_xml.name, line0, col0, track_number)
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

    del data, water_body
    for date, slc_file in slc_files.items():
        offsets = None if date == ref else looks1_map(resampled / date / "insar" / f"{date}_{suffix}_rg_rect.off", np.float32)
        out_file = merged / "SLC" / f"20{date}" / f"20{date}.slc"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        slc_width = image_size(slc_file)[1]
        # in blocks of lines: a whole swath SLC (5 GB) and the area in memory do not fit on a login node
        with open(slc_file, "rb") as slc_in, open(out_file, "wb") as slc_out:
            for block_row0 in range(row0, row1, BLOCK_ROWS):
                block_row1 = min(block_row0 + BLOCK_ROWS, row1)
                first_line, line_count = block_row0 * azimuth_looks - swath_line, (block_row1 - block_row0) * azimuth_looks
                slc_in.seek(first_line * slc_width * 8)
                slc = np.fromfile(slc_in, dtype=np.complex64, count=line_count * slc_width).reshape(line_count, slc_width)[:, swath_columns]
                if offsets is not None:
                    offset = to_slc_lines(offsets[:, columns], block_row0, block_row1, azimuth_looks, zero_is_invalid=True)
                    slc = (slc * np.exp(1j * phase_per_pixel * offset) * (offset != 0)).astype(np.complex64)
                slc.tofile(slc_out)
        write_image_header(out_file, line1 - line0, col1 - col0, "slc")
    print(f"wrote {len(slc_files)} SLCs to {merged / 'SLC'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
