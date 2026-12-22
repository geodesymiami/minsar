#!/usr/bin/env python3
"""
Summarize memory, wall time and efficiency of the *.time_log files of a run in walltimes_memory.log.

The log is self-contained, so that logs of many datasets can be aggregated (aggregate_resource_usage.py)
to fit c_memory and s_memory of job_defaults.cfg, and checked per run (check_memory_usage.py).

Header: 'key: value' lines (sensor, project, run: date of the newest time log, platform, queue and scheme; chain, command, host,
backend, cores and memory of the node, job, total time, version; bursts, looks, MiaplPy subset; for ISCE3 dates, strides, window, unwrapper).
One line per step: Row (job_defaults.cfg row), Tasks, Failed, Units (grid the step works on, in Sentinel-1 burst sizes; from memory_units.txt
and the memory_grid column of job_defaults.cfg), MaxMem, MedMem, MeanMem (MB), MaxWall, MeanWall, MeanCPU%, MinCPU%,
CPU_ratio, MaxMajorFaults, Efficiency (OK/LOW_CPU/HIGH_MAJOR_FAULTS/CHECK), LAUNCHER_PPN, LAUNCHER_NHOSTS,
launcher_file_lines, OMP_NUM_THREADS. Unwrap steps also get Unwrapper and Grid (length x width of the unwrapped interferogram).
Steps run on a node by the local backend (*.node_log) also get Parallel (tasks at once), StepWall (wall time of the step),
PeakNodeMem (MB used on the node), MeanLoad (load average of the node) and Exit.
NISAR (ISCE3): Grid (input and output length x width of dolphin); Units of the steps = output grid in burst sizes, rows nisar_<step>.
A run without failed steps is also copied to OUTDIR/walltimes_memory/walltimes_memory_<YYYYmmddTHHMM>.log, which reruns keep
(uploaded with pic/; aggregate_resource_usage.py reads them).
"""

import re
import os
import glob
import sys
import socket
import argparse
import subprocess
import time
import shutil
import h5py
from collections import defaultdict
from statistics import mean, median
from datetime import date, timedelta
from minsar.utils import process_utilities as putils
from minsar.utils import memory_units
from minsar.utils.node_resources import node_resources
from minsar.utils.unwrap_memory import load_queue_row
from minsar.objects import message_rsmas

OUTPUT_FILE = 'walltimes_memory.log'
CHAINS = ('ISCE2', 'ISCE3')
APP_COMMAND = re.compile(r'^\S+ \* ((?:minsarApp\.bash|minsarIsce3App\.bash) .*)$')
EXIT_STATUS_UNRELIABLE = ('miaplpy_load_data', 'miaplpy_load_ifgram')     # exit status 1 also after a successful run


##########################################################
def create_parser():
    DESCRIPTION = "Summarize memory usage and walltimes of the *.time_log files in walltimes_memory.log. Run in the project directory (reads memory_units.txt)."
    EXAMPLE = """
Examples:
  summarize_resource_usage.py $TE/GalapagosSenD128.template run_files
  summarize_resource_usage.py $TE/qburstChilesSenD142.template run_files miaplpy_201411_201703/network_delaunay_4/run_files
  summarize_resource_usage.py $TE/GalapagosSenD128.template run_files --outdir mintpy/pic
  summarize_resource_usage.py $TE/GalapagosSAFESenD128.template run_files_isce3 --chain ISCE3 --dolphin-config dolphin_config.yaml --outdir dolphin/pic
    """.strip()

    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument(dest='custom_template_file', help="Template file with option settings (*.template)")
    parser.add_argument(dest="log_dirs", nargs="+", help="One or more dirs containing *.time_log files")
    parser.add_argument('--outdir', dest="outdir", type=str, default=os.getcwd(), help="Output directory for summary file (Default: current directory).")
    parser.add_argument('--chain', choices=CHAINS, default='ISCE2', help="Processing chain of the run (Default: ISCE2).")
    parser.add_argument('--dolphin-config', dest="dolphin_config", default='dolphin_config.yaml', help="ISCE3: dolphin config of the run (Default: dolphin_config.yaml).")

    inps = parser.parse_args()
    if inps.chain == 'ISCE3':
        inps.template_file = os.path.abspath(inps.custom_template_file)    # ISCE3 projects hold their template already
    else:
        inps = putils.create_or_update_template(inps)

    if not os.path.isfile(inps.template_file) or not inps.template_file.endswith(".template"):
        parser.error(f"Template file not found: {inps.template_file}")

    log_files = []
    for pattern in inps.log_dirs:
        log_files.extend(glob.glob(os.path.join(pattern, "*.time_log")))

    if not log_files:
        # jobs run on the node without SLURM write no time_log; profiling must not stop a run
        print(f"No *.time_log files in: {' '.join(inps.log_dirs)}")
        sys.exit(0)

    inps.log_files = log_files

    return inps


def _parse_optional_float(content, pattern, default=None):
    m = re.search(pattern, content)
    return float(m.group(1)) if m else default


##########################################################
def parse_time_log_file(filepath):
    """
    Extract from a .time_log file (GNU time -v style): memory (MB), wall time (s), user/system time (s), CPU%,
    major page faults and whether the task failed (non-zero exit status or terminated by a signal).
    Returns None if memory or wall time are missing.
    """
    with open(filepath) as f:
        content = f.read()

    mem_match = re.search(r"Maximum resident set size\s*\(kbytes\):\s*(\d+)", content)
    wall_match = re.search(r"Elapsed \(wall clock\) time.*: ([0-9:.]+)", content)
    if not mem_match or not wall_match:
        return None

    mem_mb = int(mem_match.group(1)) / 1024
    hms = wall_match.group(1).split(":")
    try:
        if len(hms) == 3:
            h, m, s = map(float, hms)
        elif len(hms) == 2:
            h, m = 0, float(hms[0])
            s = float(hms[1])
        else:
            return None
        wall_sec = int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError:
        return None

    user_sec = _parse_optional_float(content, r"User time \(seconds\):\s*([\d.]+)")
    system_sec = _parse_optional_float(content, r"System time \(seconds\):\s*([\d.]+)")
    cpu_pct = _parse_optional_float(content, r"Percent of CPU this job got:\s*(\d+)")
    major_faults = _parse_optional_float(content, r"Major \(requiring I/O\) page faults:\s*(\d+)")
    if major_faults is not None:
        major_faults = int(major_faults)
    exit_status = _parse_optional_float(content, r"Exit status:\s*(\d+)")

    cpu_ratio = None
    if user_sec is not None and system_sec is not None and wall_sec and wall_sec > 0:
        cpu_ratio = (user_sec + system_sec) / wall_sec

    return {
        "mem_mb": mem_mb,
        "wall_sec": wall_sec,
        "user_sec": user_sec,
        "system_sec": system_sec,
        "cpu_pct": cpu_pct,
        "cpu_ratio": cpu_ratio,
        "major_faults": major_faults,
        "signal": "terminated by signal" in content,
        "exit_status": exit_status,
    }


##########################################################
def extract_runfile_name(filename):
    base = os.path.basename(filename).replace('.time_log', '')
    parts = base.split('_')

    group_parts = parts[:2]  # 'run' and step number

    for i, part in enumerate(parts[2:], start=2):
        if part.isdigit() and (len(part) == 8 or int(part) < 1000) and parts[i + 1:i + 2] != ['he5']:    # dolphin_2_he5 is a step name
            break
        group_parts.append(part)

    return '_'.join(group_parts)


##########################################################
def format_seconds(secs):
    """Format seconds as H:MM:SS."""
    return str(timedelta(seconds=int(round(secs))))


##########################################################
def get_launcher_params_from_job_file(job_file_path):
    """
    Read from a .job file: LAUNCHER_PPN, LAUNCHER_NHOSTS, OMP_NUM_THREADS. If LAUNCHER_JOB_FILE
    is set, resolve it and count non-empty lines (launcher tasks) -> launcher_file_lines. Returns dict or None.
    """
    if not job_file_path or not os.path.isfile(job_file_path):
        return None
    params = {}
    job_dir = os.path.dirname(job_file_path)
    launcher_job_file_path = None
    try:
        with open(job_file_path) as f:
            for line in f:
                m = re.search(r"LAUNCHER_PPN\s*=\s*(\S+)", line)
                if m:
                    params["LAUNCHER_PPN"] = m.group(1).strip().strip("'\"")
                m = re.search(r"LAUNCHER_NHOSTS\s*=\s*(\S+)", line)
                if m:
                    params["LAUNCHER_NHOSTS"] = m.group(1).strip().strip("'\"")
                m = re.search(r"OMP_NUM_THREADS\s*=\s*(\S+)", line)
                if m:
                    params["OMP_NUM_THREADS"] = m.group(1).strip().strip("'\"")
                m = re.search(r"LAUNCHER_JOB_FILE\s*=\s*(\S+)", line)
                if m:
                    launcher_job_file_path = m.group(1).strip().strip("'\"")

        if launcher_job_file_path:
            path = launcher_job_file_path
            resolved = path if os.path.isabs(path) and os.path.isfile(path) else None
            if not resolved and job_dir:
                base = os.path.basename(path.split("/")[-1].split("$")[-1])
                candidate = os.path.join(job_dir, base)
                if os.path.isfile(candidate):
                    resolved = candidate
            if resolved and os.path.isfile(resolved):
                with open(resolved) as lf:
                    params["launcher_file_lines"] = sum(1 for ln in lf if ln.strip())
    except (OSError, IOError):
        pass
    return params if params else None


##########################################################
def get_queue(log_dirs):
    """Return the queue of the first job file in the log directories, else $QUEUENAME."""
    for log_dir in log_dirs:
        for job_file in sorted(glob.glob(os.path.join(log_dir, '*.job'))):
            with open(job_file) as f:
                match = re.search(r'^#SBATCH\s+-p\s+(\S+)', f.read(), re.MULTILINE)
            if match:
                return match.group(1)
    return os.getenv('QUEUENAME')


def read_node_logs(log_dirs):
    """Per step, what the local runner recorded in run_NN_<step>[_N].node_log: tasks at once, wall time, node memory and load."""
    steps = {}
    for log_dir in log_dirs:
        for path in sorted(glob.glob(os.path.join(log_dir, '*.node_log'))):
            with open(path) as f:
                lines = [line.split() for line in f if line.strip()]
            if not lines or lines[0][0] != 'start':
                continue
            first = dict(zip(lines[0][2::2], lines[0][3::2]))
            samples = [line for line in lines[1:] if line[0].isdigit() and len(line) == 3]
            end = next((line for line in lines if line[0] == 'end'), None)
            last = int(end[1]) if end else int(samples[-1][0]) if samples else int(lines[0][1])
            step = steps.setdefault(extract_runfile_name(path.replace('.node_log', '.time_log')), {'wall': 0, 'parallel': 0, 'loads': [], 'mems': [], 'exit': 0})
            step['wall'] += last - int(lines[0][1])
            step['parallel'] = max(step['parallel'], int(first.get('parallel', 0)))
            step['loads'] += [float(sample[1]) for sample in samples]
            step['mems'] += [int(sample[2]) for sample in samples]
            step['exit'] = max(step['exit'], int(end[3]) if end else 1)     # no end line: the step was cut off
            step['host'], step['queue'] = first.get('host'), first.get('queue')
    return steps


def app_command(work_dir):
    """The last minsarApp.bash or minsarIsce3App.bash command line in the project log."""
    command = 'n/a'
    log = os.path.join(work_dir, 'log')
    if os.path.isfile(log):
        with open(log, errors='replace') as f:
            for line in f:
                match = APP_COMMAND.match(line.rstrip())
                if match:
                    command = match.group(1)
    return command


def run_header(chain, work_dir, queue, node_steps):
    """Header lines on how and where the run was made."""
    node = node_resources()
    backend = 'local' if node_steps else 'slurm'
    if backend == 'local' and node['where'] != 'login_node':
        cores, memory_mb = node['cores'], node['memory_mb']
    else:
        try:
            row = load_queue_row(queue)
            cores, memory_mb = row['cpus_per_node'], row['mem_per_node_mb']
        except Exception:
            cores, memory_mb = 'n/a', 'n/a'
    lines = [
        f"Chain: {chain}",
        f"Command: {app_command(work_dir)}",
        f"Host: {next((step['host'] for step in node_steps.values() if step.get('host')), node['host'])}",
        f"Queue: {queue}",
        f"Scheme: {os.getenv('JOB_SUBMISSION_SCHEME', 'n/a')}",
        f"Backend: {backend}",
        f"Cores: {cores}",
        f"Node memory: {memory_mb} MB",
    ]
    if node.get('job_id'):
        lines.append(f"Job: {node['job_id']} walltime {node.get('job_walltime') or 'n/a'} left {node.get('job_time_left') or 'n/a'}")
    start = os.getenv('MINSAR_RUN_START_EPOCH')
    if start and start.isdigit():
        stamp = '%Y-%m-%d %H:%M:%S'
        lines.append(f"Total: {time.strftime(stamp, time.localtime(int(start)))} to {time.strftime(stamp)} {format_seconds(time.time() - int(start))}")
    version = subprocess.run([os.path.join(os.environ['MINSAR_HOME'], 'minsar/scripts/minsar_version.bash'), '--one-line'], capture_output=True, text=True)
    lines.append(f"Version: {version.stdout.strip() or 'n/a'}")
    return lines


def _vrt_shape(vrt_file):
    """(length, width) of a GDAL VRT."""
    import xml.etree.ElementTree as ET
    root = ET.parse(vrt_file).getroot()
    return int(root.get('rasterYSize')), int(root.get('rasterXSize'))


def isce3_platform(template_file):
    """NISAR or SENTINEL-1 from asf.platform of the template."""
    with open(template_file) as f:
        match = re.search(r'^\s*asf\.platform\s*=\s*(\S+)', f.read(), re.MULTILINE)
    return memory_units.NISAR if match and match.group(1).upper().startswith('NISAR') else memory_units.SENTINEL1


def isce3_header(work_dir, dolphin_config):
    """Bursts, header lines and output-grid units of an ISCE3 run from its dolphin config: dates, strides, window, grid, unwrapper, workers."""
    import yaml
    path = dolphin_config if os.path.isabs(dolphin_config) else os.path.join(work_dir, dolphin_config)
    with open(path) as f:
        config = yaml.safe_load(f)

    def find(key, node=config):
        if isinstance(node, dict):
            if key in node:
                return node[key]
            for value in node.values():
                found = find(key, value)
                if found is not None:
                    return found
        return None

    files = [str(name) for name in (find('cslc_file_list') or [])]
    dates = sorted({match.group(1) for name in files for match in [re.search(r'(?<!\d)(20\d{6})(?!\d)', os.path.basename(name))] if match})
    bursts = sorted({match.group(0) for name in files for match in [re.search(r't\d+_\d+_iw\d', name)] if match})
    on_disk = {os.path.basename(path) for path in glob.glob(os.path.join(work_dir, 'gslcs', 't*', '20*'))}
    left_out = sorted(on_disk - set(dates))
    yx = lambda value: f"{value.get('y')} {value.get('x')}" if isinstance(value, dict) else 'n/a'
    output_units, grid_line = None, "Grid (length x width): n/a"
    stack_vrt = os.path.join(work_dir, str(find('work_directory') or ''), 'phase_linking', 'slc_stack.vrt')
    strides = find('strides')
    if os.path.isfile(stack_vrt) and isinstance(strides, dict):
        length, width = _vrt_shape(stack_vrt)
        out_length, out_width = length // int(strides['y']), width // int(strides['x'])
        output_units = out_length * out_width / memory_units.NOMINAL_BURST_SIZE_SAMPLES
        grid_line = f"Grid (length x width): input {length} {width} output {out_length} {out_width}"
    lines = [
        f"Bursts: {len(bursts)}",
        f"Dates: {len(dates)} {dates[0] if dates else 'n/a'} {dates[-1] if dates else 'n/a'}",
        f"Dates left out: {len(left_out)} {' '.join(left_out)}".rstrip(),
        f"Strides (y x): {yx(find('strides'))}",
        f"Half window (y x): {yx(find('half_window'))}",
        grid_line,
        f"Unwrap method: {find('unwrap_method')}",
        f"Dolphin workers: n_parallel_bursts {find('n_parallel_bursts')} threads_per_worker {find('threads_per_worker')} n_parallel_jobs {find('n_parallel_jobs')}",
    ]
    return len(bursts), lines, output_units


def isce3_tropo_method(work_dir):
    """Method given to dolphin_tropo.py in the he5 run file; no when it is not called."""
    for run_file in glob.glob(os.path.join(work_dir, 'run_files_isce3', 'run_*_dolphin_2_he5')):
        with open(run_file) as f:
            match = re.search(r'dolphin_tropo\.py \S+ --method (\w+)', f.read())
        if match:
            return match.group(1)
    return 'no'


def _isce_xml_shape(xml_file):
    """Return (length, width) of an ISCE image xml."""
    with open(xml_file) as f:
        text = f.read()
    width = re.search(r'name="width">\s*<value>(\d+)', text)
    length = re.search(r'name="length">\s*<value>(\d+)', text)
    return (int(length.group(1)), int(width.group(1))) if width and length else None


def get_miaplpy_subset(miaplpy_dir):
    """Return (length, width, burst units) of the MiaplPy slcStack, or None when it was removed."""
    if not os.path.isfile(os.path.join(miaplpy_dir, 'inputs', 'slcStack.h5')):
        return None
    with h5py.File(os.path.join(miaplpy_dir, 'inputs', 'slcStack.h5'), 'r') as f:
        _, length, width = f['/slc'].shape
    return length, width, length * width / memory_units.NOMINAL_BURST_SIZE_SAMPLES


def get_unwrap_grid(work_dir, step, sensor, miaplpy_subset):
    """Return (length, width) of the interferogram an unwrap step works on, or None."""
    if 'miaplpy' in step:
        return miaplpy_subset[:2] if miaplpy_subset else None
    if sensor == memory_units.ALOS2:
        pattern = os.path.join(work_dir, 'pairs', '*', 'insar', 'filt_*rlks_*alks.int.xml')
    else:
        pattern = os.path.join(work_dir, 'merged', 'interferograms', '*', 'filt_fine.int.xml')
    xml_files = sorted(glob.glob(pattern))
    return _isce_xml_shape(xml_files[0]) if xml_files else None


def step_row_and_units(run_dir, step, config, units, miaplpy_subset):
    """Return the job_defaults.cfg row of a step and its memory units (the units of the row's memory_grid)."""
    row = memory_units.job_defaults_row_name(run_dir, step, config)
    if row not in config:
        row = 'default'
    grid = config[row]['memory_grid']
    if grid == 'subset':
        return row, miaplpy_subset[2] if miaplpy_subset else None
    return row, memory_units.units_of_grid(units, grid)


def efficiency_label(mean_cpu_pct, max_major_faults):
    if mean_cpu_pct is not None and max_major_faults is not None:
        if mean_cpu_pct >= 85 and max_major_faults <= 10:
            return "OK"
        if mean_cpu_pct < 70:
            return "LOW_CPU"
        if max_major_faults > 100:
            return "HIGH_MAJOR_FAULTS"
        return "CHECK"
    return "n/a"


def group_sort_key(name):
    if "miaplpy" in name:
        return (1, name)
    if "mintpy" in name:
        return (2, name)
    return (0, name)


def stack_project_dir(work_dir):
    """Project holding the stack: the target of a --stack link, else work_dir."""
    for name in ("merged", "dates_resampled", "SLC"):
        path = os.path.join(work_dir, name)
        if os.path.islink(path):
            return os.path.dirname(os.path.realpath(path))
    return work_dir


##########################################################
def main(iargs=None):

    if not iargs is None:
        input_arguments = iargs
    else:
        input_arguments = sys.argv[1::]
    message_rsmas.log(os.getcwd(), os.path.basename(__file__) + ' ' + ' '.join(input_arguments))
    inps = create_parser()

    work_dir = os.getcwd()
    isce3 = inps.chain == 'ISCE3'
    config = putils.get_config_defaults(config_file='job_defaults.cfg')
    node_steps = read_node_logs(inps.log_dirs)
    queue = next((step['queue'] for step in node_steps.values() if step.get('queue') not in (None, 'none')), None) or get_queue(inps.log_dirs)

    miaplpy_subset = None
    if isce3:
        sensor = isce3_platform(inps.template_file)
        try:
            bursts, chain_lines, output_units = isce3_header(work_dir, inps.dolphin_config)
        except Exception as error:      # the record is still written
            bursts, chain_lines, output_units = None, [f"Dolphin config: not read ({error})"], None
        chain_lines.append(f"Tropospheric correction: {isce3_tropo_method(work_dir)}")
    else:
        units = memory_units.read_memory_units(stack_project_dir(work_dir))
        sensor = units['sensor']
        miaplpy_log_files = [f for f in inps.log_files if "miaplpy" in f]
        if miaplpy_log_files:
            miaplpy_dir = next(part for part in miaplpy_log_files[0].split("/") if part.startswith("miaplpy"))
            miaplpy_subset = get_miaplpy_subset(miaplpy_dir)
        chain_lines = [f"Bursts: {units['bursts'] if sensor == memory_units.SENTINEL1 else units['burst equivalents']}"]
        if sensor == memory_units.ALOS2:
            chain_lines.append(f"Range looks 1, azimuth looks 1: {units['range looks 1, azimuth looks 1']}")
        chain_lines.append(f"Range looks, azimuth looks: {units['range looks, azimuth looks']}")
        if miaplpy_subset:
            chain_lines.append(f"MiaplPy subset (length x width, burst units): {miaplpy_subset[0]} x {miaplpy_subset[1]} {miaplpy_subset[2]:.3f}")
        else:
            chain_lines.append("MiaplPy subset (length x width, burst units): n/a")

    run_date = date.fromtimestamp(max(os.path.getmtime(f) for f in inps.log_files)).isoformat()
    header = [
        "# Mem in MB. Units: grid the step works on, in Sentinel-1 burst sizes (23811 x 1505 samples); see docs/README_memory.md.",
        f"Sensor: {sensor}",
        f"Project: {os.path.basename(work_dir)}",
        f"Run: {run_date} {os.getenv('PLATFORM_NAME') or socket.gethostname()} {queue} {os.getenv('JOB_SUBMISSION_SCHEME', '')}",
        *run_header(inps.chain, work_dir, queue, node_steps),
        *chain_lines,
    ]

    data = defaultdict(list)
    unparsed = defaultdict(int)
    group_dirs = {}
    for file in inps.log_files:
        group = extract_runfile_name(file)
        group_dirs.setdefault(group, os.path.dirname(file))
        row = parse_time_log_file(file)
        if row is None:
            unparsed[group] += 1      # no memory or wall time: the task did not end normally
        else:
            data[group].append(row)

    os.makedirs(inps.outdir, exist_ok=True)
    output_file = os.path.join(inps.outdir, OUTPUT_FILE)

    any_failed = False
    with open(output_file, "w") as f:
        f.write("\n".join(header) + "\n")
        for group in sorted(data, key=group_sort_key):
            rows = data[group]
            mem_vals = [r["mem_mb"] for r in rows]
            wall_vals = [r["wall_sec"] for r in rows]
            check_exit_status = not group.endswith(EXIT_STATUS_UNRELIABLE)
            failed = sum(r["signal"] or (check_exit_status and r["exit_status"] not in (None, 0)) for r in rows) + unparsed[group]
            any_failed = any_failed or failed > 0
            if isce3 and sensor == memory_units.NISAR:
                row_name = 'nisar_' + re.sub(r'^run_\d+_', '', group)
                row_name, unit_value = (row_name if row_name in config else 'default'), output_units
            elif isce3:
                row_name = re.sub(r'^run_\d+_', '', group)
                row_name, unit_value = (row_name if row_name in config else 'default'), bursts
            else:
                row_name, unit_value = step_row_and_units(group_dirs[group], group, config, units, miaplpy_subset)
            units_str = f"{unit_value:.3f}" if unit_value is not None else "n/a"
            line = f"{group}: Row={row_name}  Tasks={len(rows) + unparsed[group]}  Failed={failed}  Units={units_str}  "
            line += (
                f"MaxMem={max(mem_vals):.2f} MB  MedMem={median(mem_vals):.2f} MB  "
                f"MeanMem={mean(mem_vals):.2f} MB  MaxWall={format_seconds(max(wall_vals))}  MeanWall={format_seconds(mean(wall_vals))}"
            )
            cpu_pcts = [r["cpu_pct"] for r in rows if r.get("cpu_pct") is not None]
            cpu_ratios = [r["cpu_ratio"] for r in rows if r.get("cpu_ratio") is not None]
            major_faults_list = [r["major_faults"] for r in rows if r.get("major_faults") is not None]
            mean_cpu_pct = mean(cpu_pcts) if cpu_pcts else None
            min_cpu_pct = min(cpu_pcts) if cpu_pcts else None
            mean_cpu_ratio = mean(cpu_ratios) if cpu_ratios else None
            max_major_faults = max(major_faults_list) if major_faults_list else None
            line += f"  MeanCPU%={mean_cpu_pct:.0f}" if mean_cpu_pct is not None else "  MeanCPU%=n/a"
            line += f"  MinCPU%={min_cpu_pct:.0f}" if min_cpu_pct is not None else "  MinCPU%=n/a"
            line += f"  CPU_ratio={mean_cpu_ratio:.2f}" if mean_cpu_ratio is not None else "  CPU_ratio=n/a"
            line += f"  MaxMajorFaults={max_major_faults}" if max_major_faults is not None else "  MaxMajorFaults=n/a"
            line += f"  Efficiency={efficiency_label(mean_cpu_pct, max_major_faults)}"
            launcher_params = get_launcher_params_from_job_file(os.path.join(group_dirs[group], f"{group}_0.job"))
            if launcher_params:
                order = ("LAUNCHER_PPN", "LAUNCHER_NHOSTS", "launcher_file_lines", "OMP_NUM_THREADS")
                line += "  " + "  ".join(f"{k}={launcher_params[k]}" for k in order if k in launcher_params)
            node_step = node_steps.get(group)
            if node_step:
                line += f"  Parallel={node_step['parallel']}  StepWall={format_seconds(node_step['wall'])}  Exit={node_step['exit']}"
                any_failed = any_failed or node_step['exit'] != 0
                if node_step['mems']:
                    line += f"  PeakNodeMem={max(node_step['mems'])}  MeanLoad={mean(node_step['loads']):.1f}"
            if "unwrap" in group and not isce3:
                line += f"  Unwrapper={memory_units.get_unwrapper(group_dirs[group], group) or 'n/a'}"
                grid = get_unwrap_grid(work_dir, group, sensor, miaplpy_subset)
                line += f"  Grid={grid[0]}x{grid[1]}" if grid else "  Grid=n/a"
            f.write(line + "\n")

    print(output_file)
    # a task without memory or wall time did not end normally
    if data and not any_failed and not any(unparsed.values()):
        stamp = time.strftime('%Y%m%dT%H%M', time.localtime(max(os.path.getmtime(f) for f in inps.log_files)))
        history_dir = os.path.join(inps.outdir, memory_units.HISTORY_DIR)
        os.makedirs(history_dir, exist_ok=True)
        shutil.copyfile(output_file, os.path.join(history_dir, f"walltimes_memory_{stamp}.log"))
    if not isce3:
        subprocess.run(['check_memory_usage.py', output_file], check=False)


if __name__ == "__main__":
    main()
