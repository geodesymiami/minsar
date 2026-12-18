#!/usr/bin/env python3
"""Per-date SAFE coverage: required subswaths, AOI coverage, azimuth extras.

Writes check results (not decisions) under SLC/coverage_check/:

  missing_subswath.txt       YYYYMMDD missing=IW2
  aoi_coverage.txt           YYYYMMDD aoi_covered=0.333 expected=1.000 bursts=1
  extra_azimuth_bursts.txt   YYYYMMDD extra=1   (bursts outside the AOI)

aoi_covered is the fraction of the AOI inside the burst footprints of the date (from the
geolocation grid of the annotation XMLs). A date is listed in aoi_coverage.txt when it covers
less than MIN_RELATIVE_AOI_COVERAGE of what the median date covers; the burst count alone
does not matter.

Example:
  check_burst_stack_coverage.py 32.25:32.28,48.92:48.95 SLC
  check_burst_stack_coverage.py 32.25:32.28,48.92:48.95 SLC --required-subswaths 1 2
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Dict, List, Optional, Sequence, Set, Tuple

from shapely.geometry import Polygon
from shapely.ops import unary_union

from minsar.utils.bbox_cli_argv import argv_kw_from_parser, fix_argv_for_negative_bbox_sn_we

SAFE_DATE_RE = re.compile(r'(\d{8})T\d{6}')
IW_RE = re.compile(r'iw([123])', re.IGNORECASE)

COVERAGE_CHECK_DIR = 'coverage_check'
MISSING_SUBSWATH = 'missing_subswath.txt'
AOI_COVERAGE = 'aoi_coverage.txt'
EXTRA_AZIMUTH_BURSTS = 'extra_azimuth_bursts.txt'

# A date missing a sliver of the AOI (e.g. a data take starting one burst later) stays in the stack
MIN_RELATIVE_AOI_COVERAGE = 0.95

_SCRIPT_DIR = Path(__file__).resolve().parent


def _load_sibling_module(name: str):
    path = _SCRIPT_DIR / f'{name}.py'
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'cannot load {path}')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_check_aoi = _load_sibling_module('check_if_bursts_includeAOI')
_check_size = _load_sibling_module('check_file_size')

bbox_sn_we_to_polygon = _check_aoi.bbox_sn_we_to_polygon
_burst_count_from_annotation = _check_size._burst_count_from_annotation


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='Check SLC/*.SAFE subswath set, AOI coverage, and azimuth extras vs AOI.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            'Examples:\n'
            '  check_burst_stack_coverage.py 32.25:32.28,48.92:48.95 SLC\n'
            '  check_burst_stack_coverage.py 32.25:32.28,48.92:48.95 SLC --required-subswaths 1 2'
        ),
    )
    parser.add_argument('bbox', metavar='AOI', help='LAT_S:LAT_N,LON_W:LON_E (S:N,W:E)')
    parser.add_argument('slc_dir', help='Directory containing *.SAFE products')
    parser.add_argument(
        '--required-subswaths',
        type=int,
        nargs='+',
        default=None,
        metavar='N',
        help='Required IW subswath numbers (default: modal set among complete SAFEs)',
    )
    return parser


def _subswaths_in_safe(safe_dir: Path) -> Dict[int, int]:
    """Return {subswath_num: burst_count} from annotation XML burstList counts."""
    counts: Dict[int, int] = {}
    annotation_dir = safe_dir / 'annotation'
    if not annotation_dir.is_dir():
        return counts
    for xml_path in sorted(annotation_dir.glob('*.xml')):
        name = xml_path.name.lower()
        match = IW_RE.search(name)
        if not match:
            continue
        swath = int(match.group(1))
        n = _burst_count_from_annotation(xml_path)
        if n > 0:
            counts[swath] = counts.get(swath, 0) + n
    if counts:
        return counts
    measurement_dir = safe_dir / 'measurement'
    if not measurement_dir.is_dir():
        return counts
    for tiff in sorted(measurement_dir.glob('*.tif*')):
        match = IW_RE.search(tiff.name)
        if match:
            swath = int(match.group(1))
            counts[swath] = counts.get(swath, 0) + 1
    return counts


def _total_bursts(subswath_counts: Dict[int, int]) -> int:
    return sum(subswath_counts.values())


def _burst_footprints_from_annotation(xml_path: Path) -> List[Polygon]:
    """One polygon per pair of consecutive geolocation-grid lines (one per burst in IW SLCs)."""
    root = ET.parse(xml_path).getroot()
    grid: Dict[int, List[Tuple[int, float, float]]] = {}
    for point in root.iter('geolocationGridPoint'):
        line = int(point.find('line').text)
        grid.setdefault(line, []).append(
            (int(point.find('pixel').text), float(point.find('longitude').text), float(point.find('latitude').text))
        )
    rows = [[(lon, lat) for _pixel, lon, lat in sorted(grid[line])] for line in sorted(grid)]
    return [Polygon(first + second[::-1]).buffer(0) for first, second in zip(rows[:-1], rows[1:])]


def _burst_footprints(safe_dir: Path) -> List[Polygon]:
    """Burst footprints of the subswaths that have a measurement TIFF."""
    swaths_with_data = {m.group(1) for m in (IW_RE.search(t.name) for t in (safe_dir / 'measurement').glob('*.tif*')) if m}
    footprints: List[Polygon] = []
    for xml_path in sorted((safe_dir / 'annotation').glob('*.xml')):
        match = IW_RE.search(xml_path.name)
        if match and match.group(1) in swaths_with_data:
            footprints.extend(_burst_footprints_from_annotation(xml_path))
    return footprints


def _date_from_safe(safe_dir: Path) -> Optional[str]:
    match = SAFE_DATE_RE.search(safe_dir.name)
    return match.group(1) if match else None


def _infer_required_subswaths(records: Sequence[dict]) -> Set[int]:
    complete = [r for r in records if r['subswaths']]
    if not complete:
        return set()
    sets = [frozenset(r['subswaths'].keys()) for r in complete]
    modal = Counter(sets).most_common(1)[0][0]
    return set(modal)


def inspect_slc(slc_dir: Path, aoi, required: Set[int]) -> Tuple[List[dict], int]:
    safes = sorted(p for p in slc_dir.glob('*.SAFE') if p.is_dir())
    records: List[dict] = []
    for safe in safes:
        ymd = _date_from_safe(safe)
        if ymd is None:
            continue
        subswaths = _subswaths_in_safe(safe)
        footprints = _burst_footprints(safe)
        aoi_covered = unary_union(footprints).intersection(aoi).area / aoi.area if footprints else 0.0
        records.append({
            'date': ymd,
            'path': safe,
            'subswaths': subswaths,
            'n_bursts': _total_bursts(subswaths),
            'aoi_covered': aoi_covered,
            'extra_azimuth': sum(1 for fp in footprints if not fp.intersects(aoi)),
        })

    if not required:
        required = _infer_required_subswaths(records)

    complete = [r for r in records if r['n_bursts'] > 0]
    expected_covered = median(r['aoi_covered'] for r in complete) if complete else 0.0

    missing_subswath: List[str] = []
    low_coverage: List[str] = []
    extra_azimuth: List[str] = []

    for r in sorted(records, key=lambda x: x['date']):
        ymd = r['date']
        present = set(r['subswaths'].keys())
        if required:
            missing = sorted(required - present)
            if missing:
                missing_subswath.append(
                    f'{ymd} missing=' + ','.join(f'IW{n}' for n in missing)
                )
        if r['aoi_covered'] < MIN_RELATIVE_AOI_COVERAGE * expected_covered:
            low_coverage.append(f'{ymd} aoi_covered={r["aoi_covered"]:.3f} expected={expected_covered:.3f} bursts={r["n_bursts"]}')
        if r['extra_azimuth'] > 0:
            extra_azimuth.append(f'{ymd} extra={r["extra_azimuth"]}')

    out_dir = slc_dir.resolve() / COVERAGE_CHECK_DIR
    out_dir.mkdir(exist_ok=True)
    (out_dir / MISSING_SUBSWATH).write_text(
        ''.join(line + '\n' for line in missing_subswath), encoding='utf-8'
    )
    (out_dir / AOI_COVERAGE).write_text(
        ''.join(line + '\n' for line in low_coverage), encoding='utf-8'
    )
    (out_dir / EXTRA_AZIMUTH_BURSTS).write_text(
        ''.join(line + '\n' for line in extra_azimuth), encoding='utf-8'
    )

    n_issues = len(missing_subswath) + len(low_coverage) + len(extra_azimuth)
    req_str = ','.join(f'IW{n}' for n in sorted(required)) if required else '(none)'
    print(f'slc: {slc_dir.resolve()}')
    print(f'SAFE directories: {len(records)}')
    print(f'Required subswaths: {req_str}')
    print(f'AOI covered by the median date: {expected_covered:.3f}')
    print(f'Dates missing a subswath: {len(missing_subswath)}')
    print(f'Dates covering less than {MIN_RELATIVE_AOI_COVERAGE} of that: {len(low_coverage)}')
    print(f'Dates with bursts outside AOI: {len(extra_azimuth)}')
    print(f'Results: {out_dir}')

    return records, n_issues


def main(argv: Optional[List[str]] = None) -> int:
    parser = create_parser()
    argv = sys.argv[1:] if argv is None else argv
    argv = fix_argv_for_negative_bbox_sn_we(argv, **argv_kw_from_parser(parser), multiple_initial_positionals=True)
    inps = parser.parse_args(argv)
    slc_dir = Path(inps.slc_dir)
    if not slc_dir.is_dir():
        print(f'ERROR: not a directory: {slc_dir}', file=sys.stderr)
        return 2
    try:
        aoi = bbox_sn_we_to_polygon(inps.bbox)
    except Exception as exc:
        print(f'ERROR: bbox parse failed ({inps.bbox!r}): {exc}', file=sys.stderr)
        return 2

    required: Set[int] = set(inps.required_subswaths) if inps.required_subswaths else set()
    _records, n_issues = inspect_slc(slc_dir, aoi, required)
    if not _records:
        print('No *.SAFE directories found.', file=sys.stderr)
        return 1
    return 1 if n_issues else 0


if __name__ == '__main__':
    sys.exit(main())
