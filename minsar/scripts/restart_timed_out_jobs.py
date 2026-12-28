#!/usr/bin/env python3
"""List jobs that ended in a timeout and were not resubmitted, with the step they reached, and restart them.

run_workflow.bash resubmits a timed-out job as long as it runs. This is for jobs whose run_workflow.bash was stopped,
e.g. by a lost login session. Restarted: minsarApp.job (from the step it reached) and horzvert_timeseries.job (skips
completed ingests). Other jobs are only listed. The restart runs in the background, survives a logout and resubmits
again after further timeouts.
"""
from __future__ import annotations

import argparse
import fcntl
import getpass
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

EXAMPLES = """Examples:
  restart_timed_out_jobs.py
  restart_timed_out_jobs.py $SCRATCHDIR/GalapagosSenD128 --days 7
  restart_timed_out_jobs.py $SCRATCHDIR/GalapagosSenD128 --submit
"""

UPDATE_COMMANDS = {"minsarApp.job": "update_single_node_jobfile.py", "horzvert_timeseries.job": "update_walltime_queuename.py"}
WAIT_FOR_RUN_WORKFLOW = timedelta(minutes=10)     # a live run_workflow.bash resubmits within this time


@dataclass
class Job:
    number: int
    state: str
    end: datetime | None
    walltime: str
    file: Path


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="List timed-out jobs that were not resubmitted, with the step they reached, and restart them.", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("projects", metavar="PROJECT_DIR", nargs="*", type=Path, help="only jobs in, or using data of, these directories (Default: all)")
    parser.add_argument("--days", metavar="N", type=int, default=3, help="jobs of the last N days (Default: 3)")
    parser.add_argument("--submit", action="store_true", help="restart minsarApp and horzvert_timeseries jobs (login node)")
    return parser


def read_jobs(days: int) -> list[Job]:
    """Jobs of the user submitted with a job file, in the order of submission."""
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    command = ["sacct", "-X", "-P", "-n", "-u", getpass.getuser(), "-S", since, "--format=JobIDRaw,State,End,Timelimit,WorkDir,SubmitLine"]
    jobs = []
    for line in subprocess.run(command, capture_output=True, text=True, check=True).stdout.splitlines():
        fields = line.split("|", 5)
        if len(fields) < 6 or not fields[5].endswith(".job"):
            continue
        number, state, end, walltime, workdir, submit_line = fields
        ended = datetime.fromisoformat(end) if re.match(r"\d{4}-", end) else None
        jobs.append(Job(int(number), state.split()[0], ended, walltime, Path(workdir) / submit_line.split()[-1]))
    return sorted(jobs, key=lambda job: job.number)


def job_text(job_file: Path) -> str:
    """Text of the job file and of the script it runs with 'bash SCRIPT'."""
    text = job_file.read_text()
    for script in re.findall(r"^bash (\S+)$", text, re.MULTILINE):
        if Path(script).is_file():
            text += Path(script).read_text()
    return text


def uses_project(job_file: Path, projects: list[Path]) -> bool:
    for project in projects:
        if project.resolve() in job_file.resolve().parents:
            return True
        if job_file.is_file() and re.search(rf"(?<![\w.-]){re.escape(project.resolve().name)}/", job_text(job_file)):
            return True
    return False


def last_log_entry(job: Job) -> str:
    """Last command in the log of the job directory written before the job ended."""
    log = job.file.parent / "log"
    last = ""
    for line in log.read_text().splitlines() if log.is_file() else []:
        stamp = re.match(r"(\d{8})[:-](\d\d)[:-](\d\d) ", line)
        if stamp and datetime.strptime("".join(stamp.groups()), "%Y%m%d%H%M") <= job.end:
            last = line
    return " ".join(last.split()[:3])


def step_reached(job: Job) -> str:
    if job.file.name != "minsarApp.job":
        return last_log_entry(job) or job.file.stem
    result = subprocess.run(["update_single_node_jobfile.py", str(job.file), "--dry-run"], capture_output=True, text=True)
    steps = [line for line in result.stdout.splitlines() if line.startswith(("Step reached:", "Phase-linking"))]
    return ", ".join(steps + result.stderr.strip().splitlines()[-1:])


def not_restarted_reason(job: Job) -> str:
    """Why the job is not restarted, or ''."""
    if job.file.name not in UPDATE_COMMANDS:
        return "restart it with the command of its workflow"
    if datetime.now() - job.end < WAIT_FOR_RUN_WORKFLOW:
        return "timed out less than 10 minutes ago, run_workflow.bash may resubmit it"
    if datetime.fromtimestamp(job.file.stat().st_mtime) > job.end:
        return "job file changed after the timeout, a resubmission may be waiting for a free slot"
    return ""


def restart(job: Job) -> bool:
    lock = open(job.file)
    fcntl.flock(lock, fcntl.LOCK_EX)     # two calls at the same time must not submit the job twice
    reason = not_restarted_reason(job)
    if reason:
        print(f"  not restarted: {reason}")
        return True
    if subprocess.run([UPDATE_COMMANDS[job.file.name], str(job.file)]).returncode != 0:
        return False
    log_file = job.file.parent / f"restart_{job.file.stem}.log"
    with open(log_file, "a") as log:
        subprocess.Popen(["run_workflow.bash", "--jobfile", str(job.file)], cwd=job.file.parent, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    print(f"  restarted: {log_file}")
    return True


def on_login_node() -> bool:
    node = subprocess.run(["node_resources.py", "--shell"], capture_output=True, text=True).stdout
    return "NODE_WHERE='login_node'" in node


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    missing = [str(project) for project in args.projects if not project.is_dir()]
    if missing:
        print(f"Error: no such directory: {' '.join(missing)}", file=sys.stderr)
        return 1
    if args.submit and not on_login_node():
        print("Error: --submit needs a login node", file=sys.stderr)
        return 1
    try:
        jobs = read_jobs(args.days)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Error: sacct: {error}", file=sys.stderr)
        return 1

    runs: dict[Path, list[Job]] = {}
    for job in jobs:
        runs.setdefault(job.file, []).append(job)
    status = 0
    for job_file, submissions in runs.items():
        last = submissions[-1]
        timeouts = sum(job.state == "TIMEOUT" for job in submissions)
        if not timeouts or (args.projects and not uses_project(job_file, args.projects)):
            continue
        if last.state != "TIMEOUT":
            print(f"{last.state} {last.number} after {timeouts} timeouts: {job_file}")
            continue
        if not job_file.is_file():
            print(f"TIMEOUT {last.number}, job file is gone: {job_file}")
            continue
        print(f"TIMEOUT {last.number} {last.end:%Y-%m-%d %H:%M}, walltime {last.walltime}, {timeouts} timeouts: {job_file}")
        print(f"  {step_reached(last)}", flush=True)
        reason = not_restarted_reason(last)
        if reason:
            print(f"  not restarted: {reason}")
        elif args.submit:
            if not restart(last):
                status = 1
        else:
            print(f"  restart: restart_timed_out_jobs.py {shlex.quote(str(job_file.parent))} --submit")
    return status


if __name__ == "__main__":
    sys.exit(main())
