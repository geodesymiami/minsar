#!/usr/bin/env python3
"""Check that the files of a Sentinel-1 topsStack needed by a processing step still exist (scratch purge)."""

import argparse
import datetime
import os
import re
import shlex
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

STACK_OPTIONS_FILE = 'stackSentinel_options.txt'
MISSING_FILES_FILE = 'missing_stack_files.txt'
REMOVED_DATES_FILE = 'removed_dates.txt'
ISCE_PRODUCT_DIRS = ['reference', 'coreg_secondarys', 'merged']
GEOMETRY_NAMES = ['hgt', 'lat', 'lon', 'los', 'shadowMask']
IFGRAM_FILES = ['filt_fine.unw', 'filt_fine.cor', 'filt_fine.unw.conncomp']
MAX_PATHS_SHOWN = 5

EXIT_COMPLETE = 0
EXIT_INCOMPLETE = 1
EXIT_NO_PRODUCTS = 2
EXIT_COMPLETE_NO_NEW_DATES = 3

EXAMPLES = """Examples:
  check_stack_completeness.py $PWD --update --mintpy --download-dir $PWD/BURST
  check_stack_completeness.py $PWD --mintpy
  check_stack_completeness.py $SCRATCHDIR/GalapagosSenA106 --miaplpy --download-dir $SCRATCHDIR/GalapagosSenA106/BURST
"""


def create_parser():
    """Return the command line parser."""
    parser = argparse.ArgumentParser(description='Check that the stack files needed by a step exist. Exit 0 complete, 1 incomplete, 2 no ISCE products, 3 complete and no new dates (--update).', epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('work_dir', metavar='WORK_DIR', type=Path, help='project directory')
    parser.add_argument('--update', action='store_true', help='files needed to add new dates to the stack')
    parser.add_argument('--mintpy', action='store_true', help='files loaded by MintPy')
    parser.add_argument('--miaplpy', action='store_true', help='files loaded by MiaplPy')
    parser.add_argument('--download-dir', dest='download_dir', metavar='DIR', type=Path, help='directory with the SAFE files (default: slc_directory of the stack, else not checked)')
    return parser


class Report:
    """Missing files, grouped for the summary."""

    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.groups = {}
        self.seen = set()

    def require(self, group, path):
        """Count path under group; record it as missing if it does not exist or is empty."""
        if path in self.seen:
            return
        self.seen.add(path)
        checked, missing = self.groups.setdefault(group, [0, []])
        self.groups[group][0] = checked + 1
        if not path.is_file() or path.stat().st_size == 0:
            missing.append(self.relative(path))

    def add_missing(self, group, item):
        """Record an item that has no single path (missing SAFE, missing pair)."""
        self.groups.setdefault(group, [0, []])
        self.groups[group][0] += 1
        self.groups[group][1].append(str(item))

    def relative(self, path):
        try:
            return str(path.relative_to(self.work_dir))
        except ValueError:
            return str(path)

    def missing_count(self):
        return sum(len(missing) for _, missing in self.groups.values())

    def summary_lines(self):
        lines = []
        for group, (checked, missing) in self.groups.items():
            if not missing:
                continue
            lines.append(f'{group}: {len(missing)} of {checked} missing')
            lines.extend(f'  {item}' for item in missing[:MAX_PATHS_SHOWN])
            if len(missing) > MAX_PATHS_SHOWN:
                lines.append('  ...')
        return lines

    def all_missing(self):
        return [item for _, missing in self.groups.values() for item in missing]


def stack_dir(work_dir):
    """Return the project that owns the ISCE products: work_dir, or the project its merged/ links to (minsarApp.bash --stack)."""
    return (work_dir / 'merged').resolve().parent


def stack_options(work_dir):
    """Return the stackSentinel.py options of the stack as a dict, from the options file or the last log entry."""
    text = ''
    options_file = work_dir / STACK_OPTIONS_FILE
    log_file = work_dir / 'log'
    if options_file.is_file():
        text = options_file.read_text().strip()
    elif log_file.is_file():
        for line in log_file.read_text(errors='replace').splitlines():
            if '+ stackSentinel.py ' in line:
                text = line.split('stackSentinel.py ', 1)[1]
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    options = {}
    for i, token in enumerate(tokens):
        if token.startswith('--') and i + 1 < len(tokens) and not tokens[i + 1].startswith('--'):
            options[token[2:]] = tokens[i + 1]
    return options


def reference_date(work_dir):
    """Return the stack reference date YYYYMMDD from the reference metadata, else from the baseline directories."""
    for xml_file in sorted((work_dir / 'reference').glob('IW*.xml')):
        try:
            for prop in ET.parse(xml_file).iter('property'):
                if prop.get('name') == 'burststartutc':
                    return prop.findtext('value').strip().split()[0].replace('-', '')
        except (ET.ParseError, AttributeError, IndexError):
            continue
    baseline_dirs = sorted(d.name for d in (work_dir / 'baselines').glob('[0-9]*_[0-9]*'))
    if baseline_dirs:
        return baseline_dirs[0].split('_')[0]
    return None


def removed_dates(work_dir):
    """Return the dates check_job_outputs.py removed from the stack."""
    removed_file = work_dir / 'run_files' / REMOVED_DATES_FILE
    if not removed_file.is_file():
        return set()
    return set(re.findall(r'removing (\d{8})\b', removed_file.read_text(errors='replace')))


def coregistered_dates(work_dir):
    """Return the sorted dates in coreg_secondarys that were not removed from the stack."""
    removed = removed_dates(work_dir)
    return sorted(d.name for d in (work_dir / 'coreg_secondarys').glob('[0-9]*') if d.is_dir() and re.fullmatch(r'\d{8}', d.name) and d.name not in removed)


def reference_swaths(work_dir):
    """Return {swath: number of bursts} of the reference."""
    swaths = {}
    for swath_dir in sorted((work_dir / 'reference').glob('IW[1-3]')):
        swaths[swath_dir.name] = len(list(swath_dir.glob('burst_*.slc.xml')))
    return swaths


def safe_dates(download_dir):
    """Return the dates that have a SAFE directory or zip file in download_dir."""
    dates = set()
    if download_dir and download_dir.is_dir():
        for entry in download_dir.iterdir():
            if entry.name.startswith('S1') and entry.suffix in ('.SAFE', '.zip'):
                match = re.search(r'_(\d{8})T', entry.name)
                if match:
                    dates.add(match.group(1))
    return dates


def check_reference(report, work_dir, swaths, nesd):
    """Reference metadata, read by every step and by MintPy and MiaplPy."""
    if not swaths:
        report.add_missing('reference', 'reference/IW*')
    for swath, num_bursts in swaths.items():
        report.require('reference', work_dir / 'reference' / f'{swath}.xml')
        if num_bursts == 0:
            report.add_missing('reference', f'reference/{swath}/burst_*.slc.xml')
        if nesd and (work_dir / 'reference' / 'overlap' / swath).is_dir():
            for position in ['top', 'bottom']:
                report.require('reference', work_dir / 'reference' / 'overlap' / f'{swath}_{position}.xml')


def check_update(report, work_dir, download_dir, swaths, dates, ref_date, options):
    """Files read by the run files of a stack update."""
    nesd = options.get('coregistration', 'NESD').upper() == 'NESD' if options else (work_dir / 'misreg').is_dir()
    check_reference(report, work_dir, swaths, nesd)

    for swath, num_bursts in swaths.items():
        for name in ['hgt', 'lat', 'lon']:
            for burst in range(1, num_bursts + 1):
                report.require('geom_reference', work_dir / 'geom_reference' / swath / f'{name}_{burst:02d}.rdr')
        for date in dates:
            report.require('coreg_secondarys', work_dir / 'coreg_secondarys' / date / f'{swath}.xml')

    if nesd:
        for kind in ['azimuth', 'range']:
            pair_dirs = sorted((work_dir / 'misreg' / kind / 'pairs').glob('[0-9]*_[0-9]*'))
            if not pair_dirs:
                report.add_missing('misreg', f'misreg/{kind}/pairs/*')
            for pair_dir in pair_dirs:
                report.require('misreg', pair_dir / f'{pair_dir.name}.txt')

    if nesd:
        num_reprocess = 2 * int(options.get('num_overlap_connections', 3))
    else:
        num_reprocess = int(options.get('num_connections', 3))
    # stackSentinel.py reprocesses the last num_reprocess coregistered dates and fails with fewer
    if 0 < len(dates) < num_reprocess:
        report.add_missing('coreg_secondarys', f'{len(dates)} coregistered dates, stack update needs {num_reprocess}')
    if download_dir is None:
        return
    available = safe_dates(download_dir)
    needed = ([ref_date] if ref_date else []) + dates[-num_reprocess:]
    for date in needed:
        report.groups.setdefault('SAFE files', [0, []])[0] += 1
        if date not in available:
            report.groups['SAFE files'][1].append(f'{report.relative(download_dir)}: {date}')


def check_merged_geometry(report, work_dir):
    for name in GEOMETRY_NAMES:
        for suffix in ['.rdr', '.rdr.vrt']:
            report.require('merged/geom_reference', work_dir / 'merged' / 'geom_reference' / (name + suffix))


def check_baselines(report, work_dir, dates, ref_date):
    for date in dates:
        pair = f'{ref_date}_{date}'
        report.require('baselines', work_dir / 'baselines' / pair / f'{pair}.txt')


def check_mintpy(report, work_dir, swaths, dates, ref_date):
    """Files read by MintPy load_data."""
    for swath in swaths:
        report.require('reference', work_dir / 'reference' / f'{swath}.xml')
    ifgram_dir = work_dir / 'merged' / 'interferograms'
    pairs = sorted(d.name for d in ifgram_dir.glob('[0-9]*_[0-9]*') if d.is_dir())
    if not pairs:
        report.add_missing('merged/interferograms', 'merged/interferograms/*')
    for pair in pairs:
        for name in IFGRAM_FILES:
            for suffix in ['', '.vrt', '.xml']:
                report.require('merged/interferograms', ifgram_dir / pair / (name + suffix))
    all_dates = sorted(set(dates) | ({ref_date} if ref_date else set()))
    for date1, date2 in zip(all_dates[:-1], all_dates[1:]):
        if f'{date1}_{date2}' not in pairs:
            report.add_missing('merged/interferograms', f'merged/interferograms/{date1}_{date2}')
    check_merged_geometry(report, work_dir)
    check_baselines(report, work_dir, dates, ref_date)


def check_miaplpy(report, work_dir, download_dir, swaths, dates, ref_date):
    """Files read by MiaplPy load_data: merged SLC VRTs and the coregistered bursts behind them."""
    for swath in swaths:
        report.require('reference', work_dir / 'reference' / f'{swath}.xml')
    all_dates = sorted(set(dates) | ({ref_date} if ref_date else set()))
    for date in all_dates:
        report.require('merged/SLC', work_dir / 'merged' / 'SLC' / date / f'{date}.slc.full.vrt')
    for date in dates:
        for swath, num_bursts in swaths.items():
            for burst in range(1, num_bursts + 1):
                report.require('coreg_secondarys bursts', work_dir / 'coreg_secondarys' / date / swath / f'burst_{burst:02d}.slc')
    # the reference bursts are VRTs into the SAFE file
    if download_dir is not None and ref_date and ref_date not in safe_dates(download_dir):
        report.add_missing('SAFE files', f'{report.relative(download_dir)}: {ref_date}')
    check_merged_geometry(report, work_dir)
    check_baselines(report, work_dir, dates, ref_date)


def write_log(work_dir, lines):
    """Append lines to the project log, in the format of the other scripts."""
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H:%M')
    with open(work_dir / 'log', 'a') as f:
        for line in lines:
            f.write(f'{stamp} + {line}\n')


def main(iargs=None):
    """Run the checks and return the exit code."""
    inps = create_parser().parse_args(iargs)
    work_dir = inps.work_dir.resolve()
    if not work_dir.is_dir():
        print(f'Directory not found: {work_dir}', file=sys.stderr)
        return EXIT_INCOMPLETE
    if not (inps.update or inps.mintpy or inps.miaplpy):
        inps.update = inps.mintpy = True

    command = 'check_stack_completeness.py ' + ' '.join(iargs if iargs is not None else sys.argv[1:])
    if not any((work_dir / name).is_dir() for name in ISCE_PRODUCT_DIRS):
        print('check_stack_completeness.py: no ISCE products')
        return EXIT_NO_PRODUCTS

    stack = stack_dir(work_dir)
    options = stack_options(stack)
    download_dir = inps.download_dir
    if 'slc_directory' in options:
        download_dir = Path(os.path.expandvars(options['slc_directory']))
    if download_dir is not None and not download_dir.is_absolute():
        download_dir = stack / download_dir

    swaths = reference_swaths(stack)
    dates = coregistered_dates(stack)
    ref_date = reference_date(stack)

    report = Report(work_dir)
    if not dates:
        report.add_missing('coreg_secondarys', 'coreg_secondarys/<date>')
    if inps.update:
        check_update(report, stack, download_dir, swaths, dates, ref_date, options)
    if inps.mintpy:
        check_mintpy(report, stack, swaths, dates, ref_date)
    if inps.miaplpy:
        check_miaplpy(report, stack, download_dir, swaths, dates, ref_date)

    missing_file = work_dir / MISSING_FILES_FILE
    if report.missing_count() == 0:
        missing_file.unlink(missing_ok=True)
        stack_dates = sorted(set(dates) | ({ref_date} if ref_date else set()))
        available = safe_dates(download_dir)
        if inps.update and available and not available - set(stack_dates):
            message = f'complete, no new dates (stack: {len(stack_dates)} dates, last {stack_dates[-1]}; {download_dir.name}: {len(available)} dates)'
            print(f'check_stack_completeness.py: {message}')
            write_log(work_dir, [f'{command}: {message}'])
            return EXIT_COMPLETE_NO_NEW_DATES
        print('check_stack_completeness.py: complete')
        write_log(work_dir, [command + ': complete'])
        return EXIT_COMPLETE

    missing_file.write_text('\n'.join(report.all_missing()) + '\n')
    lines = ['check_stack_completeness.py: incomplete'] + report.summary_lines() + [f'Full list: {MISSING_FILES_FILE}']
    print('\n'.join(lines))
    write_log(work_dir, [command + ': incomplete'] + [line for line in report.summary_lines() if not line.startswith('  ')])
    return EXIT_INCOMPLETE


if __name__ == '__main__':
    sys.exit(main())
