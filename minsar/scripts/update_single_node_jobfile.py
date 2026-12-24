#!/usr/bin/env python3
"""Prepare the job file of a timed-out single-node minsarApp.bash run for resubmission.

The step the run reached is read from the *.node_log files of the local runner (run_workflow.bash) in the directory of
the job file (the project directory). The start options of the command are replaced, and the walltime is multiplied by
rerun_walltime_factor of the minsarApp_singleNode row of job_defaults.cfg, never above MAX_WALLTIME of the queue.
A run that timed out twice at the same step with a walltime that cannot grow is not resubmitted, unless it is at MiaplPy
phase linking and more patches finished than at the previous resubmission. Exit status 1: the job should not be resubmitted.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from submit_single_node_job import FIRST_SUBMISSION, hms, job_walltime, queue_row, read_table, seconds  # noqa: E402

EXAMPLES = """Examples:
  update_single_node_jobfile.py $SCRATCHDIR/GalapagosSenD128/minsarApp.job
  update_single_node_jobfile.py minsarApp.job --dry-run
"""

WALLTIME_ROW = "minsarApp_singleNode"
MAX_RESUBMISSIONS = 10
RESUBMISSIONS = "# resubmissions: "
RESUMED_WITH = "# resumed with: "
PROGRESS = "# phase-linking patches done: "
APP = "minsarApp.bash"
START_OPTIONS_WITH_VALUE = ("--start", "--isce-start", "--miaplpy-start", "--sleep")
START_OPTIONS = ("--clean-start",)
ONE_STEP_OPTIONS = ("--dostep", "--isce-step", "--miaplpy-step")
LAST_MIAPLPY_STEP = 9      # then save_hdfeos5 (step 10), insarmaps and upload, which --skip-miaplpy reruns alone
PHASE_LINKING_STEP = 2


class NoResubmission(Exception):
    pass


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Set the start options and the walltime of a timed-out single-node minsarApp job file.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("job_file", metavar="JOBFILE", type=Path, help="minsarApp.job in the project directory")
    parser.add_argument("--dry-run", action="store_true", help="print the step, command and walltime, do not change the job file")
    return parser


def node_log_state(node_log: Path, since: int) -> str:
    """'complete', 'started' or '' (no log, or one of an earlier run)."""
    try:
        lines = node_log.read_text().splitlines()
    except OSError:
        return ""
    start = re.match(r"start (\d+)", lines[0]) if lines else None
    if not start or int(start.group(1)) < since:
        return ""
    return "complete" if re.match(r"end \d+ status 0$", lines[-1]) else "started"


def resume_step(run_files: Path, since: int, last_step: int = 99) -> tuple[int, bool] | None:
    """(step, done) of a run_files directory, for the steps up to LAST_STEP. done: LAST_STEP completed. Else step is
    where to restart: the first step that did not complete, or the last one when all that started completed (the run was
    stopped between two steps). None: no step started since the first submission."""
    states: dict[int, list[str]] = {}
    for job_file in run_files.glob("run_[0-9][0-9]_*.job"):
        step = int(job_file.name[4:6])
        if step <= last_step:
            states.setdefault(step, []).append(node_log_state(job_file.with_suffix(".node_log"), since))
    started = sorted(step for step, logs in states.items() if any(logs))
    if not started:
        return None
    incomplete = [step for step in started if any(log != "complete" for log in states[step])]
    if incomplete:
        return incomplete[0], False
    return started[-1], started[-1] == last_step


def start_options(project_dir: Path, since: int, options: list[str]) -> list[str]:
    """minsarApp.bash start options for the step the run reached."""
    if node_log_state(project_dir / "run_sarvey.node_log", since):
        return ["--start", "sarvey"]
    miaplpy = {run_files: state for run_files in project_dir.glob("miaplpy*/network_*/run_files")
               if (state := resume_step(run_files, since, LAST_MIAPLPY_STEP)) is not None}
    if miaplpy:
        if "--no-miaplpy" in options:
            return ["--start", "miaplpy"]
        # ALOS-2 runs one MiaplPy directory per swath: --skip-miaplpy would also skip a swath that has not started
        one_run = not any("_swath" in run_files.parts[-3] for run_files in miaplpy)
        if one_run and all(done for _, done in miaplpy.values()) and "--miaplpy-stop" not in options:
            return ["--start", "miaplpy", "--skip-miaplpy"]
        return ["--start", "miaplpy", "--miaplpy-start", str(min(step for step, _ in miaplpy.values()))]
    mintpy = node_log_state(project_dir / "smallbaseline_wrapper.node_log", since)
    if mintpy == "complete":
        return ["--start", "mintpy", "--skip-mintpy"]
    if mintpy:
        return ["--start", "mintpy"]
    isce = resume_step(project_dir / "run_files", since)
    if isce is not None:
        return ["--start", "ifgram", "--isce-start", str(isce[0])]
    return ["--start", "download"]


def phase_linking_patches(project_dir: Path) -> int:
    """Finished phase-linking patches: phase_linking.py skips them on a rerun, so a timed-out run still progresses."""
    return len(list(project_dir.glob("miaplpy*/inverted/PATCHES/PATCH_*/flag.npy")))


def without_start_options(options: list[str]) -> list[str]:
    kept = []
    skip = False
    for option in options:
        if skip:
            skip = False
        elif option in START_OPTIONS_WITH_VALUE:
            skip = True
        elif option.split("=")[0] not in START_OPTIONS + START_OPTIONS_WITH_VALUE:
            kept.append(option)
    return kept


def comment_value(lines: list[str], prefix: str) -> str | None:
    return next((line[len(prefix):].strip() for line in lines if line.startswith(prefix)), None)


def set_comment(lines: list[str], prefix: str, value: str, after: int) -> None:
    """Replace the comment line starting with PREFIX, or insert it after line AFTER."""
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            lines[i] = prefix + value
            return
    lines.insert(after + 1, prefix + value)


def rerun_walltime(walltime: str, queue: str) -> str:
    cfg = Path(os.environ["MINSAR_HOME"]) / "minsar/defaults/job_defaults.cfg"
    row = next(row for row in read_table(cfg, "jobname") if row["jobname"] == WALLTIME_ROW)
    wanted = hms(int(seconds(walltime) * float(row["rerun_walltime_factor"])))
    return job_walltime(WALLTIME_ROW, 1, wanted, queue_row(queue)["MAX_WALLTIME"])


def shown(tokens: list[str]) -> str:
    """Command as in the project log: template under $TE."""
    templates = os.environ.get("TEMPLATES", "")
    return " ".join("$TE" + token[len(templates):] if templates and token.startswith(templates + "/") else token for token in tokens)


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    job_file = args.job_file.resolve()
    try:
        lines = job_file.read_text().splitlines()
        command_index = max(i for i, line in enumerate(lines) if line.strip() and not line.startswith("#"))
        tokens = shlex.split(lines[command_index])
        app_index = next((i for i, token in enumerate(tokens) if Path(token).name == APP), None)
        walltime_index = next((i for i, line in enumerate(lines) if line.startswith("#SBATCH -t ")), None)
        queue = comment_value(lines, "#SBATCH -p ")
        since = comment_value(lines, FIRST_SUBMISSION)
        if app_index is None or len(tokens) < app_index + 2 or walltime_index is None or not queue or not since:
            raise NoResubmission(f"not a single-node {APP} job file: {job_file}")
        options = tokens[app_index + 2:]
        resumed_with = (comment_value(lines, RESUMED_WITH) or "").split()
        if resumed_with and options[-len(resumed_with):] == resumed_with:
            options = options[:-len(resumed_with)]     # also the --skip-* option of the previous resubmission
        one_step = [option for option in options if option in ONE_STEP_OPTIONS]
        if one_step:
            raise NoResubmission(f"a {one_step[0]} run is not resubmitted")
        resubmissions = int(comment_value(lines, RESUBMISSIONS) or 0)
        if resubmissions >= MAX_RESUBMISSIONS:
            raise NoResubmission(f"already resubmitted {resubmissions} times")

        start = start_options(job_file.parent, int(since), options)
        walltime = lines[walltime_index].split()[2]
        new_walltime = rerun_walltime(walltime, queue)
        new_tokens = tokens[:app_index + 2] + without_start_options(options) + start
        print(f"Step reached: {' '.join(start)}")
        print(f"Command: {shlex.join(new_tokens)}")
        print(f"Walltime: {walltime} --> {new_walltime} ({queue})")
        patches = phase_linking_patches(job_file.parent)
        at_phase_linking = start[-2:] == ["--miaplpy-start", str(PHASE_LINKING_STEP)]
        if at_phase_linking:
            print(f"Phase-linking patches done: {patches}")
        progressed = at_phase_linking and patches > int(comment_value(lines, PROGRESS) or 0)
        if resumed_with == start and seconds(new_walltime) <= seconds(walltime) and not progressed:
            raise NoResubmission(f"timed out twice at the same step ({' '.join(start)}) with walltime {walltime}")
    except NoResubmission as error:
        print(f"Not resubmitted: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, StopIteration) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    if args.dry_run:
        return 0
    lines[command_index] = shlex.join(new_tokens)
    lines[walltime_index] = f"#SBATCH -t {new_walltime}"
    set_comment(lines, RESUBMISSIONS, str(resubmissions + 1), walltime_index)
    set_comment(lines, RESUMED_WITH, " ".join(start), walltime_index)
    set_comment(lines, PROGRESS, str(patches), walltime_index)
    job_file.write_text("\n".join(lines) + "\n")
    with open(job_file.parent / "log", "a") as log:
        log.write(f"{time.strftime('%Y%m%d:%H-%M')} * {shown(new_tokens[app_index:])}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
