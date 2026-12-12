#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    helptext="
usage: run_minsar.bash STEM[.template] [flags] [STEM[.template] [flags] ...] [-- flags]

Run one or more datasets from the custom options file. Templates are written under \$TE.

Each argument is a dataset name such as GalapagosSenA106 or TamboraSenD134, or a path to that name. A trailing .template is optional on every one. SenA and SenAT are ascending. SenD and SenDT are descending. The text before that label is the project name. Flags after a name apply only to that dataset. Flags after -- apply to every dataset.

A dataset whose AOI lies inside the AOI of an earlier dataset of the same orbit runs MiaplPy on the stack of that dataset (minsarApp.bash --stack), without an own download or ISCE run. Datasets run one after the other. --sleep SECS, wherever given, delays only the first run.

A log line for this command and for each minsarApp.bash command is appended to \$TE/log.

options:
  -h, --help       show this help

Examples:
  run_minsar.bash GalapagosSenA106
  run_minsar.bash GalapagosSenA106 --start-date 20260101
  run_minsar.bash GalapagosSenA106.template --start-date 20260101
  run_minsar.bash $TE/GalapagosSenA106 --start-date 20260101
  run_minsar.bash GalapagosSenA106.template --start-date 20260101 CerroAzulSenA106 --no-mintpy --miaplpy
  run_minsar.bash GalapagosSenD128 GalapagosSenA106 -- --queue pvc
  run_minsar.bash GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 -- --end-date 20261120
  run_minsar.bash GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 -- --end-date 20261120 --sleep 3600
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

LOG="$TE/log"
timestamp="$(date +"%Y%m%d:%H-%M")"
{
    echo "#############################################################################################"
    echo "$timestamp * $SCRIPT_NAME $*"
} | tee -a "$LOG"

planner="${SCRIPT_DIR}/../utils/custom_template_options.py"
plan_out="$(python3 "$planner" plan "$@")"
mapfile -t commands <<< "$plan_out"
if [[ ${#commands[@]} -eq 0 ]]; then
    echo "Error: no minsarApp commands were planned." >&2
    exit 1
fi
for cmd in "${commands[@]}"; do
    timestamp="$(date +"%Y%m%d:%H-%M")"
    echo "$timestamp * $cmd" | tee -a "$LOG"
    eval "$cmd"
done
