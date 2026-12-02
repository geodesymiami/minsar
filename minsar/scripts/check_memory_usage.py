#!/usr/bin/env python3
"""Check from walltimes_memory.log of a run whether the memory of the nodes was well used."""

import argparse
import glob
import os
import sys

from minsar.utils import memory_units
from minsar.utils import process_utilities as putils
from minsar.utils.unwrap_memory import load_queue_row

DESCRIPTION = """Check from walltimes_memory.log whether the node memory was well used. One line per step with several tasks.

node_fill: tasks per node x MaxMem / usable memory (0.9 x MEM_PER_NODE of queues.cfg).
predicted: c_memory + Units x s_memory of the job_defaults.cfg row.
limit:     what sets the tasks per node, cores (cores // num_threads) or memory (usable memory // predicted).
verdict:   FAILED     tasks failed; MaxMem is a lower bound
           OVER       node_fill above 100% or MaxMem above predicted: raise the row
           UNDERUSED  limited by memory and node_fill below 60%: lower the row
           OK         otherwise"""
EXAMPLE = """
Examples:
  check_memory_usage.py
  check_memory_usage.py $SCRATCHDIR/BouldersCreekAlos2D169
  check_memory_usage.py mintpy_5-15_202311-202611/pic/walltimes_memory.log
"""
LOG_NAME = 'walltimes_memory.log'
UNDERUSED_FILL = 0.6


def create_parser():
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("path", nargs="?", default=".", metavar="PROJECT_DIR|LOG", help="project directory (newest walltimes_memory.log) or a walltimes_memory.log (default: .)")
    return parser


def find_log(path):
    """Return the log file: path itself, or the newest walltimes_memory.log of a project directory."""
    if os.path.isfile(path):
        return path
    candidates = []
    for pattern in (LOG_NAME, f'mintpy*/pic/{LOG_NAME}', f'miaplpy*/network*/pic/{LOG_NAME}'):
        candidates.extend(glob.glob(os.path.join(path, pattern)))
    if not candidates:
        raise RuntimeError(f'No {LOG_NAME} found in {path}')
    return max(candidates, key=os.path.getmtime)


def check_step(step, config, cores_per_node, mem_per_node_mb):
    """Return the table row of one step as a dict, verdict None for steps with one task."""
    row = config[step['Row']]
    tasks = int(step['Tasks'])
    max_mem = float(step['MaxMem'])
    ppn = int(step.get('LAUNCHER_PPN', 1))
    tasks_in_job = int(step.get('launcher_file_lines', tasks))
    per_node = max(1, min(ppn, tasks_in_job))    # the launcher fills one node after the other
    usable = memory_units.USABLE_MEMORY_FRACTION * mem_per_node_mb
    fill = per_node * max_mem / usable

    if row['c_memory'] == 'all':
        predicted = mem_per_node_mb
    elif step['Units'] == 'n/a':
        predicted = None
    else:
        predicted = float(row['c_memory']) + float(step['Units']) * float(row['s_memory'])

    core_ppn = max(1, cores_per_node // max(1, int(row['num_threads'])))
    memory_limited = predicted is not None and row['memory_grid'] != 'subset' and usable // predicted < core_ppn
    limit = 'memory' if memory_limited else 'cores'

    verdict = None
    if tasks > 1:
        if int(step['Failed']) > 0:
            verdict = f"FAILED ({step['Failed']} tasks)"
        elif fill > 1 or (predicted is not None and max_mem > predicted):
            verdict = 'OVER'
        elif limit == 'memory' and fill < UNDERUSED_FILL:
            verdict = f'UNDERUSED ({min(core_ppn, int(usable // max_mem))} per node would fit)'
        else:
            verdict = 'OK'
    return {'step': step['step'], 'tasks': tasks, 'per_node': per_node, 'max_mem': max_mem, 'predicted': predicted, 'fill': fill, 'limit': limit, 'verdict': verdict}


def main(argv=None):
    args = create_parser().parse_args(argv)
    try:
        log_file = find_log(args.path)
        header, steps = memory_units.read_walltimes_memory_log(log_file)
        platform, queue = header['Run'].split()[1:3]
        os.environ['PLATFORM_NAME'] = platform
        queue_row = load_queue_row(queue)
    except RuntimeError as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    config = putils.get_config_defaults(config_file='job_defaults.cfg')
    results = [check_step(step, config, queue_row['cpus_per_node'], queue_row['mem_per_node_mb']) for step in steps]

    print(f"{log_file}: {header['Project']} ({header['Sensor']}, {header['Bursts']} bursts, looks {header['Range looks, azimuth looks']}), {queue}: {queue_row['mem_per_node_mb']} MB per node")
    width = max(len(r['step']) for r in results)
    print(f"{'step':<{width}}  {'tasks':>5}  {'per_node':>8}  {'MaxMem_MB':>9}  {'predicted_MB':>12}  {'node_fill':>9}  {'limit':<6}  verdict")
    for r in results:
        predicted = f"{r['predicted']:.0f}" if r['predicted'] is not None else 'n/a'
        print(f"{r['step']:<{width}}  {r['tasks']:>5}  {r['per_node']:>8}  {r['max_mem']:>9.0f}  {predicted:>12}  {r['fill']:>8.0%}  {r['limit']:<6}  {r['verdict'] or '-'}")
    verdicts = [r['verdict'] for r in results if r['verdict']]
    counts = {name: sum(v.startswith(name) for v in verdicts) for name in ('OK', 'UNDERUSED', 'OVER', 'FAILED')}
    print(f"Summary: {len(verdicts)} steps with several tasks: {counts['OK']} OK, {counts['UNDERUSED']} UNDERUSED, {counts['OVER']} OVER, {counts['FAILED']} FAILED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
