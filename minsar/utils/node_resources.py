#!/usr/bin/env python3
"""Cores, memory and queue of the node this runs on, read from the node itself.

On a compute node a run sizes its steps from these values, so a submitted job and a run after ssh behave the same.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys

from minsar.utils.system_utils import are_we_on_slurm_system

EXAMPLE = """Examples:
  node_resources.py
  NODE_SHARE=0.5 node_resources.py
  node_resources.py --shell
  node_resources.py --get queue
"""

KEYS = ("host", "where", "queue", "cores", "memory_mb", "job_id", "job_walltime", "job_time_left")


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _meminfo_mb() -> int:
    with open("/proc/meminfo") as handle:
        for line in handle:
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    return 0


def _shared(info: dict[str, object]) -> dict[str, object]:
    """Cores and memory scaled by NODE_SHARE (0-1], so runs that share a node size their steps for their part of it."""
    value = os.environ.get("NODE_SHARE", "1")
    try:
        share = float(value)
    except ValueError:
        share = 0.0
    if not 0 < share <= 1:
        raise SystemExit(f"NODE_SHARE must be above 0 and at most 1: {value}")
    info["cores"] = max(1, int(int(info["cores"]) * share))
    info["memory_mb"] = int(int(info["memory_mb"]) * share)
    return info


def node_resources() -> dict[str, object]:
    """host, where (compute_node, login_node or no_slurm), queue, cores, memory_mb and the job on the node."""
    host = os.uname().nodename.split(".")[0]
    slurm = are_we_on_slurm_system()
    info: dict[str, object] = {"host": host, "where": slurm or "no_slurm", "queue": "", "cores": os.cpu_count() or 1, "memory_mb": _meminfo_mb(), "job_id": "", "job_walltime": "", "job_time_left": ""}
    if slurm != "compute_node":
        return _shared(info)
    node = _run(["scontrol", "show", "node", host]) if shutil.which("scontrol") else ""
    cores = re.search(r"CPUTot=(\d+)", node)
    memory = re.search(r"RealMemory=(\d+)", node)
    partitions = re.search(r"Partitions=(\S+)", node)
    if cores:
        info["cores"] = int(cores.group(1))
    if memory:
        info["memory_mb"] = int(memory.group(1))
    job = _run(["squeue", "-h", "-u", os.environ.get("USER", ""), "-w", host, "-o", "%P %i %l %L"]).splitlines()
    job_id = os.environ.get("SLURM_JOB_ID", "")
    fields = next((line.split() for line in job if not job_id or line.split()[1] == job_id), job[0].split() if job else [])
    if len(fields) == 4:
        info["queue"], info["job_id"], info["job_walltime"], info["job_time_left"] = fields
    elif partitions:
        info["queue"] = partitions.group(1).split(",")[0]
    return _shared(info)


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Print cores, memory (MB) and queue of this node.", epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--shell", action="store_true", help="print as NODE_<KEY>=value lines for eval in bash")
    parser.add_argument("--get", choices=KEYS, metavar="KEY", help=f"print one value: {', '.join(KEYS)}")
    return parser


def main(iargs: list[str] | None = None) -> int:
    inps = create_parser().parse_args(args=iargs)
    info = node_resources()
    if inps.get:
        print(info[inps.get])
    elif inps.shell:
        for key in KEYS:
            print(f"NODE_{key.upper()}='{info[key]}'")
    else:
        for key in KEYS:
            print(f"{key}: {info[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
