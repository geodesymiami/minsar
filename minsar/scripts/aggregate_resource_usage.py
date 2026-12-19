#!/usr/bin/env python3
"""Aggregate the walltimes_memory.log files of many runs into docs/memory_<sensor>_tables.md with suggested job_defaults.cfg rows."""

import argparse
import glob
import math
import os
import re
import socket
import sys
from collections import Counter, defaultdict
from datetime import date
from statistics import median

from minsar.utils import memory_units

DESCRIPTION = """Aggregate walltimes_memory.log files (summarize_resource_usage.py) of all runs of a sensor.

Writes memory_<sensor>_tables.md and memory_<sensor>.png: sources, datasets, per job_defaults.cfg row the measured
memory and walltime against the memory units, and suggested c_memory, s_memory, c_walltime, s_walltime
(line through the runs, raised to cover all of them, x 1.3 for memory and x 2 for walltime).
The section 'Rows to change' (--diff) judges memory only; walltimes are listed for reference. Steps with failed tasks are listed separately.
Reads walltimes_memory.log and the history of completed runs (pic/walltimes_memory/*.log) of each project; a run in both is counted once.
NISAR: ISCE3 runs, rows nisar_<step>, units = dolphin output grid. On Jetstream, --root /data/HDF5EOS uses all uploaded runs.
Nothing is written to job_defaults.cfg. See docs/README_memory.md."""
EXAMPLE = """
Examples:
  aggregate_resource_usage.py --sensor Sentinel1 --outdir $MINSAR_HOME/docs
  aggregate_resource_usage.py --sensor Alos2 --outdir $MINSAR_HOME/docs --diff --exclude par3CameroonAlos2D89 q1EurekaAlos2D170 q20TamboraAlos2D26
  aggregate_resource_usage.py --sensor Sentinel1 --since 2026-12-02 --outdir tmp_memory
  aggregate_resource_usage.py --sensor NISAR --root /data/HDF5EOS --outdir $MINSAR_HOME/docs --diff
"""
SENSORS = {'Sentinel1': memory_units.SENTINEL1, 'Alos2': memory_units.ALOS2, 'NISAR': memory_units.NISAR}
LOG_NAME = 'walltimes_memory.log'
PIC_DIRS = ('', 'pic/', 'mintpy*/pic/', 'miaplpy*/network*/pic/', 'dolphin*/pic/')
LOG_PATTERNS = tuple(f'{pic}{name}' for pic in PIC_DIRS for name in (LOG_NAME, f'{memory_units.HISTORY_DIR}/{memory_units.HISTORY_DIR}_*.log'))
SAFETY_FACTOR = 1.3
WALLTIME_SAFETY_FACTOR = 2.0
MIN_RUNS_FOR_SLOPE = 4
MIN_CORRELATION_FOR_SLOPE = 0.7
MIN_MEMORY_MB = 500
MIN_WALLTIME_SEC = 600
CHANGE_THRESHOLD = 0.2


def nisar_dataset_table(datasets):
    """Return the table lines of the NISAR datasets: dolphin input and output grid, dates, strides, half window."""
    rows = []
    for name, header in sorted(datasets.items()):
        grid = header.get('Grid (length x width)', 'n/a').split()
        rows.append([name, ' x '.join(grid[1:3]) or 'n/a', ' x '.join(grid[4:6]) or 'n/a', fmt(grid_units(header, '').get('output'), '{:.3f}'),
                     header.get('Dates', 'n/a').split()[0], header.get('Strides (y x)', 'n/a'), header.get('Half window (y x)', 'n/a')])
    return table(['Dataset', 'Grid input (length x width)', 'Grid output', '`output` units', 'Dates', 'Strides (y x)', 'Half window (y x)'], rows)


def isce2_dataset_table(datasets, alos2):
    """Return the table lines of the ISCE2 datasets: bursts and looks."""
    rows = []
    for name, header in sorted(datasets.items(), key=lambda item: float(item[1]['Bursts'])):
        units = grid_units(header, '')
        row = [name, header['Bursts']]
        if alos2:
            row += [header['Range looks 1, azimuth looks 1'].replace(' ', ' x '), f"{units['looks1']:.2f}"]
        row += [header['Range looks, azimuth looks'].replace(' ', ' x '), f"{units['looks']:.3f}"]
        rows.append(row)
    header = ['Dataset', 'Burst equivalents = `full` units' if alos2 else 'Bursts = `full` units']
    header += (['Looks 1 (range x azimuth)', '`looks1` units'] if alos2 else []) + ['Final looks (range x azimuth)', '`looks` units']
    return table(header, rows)


def create_parser():
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--sensor", required=True, choices=sorted(SENSORS), help="sensor of the runs")
    parser.add_argument("--root", default=os.getenv('SCRATCHDIR'), help="directory with the project directories (default: $SCRATCHDIR)")
    parser.add_argument("--since", default=None, metavar="YYYY-MM-DD", help="only runs of this date or later (date of the newest time log)")
    parser.add_argument("--exclude", nargs="+", default=[], metavar="PROJECT", help="projects to leave out (e.g. tests whose memory_units.txt does not describe the processed data)")
    parser.add_argument("--diff", action="store_true", help="add the section 'Rows to change' (suggested memory differing by more than 20%% from job_defaults.cfg)")
    parser.add_argument("--outdir", default=".", help="output directory (default: .)")
    return parser


def seconds_of(text):
    """Return seconds of h:mm:ss or m:ss."""
    seconds = 0.0
    for part in text.split(':'):
        seconds = seconds * 60 + float(part)
    return seconds


def hms(seconds):
    seconds = int(math.ceil(seconds))
    return f'{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}'


def grid_units(header, step):
    """Return the units of all grids of a run: full, looks1 (ALOS-2), looks, subset (MiaplPy steps); NISAR: output (dolphin output grid)."""
    if header['Sensor'] == memory_units.NISAR:
        grid = header.get('Grid (length x width)', 'n/a').split()
        return {'output': int(grid[4]) * int(grid[5]) / memory_units.NOMINAL_BURST_SIZE_SAMPLES} if len(grid) == 6 else {}
    full = float(header['Bursts'])
    range_looks, azimuth_looks = (int(v) for v in header['Range looks, azimuth looks'].split())
    units = {'full': full, 'looks': full / (range_looks * azimuth_looks)}
    if 'Range looks 1, azimuth looks 1' in header:
        range_looks1, azimuth_looks1 = (int(v) for v in header['Range looks 1, azimuth looks 1'].split())
        units['looks1'] = full / (range_looks1 * azimuth_looks1)
    subset = header.get('MiaplPy subset (length x width, burst units)', 'n/a')
    if 'miaplpy' in step and subset != 'n/a':
        units['subset'] = float(subset.split()[-1])
    return units


def read_logs(root, sensor, since, exclude):
    """Return (records, datasets, counts). One record per step of a run; steps repeated in several logs of a project are taken once."""
    paths = sorted(path for pattern in LOG_PATTERNS for path in glob.glob(os.path.join(root, '*', pattern)))
    records, datasets, seen = [], {}, set()
    counts = Counter()
    for path in paths:
        try:
            header, steps = memory_units.read_walltimes_memory_log(path)
        except RuntimeError:
            counts['old format'] += 1
            continue
        run_date = header['Run'].split()[0]
        # NISAR runs are ISCE3; Sentinel-1 ISCE3 records have other units and are not fitted yet
        if header.get('Chain', 'ISCE2') != ('ISCE3' if sensor == memory_units.NISAR else 'ISCE2'):
            counts['other chain'] += 1
            continue
        if header['Sensor'] != sensor or (since and run_date < since) or header['Project'] in exclude:
            counts['other sensor or date, excluded'] += 1
            continue
        counts['used'] += 1
        dataset = header['Project'] + (f" ({header.get('Strides (y x)', 'n/a')} / {header.get('Half window (y x)', 'n/a')})" if sensor == memory_units.NISAR else '')
        datasets[dataset] = header
        for step in steps:
            key = (header['Project'], step['step'], step['Tasks'], step['MaxMem'], step['MaxWall'])
            if key in seen:
                continue
            seen.add(key)
            name = re.sub(r'^run_\d+_', '', step['step'])
            records.append({
                'project': header['Project'], 'run_date': run_date, 'log': path, 'step': step['step'],
                'row': step['Row'] if step['Row'] != 'default' else f'default ({name})',
                'tasks': int(step['Tasks']), 'failed': int(step['Failed']),
                'units': None if step['Units'] == 'n/a' else float(step['Units']),
                'all_units': grid_units(header, step['step']),
                'max_mem': float(step['MaxMem']), 'med_mem': float(step['MedMem']), 'max_wall': seconds_of(step['MaxWall']),
                'ppn': step.get('LAUNCHER_PPN', ''), 'unwrapper': step.get('Unwrapper') if step.get('Unwrapper') != 'n/a' else None, 'grid': step.get('Grid'),
                'looks': header.get('Range looks, azimuth looks', 'n/a').replace(' ', ' x '),
            })
    return records, datasets, counts


def correlation(x, y):
    """Return Pearson r, or None when it is undefined."""
    n = len(x)
    if n < 3:
        return None
    mean_x, mean_y = sum(x) / n, sum(y) / n
    var_x = sum((v - mean_x) ** 2 for v in x)
    var_y = sum((v - mean_y) ** 2 for v in y)
    if var_x == 0 or var_y == 0:
        return None
    return sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y)) / math.sqrt(var_x * var_y)


def fit_envelope(x, y, minimum, factor):
    """Return (constant, slope) of a line covering all points, times the factor.

    Slope from least squares when the runs correlate with the units, otherwise 0 (constant = largest value).
    """
    r = correlation(x, y)
    slope = 0.0
    if len(x) >= MIN_RUNS_FOR_SLOPE and r is not None and r >= MIN_CORRELATION_FOR_SLOPE:
        mean_x, mean_y = sum(x) / len(x), sum(y) / len(y)
        slope = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y)) / sum((a - mean_x) ** 2 for a in x)
    constant = max(b - slope * a for a, b in zip(x, y))
    if constant < 0:      # line through the origin covering all points
        constant, slope = 0.0, max(b / a for a, b in zip(x, y) if a > 0)
    return max(minimum, factor * constant), factor * slope


def round_up(value, step):
    return int(math.ceil(value / step) * step)


def round_slope(value):
    """Round up to two significant digits."""
    if value <= 0:
        return 0
    magnitude = 10 ** (math.floor(math.log10(value)) - 1)
    return int(math.ceil(value / max(1, magnitude)) * max(1, magnitude))


def read_cfg_lines(cfg_file):
    """Return {row name: line} of job_defaults.cfg and its column names."""
    lines, columns = {}, None
    with open(cfg_file) as f:
        for line in f:
            fields = line.split()
            if not fields or line.startswith(('#', '-')):
                continue
            if fields[0] == 'jobname':
                columns = fields
            else:
                lines[fields[0]] = line.rstrip('\n')
    return lines, columns


def replace_fields(line, columns, values):
    """Return a job_defaults.cfg line with the given columns replaced, keeping the column positions."""
    tokens = re.split(r'(\s+)', line)      # fields at even positions, the spaces between them at odd ones
    for column, value in values.items():
        i = 2 * columns.index(column)
        width = len(tokens[i - 1]) + len(tokens[i])
        value = str(value)
        tokens[i - 1] = ' ' * max(1, width - len(value))
        tokens[i] = value
    return ''.join(tokens)


def analyze(records, cfg_rows, columns):
    """Return one dict per job_defaults.cfg row (unwrap rows of MiaplPy split by unwrapper) with statistics and suggested values."""
    groups = defaultdict(list)
    for record in records:
        if record['failed'] == 0:
            split = record['unwrapper'] if record['unwrapper'] and record['unwrapper'] not in record['row'] else ''
            groups[(record['row'], split)].append(record)
    results = []
    for (row, split), runs in groups.items():
        current = dict(zip(columns, cfg_rows[row].split())) if row in cfg_rows else None
        with_units = [r for r in runs if r['units'] is not None]
        result = {'row': row, 'split': split, 'runs': runs, 'current': current, 'order': min(r['step'] for r in runs),
                  'r': {grid: correlation([r['all_units'][grid] for r in runs if grid in r['all_units']], [r['max_mem'] for r in runs if grid in r['all_units']]) for grid in memory_units.GRIDS}}
        if with_units:
            x = [r['units'] for r in with_units]
            c_mem, s_mem = fit_envelope(x, [r['max_mem'] for r in with_units], MIN_MEMORY_MB, SAFETY_FACTOR)
            c_wall, s_wall = fit_envelope(x, [r['max_wall'] for r in with_units], MIN_WALLTIME_SEC, WALLTIME_SAFETY_FACTOR)
            result['suggested'] = {'c_memory': round_up(c_mem, 100), 's_memory': round_slope(s_mem), 'c_walltime': hms(round_up(c_wall, 300)), 's_walltime': hms(round_up(s_wall, 5)) if s_wall else '0'}
        results.append(result)
    return sorted(results, key=lambda result: (re.sub(r'^run_\d+_', '', result['order']).startswith('miaplpy'), result['order'], result['split']))


def predicted_memory(values, units):
    return float(values['c_memory']) + units * float(values['s_memory'])


def differs(result):
    """Whether the suggested memory differs by more than the threshold from the current row at the smallest or largest units measured."""
    current, suggested = result['current'], result.get('suggested')
    if not current or not suggested or current['c_memory'] == 'all':
        return False
    units = [r['units'] for r in result['runs'] if r['units'] is not None]
    return any(abs(predicted_memory(suggested, u) - predicted_memory(current, u)) / predicted_memory(current, u) > CHANGE_THRESHOLD for u in (min(units), max(units)))


def fmt(value, pattern='{:.0f}'):
    return 'n/a' if value is None else pattern.format(value)


def table(header, rows):
    lines = ['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header)]
    lines += ['| ' + ' | '.join(str(v) for v in row) + ' |' for row in rows]
    return lines


def unwrap_section(records):
    """Return the lines of the unwrap section: memory per pixel of the unwrapped grid by unwrapper."""
    runs = [r for r in records if r['unwrapper'] and r['grid'] and r['grid'] != 'n/a' and r['failed'] == 0]
    if not runs:
        return []
    lines = ['', '## Unwrapping by unwrapper', '', 'Bytes per pixel = MaxMem / (length x width of the unwrapped interferogram, `Grid`).', '']
    rows, per_unwrapper = [], defaultdict(list)
    for r in sorted(runs, key=lambda r: (r['unwrapper'], r['units'] or 0)):
        length, width = (int(v) for v in r['grid'].split('x'))
        bytes_per_pixel = r['max_mem'] * 1024 ** 2 / (length * width)
        per_unwrapper[r['unwrapper']].append((length * width, bytes_per_pixel))
        rows.append([r['project'], r['step'], r['unwrapper'], r['looks'], r['grid'], f"{length * width / 1e6:.2f}", fmt(r['units'], '{:.3f}'), r['tasks'], f"{r['med_mem']:.0f}", f"{r['max_mem']:.0f}", f"{bytes_per_pixel:.0f}", r['run_date']])
    lines += table(['Dataset', 'Step', 'Unwrapper', 'Looks', 'Grid', 'Mpixel', 'Units', 'Tasks', 'MedMem MB', 'MaxMem MB', 'B/pixel', 'Run date'], rows)
    lines += ['']
    summary = {}
    for unwrapper, values in sorted(per_unwrapper.items()):
        large = [b for pixels, b in values if pixels >= 5e6] or [b for _, b in values]
        summary[unwrapper] = median(large)
        lines.append(f'- {unwrapper}: {len(values)} runs, median {median(b for _, b in values):.0f} B/pixel, grids of 5 Mpixel and more: median {median(large):.0f}, max {max(large):.0f} B/pixel ({len(large)} runs)')
    if 'whirlwind' in summary and 'snaphu' in summary:
        lines.append(f"- **whirlwind / snaphu memory ratio (grids of 5 Mpixel and more): {summary['whirlwind'] / summary['snaphu']:.2f}**")
    return lines


def plot(results, sensor_name, png_file):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    results = [r for r in results if len([run for run in r['runs'] if run['units'] is not None]) >= 3]
    if not results:
        return False
    columns = 4
    n_rows = math.ceil(len(results) / columns)
    fig, axes = plt.subplots(n_rows, columns, figsize=(4 * columns, 3 * n_rows), squeeze=False)
    for ax in axes.flat[len(results):]:
        ax.axis('off')
    for ax, result in zip(axes.flat, results):
        runs = [run for run in result['runs'] if run['units'] is not None]
        x = [run['units'] for run in runs]
        ax.scatter(x, [run['max_mem'] / 1024 for run in runs], s=14, color='#1f4e79', label='MaxMem')
        span = [0, max(x) * 1.05]
        if result['current'] and result['current']['c_memory'] != 'all':
            ax.plot(span, [predicted_memory(result['current'], u) / 1024 for u in span], color='#888888', linestyle='--', linewidth=1, label='current row')
        ax.plot(span, [predicted_memory(result['suggested'], u) / 1024 for u in span], color='#c0504d', linewidth=1, label='suggested')
        grid = result['current']['memory_grid'] if result['current'] else ''
        ax.set_title(result['row'] + (f" ({result['split']})" if result['split'] else ''), fontsize=9)
        ax.set_xlabel(f'units ({grid})', fontsize=8)
        ax.set_ylabel('GB', fontsize=8)
        ax.tick_params(labelsize=7)
        ax.set_ylim(bottom=0)
    axes.flat[0].legend(fontsize=7, frameon=False)
    fig.suptitle(f'{sensor_name}: peak memory per task against memory units ({date.today().isoformat()})', fontsize=11)
    fig.tight_layout()
    fig.savefig(png_file, dpi=110)
    plt.close(fig)
    return True


def main(argv=None):
    parser = create_parser()
    args = parser.parse_args(argv)
    if not args.root:
        parser.error('--root not given and $SCRATCHDIR not set')
    sensor = SENSORS[args.sensor]
    cfg_file = os.path.join(os.environ['MINSAR_HOME'], 'minsar', 'defaults', 'job_defaults.cfg')
    cfg_rows, columns = read_cfg_lines(cfg_file)

    records, datasets, counts = read_logs(args.root, sensor, args.since, args.exclude)
    if not records:
        print(f'ERROR: no {LOG_NAME} of {sensor} in the current format under {args.root}', file=sys.stderr)
        return 1
    results = analyze(records, cfg_rows, columns)

    run_dates = sorted(r['run_date'] for r in records)
    unwrappers = Counter(r['unwrapper'] for r in records if r['unwrapper'])
    command = 'aggregate_resource_usage.py ' + ' '.join(sys.argv[1:] if argv is None else argv)
    lines = [f'# Memory and walltime of {sensor} runs: tables', '',
             f'Generated by `{command}`. Do not edit; findings are in `memory_{args.sensor}.md`, the method in `README_memory.md`.', '',
             '## Sources', '',
             f'- Generated: {date.today().isoformat()} on {os.getenv("PLATFORM_NAME") or socket.gethostname()}, root `{args.root}`' + (f', runs since {args.since}' if args.since else '') + (f", excluded: {' '.join(args.exclude)}" if args.exclude else ''),
             f"- Logs: {counts['used']} used, {counts['old format']} skipped (written before the current format), {len(datasets)} datasets, runs of {run_dates[0]} to {run_dates[-1]}",
             '- Unwrap runs: ' + (', '.join(f'{name} {n}' for name, n in sorted(unwrappers.items())) or 'none'),
             '- Datasets per looks: ' + ', '.join(f'{looks} ({n})' for looks, n in sorted(Counter(h.get('Range looks, azimuth looks', 'n/a').replace(' ', ' x ') for h in datasets.values()).items())) if sensor != memory_units.NISAR else '- Datasets per strides / half window: ' + ', '.join(f'{k} ({n})' for k, n in sorted(Counter(f"{h.get('Strides (y x)', 'n/a')} / {h.get('Half window (y x)', 'n/a')}" for h in datasets.values()).items())),
             '', '## Datasets', '', 'Units: grid in Sentinel-1 burst sizes (23811 x 1505 samples).', '']

    lines += nisar_dataset_table(datasets) if sensor == memory_units.NISAR else isce2_dataset_table(datasets, sensor == memory_units.ALOS2)

    lines += ['', '## Steps', '',
              f'Runs without failed tasks. MaxMem: largest task of a run. r: correlation of MaxMem with the units of each grid. Suggested: line covering all runs x {SAFETY_FACTOR} (walltime x {WALLTIME_SAFETY_FACTOR:g})'
              f' (slope only with {MIN_RUNS_FOR_SLOPE} or more runs and r of {MIN_CORRELATION_FOR_SLOPE} or more with the grid of the row).', '']
    step_rows = []
    for result in results:
        runs = result['runs']
        mems = sorted(r['max_mem'] for r in runs)
        units = [r['units'] for r in runs if r['units'] is not None]
        current, suggested = result['current'], result.get('suggested')
        step_rows.append([
            result['row'] + (f" ({result['split']})" if result['split'] else ''), current['memory_grid'] if current else 'n/a', len(runs),
            f'{min(units):.3g} to {max(units):.3g}' if units else 'n/a',
            f'{median(mems):.0f}', f'{mems[-1]:.0f}', hms(max(r['max_wall'] for r in runs)),
            ' / '.join(fmt(result['r'][grid], '{:.2f}') for grid in memory_units.GRIDS),
            f"{current['c_memory']} {current['s_memory']}" if current else 'n/a',
            f"{suggested['c_memory']} {suggested['s_memory']}" if suggested else 'n/a',
            f"{current['c_walltime']} {current['s_walltime']}" if current else 'n/a',
            f"{suggested['c_walltime']} {suggested['s_walltime']}" if suggested else 'n/a',
        ])
    lines += table(['Row', 'Grid', 'Runs', 'Units', 'MaxMem median MB', 'MaxMem max MB', 'MaxWall max', 'r ' + ' / '.join(memory_units.GRIDS),
                    'Current c_memory s_memory', 'Suggested c_memory s_memory', 'Current c_walltime s_walltime', 'Suggested c_walltime s_walltime'], step_rows)

    lines += unwrap_section(records)

    failed = [r for r in records if r['failed'] > 0]
    lines += ['', '## Steps with failed tasks', '', 'Not used above: the peak of a failed step is a lower bound.', '']
    if failed:
        lines += table(['Dataset', 'Step', 'Tasks', 'Failed', 'Units', 'MaxMem MB', 'LAUNCHER_PPN', 'Run date'],
                       [[r['project'], r['step'], r['tasks'], r['failed'], fmt(r['units'], '{:.3f}'), f"{r['max_mem']:.0f}", r['ppn'], r['run_date']] for r in failed])
    else:
        lines.append('None.')

    diff_lines = []
    if args.diff:
        diff_lines = ['', '## Rows to change', '',
                      f'Rows whose suggested memory differs by more than {CHANGE_THRESHOLD:.0%} from `job_defaults.cfg` at the smallest or largest units measured.'
                      ' Lines in `job_defaults.cfg` format: current, then suggested. Rows with few runs: check before accepting.', '', '```']
        changed = [result for result in results if differs(result) and not result['split']]
        for result in changed:
            line = cfg_rows[result['row']]
            diff_lines += [f"# {result['row']}: {len(result['runs'])} runs", line, replace_fields(line, columns, {column: result['suggested'][column] for column in ('c_memory', 's_memory')})]
        diff_lines += ['```'] if changed else ['# none', '```']
        lines += diff_lines

    os.makedirs(args.outdir, exist_ok=True)
    png_file = os.path.join(args.outdir, f'memory_{args.sensor}.png')
    if plot([r for r in results if 'suggested' in r], sensor, png_file):
        lines += ['', f'![MaxMem against units](memory_{args.sensor}.png)']
    out_file = os.path.join(args.outdir, f'memory_{args.sensor}_tables.md')
    with open(out_file, 'w') as f:
        f.write('\n'.join(lines) + '\n')
    print(out_file)
    print('\n'.join(diff_lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
