#!/usr/bin/env bash
# Run generated ISCE3 workflow files locally or submit their SLURM jobs.

set -o pipefail

SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export MINSAR_HOME="${MINSAR_HOME:-$(cd "${SCRIPT_DIR}/../../../.." && pwd)}"
MINSAR_UTILS="${MINSAR_HOME}/minsar/lib/utils.sh"
WORKFLOW_UTILS="${MINSAR_HOME}/minsar/lib/workflow_utils.sh"
SUBMIT_JOBS="${MINSAR_HOME}/minsar/bin/submit_jobs.bash"
ISCE3_JOB_DEFAULTS="job_defaults.cfg"
[[ -f "$MINSAR_UTILS" ]] || {
    echo "Error: MinSAR utilities not found: $MINSAR_UTILS" >&2
    exit 1
}
[[ -f "$WORKFLOW_UTILS" ]] || {
    echo "Error: workflow utilities not found: $WORKFLOW_UTILS" >&2
    exit 1
}
[[ -f "$SUBMIT_JOBS" ]] || {
    echo "Error: submit_jobs.bash not found: $SUBMIT_JOBS" >&2
    exit 1
}
source "$MINSAR_UTILS" >/dev/null
source "$WORKFLOW_UTILS"

print_help() {
    cat <<EOF
usage: ${SCRIPT_NAME} [RUN_DIR] [OPTIONS]

Run ISCE3 steps from RUN_DIR (default: ./run_files_isce3). Project dir is the parent of RUN_DIR.

options:
  -h, --help            show this help
  --backend BACKEND     auto, local, or slurm (default: auto)
  --start STEP          first step, inclusive
  --end STEP, --stop STEP
                        last step, inclusive
  --dostep STEP         run one step only
  --max-parallel N      local backend: upper limit of tasks at once (default: \$RUN_WORKFLOW_MAX_PARALLEL, else LAUNCHER_PPN of each job file)
  --dry-run             print commands without executing or submitting

STEP may be a step number, step name, run-file basename, or a coarse alias:
  download, download_create_cslc, dolphin, he5, ingest.
  download ends at create_cslc (SAFE), download_cslc (CSLC), download_gslc (NISAR GSLC), or reformat_disp (DISP-S1 only).

SAFE steps:    download_safe, create_cslc, dolphin_wrapped, dolphin_unwrap, dolphin_timeseries, dolphin_2_he5, ingest_insarmaps
SAFE steps (opera): download_safe, create_cslc, disp_s1_process, reformat_disp, dolphin_2_he5, ingest_insarmaps
CSLC steps (single-run): download_cslc, dolphin_wrapped, dolphin_unwrap, dolphin_timeseries, dolphin_2_he5, ingest_insarmaps
CSLC steps (opera):    download_cslc, disp_s1_process, reformat_disp, dolphin_2_he5, ingest_insarmaps
SAFE/CSLC monolithic: dolphin instead of dolphin_wrapped/unwrap/timeseries (create_isce3_runfiles.py --no-dolphin-split)
DISP-S1 steps: download_disp, reformat_disp, dolphin_2_he5, ingest_insarmaps
NISAR GSLC steps: download_gslc, dolphin_wrapped, dolphin_unwrap, dolphin_timeseries, dolphin_2_he5, ingest_insarmaps
Legacy sidecar run files (run_disp_s1_process, run_reformat_disp) remain supported for older projects.

Examples:
  ${SCRIPT_NAME}
  ${SCRIPT_NAME} run_files_isce3
  ${SCRIPT_NAME} run_files_isce3 --start 2
  ${SCRIPT_NAME} run_files_isce3 --start 2 --stop 3
  ${SCRIPT_NAME} run_files_isce3 --dostep 3
  ${SCRIPT_NAME} run_files_isce3 --start download --end download
  ${SCRIPT_NAME} run_files_isce3 --start dolphin_unwrap --end ingest_insarmaps
  ${SCRIPT_NAME} run_files_isce3 --dostep ingest_insarmaps
  ${SCRIPT_NAME} \$SCRATCHDIR/HawaiiPunaFalkdispSenD87/run_files_isce3 --dostep download_cslc
  ${SCRIPT_NAME} \$SCRATCHDIR/HawaiiPunaFalkdispSenD87/run_files_isce3 --dostep disp_s1_process
  ${SCRIPT_NAME} \$SCRATCHDIR/HawaiiPunaFalkdispSenD87/run_files_isce3 --dostep reformat_disp
  ${SCRIPT_NAME} run_files_isce3 --backend local
  ${SCRIPT_NAME} run_files_isce3 --backend local --max-parallel 12
  ${SCRIPT_NAME} \$SCRATCHDIR/HawaiiPunaSenD87/run_files_isce3 --start dolphin_wrapped
EOF
}

die() {
    echo "Error: $*" >&2
    exit 1
}

print_step_banner() {
    local title="$1"
    echo "######################"
    echo "$title"
    echo "######################"
}

require_value() {
    local option="$1"
    local value="${2:-}"
    [[ -n "$value" && "$value" != --* ]] || die "$option requires a value"
}

backend="auto"
start_step=""
end_step=""
do_step=""
max_parallel="${RUN_WORKFLOW_MAX_PARALLEL:-}"
dry_run=false
wait_time=30
run_dir_arg=""
DEFAULT_RUN_DIR_NAME="run_files_isce3"

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            print_help
            exit 0
            ;;
        --backend)
            require_value "$1" "${2:-}"
            backend="$2"
            shift 2
            ;;
        --start)
            require_value "$1" "${2:-}"
            start_step="$2"
            shift 2
            ;;
        --end|--stop)
            require_value "$1" "${2:-}"
            end_step="$2"
            shift 2
            ;;
        --dostep)
            require_value "$1" "${2:-}"
            do_step="$2"
            shift 2
            ;;
        --max-parallel)
            require_value "$1" "${2:-}"
            max_parallel="$2"
            shift 2
            ;;
        --dry-run)
            dry_run=true
            shift
            ;;
        -?*|--*)
            die "unknown option: $1"
            ;;
        *)
            if [[ -n "$run_dir_arg" ]]; then
                die "unexpected positional argument: $1"
            fi
            run_dir_arg="$1"
            shift
            ;;
    esac
done

[[ "$backend" == "auto" || "$backend" == "local" || "$backend" == "slurm" ]] || die "--backend must be auto, local, or slurm"
[[ -z "$max_parallel" || "$max_parallel" =~ ^[1-9][0-9]*$ ]] || die "--max-parallel must be a positive integer"
[[ -z "$do_step" || ( -z "$start_step" && -z "$end_step" ) ]] || die "--dostep cannot be combined with --start or --end"

if [[ "${SHORT_JOB_COMPLETION_WAITTIME:-}" == [Tt]rue ]]; then
    wait_time=10
fi

if [[ "$backend" == "auto" ]]; then
    slurm_status="$(minsar_are_we_on_slurm_system 2>/dev/null)" || die "automatic SLURM detection failed; use --backend local or --backend slurm"
    case "$slurm_status" in
        login_node)
            if [[ -z "${SLURM_JOB_ID:-}" ]]; then
                backend="slurm"
            else
                backend="local"
            fi
            ;;
        compute_node|False)
            backend="local"
            ;;
        *)
            die "automatic SLURM detection returned unexpected status: $slurm_status"
            ;;
    esac
fi
echo "Backend: $backend"

if [[ -z "$run_dir_arg" ]]; then
    run_dir_arg="$DEFAULT_RUN_DIR_NAME"
fi
if [[ "$run_dir_arg" == /* ]]; then
    run_dir="$run_dir_arg"
else
    run_dir="$(pwd -P)/$run_dir_arg"
fi
[[ -d "$run_dir" ]] || die "run files directory not found: $run_dir"
run_dir="$(cd "$run_dir" && pwd -P)"
work_dir="$(cd "$run_dir/.." && pwd -P)"
project_name="$(basename "$work_dir")"

job_uses_launcher() {
    local job_file="$1"
    local line
    while IFS= read -r line; do
        [[ "$line" == "export LAUNCHER_JOB_FILE="* ]] && return 0
    done < "$job_file"
    return 1
}

job_export_value() {
    local job_file="$1"
    local var="$2"
    local prefix="export ${var}="
    local line
    while IFS= read -r line; do
        if [[ "$line" == "${prefix}"* ]]; then
            echo "${line#"$prefix"}"
            return 0
        fi
    done < "$job_file"
    return 1
}

local_launcher_parallel() {
    local job_file="$1"
    local n
    # LAUNCHER_PPN is sized for cores and memory by the run-file generator; --max-parallel only lowers it
    n="$(job_export_value "$job_file" LAUNCHER_PPN || true)"
    [[ "$n" =~ ^[1-9][0-9]*$ ]] || n="${max_parallel:-1}"
    if [[ -n "$max_parallel" && "$max_parallel" -lt "$n" ]]; then
        n="$max_parallel"
    fi
    echo "$n"
}

step_prefix() {
    local stem="$1"
    if [[ "$stem" =~ ^(run_[0-9][0-9]_.+)_[0-9]+$ ]]; then
        echo "${BASH_REMATCH[1]}"
    else
        echo "$stem"
    fi
}

list_jobs_for_pattern() {
    local pattern="$1"
    if ls -1v "${pattern}"*.job >/dev/null 2>&1; then
        ls -1v "${pattern}"*.job
        return 0
    fi
    local job
    local nullglob_state
    nullglob_state="$(shopt -p nullglob)"
    shopt -s nullglob
    for job in "${pattern}"*.job; do
        printf '%s\n' "$job"
    done
    eval "$nullglob_state"
}

jobs_for_step() {
    local index="$1"
    list_jobs_for_pattern "${stage_patterns[$index]}"
}

stage_numbers=()
stage_names=()
stage_patterns=()

shopt -s nullglob
all_run_files=("$run_dir"/run_[0-9][0-9]_*)
shopt -u nullglob

for run_file in "${all_run_files[@]}"; do
    [[ "$run_file" == *.job ]] && continue
    run_basename="$(basename "$run_file")"
    [[ "$run_basename" == *.* ]] && continue
    [[ "$run_basename" =~ ^run_([0-9][0-9])_(.+)$ ]] || die "invalid run filename: $run_file"
    number_token="${BASH_REMATCH[1]}"
    name="${BASH_REMATCH[2]}"
    number="$((10#$number_token))"
    # Prefer run_*_dolphin_2_he5 over legacy run_*_dolphin_2_hdfeos5 (same NN).
    display_name="$name"
    [[ "$name" == "dolphin_2_hdfeos5" ]] && display_name="dolphin_2_he5"
    already_index=""
    for index in "${!stage_numbers[@]}"; do
        if [[ "${stage_numbers[$index]}" == "$number" ]]; then
            already_index="$index"
            break
        fi
    done
    if [[ -n "$already_index" ]]; then
        if [[ "$name" == "dolphin_2_he5" && "${stage_names[$already_index]}" == "dolphin_2_he5" ]]; then
            stage_patterns[$already_index]="$run_dir/run_${number_token}_dolphin_2_he5"
        fi
        continue
    fi
    stage_numbers+=("$number")
    stage_names+=("$display_name")
    stage_patterns+=("$run_dir/run_${number_token}_${name}")
done

# Sidecar steps outside the numbered run_NN_* sequence (e.g. disp_s1_process, reformat_disp).
for entry in "disp_s1_process:run_disp_s1_process" "reformat_disp:run_reformat_disp"; do
    stage_name="${entry%%:*}"
    run_basename="${entry#*:}"
    run_file="$run_dir/$run_basename"
    if [[ -f "$run_file" ]]; then
        stage_numbers+=("0")
        stage_names+=("$stage_name")
        stage_patterns+=("$run_dir/$run_basename")
    fi
done

stage_count="${#stage_names[@]}"
[[ "$stage_count" -gt 0 ]] || die "no run files found in $run_dir"

stage_exists() {
    local wanted="$1"
    local name
    for name in "${stage_names[@]}"; do
        [[ "$name" == "$wanted" ]] && return 0
    done
    return 1
}

first_existing_stage() {
    local name
    for name in "$@"; do
        if stage_exists "$name"; then
            echo "$name"
            return 0
        fi
    done
    return 1
}

expand_step_alias() {
    local value="$1"
    local which="$2"
    case "$value" in
        download|download_create_cslc)
            if [[ "$which" == "end" ]]; then
                # reformat_disp ends download only for DISP-S1. Opera reformat is a later science step.
                if stage_exists download_disp; then
                    first_existing_stage reformat_disp download_disp || echo "$value"
                else
                    first_existing_stage create_cslc download_safe download_cslc download_gslc || echo "$value"
                fi
            else
                first_existing_stage download_safe download_cslc download_gslc download_disp || echo "$value"
            fi
            ;;
        dolphin)
            if [[ "$which" == "end" ]]; then
                first_existing_stage dolphin_timeseries reformat_disp disp_s1_process dolphin dolphin_unwrap dolphin_wrapped || echo "$value"
            else
                first_existing_stage dolphin_wrapped disp_s1_process dolphin || echo "$value"
            fi
            ;;
        he5|hdfeos5|dolphin2he5|dolphin2hdfeos5|dolphin_2_hdfeos5)
            echo "dolphin_2_he5"
            ;;
        ingest)
            echo "ingest_insarmaps"
            ;;
        upload)
            echo "upload"
            ;;
        *)
            echo "$value"
            ;;
    esac
}

resolve_step() {
    local value="$1"
    local index
    local job
    local stem
    for ((index = 0; index < stage_count; index++)); do
        if [[ "$value" == "${stage_numbers[$index]}" || "$value" == "${stage_names[$index]}" ]]; then
            echo "$index"
            return 0
        fi
        while IFS= read -r job; do
            stem="$(basename "$job" .job)"
            if [[ "$value" == "$stem" || "$value" == "$(step_prefix "$stem")" ]]; then
                echo "$index"
                return 0
            fi
        done < <(jobs_for_step "$index")
    done
    return 1
}

start_index=0
end_index=$((stage_count - 1))

if [[ -n "$do_step" ]]; then
    case "$do_step" in
        download|download_create_cslc|dolphin)
            start_index="$(resolve_step "$(expand_step_alias "$do_step" start)")" || die "unknown step: $do_step"
            end_index="$(resolve_step "$(expand_step_alias "$do_step" end)")" || die "unknown step: $do_step"
            ;;
        *)
            start_index="$(resolve_step "$(expand_step_alias "$do_step" start)")" || die "unknown step: $do_step"
            end_index="$start_index"
            ;;
    esac
else
    if [[ -n "$start_step" ]]; then
        start_index="$(resolve_step "$(expand_step_alias "$start_step" start)")" || die "unknown step: $start_step"
    fi
    if [[ -n "$end_step" ]]; then
        end_index="$(resolve_step "$(expand_step_alias "$end_step" end)")" || die "unknown step: $end_step"
    fi
fi

[[ "$start_index" -le "$end_index" ]] || die "--start follows --end"

log_parts=("${SCRIPT_NAME}" "$run_dir_display")
[[ "$backend" != "auto" ]] && log_parts+=(--backend "$backend")
[[ "$dry_run" == "true" ]] && log_parts+=(--dry-run)
[[ -n "$max_parallel" ]] && log_parts+=(--max-parallel "$max_parallel")
if [[ "$start_index" -eq "$end_index" ]]; then
    log_parts+=(--dostep "${stage_names[$start_index]}")
else
    log_parts+=(--start "${stage_names[$start_index]}" --stop "${stage_names[$end_index]}")
fi
echo "$(date +"%Y%m%d:%H-%M") + ${log_parts[*]}" >> "${work_dir}"/log

run_task_list() {
    local run_file="$1"
    local job_file="${2:-${run_file}.job}"
    local task
    local failed=0
    local running=0
    local task_index=0
    local n_parallel nthreads

    n_parallel="$(local_launcher_parallel "$job_file")"
    nthreads="$(job_export_value "$job_file" OMP_NUM_THREADS || true)"
    [[ "$nthreads" =~ ^[1-9][0-9]*$ ]] || nthreads=1
    export OMP_NUM_THREADS="$nthreads"
    echo "Local launcher: ${n_parallel} parallel tasks (OMP_NUM_THREADS=${nthreads})"

    while IFS= read -r task || [[ -n "$task" ]]; do
        [[ -n "${task//[[:space:]]/}" ]] || continue
        [[ "$task" != \#* ]] || continue
        if [[ "$dry_run" == "true" ]]; then
            echo "$task"
            continue
        fi
        task_index=$((task_index + 1))
        export LAUNCHER_JID="$task_index"    # in the tasks' time_log names
        if [[ "$(basename "$run_file")" == *create_cslc* ]]; then
            (
                export_sweets_pixi_gdal_proj
                bash -c "$task"
            ) &
        else
            bash -c "$task" &
        fi
        running=$((running + 1))
        if [[ "$running" -ge "$n_parallel" ]]; then
            wait -n || failed=1
            running=$((running - 1))
            [[ "$failed" -eq 0 ]] || break
        fi
    done < "$run_file"

    while [[ "$running" -gt 0 ]]; do
        wait -n || failed=1
        running=$((running - 1))
    done
    return "$failed"
}

# stderr also goes to RUN_FILE.e, as in SLURM jobs, so the error is kept after the terminal scrolls
run_isce3_runfile() {
    unset GDAL_DRIVER_PATH GDAL_DATA PROJ_LIB PROJ_DATA
    /usr/bin/time -v -o "$1.time_log" bash "$1" 2> >(tee "$1.e" >&2)
}

# Load and used memory of the node every 30 s, for walltimes_memory.log (summarize_resource_usage.py)
sample_node() {
    local node_log="$1"
    while true; do
        echo "$(date +%s) $(cut -d' ' -f1 /proc/loadavg) $(awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{printf "%d", (t-a)/1024}' /proc/meminfo)" >> "$node_log"
        sleep 30
    done
}

# Runs "$@" with the node sampled into RUN_FILE.node_log
with_node_log() {
    local run_file="$1"
    local parallel="$2"
    local omp="$3"
    shift 3
    local node_log="${run_file}.node_log"
    local sampler_pid status

    echo "start $(date +%s) host $(hostname -s) queue ${QUEUENAME:-none} parallel $parallel omp ${omp:-0}" > "$node_log"
    sample_node "$node_log" &
    sampler_pid=$!
    status=0
    ( "$@" ) || status=$?
    kill "$sampler_pid" 2>/dev/null || true
    wait "$sampler_pid" 2>/dev/null || true
    echo "end $(date +%s) status $status" >> "$node_log"
    return "$status"
}

job_path_for_display() {
    local job_file="$1"
    if [[ "$job_file" == "$work_dir"/* ]]; then
        echo "${job_file#"$work_dir"/}"
    else
        echo "$job_file"
    fi
}

print_job_stderr_tail() {
    local job_file="$1"
    local jobnumber="$2"
    local err_file stderr_spec

    stderr_spec="$(grep -E '^#SBATCH[[:space:]]+-e[[:space:]]+' "$job_file" | awk '{print $3}' | tail -1)" || true
    if [[ -n "$stderr_spec" ]]; then
        err_file="${stderr_spec//%J/$jobnumber}"
    else
        err_file="${job_file%.job}_${jobnumber}.e"
    fi

    echo "Job stderr (last 5 lines): $err_file"
    if [[ -f "$err_file" && -s "$err_file" ]]; then
        tail -n 5 "$err_file"
    elif [[ -f "$err_file" ]]; then
        echo "(stderr file is empty)"
    else
        echo "(stderr file not found)"
    fi
}

file_mtime_epoch() {
    local path="$1"
    if stat -c %Y "$path" >/dev/null 2>&1; then
        stat -c %Y "$path"
    else
        stat -f %m "$path"
    fi
}

print_ingest_insarmaps_url_if_applicable() {
    local job_file="$1"
    local step_start_epoch="$2"
    local job_basename log_file log_mtime url

    job_basename=$(basename "$job_file" .job)
    [[ "$job_basename" == *ingest_insarmaps* ]] || return 0
    [[ -n "$step_start_epoch" ]] || return 0
    log_file="$(minsar_insarmaps_log_path "$work_dir" "$work_dir" 2>/dev/null || true)"
    [[ -n "$log_file" && -f "$log_file" ]] || return 0

    log_mtime="$(file_mtime_epoch "$log_file" 2>/dev/null || echo 0)"
    [[ "$log_mtime" -gt "$step_start_epoch" ]] || return 0

    url=$(tail -n 1 "$log_file")
    [[ "$url" == http://* || "$url" == https://* ]] || return 0
    echo "insarmaps.log:"
    echo "$url"
    echo
}

run_job_validation() {
    local job_file="$1"
    local step_start_epoch="${2:-}"
    local display_path
    display_path="$(job_path_for_display "$job_file")"
    print_step_banner "Checking outputs:   validate_isce3_job_outputs.py ${display_path}"
    if [[ "$dry_run" == "true" ]]; then
        return 0
    fi
    validate_isce3_job_outputs.py "$job_file" || die "validation failed: ${display_path}"
    print_ingest_insarmaps_url_if_applicable "$job_file" "$step_start_epoch"
}

run_runfile_only_stage() {
    local index="$1"
    local run_file="${stage_patterns[$index]}"
    [[ -f "$run_file" ]] || die "run file not found: $run_file"
    cd "$work_dir" || die "cannot cd to $work_dir"
    print_step_banner "Running:    $(basename "$run_file")"
    if [[ "$dry_run" != "true" ]]; then
        with_node_log "$run_file" 1 "${OMP_NUM_THREADS:-0}" run_isce3_runfile "$run_file" || die "step failed: ${stage_names[$index]}"
    fi
}

run_local_stage() {
    local index="$1"
    local step_start_epoch="${2:-}"
    local job_file
    local run_file
    local job_count=0

    cd "$work_dir" || die "cannot cd to $work_dir"
    while IFS= read -r job_file; do
        job_count=$((job_count + 1))
        run_file="${job_file%.job}"
        [[ -f "$run_file" ]] || die "run file not found: $run_file"
        print_step_banner "Running:    $(basename "$run_file")"
        if [[ "$dry_run" == "true" ]]; then
            if job_uses_launcher "$job_file"; then run_task_list "$run_file" "$job_file"; fi
        elif job_uses_launcher "$job_file"; then
            with_node_log "$run_file" "$(local_launcher_parallel "$job_file")" "$(job_export_value "$job_file" OMP_NUM_THREADS || true)" run_task_list "$run_file" "$job_file" || die "task list failed: $run_file"
        else
            with_node_log "$run_file" 1 "${OMP_NUM_THREADS:-0}" run_isce3_runfile "$run_file" || die "step failed: ${stage_names[$index]}"
        fi
    done < <(jobs_for_step "$index")
    if [[ "$job_count" -eq 0 ]]; then
        run_runfile_only_stage "$index"
        return 0
    fi

    while IFS= read -r job_file; do
        run_job_validation "$job_file" "$step_start_epoch"
    done < <(jobs_for_step "$index")
}

log_submit_jobs_command() {
    local target="$1"
    local display="$target"
    if [[ "$target" == "$work_dir"/* ]]; then
        display="${target#"$work_dir"/}"
    fi
    echo "$(date +"%Y%m%d:%H-%M") + submit_jobs.bash ${display}" >> "${work_dir}/log"
}

wait_for_slurm_jobs() {
    local step_name="$1"
    local file_pattern="$2"
    shift 2
    local files=("$@")
    local jobnumbers=()
    local jns
    local exit_status
    local sbc_command
    local num_jobs num_complete num_running num_pending num_timeout num_waiting
    local j file jobnumber state
    local init_walltime init_queue updated_walltime updated_queue datetime rerun_line

    sbc_command="$SUBMIT_JOBS $file_pattern"
    echo "Jobfiles to submit:"
    printf '%s\n' "${files[@]}"
    echo "Job submission command:"
    echo "$sbc_command"

    if [[ "$dry_run" == "true" ]]; then
        return 0
    fi

    log_submit_jobs_command "$file_pattern"
    jns="$("$SUBMIT_JOBS" "$file_pattern")"
    exit_status="$?"
    [[ "$exit_status" -eq 0 ]] || die "submit_jobs.bash failed for $file_pattern"
    jobnumbers=($jns)
    echo "Jobs submitted: $(convert_array_to_comma_separated_string "${jobnumbers[@]}")"
    sleep 5

    num_jobs="${#jobnumbers[@]}"
    num_complete=0
    command -v sacct >/dev/null 2>&1 || die "sacct is not available; use --backend local"

    while [[ "$num_complete" -lt "$num_jobs" ]]; do
        num_complete=0
        num_running=0
        num_pending=0
        num_timeout=0
        num_waiting=0
        sleep "$wait_time"

        for ((j = 0; j < "${#jobnumbers[@]}"; j++)); do
            file="${files[$j]}"
            jobnumber="${jobnumbers[$j]}"
            state="$(sacct --format="State" -j "$jobnumber" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' | head -3 | tail -1)"
            if [[ "$state" == *"COMPLETED"* ]]; then
                num_complete=$((num_complete + 1))
            elif [[ "$state" == *"RUNNING"* ]]; then
                num_running=$((num_running + 1))
            elif [[ "$state" == *"PENDING"* ]]; then
                num_pending=$((num_pending + 1))
            elif [[ "$state" == *"TIMEOUT"* || "$state" == *"NODE_FAIL"* ]]; then
                num_timeout=$((num_timeout + 1))
                if [[ "$state" == *"TIMEOUT"* ]]; then
                    init_walltime="$(grep -oE '#SBATCH -t [0-9]+:[0-9]+:[0-9]+' "$file" | awk '{print $3}')"
                    init_queue="$(grep -oE '#SBATCH -p [^[:space:]]+' "$file" | awk '{print $3}')"
                    echo "Job file ${file} timed out with walltime of ${init_walltime}."
                    update_walltime_queuename.py --config "$ISCE3_JOB_DEFAULTS" "$file" &>/dev/null
                    updated_walltime="$(grep -oE '#SBATCH -t [0-9]+:[0-9]+:[0-9]+' "$file" | awk '{print $3}')"
                    updated_queue="$(grep -oE '#SBATCH -p [^[:space:]]+' "$file" | awk '{print $3}')"
                    datetime="$(date +"%Y-%m-%d:%H-%M")"
                    rerun_line="${datetime}: re-running: ${file}: ${init_walltime} --> ${updated_walltime}"
                    if [[ -n "$init_queue" && -n "$updated_queue" && "$init_queue" != "$updated_queue" ]]; then
                        rerun_line="${rerun_line}   ${init_queue} --> ${updated_queue}"
                    fi
                    echo "$rerun_line" >> "${run_dir}/rerun.log"
                    echo "Resubmitting file (${file}) with new walltime of ${updated_walltime}"
                fi
                jobnumbers=($(remove_from_list "$jobnumber" "${jobnumbers[@]}"))
                files=($(remove_from_list "$file" "${files[@]}"))
                log_submit_jobs_command "${file%.*}"
                jobnumber="$($SUBMIT_JOBS "${file%.*}")"
                exit_status="$?"
                if [[ "$exit_status" -eq 0 ]]; then
                    jobnumbers+=("$jobnumber")
                    files+=("$file")
                    j=$((j - 1))
                    echo "Resubmitted as jobnumber: ${jobnumber}."
                else
                    die "resubmit failed for $file"
                fi
            elif [[ "$state" == *"FAILED"* || "$state" == *"CANCELLED"* ]]; then
                print_job_stderr_tail "$file" "$jobnumber"
                die "job $file: state $state"
            else
                echo "Strange job state: $state, encountered."
                continue
            fi
        done

        num_waiting=$((num_jobs - num_complete - num_running - num_pending))
        printf "%s, %s, %-7s: %-12s, %-10s, %-10s, %-12s.\n" "$project_name" "$step_name" "$num_jobs jobs" "$num_complete COMPLETED" "$num_running RUNNING" "$num_pending PENDING" "$num_waiting WAITING"
    done
}

check_step_outputs() {
    local step_start_epoch="${1:-}"
    shift
    local files=("$@")
    local job_file

    for job_file in "${files[@]}"; do
        run_job_validation "$job_file" "$step_start_epoch"
    done
    echo
}

if [[ "$backend" == "slurm" && "$dry_run" != "true" ]]; then
    command -v sbatch >/dev/null 2>&1 || die "sbatch is not available; use --backend local"
fi

find_project_template() {
    local templates=()
    local nullglob_state
    nullglob_state="$(shopt -p nullglob)"
    shopt -s nullglob
    templates=("$work_dir"/*.template)
    if [[ "${#templates[@]}" -eq 0 ]]; then
        templates=("$(dirname "$work_dir")"/*.template)
    fi
    eval "$nullglob_state"
    [[ "${#templates[@]}" -gt 0 ]] || die "No *.template found in $work_dir or $(dirname "$work_dir")"
    echo "${templates[0]}"
}

sweets_pixi_prefix() {
    if [[ -n "${SWEETS_ENV:-}" ]]; then
        echo "$SWEETS_ENV"
        return
    fi
    echo "${MINSAR_HOME}/tools/sweets/.pixi/envs/default"
}

export_sweets_pixi_gdal_proj() {
    local prefix
    prefix="$(sweets_pixi_prefix)"
    export PATH="${prefix}/bin:${PATH}"
    export PROJ_LIB="${prefix}/share/proj"
    export PROJ_DATA="${prefix}/share/proj"
    export GDAL_DATA="${prefix}/share/gdal"
    export GDAL_DRIVER_PATH="${prefix}/lib/gdalplugins"
}

write_create_cslc_jobfile() {
    local run_file="$1"
    local template queue_file queue
    local cmd
    [[ -f "$run_file" ]] || die "create_cslc task list not found: $run_file"
    if ! grep -q '[^[:space:]]' "$run_file"; then
        die "create_cslc task list is empty: $run_file (run download_safe first)"
    fi
    template="$(find_project_template)"
    cmd=(job_submission.py --template "$template" "$run_file" --outdir "$run_dir" --writeonly)
    queue_file="$run_dir/.isce3_create_cslc_queue"
    if [[ -f "$queue_file" ]]; then
        queue="$(tr -d '[:space:]' < "$queue_file")"
        if [[ -n "$queue" ]]; then
            cmd+=(--queue "$queue")
        fi
    fi
    echo "Creating create_cslc jobfile:"
    echo "${cmd[*]}"
    if [[ "$dry_run" == "true" ]]; then
        return 0
    fi
    [[ -f "${run_file}.job" ]] && rm -f "${run_file}.job"
    "${cmd[@]}" || die "job_submission.py failed for $run_file"
}

# walltimes_memory.log of the run in <dolphin dir>/pic, which the upload step copies to the data server
write_resource_record() {
    local template dolphin_dir config
    template="$(ls "$work_dir"/*.template 2>/dev/null | head -n 1)"
    [[ -n "$template" ]] || return 0
    ls "$run_dir"/*.time_log >/dev/null 2>&1 || return 0
    dolphin_dir="$(awk '$1 == "upload_data_products.py" {print $2; exit}' "$run_dir"/run_*_upload 2>/dev/null)"
    config="$(grep -ho -- '--config [^ ]*' "$run_dir"/run_*_dolphin_* 2>/dev/null | awk 'NR == 1 {print $2}')"
    resource_record_dir="${dolphin_dir:-dolphin}/pic"
    ( cd "$work_dir" && summarize_resource_usage.py "$template" "$(basename "$run_dir")" --chain ISCE3 --dolphin-config "${config:-dolphin_config.yaml}" --outdir "$resource_record_dir" ) || true
}

# Failed step and the last error lines of its .e file, printed last and added to the project log
report_failed_step() {
    local err_file error_lines
    err_file="$(ls -t "$run_dir"/run_*_"${current_step}".e "$run_dir"/run_*_"${current_step}"_*.e 2>/dev/null | head -n 1)"
    {
        echo "Error: step ${current_step} failed"
        if [[ -n "$err_file" ]]; then
            error_lines="$(grep -E "Error|Exception|Traceback|Killed|CANCELLED|TIME LIMIT" "$err_file" | grep -v -i warning | tail -n 5)"
            [[ -n "$error_lines" ]] || error_lines="$(tail -n 5 "$err_file")"
            printf '%s\n' "$error_lines"
            echo "Log: ${err_file#"$work_dir"/}"
        fi
    } >&2
    echo "$(date +"%Y%m%d:%H-%M") Error: step ${current_step} failed${err_file:+ (${err_file#"$work_dir"/})}" >> "$work_dir/log"
}

# Dates whose tropospheric correction is ERA5 or none (dolphin_tropo.py tropo.log), printed and added to the project log
report_tropo_gaps() {
    local tropo_dir log_file era5_dates uncorrected_dates line
    tropo_dir="$(grep -ho -- '--tropo-dir [^ ]*' "$run_dir"/run_*_dolphin_2_he5 2>/dev/null | awk 'NR == 1 {print $2}')"
    [[ -n "$tropo_dir" ]] || return 0
    [[ "$tropo_dir" == /* ]] || tropo_dir="$work_dir/$tropo_dir"
    log_file="$tropo_dir/tropo.log"
    [[ -f "$log_file" ]] || return 0
    era5_dates="$(awk -F': *' '$1 == "era5_dates" {print $2}' "$log_file")"
    uncorrected_dates="$(awk -F': *' '$1 == "uncorrected_dates" {print $2}' "$log_file")"
    for line in "${era5_dates:+Tropospheric correction: ERA5 for $era5_dates}" "${uncorrected_dates:+Tropospheric correction: none for $uncorrected_dates}"; do
        [[ -n "$line" ]] || continue
        echo "$line"
        echo "$(date +"%Y%m%d:%H-%M") $line" >> "$work_dir/log"
    done
}

current_step=""
resource_record_dir=""
record_failed_run() {
    local status=$?
    if [[ "$status" -ne 0 && -n "$current_step" && "$dry_run" != "true" ]]; then
        write_resource_record
        # a run with an upload step also sends the record of its failure to the data server
        if [[ -n "$resource_record_dir" && -f "$work_dir/$resource_record_dir/walltimes_memory.log" ]] && ls "$run_dir"/run_*_upload >/dev/null 2>&1; then
            ( cd "$work_dir" && upload_data_products.py "$resource_record_dir" --quiet-summary ) || true
        fi
        report_failed_step
    fi
    exit "$status"
}
trap record_failed_run EXIT

for ((index = start_index; index <= end_index; index++)); do
    current_step="${stage_names[$index]}"
    if [[ "$current_step" == "upload" && "$dry_run" != "true" ]]; then
        write_resource_record
    fi
    ingest_step_start_epoch=""
    if [[ "${stage_names[$index]}" == "ingest_insarmaps" && "$dry_run" != "true" ]]; then
        ingest_step_start_epoch=$(date +%s)
    fi
    if [[ "${stage_names[$index]}" == "create_cslc" ]]; then
        write_create_cslc_jobfile "${stage_patterns[$index]}"
    fi
    if [[ "$backend" == "local" ]]; then
        run_local_stage "$index" "$ingest_step_start_epoch"
    else
        files=()
        while IFS= read -r job_file; do
            files+=("$job_file")
        done < <(list_jobs_for_pattern "${stage_patterns[$index]}")
        if [[ "${#files[@]}" -eq 0 ]]; then
            if [[ -f "${stage_patterns[$index]}" ]]; then
                run_runfile_only_stage "$index"
                continue
            fi
            [[ "$dry_run" == "true" ]] || die "no job files for step ${stage_names[$index]}"
            echo "no job files for step ${stage_names[$index]} (dry-run)"
            continue
        fi
        for job_file in "${files[@]}"; do
            print_step_banner "Running:    $(basename "$job_file" .job)"
        done
        wait_for_slurm_jobs "${stage_names[$index]}" "${stage_patterns[$index]}" "${files[@]}"
        check_step_outputs "$ingest_step_start_epoch" "${files[@]}"
    fi
done

if [[ "$dry_run" != "true" ]] && printf '%s\n' "${stage_names[@]:start_index:end_index-start_index+1}" | grep -qx dolphin_2_he5; then
    report_tropo_gaps
fi
