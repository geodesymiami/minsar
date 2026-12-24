#!/usr/bin/env python3
"""Run several minsarIsce3App.bash datasets: with step jobs, or on one node with downloads overlapping the processing."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

DESCRIPTION = """Run one or more datasets from the custom options file with minsarIsce3App.bash.
Dataset names, --stack and the options for every dataset work as in run_minsar.bash; NISAR names
(FernandinaNisarA163) too. A dataset without a custom section runs its existing $TE/STEM.template.

On a login node the datasets run one after the other, each step as a job. --single-node submits
all of them as one job on one node. On a compute node they run there:
downloads run one after the other, the other steps too, and a download runs while an earlier
dataset is processed, and the same command given again continues an unfinished run at the first
step that did not finish.

A Sentinel-1 dataset inside an earlier one of the same orbit runs dolphin on its GSLCs. NISAR
datasets do that only with --stack PARENT."""

EXAMPLES = """Examples:
  run_minsarIsce3.py FernandinaNisarA163 FernandinaNisarD26 --iono-method split --stride 6 3
  run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 --start-date 20230101
  run_minsarIsce3.py GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 --start-date 20230101
  run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 AlcedoSenD128 AlcedoSenA106 --queue pvc --single-node
  run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 --queue skx-dev --single-node --walltime 02:00:00
  run_minsarIsce3.py AlcedoSenD128 CerroAzulSenD128 --stack GalapagosSenD128
"""

SINGLE_NODE_SCHEME = "singleJob_singleNode"
STATE_FILE = "run_minsarIsce3_state.json"
STEP_LOG = "run_minsarIsce3.log"
RUN_DIR = "run_files_isce3"
_print_lock = threading.Lock()
_children: set[subprocess.Popen] = set()
_children_lock = threading.Lock()


LOG_FILES: list[Path] = []


def append_log(text: str) -> None:
    """Append to $TE/log and to log in the directory this command was run from (once if that is $TE)."""
    for path in LOG_FILES:
        with open(path, "a") as log:
            log.write(text)


def say(text: str) -> None:
    with _print_lock:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}", flush=True)


def create_parser() -> argparse.ArgumentParser:
    usage = "run_minsarIsce3.py STEM[.template] [STEM[.template] ...] [options]"
    parser = argparse.ArgumentParser(usage=usage, description=DESCRIPTION, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--queue", metavar="QUEUE", help="SLURM queue (Default: $QUEUENAME)")
    parser.add_argument("--single-node", action="store_true", help="all datasets as one job on one node (JOB_SUBMISSION_SCHEME=singleJob_singleNode)")
    parser.add_argument("--walltime", metavar="T", help="walltime HH:MM[:SS] of that job (Default: minsarIsce3App_singleNode in job_defaults.cfg for each dataset with an own download)")
    parser.add_argument("--sleep", metavar="SECS", type=float, help="delay before the first step")
    parser.add_argument("--dry-run", action="store_true", help="print the commands (and the job file) without running")
    return parser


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
    append_log(f"{datetime.now():%Y%m%d:%H-%M} * {shlex.join(cmd)}\n")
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


def run_step(dataset: Dataset, step: str) -> bool:
    runner = Path(os.environ["MINSAR_HOME"]) / "minsar/src/minsar/cli/run_isce3_workflow.bash"
    cmd = [str(runner), RUN_DIR, "--dostep", step, "--backend", "local"]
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


def download_lane(datasets: list[Dataset], scratch: Path, queue: str | None) -> None:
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
                if not run_step(dataset, step):
                    break
        except Exception as exc:  # the processing lane must not wait forever
            dataset.failed = dataset.failed or f"error: {exc}"
            say(f"{dataset.name}: {exc}")
        finally:
            dataset.downloaded.set()


def processing_lane(datasets: list[Dataset], scratch: Path, queue: str | None) -> None:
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
            if not run_step(dataset, step):
                break


def print_summary(datasets: list[Dataset]) -> None:
    print("\n#########################\nStep times in minutes (run_minsarIsce3.py):")
    for dataset in datasets:
        steps = dataset.state.get("steps", {})
        parts = [f"{step} {info['seconds'] / 60:.1f}" for step, info in steps.items() if "seconds" in info]
        total = sum(info.get("seconds", 0) for info in steps.values()) / 60
        status = f"FAILED at {dataset.failed}" if dataset.failed else "ok"
        print(f"{dataset.name}: {status}, total {total:.1f}: " + ", ".join(parts))
        records = sorted(dataset.project_dir.glob("*/pic/walltimes_memory.log"), key=lambda path: path.stat().st_mtime)
        append_log(f"{datetime.now():%Y%m%d:%H-%M} * {dataset.name}: {status}, {total:.1f} min, {records[-1] if records else 'no walltimes_memory.log'}\n")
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


def submit_job(own: argparse.Namespace, plans: list[dict], in_job: list[str]) -> int:
    """Submit this command as one job on one node (submit_single_node_job.py)."""
    parents = sum(1 for plan in plans if not plan.get("parent"))
    cmd = ["submit_single_node_job.py", f"run_minsarIsce3_{plans[0]['stem']}", "--walltime-row", "minsarIsce3App_singleNode", "--datasets", str(parents)]
    cmd += (["--queue", own.queue] if own.queue else []) + (["--walltime", own.walltime] if own.walltime else []) + (["--dry-run"] if own.dry_run else [])
    rc = subprocess.run(cmd + ["--", "run_minsarIsce3.py", *in_job]).returncode
    if rc == 0 and not own.dry_run:
        print("After a timeout, give the same command again to continue.")
    return rc


def run_with_step_jobs(own: argparse.Namespace, plans: list[dict], scratch: Path) -> int:
    """One minsarIsce3App.bash after the other, as run_minsar.bash; the first failure stops the run."""
    for i, plan in enumerate(plans):
        cmd = plan["command"] + (["--queue", own.queue] if own.queue else [])
        if own.dry_run:
            print(shlex.join(cmd))
            continue
        if i == 0 and own.sleep:
            say(f"sleeping {own.sleep:g} secs")
            time.sleep(own.sleep)
        start = f"{datetime.now():%Y%m%d:%H-%M}"
        print(f"{start} * {shlex.join(cmd)}", flush=True)
        append_log(f"{start} * {shlex.join(cmd)}\n")
        rc = subprocess.run(cmd).returncode
        records = sorted((scratch / plan["project"]).glob("*/pic/walltimes_memory.log"), key=lambda path: path.stat().st_mtime)
        result = f"{datetime.now():%Y%m%d:%H-%M} * {plan['project']}: start {start}, exit code {rc}, {records[-1] if records else 'no walltimes_memory.log'}"
        print(result, flush=True)
        append_log(result + "\n")
        if rc != 0:
            return rc
    return 0


def main(argv: list[str]) -> int:
    own, rest = create_parser().parse_known_args(argv)
    for name in ("MINSAR_HOME", "SCRATCHDIR", "TE"):
        if not os.environ.get(name):
            print(f"Error: {name} is not set", file=sys.stderr)
            return 1
    sys.path.insert(0, os.environ["MINSAR_HOME"])
    from minsar.utils.custom_template_options import plan_isce3

    from minsar.utils.node_resources import node_resources

    scratch = Path(os.environ["SCRATCHDIR"])
    node = node_resources()
    LOG_FILES[:] = sorted({(Path(os.environ["TE"]) / "log").resolve(), Path.cwd().resolve() / "log"})
    try:
        plans = plan_isce3(rest)
        single_node = own.single_node or os.environ.get("JOB_SUBMISSION_SCHEME") == SINGLE_NODE_SCHEME
        if node["where"] == "login_node" and single_node:
            in_job = [*rest, "--single-node"] + (["--queue", own.queue] if own.queue else [])
            if own.sleep:
                in_job += ["--sleep", str(own.sleep)]
            return submit_job(own, plans, in_job)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not own.dry_run:
        append_log("#" * 93 + f"\n{datetime.now():%Y%m%d:%H-%M} * run_minsarIsce3.py {shlex.join(argv)}\n")
    if node["where"] == "login_node":
        return run_with_step_jobs(own, plans, scratch)
    datasets = [Dataset(plan, scratch) for plan in plans]
    os.environ["JOB_SUBMISSION_SCHEME"] = SINGLE_NODE_SCHEME    # job files of the steps are sized for this node
    os.environ.setdefault("MINSAR_RUN_START_EPOCH", str(int(time.time())))    # Total line of walltimes_memory.log
    node_queue = node["queue"] or None
    if own.queue and node_queue and own.queue != node_queue:
        print(f"--queue {own.queue} ignored on a node of queue {node_queue}")
    if own.dry_run:
        for dataset in datasets:
            lane = f"dolphin on {dataset.parent}" if dataset.parent else "download, then processing"
            print(f"{dataset.name} ({lane}):\n  {shlex.join(dataset.command + (['--queue', node_queue] if node_queue else []))}")
        return 0

    signal.signal(signal.SIGTERM, stop_children)
    signal.signal(signal.SIGINT, stop_children)
    if own.sleep:
        say(f"sleeping {own.sleep:g} secs")
        time.sleep(own.sleep)
    downloads = threading.Thread(target=download_lane, args=(datasets, scratch, node_queue), daemon=True)
    downloads.start()
    processing_lane(datasets, scratch, node_queue)
    downloads.join()
    print_summary(datasets)
    return 1 if any(dataset.failed for dataset in datasets) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
