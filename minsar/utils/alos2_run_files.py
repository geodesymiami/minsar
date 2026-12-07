"""Build MinSAR run files from the alosStack cmd_1.sh .. cmd_4.sh (cmd_3.sh is the ionosphere)."""

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

ARRAY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=\((.*)\)\s*$")
FOR_RE = re.compile(r"^for \(\(i=0;i<\$\{#([A-Za-z_][A-Za-z0-9_]*)\[@\]\};i\+\+\)\); do\s*$")
PROGRAM_RE = re.compile(r"([A-Za-z0-9_]+)\.py(?:\s|$)")
# alosStack writes these two commented out, for a manual check of fig_ion first
COMMENTED_ION_RE = re.compile(r"^(\s*)#(\S*/ion_(?:ls|correct)\.py\s)")
PAIR_RE = re.compile(r"^\d{6}-\d{6}$")
PAIR_ARRAYS = ("insarpair", "ionpair", "ionpair1")

# (run-file stem, (program, is_loop) for each step joined into one task)
RUN_FILES = (
    ("run_01_read_baseline_burst", (("read_data.py", False), ("compute_baseline.py", False), ("compute_burst_sync.py", False))),
    ("run_02_estimate_slc_offset", (("estimate_slc_offset.py", True),)),
    ("run_03_estimate_swath_frame_offset", (("estimate_swath_offset.py", False), ("estimate_frame_offset.py", False))),
    ("run_04_resample_common_grid", (("resample_common_grid.py", True),)),
    ("run_05_mosaic_rdr2geo", (("mosaic_parameter.py", False), ("rdr2geo.py", False))),
    ("run_06_geo2rdr", (("geo2rdr.py", True),)),
    ("run_07_pair_up", (("pair_up.py", False),)),
    ("run_08_form_interferogram", (("form_interferogram.py", True),)),
    ("run_09_mosaic_interferogram", (("mosaic_interferogram.py", True),)),
    ("run_10_radar_dem_offset", (("radar_dem_offset.py", False),)),
    ("run_11_rect_range_offset", (("rect_range_offset.py", True),)),
    ("run_12_diff_look_filt", (("diff_interferogram.py", True), ("look_coherence.py", True), ("filt.py", True))),
    ("run_13_look_geom", (("look_geom.py", False),)),
    ("run_14_geocode_los", (("geocode.py", False),)),
    ("run_15_unwrap", (("unwrap_snaphu.py", True),)),
    ("run_16_geocode", (("geocode.py", True),)),
)

# ion_correct.py has to run between look_coherence.py and filt.py, so run_12 is split
RUN_FILES_IONOSPHERE = RUN_FILES[:11] + (
    ("run_12_diff_look", (("diff_interferogram.py", True), ("look_coherence.py", True))),
    ("run_13_ion_pair_up", (("pair_up.py", False),)),
    ("run_14_ion_subband", (("ion_subband.py", True),)),
    ("run_15_ion_unwrap", (("ion_unwrap.py", True),)),
    ("run_16_ion_filt", (("ion_filt.py", True),)),
    ("run_17_ion_check_prep", (("looks.py", True), ("imageMath.py", True))),
    ("run_18_ion_check", (("ion_check.py", False),)),
    ("run_19_ion_ls", (("ion_ls.py", False),)),
    ("run_20_ion_correct_filt", (("ion_correct.py", True), ("filt.py", True))),
    ("run_21_look_geom", (("look_geom.py", False),)),
    ("run_22_geocode_los", (("geocode.py", False),)),
    ("run_23_unwrap", (("unwrap_snaphu.py", True),)),
    ("run_24_geocode", (("geocode.py", True),)),
)


@dataclass
class Step:
    program: str
    loop: bool
    tasks: list
    keys: list
    used: bool = field(default=False)


def write_alos2_run_files(alos2_cmds, run_dir, work_dir, unwrap_method="auto", ion_exclude_pairs=None,
                          whirlwind_conncomp_min_coherence=None, after_read_command=None):
    """Write the run files and, where a task cds more than once, a bash file per task."""
    planned = plan_alos2_run_files(alos2_cmds, unwrap_method, ion_exclude_pairs, whirlwind_conncomp_min_coherence, after_read_command)
    run_dir = Path(run_dir)
    work_dir = Path(work_dir)
    tasks_dir = run_dir / "tasks"
    run_dir.mkdir(parents=True, exist_ok=True)
    tasks_dir.mkdir(parents=True, exist_ok=True)
    _clear_previous(run_dir, tasks_dir)
    written = []
    for name, tasks in planned:
        lines = []
        for key, body in tasks:
            if _cd_count(body) > 1:
                task_name = f"{name}.bash" if key is None else f"{name}_{key}.bash"
                task_path = tasks_dir / task_name
                _write_task(task_path, work_dir, body)
                lines.append(f"bash {_bash_command(task_path)}")
            else:
                lines.append(" && ".join(body))
        path = run_dir / name
        path.write_text("".join(f"{line}\n" for line in lines))
        written.append(path)
    if run_dir.resolve() == (work_dir / "run_files").resolve():
        list_path = work_dir / "run_files_list"
        list_path.write_text("".join(f"{path.resolve()}\n" for path in written))
    return written


def plan_alos2_run_files(alos2_cmds, unwrap_method="auto", ion_exclude_pairs=None, whirlwind_conncomp_min_coherence=None,
                         after_read_command=None):
    """Return (run-file stem, [(key or None, shell lines), ...]) in plan order.

    after_read_command (e.g. crop_alos2_dates.py for --crop-azimuth) ends the run_01 task, after compute_burst_sync.py.
    unwrap_method whirlwind (also auto) calls unwrap_whirlwind.py (MinSAR addition) in place of unwrap_snaphu.py;
    whirlwind_conncomp_min_coherence goes to its -conncomp_min_coherence.
    A cmd_3.sh with ionosphere commands selects the ionosphere layout; ion_exclude_pairs go to ion_ls.py -exc_pair.
    """
    unwrap_method = _unwrap_method(unwrap_method)
    whirlwind_command = _whirlwind_command(whirlwind_conncomp_min_coherence)
    exclude_pairs = _ion_exclude_pairs(ion_exclude_pairs)
    alos2_cmds = Path(alos2_cmds)
    ionosphere = _has_ionosphere(alos2_cmds / "cmd_3.sh")
    if exclude_pairs and not ionosphere:
        raise RuntimeError("alos2Stack.ionExcludePairs needs alos2Stack.doIonosphere = True")
    steps = []
    arrays = {}
    for index in (1, 2, 3, 4) if ionosphere else (1, 2, 4):
        path = alos2_cmds / f"cmd_{index}.sh"
        if not path.is_file():
            raise RuntimeError(f"missing {path}")
        steps.extend(_parse_cmd(path, arrays))
    if arrays.get("ionpair2"):
        raise RuntimeError("ionosphere pairs that are not InSAR pairs are not supported")
    planned = []
    for name, spec in RUN_FILES_IONOSPHERE if ionosphere else RUN_FILES:
        chosen = [_take(steps, program, loop) for program, loop in spec]
        tasks = _combine(name, chosen)
        programs = [program for program, _ in spec]
        if unwrap_method == "whirlwind" and "unwrap_snaphu.py" in programs:
            tasks = [(key, [line.replace("unwrap_snaphu.py", whirlwind_command) for line in body]) for key, body in tasks]
        if exclude_pairs and "ion_ls.py" in programs:
            tasks = [(key, [_add_exclude_pairs(line, exclude_pairs) for line in body]) for key, body in tasks]
        if after_read_command and "read_data.py" in programs:
            tasks = [(key, body + [after_read_command]) for key, body in tasks]
        planned.append((name, tasks))
    unused = [step.program for step in steps if not step.used]
    if unused:
        raise RuntimeError(f"alosStack commands not in the run-file plan: {', '.join(unused)}")
    return planned


def _whirlwind_command(conncomp_min_coherence):
    """Return unwrap_whirlwind.py with its whirlwind options. None and auto mean no option."""
    value = "auto" if conncomp_min_coherence is None else str(conncomp_min_coherence).strip()
    if value.lower() in ("", "auto", "none"):
        return "unwrap_whirlwind.py"
    try:
        float(value)
    except ValueError:
        raise RuntimeError(f"alos2Stack.whirlwind.connCompMinCoherence must be a number, not {value}")
    return f"unwrap_whirlwind.py -conncomp_min_coherence {value}"


def _unwrap_method(value):
    """Return snaphu or whirlwind. None and auto mean whirlwind."""
    method = "auto" if value is None else str(value).strip().lower()
    if method in ("auto", "none", "whirlwind"):
        return "whirlwind"
    if method == "snaphu":
        return "snaphu"
    raise RuntimeError(f"alos2Stack.unwMethod must be snaphu or whirlwind, not {value}")


def _has_ionosphere(cmd_3):
    return cmd_3.is_file() and ".py" in cmd_3.read_text()


def _ion_exclude_pairs(value):
    return parse_alos2_pairs(value, "alos2Stack.ionExcludePairs")


def parse_alos2_pairs(value, key):
    """Return the YYMMDD-YYMMDD pairs of a comma or space separated value. None, auto and no mean none."""
    if value is None or isinstance(value, str):
        text = "" if value is None else value.strip()
        if text.lower() in ("", "auto", "none", "no"):
            return []
        value = re.split(r"[,\s]+", text)
    pairs = [str(pair) for pair in value]
    bad = [pair for pair in pairs if not PAIR_RE.match(pair)]
    if bad:
        raise RuntimeError(f"{key} must be YYMMDD-YYMMDD pairs, got {' '.join(bad)}")
    return pairs


def _add_exclude_pairs(line, pairs):
    if _program(line) != "ion_ls.py":
        return line
    return f"{line} -exc_pair {' '.join(pairs)}"


def _parse_cmd(path, arrays):
    """arrays carries the date and pair lists over to a later cmd file that only lists them with ls."""
    lines = [COMMENTED_ION_RE.sub(r"\1\2", line) for line in path.read_text().splitlines()]
    for line in lines:
        match = ARRAY_RE.match(line.strip())
        if match and "$(" not in match.group(2):
            arrays[match.group(1)] = shlex.split(match.group(2))
    steps = []
    serial = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        match = FOR_RE.match(stripped)
        if match:
            steps.extend(_serial_steps(serial))
            serial = []
            body, index = _loop_body(lines, index + 1)
            array_name = match.group(1)
            if array_name not in arrays:
                raise RuntimeError(f"cannot find {array_name}=() in {path}")
            steps.extend(_loop_steps(body, arrays[array_name], array_name, path))
            continue
        if stripped and not stripped.startswith("#") and not _skip(stripped) and not ARRAY_RE.match(stripped):
            serial.append(stripped)
        index += 1
    steps.extend(_serial_steps(serial))
    return steps


def _loop_body(lines, start):
    body = []
    index = start
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == "done":
            return body, index + 1
        if stripped and not stripped.startswith("#") and not _skip(stripped):
            body.append(stripped)
        index += 1
    raise RuntimeError("for loop has no done")


def _skip(stripped):
    if stripped in {"continue", "fi", "do", "done", "(", ") &", ")&"} or stripped.startswith(") &"):
        return True
    if stripped.startswith("if ") or stripped.startswith("IFS=") or stripped.startswith("ref_date=") or stripped.startswith("sec_date="):
        return True
    if stripped.startswith("for ") or "_minsar_" in stripped or stripped.startswith("wait ") or stripped == "exit 1":
        return True
    return False


def _serial_steps(lines):
    for line in lines:
        if "${" in line:
            raise RuntimeError(f"unexpanded shell variable outside a date or pair loop: {line}")
    return [
        Step(program, False, [body], [None])
        for program, body in _chunk(lines)
    ]


def _loop_steps(body, values, array_name, path):
    if not values:
        return []
    expanded = []
    for value in values:
        lines = [_substitute(line, array_name, value, path) for line in body]
        expanded.append(_chunk(lines))
    width = len(expanded[0])
    steps = []
    for column in range(width):
        program = expanded[0][column][0]
        tasks = []
        for item, value in zip(expanded, values):
            if len(item) != width or item[column][0] != program:
                raise RuntimeError(f"loop body in {path} does not have the same commands for every {array_name}")
            tasks.append(item[column][1])
        steps.append(Step(program, True, tasks, list(values)))
    return steps


def _substitute(line, array_name, value, path):
    text = line.replace(f"${{{array_name}[i]}}", value)
    if array_name in PAIR_ARRAYS:
        ref, sec = value.split("-", 1)
        text = text.replace("${ref_date}", ref).replace("${sec_date}", sec)
    if "${" in text:
        raise RuntimeError(f"unexpanded shell variable in {path}: {text}")
    return text


def _chunk(lines):
    chunks = []
    program = None
    current = []
    pending = []
    for line in lines:
        found = _program(line)
        if found:
            if program and found != program:
                chunks.append((program, current))
                current = pending + [line]
            else:
                current.extend(pending)
                current.append(line)
            pending = []
            program = found
        else:
            pending.append(line)
    if program:
        current.extend(pending)
        chunks.append((program, current))
    elif pending:
        raise RuntimeError(f"shell lines are not attached to an alosStack program: {pending[0]}")
    return chunks


def _program(line):
    match = PROGRAM_RE.search(line.strip())
    if not match:
        return None
    return f"{match.group(1)}.py"


def _take(steps, program, loop):
    for step in steps:
        if not step.used and step.program == program and step.loop == loop:
            step.used = True
            return step
    kind = "loop" if loop else "single call"
    raise RuntimeError(f"missing {kind} of {program}")


def _combine(name, steps):
    count = len(steps[0].tasks)
    keys = steps[0].keys
    for step in steps[1:]:
        if len(step.tasks) != count or step.keys != keys:
            raise RuntimeError(f"{name} joins steps that do not share the same dates or pairs")
    tasks = []
    for index in range(count):
        body = []
        for step in steps:
            body.extend(step.tasks[index])
        tasks.append((keys[index], body))
    return tasks


def _cd_count(lines):
    return sum(1 for line in lines if line.startswith("cd "))


def _write_task(path, work_dir, body):
    lines = ["#!/usr/bin/env bash", "set -eo pipefail", f"cd {shlex.quote(str(work_dir))}"]
    lines.extend(body)
    path.write_text("".join(f"{line}\n" for line in lines))
    path.chmod(0o755)


def _bash_command(task_path):
    """Absolute path. The launcher cwd is not the project for these wrappers."""
    return shlex.quote(str(task_path.resolve()))


def _clear_previous(run_dir, tasks_dir):
    for path in run_dir.iterdir():
        if not path.is_file():
            continue
        if path.suffix in {".job", ".e", ".o"}:
            continue
        if re.match(r"run_\d\d_", path.name):
            path.unlink()
    for path in tasks_dir.glob("run_*.bash"):
        path.unlink()
