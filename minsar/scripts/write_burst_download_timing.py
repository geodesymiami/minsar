#!/usr/bin/env python3
"""
Append the timing of a burst2stack run to <dir>/download_timing.txt (layout of granule_pipeline.py).

One line per date, read from burst2stack_YYYYMMDD.e: download_s is "Downloading data..." to
"Download complete.", unpack_s is "Creating SAFEs..." to "SAFEs created!", GB is the size of the
burst GeoTIFFs of that date. A date that was retried shows its last try.
"""

import argparse
import datetime
import glob
import os
import re
from pathlib import Path

from minsar.utils.granule_pipeline import TimingLog, format_timing_block

EXAMPLE = """Examples:
  write_burst_download_timing.py BURST
  write_burst_download_timing.py BURST --since 1796500000
"""

LOG_LINE = re.compile(r'^(\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2} [AP]M) - \w+ - (.*)$')
EVENTS = {'Downloading data': 'download_start', 'Download complete': 'download_end', 'Creating SAFEs': 'pack_start', 'SAFEs created': 'pack_end'}


def create_parser():
    parser = argparse.ArgumentParser(description='Append burst2stack download and SAFE-creation times to download_timing.txt.',
                                     formatter_class=argparse.RawTextHelpFormatter, epilog=EXAMPLE)
    parser.add_argument('burst_dir', metavar='DIR', help='directory with burst2stack_YYYYMMDD.e and the burst GeoTIFFs')
    parser.add_argument('--since', type=float, default=0, metavar='EPOCH', help='only logs modified at or after this time (default: all)')
    return parser


def parse_burst2stack_log(path):
    """Return (event times, number of bursts, last log message) of one burst2stack_YYYYMMDD.e."""
    times, bursts, last_message = {}, None, ''
    for line in Path(path).read_text(errors='replace').splitlines():
        match = LOG_LINE.match(line)
        if not match:
            if line.strip():
                last_message = line.strip()
            continue
        stamp = datetime.datetime.strptime(match.group(1), '%m/%d/%Y %I:%M:%S %p')
        last_message = match.group(2)
        found = re.match(r'Found (\d+) burst', last_message)
        if found:
            bursts = int(found.group(1))
        for text, event in EVENTS.items():
            if last_message.startswith(text):
                times[event] = stamp
    return times, bursts, last_message


def timing_rows(burst_dir, since):
    """Rows for format_timing_block: a download row and, once SAFE creation started, an unpack row per date."""
    rows = []
    for log in sorted(glob.glob(os.path.join(burst_dir, 'burst2stack_[0-9]*.e'))):
        if os.path.getmtime(log) < since:
            continue
        date = re.search(r'burst2stack_(\d{8})\.e$', log).group(1)
        times, bursts, last_message = parse_burst2stack_log(log)
        note = f'{bursts} bursts' if bursts else ''
        if 'download_start' not in times:
            rows.append(dict(granule=date, step='download', attempt=1, status='failed', seconds=0, message=last_message[:200]))
            continue
        downloaded = 'download_end' in times
        end = times.get('download_end') or datetime.datetime.fromtimestamp(os.path.getmtime(log))
        size = sum(os.path.getsize(f) for f in glob.glob(os.path.join(burst_dir, f'*_{date}T*BURST.tif*')))
        rows.append(dict(granule=date, step='download', attempt=1, status='ok' if downloaded else 'failed',
                         seconds=(end - times['download_start']).total_seconds(), bytes_this_attempt=size,
                         message=note if downloaded else last_message[:200]))
        if 'pack_start' in times:
            packed = 'pack_end' in times
            end = times.get('pack_end') or datetime.datetime.fromtimestamp(os.path.getmtime(log))
            rows.append(dict(granule=date, step='unpack', status='ok' if packed else 'failed',
                             seconds=(end - times['pack_start']).total_seconds(), message='' if packed else last_message[:200]))
    return rows


def main(iargs=None):
    inps = create_parser().parse_args(iargs)
    rows = timing_rows(inps.burst_dir, inps.since)
    if not rows:
        return
    timing = TimingLog(inps.burst_dir)
    with open(timing.path, 'w') as f:
        f.write(timing.earlier_runs + format_timing_block(rows, timing.header))


if __name__ == '__main__':
    main()
