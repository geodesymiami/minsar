"""Memory units of a stack: the grid a processing step works on, in Sentinel-1 burst sizes.

full    bursts (ALOS-2: burst equivalents, SLC samples / samples of one Sentinel-1 burst)
looks1  full / (range looks 1 x azimuth looks 1)      ALOS-2 only
looks   full / (final range looks x final azimuth looks)
subset  MiaplPy subset, passed by the caller
output  ISCE3 NISAR: dolphin output grid (input grid / strides), read from the run by summarize_resource_usage.py

memory_units.txt in the project directory holds them. See docs/README_memory.md.
"""

import glob
import os
import re
import xml.etree.ElementTree as ET

NOMINAL_BURST_SIZE_SAMPLES = 23811 * 1505
BYTES_PER_SLC_SAMPLE = 8
MEMORY_UNITS_FILE = 'memory_units.txt'
GRIDS = ('full', 'looks1', 'looks', 'subset', 'output')
SENTINEL1 = 'SENTINEL-1'
ALOS2 = 'ALOS-2'
NISAR = 'NISAR'
HISTORY_DIR = 'walltimes_memory'     # pic/walltimes_memory/: one record per completed run, kept across reruns
USABLE_MEMORY_FRACTION = 0.9     # tasks failed above about 175 GB on 192 GB nodes

_ALOS2_IMG = re.compile(r'^IMG-(?P<pol>[HV]{2})-ALOS2\d{5}(?P<frame>\d{4})-\d{6}-.*?(?:-F(?P<swath>\d))?$')


def _alos2_stack_selection(work_dir):
    """Return reference date, polarization, swaths, frames and data directory from alosStack.xml."""
    xml_path = os.path.join(work_dir, 'alosStack.xml')
    if not os.path.isfile(xml_path):
        raise RuntimeError(f'File not found: {xml_path}')
    properties = {node.get('name'): (node.text or '').strip() for node in ET.parse(xml_path).getroot().iter('property')}
    for name in ('reference date of the stack', 'polarization', 'data directory'):
        if not properties.get(name):
            raise RuntimeError(f'{xml_path}: no "{name}"')
    swaths = None
    if properties.get('starting swath') and properties.get('ending swath'):
        swaths = list(range(int(properties['starting swath']), int(properties['ending swath']) + 1))
    frames = re.findall(r'\d{4}', properties.get('frames', ''))
    return {
        'reference date': properties['reference date of the stack'],
        'polarization': properties['polarization'],
        'data directory': properties['data directory'],
        'swaths': swaths,
        'frames': frames,
    }


def get_alos2_burst_equivalents(work_dir):
    """Return (burst equivalents, selection) of the reference date of an alosStack project.

    Size of the IMG files of the selected polarization, frames and swaths / 8 bytes / samples of one Sentinel-1 burst.
    Unset swaths or frames in alosStack.xml mean all of them.
    """
    selection = _alos2_stack_selection(work_dir)
    date_dir = os.path.join(selection['data directory'], selection['reference date'])
    total_bytes = 0
    swaths_found, frames_found = set(), set()
    for path in glob.glob(os.path.join(date_dir, 'IMG-*')):
        match = _ALOS2_IMG.match(os.path.basename(path))
        if not match or match.group('pol') != selection['polarization']:
            continue
        if selection['frames'] and match.group('frame') not in selection['frames']:
            continue
        swath = int(match.group('swath')) if match.group('swath') else None
        if swath is not None and selection['swaths'] and swath not in selection['swaths']:
            continue
        total_bytes += os.path.getsize(path)
        frames_found.add(match.group('frame'))
        if swath is not None:
            swaths_found.add(swath)
    if total_bytes == 0:
        raise RuntimeError(f'No IMG-{selection["polarization"]} files of the selected frames and swaths in {date_dir}')
    selection['swaths'] = sorted(swaths_found)
    selection['frames'] = sorted(frames_found)
    return total_bytes / BYTES_PER_SLC_SAMPLE / NOMINAL_BURST_SIZE_SAMPLES, selection


def get_alos2_looks(work_dir):
    """Return (range looks 1, azimuth looks 1, range looks 2, azimuth looks 2) from alos2_cmds/cmd_*.sh.

    The command scripts carry the looks the tasks run with, also when the template leaves them on auto.
    """
    scripts = sorted(glob.glob(os.path.join(work_dir, 'alos2_cmds', 'cmd_*.sh')))
    text = ''.join(open(script).read() for script in scripts)
    looks = []
    for flag in ('nrlks1', 'nalks1', 'nrlks2', 'nalks2'):
        values = set(re.findall(rf'-{flag}\s+(\d+)', text))
        if len(values) != 1:
            raise RuntimeError(f'Expected one value of -{flag} in {os.path.join(work_dir, "alos2_cmds")}/cmd_*.sh, found: {sorted(values)}')
        looks.append(int(values.pop()))
    return tuple(looks)


def sentinel1_memory_units(bursts, range_looks, azimuth_looks):
    """Return the memory_units.txt entries of a topsStack project."""
    range_looks, azimuth_looks = int(range_looks), int(azimuth_looks)
    return {
        'sensor': SENTINEL1,
        'bursts': f'{int(bursts)}',
        'range looks, azimuth looks': f'{range_looks} {azimuth_looks}',
        'units full': f'{float(bursts):.3f}',
        'units looks': f'{float(bursts) / (range_looks * azimuth_looks):.3f}',
    }


def alos2_memory_units(work_dir):
    """Return the memory_units.txt entries of an alosStack project."""
    burst_equivalents, selection = get_alos2_burst_equivalents(work_dir)
    range_looks1, azimuth_looks1, range_looks2, azimuth_looks2 = get_alos2_looks(work_dir)
    looks1 = range_looks1 * azimuth_looks1
    return {
        'sensor': ALOS2,
        'reference date': selection['reference date'],
        'frames': ' '.join(selection['frames']),
        'swaths': ' '.join(str(swath) for swath in selection['swaths']),
        'polarization': selection['polarization'],
        'burst equivalents': f'{burst_equivalents:.1f}',
        'range looks 1, azimuth looks 1': f'{range_looks1} {azimuth_looks1}',
        'range looks, azimuth looks': f'{range_looks1 * range_looks2} {azimuth_looks1 * azimuth_looks2}',
        'units full': f'{burst_equivalents:.3f}',
        'units looks1': f'{burst_equivalents / looks1:.3f}',
        'units looks': f'{burst_equivalents / (looks1 * range_looks2 * azimuth_looks2):.3f}',
    }


def write_memory_units(work_dir, entries):
    """Write memory_units.txt and return its path."""
    path = os.path.join(work_dir, MEMORY_UNITS_FILE)
    with open(path, 'w') as f:
        for key, value in entries.items():
            f.write(f'{key}: {value}\n')
    return path


def read_memory_units(work_dir):
    """Return the entries of memory_units.txt as a dict of strings."""
    path = os.path.join(work_dir, MEMORY_UNITS_FILE)
    if not os.path.isfile(path):
        raise RuntimeError(f'File not found: {path}')
    entries = {}
    with open(path) as f:
        for line in f:
            if ':' in line:
                key, value = line.split(':', 1)
                entries[key.strip()] = value.strip()
    return entries


def units_of_grid(entries, grid):
    """Return the units of a memory_grid (full, looks1, looks) from memory_units.txt entries."""
    key = f'units {grid}'
    if key not in entries:
        raise RuntimeError(f'No "{key}" in {MEMORY_UNITS_FILE} (sensor {entries.get("sensor")})')
    return float(entries[key])


def get_unwrapper(run_dir, step):
    """Return the unwrapper (whirlwind, snaphu, icu) of an unwrap step from its run file, or None.

    step is the run file name without the job index, e.g. run_16_unwrap.
    """
    run_file = next((p for p in (os.path.join(run_dir, f'{step}_0'), os.path.join(run_dir, step)) if os.path.isfile(p)), None)
    if not run_file:
        return None
    with open(run_file) as f:
        first_line = next((ln for ln in f if ln.strip()), '')

    text = first_line
    config = re.search(r'SentinelWrapper\.py\s+-c\s+(\S+)', first_line)
    task_script = re.search(r'\bbash\s+(\S+\.bash)', first_line)
    referenced = config.group(1) if config else task_script.group(1) if task_script else None
    if referenced and os.path.isfile(referenced):
        with open(referenced) as f:
            text = f.read()

    method = re.search(r'^\s*method\s*:\s*(\w+)', text, re.MULTILINE)
    if method:
        return method.group(1)
    for name in ('whirlwind', 'snaphu', 'icu'):
        if name in text:
            return name
    if 'unwrap_ifgram.py' in text:
        return 'snaphu'
    return None


def job_defaults_row_name(run_dir, run_file_base, config):
    """Return the job_defaults.cfg row of a run file, e.g. run_06_geo2rdr in run_dir.

    The unwrap step has one row per unwrapper (unwrap_<unwrapper>, read from the run file). In an ALOS-2 project
    (sensor in memory_units.txt of the parent directory) alosStack steps use the alos2_<step> rows.
    """
    name = re.sub(r'^run_\d+_', '', run_file_base)
    if name == 'unwrap':
        unwrapper = get_unwrapper(run_dir, run_file_base)
        if unwrapper is None:
            raise RuntimeError(f'Unwrapper not found in run file {os.path.join(run_dir, run_file_base)}')
        name = f'unwrap_{unwrapper}'
    work_dir = os.path.dirname(os.path.abspath(run_dir))
    if os.path.isfile(os.path.join(work_dir, MEMORY_UNITS_FILE)) and read_memory_units(work_dir)['sensor'] == ALOS2 and f'alos2_{name}' in config:
        name = f'alos2_{name}'
    return name


def read_walltimes_memory_log(path):
    """Return (header, steps) of a walltimes_memory.log: header dict and one dict per step ('step' plus its key=value fields)."""
    header, steps = {}, []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            key, _, rest = line.partition(':')
            if key.startswith('run_'):
                fields = dict(re.findall(r'(\S+?)=(\S+)', rest))
                fields['step'] = key
                steps.append(fields)
            else:
                header[key.strip()] = rest.strip()
    if 'Sensor' not in header or 'Run' not in header:
        raise RuntimeError(f'{path}: no Sensor and Run lines (written before the current format; rerun summarize_resource_usage.py)')
    return header, steps
