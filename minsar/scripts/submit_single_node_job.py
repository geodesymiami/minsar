#!/usr/bin/env python3
"""Submit one job on one node that runs a whole command (job scheme singleJob_singleNode).

The job file and the job's .o/.e files are written to the current directory. Its walltime is the c_walltime of ROW in job_defaults.cfg
times the number of datasets, or --walltime; never more than MAX_WALLTIME of the queue.
"""
import argparse
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

# update_single_node_jobfile.py counts only steps run after this time
FIRST_SUBMISSION = "# first submission: "

EXAMPLES = """Examples:
  submit_single_node_job.py minsarApp --walltime-row minsarApp_singleNode --queue pvc --write-only -- minsarApp.bash $TE/GalapagosSenD128.template
  submit_single_node_job.py run_minsar_GalapagosSenD128 --walltime-row minsarApp_singleNode --datasets 2 --dry-run -- run_minsar.bash GalapagosSenD128 GalapagosSenA106
  submit_single_node_job.py minsarIsce3App_qqdGalapagos --walltime-row minsarIsce3App_singleNode --walltime 24:00:00 -- minsarIsce3App.bash $TE/qqdGalapagos.template
"""


def create_parser() -> argparse.ArgumentParser:
    usage = "%(prog)s [-h] NAME --walltime-row ROW [--walltime T] [--datasets N] [--queue QUEUE] [--workdir DIR] [--write-only] [--dry-run] -- COMMAND ..."
    parser = argparse.ArgumentParser(usage=usage, description="Submit COMMAND as one job on one node.", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", metavar="NAME", help="SLURM job name; the job file is NAME.job in the current directory")
    parser.add_argument("--walltime-row", metavar="ROW", required=True, help="row of job_defaults.cfg with the default walltime")
    parser.add_argument("--walltime", metavar="T", help="walltime HH:MM[:SS] (Default: c_walltime of ROW times N)")
    parser.add_argument("--datasets", metavar="N", type=int, default=1, help="number of datasets the default walltime is multiplied by (Default: 1)")
    parser.add_argument("--queue", metavar="QUEUE", help="SLURM queue (Default: $QUEUENAME)")
    parser.add_argument("--workdir", metavar="DIR", type=Path, help="directory the job starts in (Default: current directory)")
    parser.add_argument("--write-only", action="store_true", help="write the job file, do not submit (run_workflow.bash --jobfile submits it)")
    parser.add_argument("--dry-run", action="store_true", help="print the job file, do not submit")
    return parser


def read_table(path: Path, header_start: str) -> list[dict]:
    """Rows of a whitespace-separated config table as dicts keyed by its header line."""
    header = None
    rows = []
    for line in path.read_text().splitlines():
        fields = line.split("#")[0].split()
        if not fields:
            continue
        if fields[0] == header_start:
            header = fields
        elif header:
            rows.append(dict(zip(header, fields)))
    return rows


def seconds(walltime: str) -> int:
    """HH:MM or HH:MM:SS as seconds."""
    parts = [int(part) for part in walltime.split(":")]
    if len(parts) not in (2, 3):
        raise ValueError(f"walltime is not HH:MM[:SS]: {walltime}")
    parts += [0] * (3 - len(parts))
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def hms(total: int) -> str:
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def queue_row(queue: str) -> dict:
    """Row of queues.cfg for QUEUE on this platform."""
    cfg = Path(os.environ["MINSAR_HOME"]) / "minsar/defaults/queues.cfg"
    matches = [row for row in read_table(cfg, "PLATFORM_NAME") if row.get("QUEUENAME") == queue]
    if not matches:
        raise ValueError(f"queue {queue} is not in {cfg}")
    preferred = [row for row in matches if row.get("PLATFORM_NAME") == os.environ.get("PLATFORM_NAME", "")]
    return (preferred or matches)[0]


def job_walltime(row_name: str, datasets: int, walltime: str | None, max_walltime: str) -> str:
    """Walltime of the job: --walltime or the row value times datasets, capped at the queue maximum."""
    if walltime:
        wanted = seconds(walltime)
    else:
        cfg = Path(os.environ["MINSAR_HOME"]) / "minsar/defaults/job_defaults.cfg"
        rows = [row for row in read_table(cfg, "jobname") if row["jobname"] == row_name]
        if not rows:
            raise ValueError(f"{row_name} is not in {cfg}")
        wanted = seconds(rows[0]["c_walltime"]) * max(1, datasets)
    limit = seconds(max_walltime)
    if wanted > limit:
        print(f"Walltime {hms(wanted)} cut to the maximum of the queue: {hms(limit)}")
        wanted = limit
    return hms(wanted)


def job_text(name: str, command: list[str], queue: str, walltime: str, workdir: Path, log_dir: Path) -> str:
    row = queue_row(queue)
    account = os.environ.get("JOBSCHEDULER_PROJECTNAME", "")
    if not account:
        raise ValueError("JOBSCHEDULER_PROJECTNAME is not set")
    return (
        "#! /bin/bash\n"
        f"#SBATCH -J {name}\n"
        f"#SBATCH -A {account}\n"
        "#SBATCH -N 1\n"
        f"#SBATCH -n {row['CPUS_PER_NODE']}\n"
        f"#SBATCH -o {log_dir}/{name}_%J.o\n"
        f"#SBATCH -e {log_dir}/{name}_%J.e\n"
        f"#SBATCH -p {queue}\n"
        f"#SBATCH -t {walltime}\n"
        f"{FIRST_SUBMISSION}{int(time.time())}\n"
        f"cd {shlex.quote(str(workdir))}\n"
        f"{shlex.join(command)}\n"
    )


def main(argv: list[str]) -> int:
    split = argv.index("--") if "--" in argv else len(argv)
    args = create_parser().parse_args(argv[:split])
    command = argv[split + 1:]
    try:
        if not command:
            raise ValueError("no COMMAND after --")
        queue = args.queue or os.environ.get("QUEUENAME", "")
        if not queue:
            raise ValueError("no queue: give --queue or set QUEUENAME")
        cwd = Path.cwd()
        walltime = job_walltime(args.walltime_row, args.datasets, args.walltime, queue_row(queue)["MAX_WALLTIME"])
        text = job_text(args.name, command, queue, walltime, (args.workdir or cwd).resolve(), cwd)
    except (ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    job_file = cwd / f"{args.name}.job"
    if args.dry_run:
        print(f"Would submit {job_file}:\n{text}", end="")
        return 0
    job_file.write_text(text)
    if args.write_only:
        print(f"Job file: {job_file}")
        return 0
    result = subprocess.run(["sbatch", str(job_file)], capture_output=True, text=True)
    print((result.stdout + result.stderr).strip())
    print(f"Job file: {job_file}")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
