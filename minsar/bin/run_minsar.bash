#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    helptext="
usage: run_minsar.bash STEM[.template] [STEM[.template] ...] [options]

Run one or more datasets from the custom options file. Templates are written under \$TE. A dataset without a custom section runs its existing \$TE/STEM.template.

Each argument is a dataset name such as GalapagosSenA106 or TamboraSenD134, or a path to that name. A trailing .template is optional on every one. SenA and SenAT are ascending. SenD and SenDT are descending. The text before that label is the project name. Options apply to every dataset, wherever given.

A dataset whose AOI lies inside the AOI of an earlier dataset of the same orbit runs MiaplPy on the stack of that dataset (minsarApp.bash --stack), without an own download or ISCE run. --stack PARENT gives that to every dataset but PARENT. Datasets run one after the other. On a compute node the download of the next dataset with an own stack runs while an earlier dataset is processed (not with --start, --stop or --dostep). --sleep SECS delays only the first run.

--single-node runs all datasets in one job on one node: given on a login node, the command is submitted as that job. On a compute node the datasets run there.

A log line for this command, for each minsarApp.bash command and for the result of each dataset is appended to \$TE/log and to log in the current directory (once if that is \$TE).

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

LOGS=("$TE/log")
[[ "$(cd "$TE" && pwd -P)" == "$(pwd -P)" ]] || LOGS+=("$(pwd -P)/log")
log() { printf '%s\n' "$@" | tee -a "${LOGS[@]}"; }
timestamp="$(date +"%Y%m%d:%H-%M")"
log "#############################################################################################" "$timestamp * $SCRIPT_NAME $*"

mapfile -t commands <<< "$plan_out"
if [[ ${#commands[@]} -eq 0 ]]; then
    echo "Error: no minsarApp commands were planned." >&2
    exit 1
fi
dataset_of() {
    local first project flight orbit
    read -r _ first project _ flight _ orbit _ <<< "$1"
    if [[ "$first" == *.template ]]; then basename "$first" .template; return; fi
    if [[ "$flight" == asc ]]; then echo "${project}SenA${orbit}"; else echo "${project}SenD${orbit}"; fi
}

# On a node, the download of the next dataset runs while an earlier dataset is processed
own_downloads=0
for cmd in "${commands[@]}"; do
    [[ "$cmd" == *" --stack "* ]] || own_downloads=$((own_downloads + 1))
done
overlap_downloads=0
if [[ "${JOB_SUBMISSION_SCHEME:-}" == "singleJob_singleNode" && "$own_downloads" -ge 2 && "${commands[0]}" != *" --stack "* ]]; then
    case " $* " in
        *" --start "*|*" --stop "*|*" --dostep "*) ;;
        *) overlap_downloads=1 ;;
    esac
fi
if [[ "$overlap_downloads" == 1 ]]; then
    DOWNLOAD_DIR="$(pwd)/tmp_run_minsar_downloads_$$_${RANDOM}"
    mkdir -p "$DOWNLOAD_DIR"
    (
        for cmd in "${commands[@]}"; do
            [[ "$cmd" == *" --stack "* ]] && continue
            dataset="$(dataset_of "$cmd")"
            log "$(date +"%Y%m%d:%H-%M") * $cmd --dostep download" > /dev/null
            status=0
            eval "$cmd --dostep download" > "$DOWNLOAD_DIR/$dataset.log" 2>&1 || status=$?
            echo "$status" > "$DOWNLOAD_DIR/$dataset.status"
            [[ "$status" -eq 0 ]] || break
        done
    ) &
    download_lane=$!
    trap 'pkill -P "$download_lane" 2>/dev/null || true; kill "$download_lane" 2>/dev/null || true' EXIT
fi

for cmd in "${commands[@]}"; do
    timestamp="$(date +"%Y%m%d:%H-%M")"
    dataset="$(dataset_of "$cmd")"
    start="$(date +"%Y%m%d:%H-%M")"
    status=0
    if [[ "$overlap_downloads" == 1 && "$cmd" != *" --stack "* ]]; then
        until [[ -f "$DOWNLOAD_DIR/$dataset.status" ]]; do
            kill -0 "$download_lane" 2>/dev/null || break
            sleep 10
        done
        status="$(cat "$DOWNLOAD_DIR/$dataset.status" 2>/dev/null || echo 1)"
        if [[ "$status" -ne 0 ]]; then
            log "$(date +"%Y%m%d:%H-%M") * $dataset: download failed, exit code $status, see $DOWNLOAD_DIR/$dataset.log"
            exit "$status"
        fi
        cmd="$(sed -E 's/ --sleep(=| +)[^ ]+//' <<< "$cmd") --start preprocess"
    fi
    log "$timestamp * $cmd"
    eval "$cmd" || status=$?
    record="$(ls -t "$SCRATCHDIR/$dataset"/*/pic/walltimes_memory.log "$SCRATCHDIR/$dataset"/*/*/pic/walltimes_memory.log 2>/dev/null | head -n 1 || true)"
    log "$(date +"%Y%m%d:%H-%M") * $dataset: start $start, exit code $status, ${record:-no walltimes_memory.log}"
    [[ "$status" -eq 0 ]] || exit "$status"
done
if [[ "$overlap_downloads" == 1 ]]; then rm -rf "$DOWNLOAD_DIR"; fi
