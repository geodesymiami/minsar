#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    helptext="
usage: run_minsar.bash DATASET [DATASET ...] [options]
       run_minsar.bash AOI NAME [options]

Run minsarApp.bash for one or more datasets, then horzvert_timeseries.bash for each ascending/descending pair.

DATASET is GalapagosSenA106, \$TE/GalapagosSenA106 or \$TE/GalapagosSenA106.template. An existing template runs as it is. Without one, the template is written from the section of the dataset in \$CUSTOM_TEMPLATE_OPTIONS.
AOI NAME writes the ascending and the descending template (one with --flight-dir), with the AOI options of minsarApp.bash, and runs both.

All options of minsarApp.bash except --stack are accepted and go to every dataset. A dataset with minsar.stack = PARENT in its custom section runs with --stack PARENT, after PARENT if that is in the same command.
horzvert needs horzvert.refLalo in the custom options file. It uses the MiaplPy results if both runs have them, else MintPy.

On a login node the datasets run one after the other, with step jobs. On a compute node they run there.
The output of each run goes to run_minsar.log in its project directory. The command waits until all is done.
Details: docs/command_line_options.md

options:
  -h, --help             show this help
  --single-node          one job on one node for each dataset, submitted together, then one horzvert job for each pair
  --walltime HH:MM[:SS]  walltime of each dataset job (Default: minsarApp_singleNode in job_defaults.cfg)
  --sleep SECS           sleep before the first run
  --no-horzvert          only the datasets
  --dry-run              print the commands, run nothing (AOI NAME writes the templates)

Examples:
  run_minsar.bash FernandinaSenD128 FernandinaSenA106
  run_minsar.bash \$TE/FernandinaSenD128.template \$TE/FernandinaSenA106.template --single-node
  run_minsar.bash FernandinaSenD128 FernandinaSenA106 CerroAzulSenD128 CerroAzulSenA106 --start-date 20260101 --end-date 20260331
  run_minsar.bash GalapagosSenA106 --start mintpy
  run_minsar.bash -0.425:-0.319,-91.641:-91.449 FernandinaTry1 --start-date 20260701 --end-date 20261031
  run_minsar.bash -0.425:-0.319,-91.641:-91.449 FernandinaTry1 --platform S1 --flight-dir desc --miaplpy
"
    echo "$helptext"
    exit 0
fi

if [[ $# -lt 1 ]]; then
    echo "Error: give at least one dataset name, or AOI and NAME. Use $SCRIPT_NAME --help." >&2
    exit 1
fi

: "${TE:?ERROR: TE is not set}"
: "${SCRATCHDIR:?ERROR: SCRATCHDIR is not set}"
mkdir -p "$TE"

plan="$(python3 "${SCRIPT_DIR}/../utils/custom_template_options.py" plan -- "$@")"

stems=(); parents=(); commands=()
hv_projects=(); hv_asc=(); hv_desc=(); hv_commands=()
notes=(); sleep_time=""
while IFS=$'\t' read -r kind a b c d; do
    case "$kind" in
        sleep)    sleep_time="$a" ;;
        note)     notes+=("$a") ;;
        run)      stems+=("$a"); parents+=("$b"); commands+=("$c") ;;
        horzvert) hv_projects+=("$a"); hv_asc+=("$b"); hv_desc+=("$c"); hv_commands+=("$d") ;;
    esac
done <<< "$plan"

source "${SCRIPT_DIR}/../lib/utils.sh" > /dev/null
eval "$(node_resources.py --shell | grep -E "^NODE_WHERE=")"
dry_run=0; single_node=0
if [[ "${JOB_SUBMISSION_SCHEME:-}" == "singleJob_singleNode" ]]; then single_node=1; fi
for arg in "$@"; do
    case "$arg" in
        --dry-run)     dry_run=1 ;;
        --single-node) single_node=1 ;;
    esac
done
# the dataset jobs run at the same time
parallel=0
if [[ "$NODE_WHERE" == "login_node" && "$single_node" == 1 ]]; then parallel=1; fi

for note in "${notes[@]}"; do echo "Note: $note"; done
if [[ "$dry_run" == 1 ]]; then
    for i in "${!stems[@]}"; do
        after=""
        if [[ "${parents[i]}" != "-" ]]; then after=" (after ${parents[i]})"; fi
        if [[ "$parallel" == 1 ]]; then echo "job ${stems[i]}${after}:"; fi
        echo "${commands[i]}"
    done
    for i in "${!hv_projects[@]}"; do
        if [[ "$parallel" == 1 ]]; then echo "job horzvert ${hv_projects[i]} (after ${hv_asc[i]} and ${hv_desc[i]}):"; fi
        echo "${hv_commands[i]}"
    done
    exit 0
fi

# On a compute node this sets the job scheme and the queue of the node
if [[ "$NODE_WHERE" != "login_node" ]]; then minsar_single_node_dispatch run_minsar.bash minsarApp_singleNode "$@"; fi

LOGS=("$TE/log")
[[ "$(cd "$TE" && pwd -P)" == "$(pwd -P)" ]] || LOGS+=("$(pwd -P)/log")
now() { date +"%Y%m%d:%H-%M"; }
log() { printf '%s\n' "$@" | tee -a "${LOGS[@]}"; }

STATUS_DIR="$(pwd -P)/tmp_run_minsar_$$_${RANDOM}"
mkdir -p "$STATUS_DIR"

kill_children() {
    local pid
    for pid in $(pgrep -P "$1" || true); do
        kill_children "$pid"
        kill "$pid" 2>/dev/null || true
    done
}
# background runs ignore Ctrl-C
trap 'kill_children $$; rm -rf "$STATUS_DIR"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

set_status() { echo "$2" > "$STATUS_DIR/$1.tmp" && mv "$STATUS_DIR/$1.tmp" "$STATUS_DIR/$1"; }

# Status of a run, waiting for its end
wait_status() {
    until [[ -f "$STATUS_DIR/$1" ]]; do sleep 10; done
    cat "$STATUS_DIR/$1"
}

# Opened for each line: --clean-start deletes the project directory during the run
write_log() {
    local line
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ -d "${1%/*}" ]] || mkdir -p "${1%/*}"
        printf '%s\n' "$line" >> "$1"
    done
}

# Usage: run_logged PROJECT COMMAND
run_logged() {
    mkdir -p "$SCRATCHDIR/$1"
    { echo "$(now) * $2"; eval "$2"; } < /dev/null 2>&1 | write_log "$SCRATCHDIR/$1/run_minsar.log"
}

# Usage: run_dataset INDEX
run_dataset() {
    local stem="${stems[$1]}" parent="${parents[$1]}" cmd="${commands[$1]}" status=0 start record
    if [[ "$parent" != "-" && "$(wait_status "$parent")" != 0 ]]; then
        log "$(now) * $stem: skipped, $parent failed"
        set_status "$stem" 1
        return 0
    fi
    if [[ "$overlap_downloads" == 1 && "$cmd" != *" --stack "* ]]; then
        status="$(wait_status "download_$stem")"
        if [[ "$status" != 0 ]]; then
            log "$(now) * $stem: download failed, exit code $status, see $SCRATCHDIR/$stem/run_minsar.log"
            set_status "$stem" "$status"
            return 0
        fi
        # --clean-start would delete the download
        cmd="${cmd// --clean-start/} --start preprocess"
    fi
    start="$(now)"
    log "$start * $cmd"
    run_logged "$stem" "$cmd" || status=$?
    record="$(ls -t "$SCRATCHDIR/$stem"/*/pic/walltimes_memory.log "$SCRATCHDIR/$stem"/*/*/pic/walltimes_memory.log 2>/dev/null | head -n 1 || true)"
    log "$(now) * $stem: start $start, exit code $status, ${record:-no walltimes_memory.log}"
    if [[ "$status" != 0 ]]; then
        tail -n 10 "$SCRATCHDIR/$stem/run_minsar.log"
        echo "Log: $SCRATCHDIR/$stem/run_minsar.log"
    fi
    set_status "$stem" "$status"
}

# Usage: run_horzvert INDEX
run_horzvert() {
    local project="${hv_projects[$1]}" cmd="${hv_commands[$1]}" status=0 stem product_dir log_file
    log_file="$SCRATCHDIR/$project/run_minsar.log"
    for stem in "${hv_asc[$1]}" "${hv_desc[$1]}"; do
        if [[ "$(wait_status "$stem")" != 0 ]]; then
            log "$(now) * horzvert $project: skipped, $stem failed"
            set_status "horzvert_$1" 1
            return 0
        fi
    done
    log "$(now) * $cmd"
    run_logged "$project" "cd \"\$SCRATCHDIR\" && $cmd" || status=$?
    log "$(now) * horzvert $project: exit code $status"
    if [[ "$status" != 0 ]]; then
        tail -n 10 "$log_file"
        echo "Log: $log_file"
    fi
    product_dir="$(sed -n 's/^Product dir: //p' "$log_file" | tail -n 1)"
    if [[ "$status" == 0 && -s "$product_dir/urls.log" ]]; then head -n 1 "$product_dir/urls.log"; fi
    set_status "horzvert_$1" "$status"
}

# On a node, the download of the next dataset runs while an earlier dataset is processed
download_lane() {
    local i status
    for i in "${!stems[@]}"; do
        [[ "${commands[i]}" == *" --stack "* ]] && continue
        log "$(now) * ${commands[i]} --dostep download" > /dev/null
        status=0
        run_logged "${stems[i]}" "${commands[i]} --dostep download" || status=$?
        set_status "download_${stems[i]}" "$status"
    done
}

log "#############################################################################################" "$(now) * $SCRIPT_NAME $*"
if [[ -n "$sleep_time" ]]; then
    echo "sleeping $sleep_time secs before starting ..."
    sleep "$sleep_time"
fi

own_downloads=0
for cmd in "${commands[@]}"; do
    [[ "$cmd" == *" --stack "* ]] || own_downloads=$((own_downloads + 1))
done
overlap_downloads=0
if [[ "$NODE_WHERE" == "compute_node" && "$own_downloads" -ge 2 ]]; then
    case " $* " in
        *" --start "*|*" --stop "*|*" --end "*|*" --dostep "*|*" --isce-start "*|*" --isce-step "*|*" --miaplpy-start "*|*" --miaplpy-step "*) ;;
        *) overlap_downloads=1 ;;
    esac
fi
if [[ "$overlap_downloads" == 1 ]]; then download_lane & fi

for i in "${!stems[@]}"; do
    if [[ "$parallel" == 1 ]]; then run_dataset "$i" & else run_dataset "$i"; fi
done
for i in "${!hv_projects[@]}"; do
    if [[ "$parallel" == 1 ]]; then run_horzvert "$i" & else run_horzvert "$i"; fi
done
wait

failed=0
for file in "$STATUS_DIR"/*; do
    [[ "$(cat "$file")" == 0 ]] || failed=1
done
for i in "${!stems[@]}"; do [[ -f "$STATUS_DIR/${stems[i]}" ]] || failed=1; done
exit "$failed"
