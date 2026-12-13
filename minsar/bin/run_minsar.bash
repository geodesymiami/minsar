#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    helptext="
usage: run_minsar.bash STEM[.template] [STEM[.template] ...] [options]

Run one or more datasets from the custom options file. Templates are written under \$TE.

Each argument is a dataset name such as GalapagosSenA106 or TamboraSenD134, or a path to that name. A trailing .template is optional on every one. SenA and SenAT are ascending. SenD and SenDT are descending. The text before that label is the project name. Options apply to every dataset, wherever given.

A dataset whose AOI lies inside the AOI of an earlier dataset of the same orbit runs MiaplPy on the stack of that dataset (minsarApp.bash --stack), without an own download or ISCE run. --stack PARENT gives that to every dataset but PARENT. Datasets run one after the other. --sleep SECS delays only the first run.

--single-node runs all datasets in one job on one node: given on a login node, the command is submitted as that job. On a compute node the datasets run there.

A log line for this command, for each minsarApp.bash command and for the result of each dataset is appended to \$TE/log.

options:
  -h, --help             show this help
  --single-node          all datasets as one job on one node (JOB_SUBMISSION_SCHEME=singleJob_singleNode)
  --walltime HH:MM[:SS]  walltime of that job (Default: minsarApp_singleNode in job_defaults.cfg for each dataset with an own stack)

Examples:
  run_minsar.bash GalapagosSenA106
  run_minsar.bash GalapagosSenA106 --start-date 20260101
  run_minsar.bash GalapagosSenA106.template --start-date 20260101
  run_minsar.bash $TE/GalapagosSenA106 --start-date 20260101
  run_minsar.bash GalapagosSenD128 GalapagosSenA106 --queue pvc
  run_minsar.bash GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 --end-date 20261120
  run_minsar.bash GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 --end-date 20261120 --sleep 3600
  run_minsar.bash AlcedoSenD128 CerroAzulSenD128 --stack GalapagosSenD128
  run_minsar.bash GalapagosSenD128 AlcedoSenD128 GalapagosSenA106 --queue pvc --single-node
  run_minsar.bash GalapagosSenD128 AlcedoSenD128 --queue pvc --single-node --walltime 24:00:00
"
    echo "$helptext"
    exit 0
fi

if [[ $# -lt 1 ]]; then
    echo "Error: give at least one dataset name. Use $SCRIPT_NAME --help." >&2
    exit 1
fi

: "${TE:?ERROR: TE is not set}"
mkdir -p "$TE"

planner="${SCRIPT_DIR}/../utils/custom_template_options.py"
plan_out="$(python3 "$planner" plan "$@")"

source "${SCRIPT_DIR}/../lib/utils.sh" > /dev/null
MINSAR_SINGLE_NODE_DATASETS="$(grep -vc -- " --stack " <<< "$plan_out" || true)" minsar_single_node_dispatch run_minsar.bash minsarApp_singleNode "$@"

LOG="$TE/log"
timestamp="$(date +"%Y%m%d:%H-%M")"
{
    echo "#############################################################################################"
    echo "$timestamp * $SCRIPT_NAME $*"
} | tee -a "$LOG"

mapfile -t commands <<< "$plan_out"
if [[ ${#commands[@]} -eq 0 ]]; then
    echo "Error: no minsarApp commands were planned." >&2
    exit 1
fi
for cmd in "${commands[@]}"; do
    timestamp="$(date +"%Y%m%d:%H-%M")"
    echo "$timestamp * $cmd" | tee -a "$LOG"
    read -r _ _ project _ flight _ orbit _ <<< "$cmd"
    if [[ "$flight" == asc ]]; then dataset="${project}SenA${orbit}"; else dataset="${project}SenD${orbit}"; fi
    start="$(date +"%Y%m%d:%H-%M")"
    status=0
    eval "$cmd" || status=$?
    record="$(ls -t "$SCRATCHDIR/$dataset"/*/pic/walltimes_memory.log "$SCRATCHDIR/$dataset"/*/*/pic/walltimes_memory.log 2>/dev/null | head -n 1 || true)"
    echo "$(date +"%Y%m%d:%H-%M") * $dataset: start $start, exit code $status, ${record:-no walltimes_memory.log}" | tee -a "$LOG"
    [[ "$status" -eq 0 ]] || exit "$status"
done
