#!/usr/bin/env python3
"""Run several minsarIsce3App.bash datasets on one node, downloads overlapping the processing."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

DESCRIPTION = """Run one or more datasets from the custom options file with minsarIsce3App.bash, on one node.
Dataset names, --stack and the options for every dataset work as in run_minsar.bash.

Downloads run one after the other, the other steps too, and a download runs while an earlier
dataset is processed. A dataset inside an earlier one of the same orbit runs dolphin on its GSLCs.
The same command given again continues an unfinished run at the first step that did not finish.
Without --queue it runs here (compute node); with --queue it is submitted as one job."""

EXAMPLES = """Examples:
  run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 --start-date 20230101
  run_minsarIsce3.py GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 --start-date 20230101 --max-parallel 32
  run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 AlcedoSenD128 AlcedoSenA106 --queue pvc
  run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 --queue skx-dev --wall-time 02:00:00
  run_minsarIsce3.py AlcedoSenD128 CerroAzulSenD128 --stack GalapagosSenD128
"""

STATE_FILE = "run_minsarIsce3_state.json"
STEP_LOG = "run_minsarIsce3.log"
RUN_DIR = "run_files_isce3"
_print_lock = threading.Lock()
_children: set[subprocess.Popen] = set()
_children_lock = threading.Lock()


def say(text: str) -> None:
    with _print_lock:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}", flush=True)


def create_parser() -> argparse.ArgumentParser:
    usage = "run_minsarIsce3.py STEM[.template] [STEM[.template] ...] [options]"
    parser = argparse.ArgumentParser(usage=usage, description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--queue", metavar="QUEUE", help="submit as a one-node job on QUEUE (e.g. skx-dev, pvc)")
    parser.add_argument("--wall-time", metavar="T", help="job walltime HH:MM:SS (Default: maximum of QUEUE)")
    parser.add_argument("--max-parallel", metavar="N", type=int, help="COMPASS tasks at once (Default: node CPUs / 3)")
    parser.add_argument("--sleep", metavar="SECS", type=float, help="delay before the first step")
    parser.add_argument("--dry-run", action="store_true", help="print the commands (and the job file) without running")
    return parser


def queue_row(queue: str) -> dict:
    """CPUS_PER_NODE and MAX_WALLTIME of QUEUE from queues.cfg."""
    cfg = Path(os.environ["MINSAR_HOME"]) / "minsar/defaults/queues.cfg"
    lines = [line.split() for line in cfg.read_text().splitlines() if line.strip() and not line.startswith("#")]
    rows = [dict(zip(lines[0], row)) for row in lines[1:]]
    platform = os.environ.get("PLATFORM_NAME", "")
    matches = [row for row in rows if row.get("QUEUENAME") == queue]
    preferred = [row for row in matches if row.get("PLATFORM_NAME") == platform]
    if not matches:
        raise ValueError(f"queue {queue} is not in {cfg}")
    return (preferred or matches)[0]


def node_queue_name() -> str | None:
    """Queue (partition) of the job this node runs, also in a shell that ssh opened on the node."""
    queue = os.environ.get("SLURM_JOB_PARTITION")
    if queue or not shutil.which("squeue"):
        return queue or None
    cmd = ["squeue", "-h", "-u", os.environ.get("USER", ""), "-w", os.uname().nodename.split(".")[0], "-o", "%P"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return (result.stdout.split() or [None])[0]


def list_steps(project_dir: Path) -> list[str]:
    """Step names in run order, as run_isce3_workflow.bash sees them (first run file of each number)."""
    steps: dict[str, str] = {}
    for path in sorted((project_dir / RUN_DIR).glob("run_[0-9][0-9]_*")):
        match = re.fullmatch(r"run_(\d\d)_([^.]+)", path.name)
        if match and match.group(1) not in steps:
            steps[match.group(1)] = match.group(2)
    return [steps[number] for number in sorted(steps)]


class Dataset:
    def __init__(self, plan: dict, scratch: Path):
        self.stem: str = plan["stem"]
        self.command: list[str] = plan["command"]
        self.parent: str | None = plan["parent"]
        self.project_dir = scratch / plan["project"]
        self.identity = shlex.join(self.command)
        self.state: dict = {}
        self.failed = ""
        self.downloaded = threading.Event()

    @property
    def name(self) -> str:
        return self.project_dir.name

    def load_state(self) -> None:
        """Keep the state of an unfinished run of the same command; otherwise start from scratch."""
        path = self.project_dir / STATE_FILE
        state = json.loads(path.read_text()) if path.is_file() else {}
        if state.get("command") == self.identity and not state.get("finished"):
            self.state = state
            done = [step for step, info in state.get("steps", {}).items() if info.get("rc") == 0]
            if done:
                say(f"{self.name}: continuing, done: {' '.join(done)}")
        else:
            self.state = {"command": self.identity, "prepared": False, "finished": False, "steps": {}}

    def save_state(self) -> None:
        if self.project_dir.is_dir():
            tmp = self.project_dir / (STATE_FILE + ".tmp")
            tmp.write_text(json.dumps(self.state, indent=1) + "\n")
            tmp.replace(self.project_dir / STATE_FILE)

    def done(self, step: str) -> bool:
        return self.state["steps"].get(step, {}).get("rc") == 0

    def next_step(self) -> str | None:
        for step in list_steps(self.project_dir):
            if not self.done(step):
                return step
        return None


def run_logged(cmd: list[str], cwd: Path, log_path: Path | None) -> tuple[int, str]:
    """Run cmd in its own process group; output to log_path, or returned when log_path is None."""
    out = open(log_path, "a") if log_path else subprocess.PIPE
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        with _children_lock:
            _children.add(proc)
        captured, _ = proc.communicate()
        with _children_lock:
            _children.discard(proc)
        return proc.returncode, captured or ""
    finally:
        if log_path:
            out.close()


def prepare(dataset: Dataset, scratch: Path, queue: str | None) -> bool:
    """Template, project directory and run files (minsarIsce3App.bash --no-run)."""
    if dataset.state.get("prepared"):
        return True
    cmd = dataset.command + (["--queue", queue] if queue else []) + ["--no-run"]
    say(f"{dataset.name}: {shlex.join(cmd)}")
    with open(Path(os.environ["TE"]) / "log", "a") as log:
        log.write(f"{datetime.now():%Y%m%d:%H-%M} * {shlex.join(cmd)}\n")
    start = time.time()
    rc, output = run_logged(cmd, scratch, None)
    projects = re.findall(r"^Project:\s*(?:\$SCRATCHDIR/)?(\S+)", output, re.MULTILINE)
    if projects:
        resolved = scratch / Path(projects[-1]).name
        if resolved != dataset.project_dir:
            dataset.project_dir = resolved
            dataset.load_state()
    if dataset.project_dir.is_dir():
        with open(dataset.project_dir / STEP_LOG, "a") as log:
            log.write(output)
    if rc != 0:
        dataset.failed = "run files"
        say(f"{dataset.name}: run files FAILED rc={rc}\n" + "\n".join(output.splitlines()[-15:]))
        return False
    dataset.state["prepared"] = True
    dataset.state["prepare_seconds"] = round(time.time() - start)
    dataset.save_state()
    return True


def run_step(dataset: Dataset, step: str, max_parallel: int) -> bool:
    runner = Path(os.environ["MINSAR_HOME"]) / "minsar/src/minsar/cli/run_isce3_workflow.bash"
    cmd = [str(runner), RUN_DIR, "--dostep", step, "--backend", "local", "--max-parallel", str(max_parallel)]
    say(f"{dataset.name}: {step} START")
    start = time.time()
    info = {"start": f"{datetime.now():%Y-%m-%d %H:%M:%S}"}
    dataset.state["steps"][step] = info
    dataset.save_state()
    rc, _ = run_logged(cmd, dataset.project_dir, dataset.project_dir / STEP_LOG)
    info.update({"end": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "seconds": round(time.time() - start), "rc": rc})
    dataset.save_state()
    say(f"{dataset.name}: {step} END rc={rc} {info['seconds'] / 60:.1f} min")
    if rc != 0:
        dataset.failed = step
    return rc == 0


def download_lane(datasets: list[Dataset], scratch: Path, queue: str | None, max_parallel: int) -> None:
    """Run files and download steps of the datasets with an own download, one after the other."""
    for dataset in datasets:
        try:
            if dataset.parent:
                continue
            dataset.load_state()
            if not prepare(dataset, scratch, queue):
                continue
            while True:
                step = dataset.next_step()
                if step is None or not step.startswith("download"):
                    break
                if not run_step(dataset, step, max_parallel):
                    break
        except Exception as exc:  # the processing lane must not wait forever
            dataset.failed = dataset.failed or f"error: {exc}"
            say(f"{dataset.name}: {exc}")
        finally:
            dataset.downloaded.set()


def processing_lane(datasets: list[Dataset], scratch: Path, queue: str | None, max_parallel: int) -> None:
    by_project = {dataset.name: dataset for dataset in datasets}
    for dataset in datasets:
        if dataset.parent:
            parent = by_project.get(dataset.parent)
            if parent is not None and parent.failed:
                dataset.failed = f"parent {parent.name} failed"
                say(f"{dataset.name}: skipped, {dataset.failed}")
                continue
            dataset.load_state()
            if not prepare(dataset, scratch, queue):
                continue
        else:
            dataset.downloaded.wait()
            if dataset.failed:
                continue
        while True:
            step = dataset.next_step()
            if step is None:
                dataset.state["finished"] = True
                dataset.save_state()
                say(f"{dataset.name}: finished")
                break
            if not run_step(dataset, step, max_parallel):
                break


def print_summary(datasets: list[Dataset]) -> None:
    print("\n#########################\nStep times in minutes (run_minsarIsce3.py):")
    for dataset in datasets:
        steps = dataset.state.get("steps", {})
        parts = [f"{step} {info['seconds'] / 60:.1f}" for step, info in steps.items() if "seconds" in info]
        total = sum(info.get("seconds", 0) for info in steps.values()) / 60
        status = f"FAILED at {dataset.failed}" if dataset.failed else "ok"
        print(f"{dataset.name}: {status}, total {total:.1f}: " + ", ".join(parts))
    sys.stdout.flush()


def stop_children(signum, _frame) -> None:
    with _children_lock:
        for proc in _children:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    say(f"stopped by signal {signum}; the same command continues the run")
    os._exit(128 + signum)


def submit_job(own: argparse.Namespace, plans: list[dict], argv_without_queue: list[str], scratch: Path) -> int:
    queue = own.queue
    row = queue_row(queue)
    wall_time = own.wall_time or row["MAX_WALLTIME"]
    if wall_time.count(":") == 1:
        wall_time += ":00"
    account = os.environ.get("JOBSCHEDULER_PROJECTNAME", "")
    if not account:
        raise ValueError("JOBSCHEDULER_PROJECTNAME is not set")
    job_name = f"run_minsarIsce3_{plans[0]['stem']}"
    job_file = scratch / f"{job_name}.job"
    command = shlex.join(["run_minsarIsce3.py", *argv_without_queue])
    text = (
        "#! /bin/bash\n"
        f"#SBATCH -J {job_name}\n"
        f"#SBATCH -A {account}\n"
        "#SBATCH -N 1\n"
        f"#SBATCH -n {row['CPUS_PER_NODE']}\n"
        f"#SBATCH -o {scratch}/{job_name}_%J.o\n"
        f"#SBATCH -e {scratch}/{job_name}_%J.e\n"
        f"#SBATCH -p {queue}\n"
        f"#SBATCH -t {wall_time}\n"
        f"cd {scratch}\n"
        f"{command}\n"
    )
    if own.dry_run:
        print(f"Would submit {job_file}:\n{text}")
        return 0
    job_file.write_text(text)
    result = subprocess.run(["sbatch", str(job_file)], capture_output=True, text=True)
    print((result.stdout + result.stderr).strip())
    print(f"Job file: {job_file}\nAfter a timeout, give the same command again to continue.")
    return result.returncode


def main(argv: list[str]) -> int:
    own, rest = create_parser().parse_known_args(argv)
    for name in ("MINSAR_HOME", "SCRATCHDIR", "TE"):
        if not os.environ.get(name):
            print(f"Error: {name} is not set", file=sys.stderr)
            return 1
    sys.path.insert(0, os.environ["MINSAR_HOME"])
    from minsar.utils.custom_template_options import plan_isce3

    scratch = Path(os.environ["SCRATCHDIR"])
    try:
        plans = plan_isce3(rest)
        with open(Path(os.environ["TE"]) / "log", "a") as log:
            log.write("#" * 93 + f"\n{datetime.now():%Y%m%d:%H-%M} * run_minsarIsce3.py {shlex.join(argv)}\n")
        if own.queue:
            in_job = list(rest)
            if own.max_parallel:
                in_job += ["--max-parallel", str(own.max_parallel)]
            if own.sleep:
                in_job += ["--sleep", str(own.sleep)]
            return submit_job(own, plans, in_job, scratch)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    datasets = [Dataset(plan, scratch) for plan in plans]
    from minsar.utils.system_utils import are_we_on_slurm_system

    node_queue = node_queue_name()
    max_parallel = own.max_parallel or max(1, (os.cpu_count() or 3) // 3)
    if own.dry_run:
        for dataset in datasets:
            lane = f"dolphin on {dataset.parent}" if dataset.parent else "download, then processing"
            print(f"{dataset.name} ({lane}):\n  {shlex.join(dataset.command + (['--queue', node_queue] if node_queue else []))}")
        print(f"COMPASS tasks at once: {max_parallel}")
        return 0
    if are_we_on_slurm_system() == "login_node":
        print("Error: not on a compute node; give --queue QUEUE to submit a job", file=sys.stderr)
        return 1

    signal.signal(signal.SIGTERM, stop_children)
    signal.signal(signal.SIGINT, stop_children)
    if own.sleep:
        say(f"sleeping {own.sleep:g} secs")
        time.sleep(own.sleep)
    downloads = threading.Thread(target=download_lane, args=(datasets, scratch, node_queue, max_parallel), daemon=True)
    downloads.start()
    processing_lane(datasets, scratch, node_queue, max_parallel)
    downloads.join()
    print_summary(datasets)
    return 1 if any(dataset.failed for dataset in datasets) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
