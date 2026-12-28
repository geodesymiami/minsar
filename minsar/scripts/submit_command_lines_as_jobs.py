#!/usr/bin/env python3
"""Run the minsarApp.bash command lines of a file as single-node jobs, a limited number at a time.

Each command runs with --single-node: it waits for its job and resubmits it after a timeout. The next command starts
when one has finished or failed. The output of each command goes to <FILE stem>_logs/ next to FILE.
"""
from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from submit_single_node_job import queue_row  # noqa: E402

EXAMPLES = """Examples:
  submit_command_lines_as_jobs.py commands.txt --queue skx-dev
  submit_command_lines_as_jobs.py commands.txt --lines 1-14 --queue skx-dev
  submit_command_lines_as_jobs.py commands.txt --lines 5-14 --max-jobs 2 --dry-run
"""

APP = "minsarApp.bash"
START_INTERVAL = 10     # seconds between the first commands, so that their jobs are submitted in the order of FILE


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the minsarApp.bash command lines of FILE as single-node jobs, a limited number at a time.", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", metavar="FILE", type=Path, help="one minsarApp.bash command per line; empty and # lines are skipped")
    parser.add_argument("--lines", metavar="M-N", help="command lines to run, empty and # lines not counted (Default: all)")
    parser.add_argument("--queue", metavar="QUEUE", default=os.environ.get("QUEUENAME"), help="SLURM queue of commands without --queue (Default: $QUEUENAME)")
    parser.add_argument("--max-jobs", metavar="N", type=int, help="commands at a time (Default: MAX_SUBMIT of the queue in queues.cfg)")
    parser.add_argument("--dry-run", action="store_true", help="print the commands, do not run them")
    return parser


def read_commands(file: Path, lines: str | None) -> list[tuple[int, list[str]]]:
    """(number, tokens) of the selected command lines."""
    texts = [line.strip() for line in file.read_text().splitlines() if line.strip() and not line.strip().startswith("#")]
    first, last = 1, len(texts)
    if lines:
        first, _, end = lines.partition("-")
        first, last = int(first), int(end or first)
        if not 1 <= first <= last <= len(texts):
            raise ValueError(f"--lines {lines}: {file} has {len(texts)} command lines")
    commands = [(number, [os.path.expandvars(token) for token in shlex.split(texts[number - 1])]) for number in range(first, last + 1)]
    for number, tokens in commands:
        if Path(tokens[0]).name != APP or len(tokens) < 2:
            raise ValueError(f"command line {number} is not a {APP} command: {texts[number - 1]}")
    return commands


def with_job_options(tokens: list[str], queue: str) -> list[str]:
    options = [] if any(token.split("=")[0] == "--queue" for token in tokens) else ["--queue", queue]
    return tokens + options + ([] if "--single-node" in tokens else ["--single-node"])


def report(text: str) -> None:
    try:
        print(f"{time.strftime('%Y%m%d:%H-%M')} {text}", flush=True)
    except OSError:     # terminal is gone
        pass


def run_command(number: int, tokens: list[str], log_file: Path, delay: int) -> int:
    time.sleep(delay)
    report(f"start {number}: {shlex.join(tokens)}")
    with open(log_file, "w") as log:
        status = subprocess.run(tokens, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT).returncode
    report(f"{'done' if status == 0 else 'FAILED'} {number}: {log_file}")
    return status


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    try:
        if not args.queue:
            raise ValueError("no queue: give --queue or set QUEUENAME")
        max_jobs = int(queue_row(args.queue)["MAX_SUBMIT"]) if args.max_jobs is None else args.max_jobs
        if max_jobs < 1:
            raise ValueError("--max-jobs must be at least 1")
        commands = [(number, with_job_options(tokens, args.queue)) for number, tokens in read_commands(args.file, args.lines)]
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"{len(commands)} commands, {max_jobs} at a time")
        for number, tokens in commands:
            print(f"{number}: {shlex.join(tokens)}")
        return 0
    node = subprocess.run(["node_resources.py", "--shell"], capture_output=True, text=True).stdout
    if "NODE_WHERE='login_node'" not in node:
        print("Error: run it on a login node", file=sys.stderr)
        return 1

    log_dir = args.file.resolve().parent / f"{args.file.stem}_logs"
    log_dir.mkdir(exist_ok=True)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)     # also for the commands: they resubmit after a timeout
    with ThreadPoolExecutor(max_jobs) as pool:
        runs = [pool.submit(run_command, number, tokens, log_dir / f"{number:02d}.log", START_INTERVAL * index if index < max_jobs else 0)
                for index, (number, tokens) in enumerate(commands)]
        failed = [number for (number, _), run in zip(commands, runs) if run.result() != 0]
    report(f"{len(commands) - len(failed)} of {len(commands)} commands completed" + (f", failed: {' '.join(map(str, failed))}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
