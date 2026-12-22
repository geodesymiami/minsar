#!/usr/bin/env bash
# Identify a dataset (template or AOI+name), write ISCE3 run/job files, then submit.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"
export MINSAR_HOME="${MINSAR_HOME:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
MINSAR_UTILS="${MINSAR_HOME}/minsar/lib/utils.sh"
GENERATOR="${MINSAR_HOME}/minsar/src/minsar/cli/create_isce3_runfiles.py"
RUNNER="${MINSAR_HOME}/minsar/src/minsar/cli/run_isce3_workflow.bash"
ISCE3_RUN_DIR_NAME="run_files_isce3"
[[ -f "$MINSAR_UTILS" ]] && source "$MINSAR_UTILS"

print_help() {
    cat <<EOF
usage: ${SCRIPT_NAME} TEMPLATE [OPTIONS]
       ${SCRIPT_NAME} AOI NAME --flight-dir {asc,desc} [create_template and OPTIONS]
       ${SCRIPT_NAME} NAME --platform NISAR --asf.relativeOrbit N --asf.frame N [OPTIONS]

Run an ISCE3 SAFE/CSLC/DISP workflow (Sentinel-1) or a NISAR GSLC workflow. Use --start --end --dostep for processing steps.
single-run steps: [download, dolphin_wrapped, dolphin_unwrap, dolphin_timeseries, dolphin_2_he5, ingest_insarmaps, upload]
opera steps: [download, disp_s1_process, reformat_disp, dolphin_2_he5, ingest_insarmaps, upload]
NISAR steps: [download, mintpy, upload_mintpy, dolphin_wrapped, dolphin_unwrap, dolphin_timeseries, dolphin_2_he5, ingest_insarmaps, upload]
mintpy is MintPy on the downloaded GUNWs (mintpy_gunw_*, with HDF-EOS5), upload_mintpy ingests and uploads it; both only with ionosphere method gunw and without --stack.
A mintpy step or --iono-method gunw with a GUNW missing between two dates: the run uses the longest connected period (written as --start-date, --end-date into the template) and lists the gaps in PROJECT/missing_GUNW_pairs.txt.
Additional step for data-type safe: create_cslc. For disp-s1: reformat_disp
NISAR (--platform NISAR with an AOI, or asf.platform = NISAR in the template): data-type gslc, no token in the name (HawaiiKilaueaNisarA151).
Template or project names that contain SAFE, CSLC, or DISPS1/DISP (and Opera) set --data-type and --dolphin-mode when those flags are omitted.
Aliases: download, dolphin, he5, ingest, dolphin2he5. Hyphens and run_NN_ prefixes are accepted (dolphin-2-he5, run_04_dolphin_2_he5).
upload is the last workflow step (run file only, no SLURM job). A full run ends at upload.
--dostep stops at that step; use --dostep upload or --end upload to upload existing products.
Additional --section.option flags go to dolphin config.
AOI and NAME: create_template.py writes \$TE/NAME<SAFE|CSLC|DISPS1>Sen{A,D}NNN.template (--template-dir DIR elsewhere), then the run uses it.
Per-dataset keys from CUSTOM_TEMPLATE_OPTIONS are applied only to templates written by an AOI run.
minsar.aoi selects the bursts; dolphin.subset.lalo (default minsar.aoi) crops the dolphin output.
NAME and --asf.frame (NISAR, no AOI): the whole frame; the AOI and flight direction come from the frame at the ASF, the template is NAMEF<frame>Nisar{A,D}NNN.
--whole-frame with --asf.frame adds the frames to NAME, unless it ends in them: Appalachia is AppalachiaF20NisarA47 for 20 and AppalachiaF19F20F21NisarA47 for 19,20,21.

options:
  -h, --help            show this help
  --data-type TYPE      safe, cslc, or disp-s1 (Default: safe); NISAR: gslc
  --start STEP          first step
  --end STEP, --stop STEP
                        last step, inclusive
  --dostep STEP         run one step only
  --start-date DATE     asf.startDate: YYYYMMDD, YYYY-MM-DD or auto
  --end-date DATE       asf.endDate: YYYYMMDD, YYYY-MM-DD or auto (today; NISAR: the last date with a GUNW, except with --iono-method split or no)
  --<key> VALUE         write a mintpy.*, miaplpy.*, minsar.*, topsStack.*, asf.* or dolphin.* option into the template
  --flight-dir DIR      asc or desc
  --dolphin-dir DIR     work directory (Default: dolphin_<preset> from strides and half-window, e.g. dolphin_vvfine_ms15, dolphin_standard_ms15; else dolphin_s<Y>-<X>_hw<Y>-<X>_ms<N>)
  --unwrap-method NAME  whirlwind, snaphu, spurt, icu or phass (Default: dolphin.unwrap.method, auto for whirlwind)
  --tropo-method NAME   tropospheric correction: opera, era5 or no (Default: dolphin.troposphericDelay.method, auto for opera)
  --tropo-missing NAME  dates without tropo model data: era5 (fill OPERA gaps), skip or stop (Default: dolphin.troposphericDelay.missingDates, auto for skip)
  --iono-method NAME    NISAR ionospheric correction: auto, gunw, split or no; auto is the corrections of PARENT with --stack, else gunw, or split where GUNW pairs leave dates unlinked (Default: dolphin.ionosphericDelay.method)
  --whole-frame         NISAR: download the whole GSLC frames (Default: minsar.download = aoi / whole-frame, auto for aoi: the AOI rows and columns only); dolphin reads GeoTIFF copies of the AOI window;
                        MintPy takes 2 x 2 looks (mean) on the GUNWs unless the template sets mintpy.multilook.*
  --parallel N          NISAR downloads at once (Default: minsar.downloadParallel, auto for 32)
  --half-window Y X     phase-linking half-window or from --half-window-preset (Default: 6 12)
  --stride Y X          output strides (Default: dolphin.strides, auto for 3,6)
  --resolution NAME     NISAR dolphin.strides and dolphin.halfWindow (pixel, window): vvfine 1,1 6,6 (5 m, 65 m); vfine 3,3 6,6 (15 m, 65 m);
                        fine 6,6 12,12 (30 m, 125 m); coarse 20,20 12,12 (100 m, 125 m); vcoarse 40,40 12,12 (200 m, 125 m);
                        --stride and --half-window win
  --half-window-preset {standard,dry,wet,arctic}
                        phase-linking half-window: standard 6x12, dry 5x11, wet 9x18, arctic 9x19 (Default: standard)
  --dolphin-mode MODE   {single-run,opera} (one Dolphin stack or local DISP-S1; not for disp-s1) (Default: single-run)
  --dolphin-config PRESET
                        single-run science preset: disp-s1, disp-s1-downloaded, disp-s1-process, pydantic (Default: disp-s1)
  --stack PARENT        dolphin on the data of \$SCRATCHDIR/PARENT. SAFE: links gslcs/, dem.tif, watermask.tif (default --start dolphin_wrapped);
                        NISAR: dolphin_wrapped first links PARENT's whole-frame GSLCs and GUNWs and cuts the AOI (no download step)
                        PARENT must contain the AOI, its bursts and the dates (--start-date, --end-date)
                        Platform, flight direction, track and NISAR frame are those of PARENT's name
  --link-project-dir DIR  testing: symlink data/, geometry/, watermask.tif, dolphin/geometry/ from an existing project (e.g. ../PopoCSLCSenD143)
  --reference-method METHOD
                        disp-s1-reformat reference: NONE, POINT, MEDIAN, BORDER, HIGH_COHERENCE (Default: HIGH_COHERENCE)
  --backend BACKEND     auto, local, or slurm (Default: auto)
  --single-node         whole run as one job on one node (JOB_SUBMISSION_SCHEME=singleJob_singleNode)
  --walltime HH:MM[:SS] walltime of that job (Default: minsarIsce3App_singleNode in job_defaults.cfg)
  --sleep SECS          sleep seconds before running
  --dry-run             print the generator plan without writing run files or submitting (an AOI run still writes the template)
  --no-run              write run/job files without starting run_isce3_workflow.bash

Examples:
  ${SCRIPT_NAME} -0.464:-0.381,-91.165:-91.081 qqAlcedo --flight-dir desc --start-date 20260426 --end-date 20260807 --stack qqGalapagosSAFESenD128
  ${SCRIPT_NAME} -0.464:-0.381,-91.165:-91.081 qqAlcedo --flight-dir desc --start-date 20260426 --end-date 20260807
  ${SCRIPT_NAME} \$TE/qqAlcedoSAFESenD128.template --dolphin.subset.lalo -0.44:-0.40,-91.15:-91.10 --start dolphin_wrapped
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20220331
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type safe --start-date 20220101 --end-date 20220331
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type safe --start-date 20220101 --end-date 20220331 --backend local
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type disp-s1 --start-date 20220101 --end-date 20230331
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode opera --start-date 20220101 --end-date 20220331
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --stride 2 4 --half-window 6 12  --start-date 20220101 --end-date 20241212
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset dry --start-date 20220101 --end-date 20241212
  ${SCRIPT_NAME} 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode opera --reference-method BORDER --start-date 20220101 --end-date 20241212
  ${SCRIPT_NAME} 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --start-date 20170101 --end-date 20211231
  ${SCRIPT_NAME} 19.28:19.4,-155.355:-155.200 HawaiiKilauea --flight-dir asc --platform NISAR --start-date 20260601 --end-date 20260930
  ${SCRIPT_NAME} \$TE/HawaiiKilaueaNisarA151.template --iono-method no --start dolphin_2_he5
  ${SCRIPT_NAME} \$TE/OsborneRoadSlideFrameNisarD143.template --resolution coarse
  ${SCRIPT_NAME} Appalachia --platform NISAR --asf.relativeOrbit 119 --asf.frame 20
  ${SCRIPT_NAME} Appalachia --platform NISAR --asf.relativeOrbit 47 --asf.frame 19,20,21 --whole-frame --start-date 20251214 --stop mintpy
  ${SCRIPT_NAME} 35.47:35.72,-82.44:-82.19 BlackMountain --stack AppalachiaF20NisarA119
  ${SCRIPT_NAME} 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --start-date 20170101 --end-date 20211231
EOF
}

die() {
    echo "Error: $*" >&2
    exit 1
}

is_consume_one() {
    case "$1" in
        --data-type|--platform|--flight-dir|--track|--stack|--relativeOrbit|--frame-id|--queue|--long-queue|--config|--half-window-preset|--burst-count-method|--dolphin-dir|--from-dolphin-dir|--link-project-dir|--unwrap-method|--tropo-method|--tropo-missing|--ministack-size|--dolphin-mode|--dolphin-config|--reference-method|--backend)
            return 0
            ;;
    esac
    [[ "$1" == --*.* ]] && return 0
    return 1
}

is_consume_two() {
    case "$1" in
        --half-window|--stride|--worker-settings.block-shape)
            return 0
            ;;
    esac
    return 1
}

is_flag() {
    case "$1" in
        --safe|--cslc|--disp-S1|--dry-run|--no-dolphin-split|--preset-naming|--no-preset-naming)
            return 0
            ;;
    esac
    return 1
}

normalize_step() {
    local step="$1"
    step="${step%.job}"
    if [[ "$step" =~ ^run_[0-9][0-9]_(.+)$ ]]; then
        step="${BASH_REMATCH[1]}"
    fi
    step="${step//-/_}"
    case "$step" in
        he5|hdfeos5|dolphin2he5|dolphin2hdfeos5|dolphin_2_hdfeos5) step="dolphin_2_he5" ;;
    esac
    printf '%s\n' "$step"
}

infer_dataset_from_name() {
    local name="$1"
    local lower prefix_len
    name="${name##*/}"
    name="${name%.template}"
    lower="${name,,}"
    inferred_data_type=""
    inferred_dolphin_mode=""
    inferred_dolphin_config=""
    local sensor=""
    if [[ "$lower" =~ ^(.+)(sen|s1|tsx|alos2|csk|rs2|env|nisar)[ad][0-9]+$ ]]; then
        sensor="${BASH_REMATCH[2]}"
        prefix_len="${#BASH_REMATCH[1]}"
        name="${name:0:prefix_len}"
        lower="${name,,}"
    fi
    if [[ "$lower" == *opera ]]; then
        inferred_dolphin_mode="opera"
        name="${name:0:${#name}-5}"
        lower="${name,,}"
    elif [[ "$lower" == *standard ]]; then
        inferred_dolphin_mode="single-run"
        name="${name:0:${#name}-8}"
        lower="${name,,}"
    fi
    # Config token sits after CSLC/SAFE (DispS1Downloaded, DispS1Process, Pydantic); strip before data-type.
    if [[ "$name" == *DispS1Downloaded ]]; then
        inferred_dolphin_config="disp-s1-downloaded"
        name="${name:0:${#name}-16}"
        lower="${name,,}"
    elif [[ "$name" == *DispS1Process ]]; then
        inferred_dolphin_config="disp-s1-process"
        name="${name:0:${#name}-14}"
        lower="${name,,}"
    elif [[ "$name" == *Pydantic ]]; then
        inferred_dolphin_config="pydantic"
        name="${name:0:${#name}-8}"
        lower="${name,,}"
    fi
    if [[ "$lower" == *disps1 ]]; then
        inferred_data_type="disp-s1"
        inferred_dolphin_mode=""
        inferred_dolphin_config=""
    elif [[ "$lower" == *cslc ]]; then
        inferred_data_type="cslc"
    elif [[ "$lower" == *safe ]]; then
        inferred_data_type="safe"
    elif [[ "$lower" == *disp ]]; then
        inferred_data_type="disp-s1"
        inferred_dolphin_mode=""
        inferred_dolphin_config=""
    elif [[ "$sensor" == "nisar" ]]; then
        inferred_data_type="gslc"
        inferred_dolphin_mode=""
    else
        inferred_data_type=""
        inferred_dolphin_mode=""
    fi
}

cli_dataset_from_gen_args() {
    local i=0
    cli_data_type=""
    cli_dolphin_mode=""
    while [[ "$i" -lt "${#gen_args[@]}" ]]; do
        case "${gen_args[$i]}" in
            --data-type)
                cli_data_type="${gen_args[$((i + 1))]:-}"
                ;;
            --safe)
                cli_data_type="safe"
                ;;
            --cslc)
                cli_data_type="cslc"
                ;;
            --disp-S1)
                cli_data_type="disp-s1"
                ;;
            --dolphin-mode)
                cli_dolphin_mode="${gen_args[$((i + 1))]:-}"
                ;;
        esac
        i=$((i + 1))
    done
    case "${cli_data_type,,}" in
        disp|disp-s1|disp_s1) cli_data_type="disp-s1" ;;
    esac
}

resolve_dataset() {
    local run_dir="$work_dir/$ISCE3_RUN_DIR_NAME"
    infer_dataset_from_name "$project"
    if [[ -z "$inferred_dolphin_mode" && "$inferred_data_type" != "disp-s1" && -f "$work_dir/.isce3_run_slice" ]]; then
        inferred_dolphin_mode="$(sed -n 's/^dolphin_mode=//p' "$work_dir/.isce3_run_slice" | head -1)"
    fi
    if [[ -z "$inferred_data_type" && -d "$run_dir" ]]; then
        if [[ -f "$run_dir/run_01_download_cslc" ]] || compgen -G "$run_dir/run_*_download_cslc" >/dev/null; then
            inferred_data_type="cslc"
        elif [[ -f "$run_dir/run_01_download_safe" ]] || compgen -G "$run_dir/run_*_download_safe" >/dev/null; then
            inferred_data_type="safe"
        elif [[ -f "$run_dir/run_01_download_disp" ]] || compgen -G "$run_dir/run_*_download_disp" >/dev/null; then
            inferred_data_type="disp-s1"
        elif compgen -G "$run_dir/run_*_download_gslc" >/dev/null; then
            inferred_data_type="gslc"
        fi
    fi
    if [[ -z "$inferred_dolphin_mode" && "$inferred_data_type" != "disp-s1" && -d "$run_dir" ]] \
        && compgen -G "$run_dir/run_*_disp_s1_process" >/dev/null; then
        inferred_dolphin_mode="opera"
    fi
    cli_dataset_from_gen_args
    final_data_type="${cli_data_type:-${inferred_data_type:-safe}}"
    final_dolphin_mode="${cli_dolphin_mode:-${inferred_dolphin_mode:-single-run}}"
    case "${final_data_type,,}" in
        disp|disp-s1|disp_s1)
            final_data_type="disp-s1"
            final_dolphin_mode=""
            ;;
    esac
    dataset_notes=()
    if [[ -z "$cli_data_type" && -n "$inferred_data_type" ]]; then
        dataset_notes+=("--data-type $inferred_data_type")
    fi
    if [[ -z "$cli_dolphin_mode" && -n "$inferred_dolphin_mode" && "$final_data_type" != "disp-s1" ]]; then
        dataset_notes+=("--dolphin-mode $inferred_dolphin_mode")
    fi
}

steps_for_dataset() {
    local mode="${final_dolphin_mode:-single-run}"
    case "$final_data_type" in
        disp-s1)
            printf '%s\n' "download download_disp reformat_disp dolphin_2_he5 ingest_insarmaps upload he5 ingest"
            ;;
        gslc)
            printf '%s\n' "download download_gslc mintpy upload_mintpy dolphin dolphin_wrapped dolphin_unwrap dolphin_timeseries dolphin_2_he5 ingest_insarmaps upload he5 ingest"
            ;;
        cslc)
            if [[ "$mode" == "opera" ]]; then
                printf '%s\n' "download download_cslc disp_s1_process reformat_disp dolphin_2_he5 ingest_insarmaps upload dolphin he5 ingest"
            else
                printf '%s\n' "download download_cslc dolphin dolphin_wrapped dolphin_unwrap dolphin_timeseries dolphin_2_he5 ingest_insarmaps upload he5 ingest"
            fi
            ;;
        *)
            if [[ "$mode" == "opera" ]]; then
                printf '%s\n' "download download_create_cslc download_safe create_cslc disp_s1_process reformat_disp dolphin_2_he5 ingest_insarmaps upload dolphin he5 ingest"
            else
                printf '%s\n' "download download_create_cslc download_safe create_cslc dolphin dolphin_wrapped dolphin_unwrap dolphin_timeseries dolphin_2_he5 ingest_insarmaps upload he5 ingest"
            fi
            ;;
    esac
}

require_known_step() {
    local step="$1"
    local label="$2"
    local known
    [[ -n "$step" ]] || return 0
    [[ "$step" =~ ^[0-9]+$ ]] && return 0
    known=" $(steps_for_dataset) "
    if [[ "$known" != *" $step "* ]]; then
        die "$label $step is not a step for data-type ${final_data_type}${final_dolphin_mode:+ --dolphin-mode ${final_dolphin_mode}}. Steps: $(steps_for_dataset)"
    fi
}

resolve_app_end() {
    PYTHONPATH="$MINSAR_HOME" python3 - "$final_data_type" "${final_dolphin_mode:-single-run}" "$app_start" <<'PY'
import sys
from minsar.utils.isce3_steps import default_end_step, _workflow_key

workflow = _workflow_key(sys.argv[1])
dolphin_mode = sys.argv[2] or "single-run"
start = sys.argv[3] or None
print(default_end_step(workflow, dolphin_mode, start=start or None))
PY
}

build_gen_step_args() {
    gen_step_args=()
    if [[ -n "$app_dostep" ]]; then
        gen_step_args+=(--dostep "$app_dostep")
    elif [[ -n "$app_start" || -n "$app_end" ]]; then
        [[ -n "$app_start" ]] && gen_step_args+=(--start "$app_start")
        if [[ -n "$app_end" ]]; then
            gen_step_args+=(--end "$app_end")
        elif [[ -n "$app_start" ]]; then
            gen_step_args+=(--end "$(resolve_app_end)")
        fi
    else
        gen_step_args+=(--start download --end upload)
    fi
}

build_run_step_args() {
    run_step_args=()
    if [[ -n "$app_dostep" ]]; then
        run_step_args+=(--dostep "$app_dostep")
    else
        run_step_args+=(--start "${app_start:-download}" --end "${app_end:-$(resolve_app_end)}")
    fi
}

run_includes_ingest_insarmaps() {
    local effective_start="" effective_end="" line
    if [[ -n "$app_dostep" ]]; then
        line="$(PYTHONPATH="$MINSAR_HOME" python3 - "$final_data_type" "${final_dolphin_mode:-single-run}" "$app_dostep" <<'PY'
import sys
from minsar.utils.isce3_steps import selected_stage_names, _workflow_key

workflow = _workflow_key(sys.argv[1])
dolphin_mode = sys.argv[2] or "single-run"
dostep = sys.argv[3]
stages = selected_stage_names(workflow, dolphin_mode, dostep=dostep)
print("yes" if "ingest_insarmaps" in stages else "no")
PY
)"
        [[ "$line" == yes ]]
        return
    fi
    effective_start="${app_start:-download}"
    effective_end="${app_end:-$(resolve_app_end)}"
    line="$(PYTHONPATH="$MINSAR_HOME" python3 - "$final_data_type" "${final_dolphin_mode:-single-run}" "$effective_start" "$effective_end" <<'PY'
import sys
from minsar.utils.isce3_steps import selected_stage_names, _workflow_key

workflow = _workflow_key(sys.argv[1])
dolphin_mode = sys.argv[2] or "single-run"
start, end = sys.argv[3], sys.argv[4]
stages = selected_stage_names(workflow, dolphin_mode, start=start, end=end)
print("yes" if "ingest_insarmaps" in stages else "no")
PY
)"
    [[ "$line" == yes ]]
}

find_isce3_insarmaps_log() {
    local search_dir="." dir mode candidate log_file
    if log_file="$(minsar_insarmaps_log_path "$work_dir" "$work_dir" 2>/dev/null || true)"; then
        [[ -n "$log_file" && -f "$log_file" ]] && printf '%s\n' "$log_file" && return 0
    fi
    if [[ -f "$work_dir/.isce3_run_slice" ]]; then
        mode="$(sed -n 's/^dolphin_mode=//p' "$work_dir/.isce3_run_slice" | head -1)"
        mode="${mode:-single-run}"
        if [[ "$mode" != "opera" ]] && ! compgen -G "$work_dir/$ISCE3_RUN_DIR_NAME/run_*_download_disp*" >/dev/null; then
            dir="$(sed -n 's/^dolphin_dir=//p' "$work_dir/.isce3_run_slice" | head -1)"
            dir="${dir:-dolphin}"
            search_dir="${dir}/timeseries"
        fi
    fi
    for candidate in \
        "$work_dir/$search_dir/insarmaps.log" \
        "$work_dir/$search_dir/pic/insarmaps.log" \
        "$work_dir/insarmaps.log" \
        "$work_dir/pic/insarmaps.log"; do
        if [[ -f "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

file_mtime_epoch() {
    local path="$1"
    if stat -c %Y "$path" >/dev/null 2>&1; then
        stat -c %Y "$path"
    else
        stat -f %m "$path"
    fi
}

print_insarmaps_log_summary_if_ingested() {
    local log_file line mtime
    run_includes_ingest_insarmaps || return 0
    log_file="$(find_isce3_insarmaps_log || true)"
    [[ -n "$log_file" && -f "$log_file" ]] || return 0
    mtime="$(file_mtime_epoch "$log_file" 2>/dev/null || echo 0)"
    [[ "$mtime" -gt "${MINSAR_RUN_START_EPOCH:-0}" ]] || return 0
    line="$(tail -n 1 "$log_file")"
    [[ "$line" == http://* || "$line" == https://* ]] || return 0
    echo "insarmaps.log:"
    echo "$line"
    echo
}

filter_gen_args_for_steps() {
    [[ ${#gen_args[@]} -gt 0 ]] || return 0
    local -a filtered=()
    local line
    while IFS= read -r line; do
        [[ -n "$line" ]] && filtered+=("$line")
    done < <(
        PYTHONPATH="$MINSAR_HOME" python3 - "$final_data_type" "${final_dolphin_mode:-single-run}" "$explicit_data_type" "$explicit_dolphin_mode" "$app_dostep" "$app_start" "$app_end" "${gen_args[@]}" <<'PY'
import sys
from minsar.utils.isce3_steps import filter_generator_argv

data_type, dolphin_mode, explicit_data_type, explicit_dolphin_mode, dostep, step_start, step_end, *argv = sys.argv[1:]
out = filter_generator_argv(
    argv,
    data_type=data_type,
    dolphin_mode=dolphin_mode or "single-run",
    dostep=dostep or None,
    start=step_start or None,
    end=step_end or None,
    explicit_data_type=explicit_data_type == "true",
    explicit_dolphin_mode=explicit_dolphin_mode == "true",
)
for item in out:
    print(item)
PY
    )
    gen_args=("${filtered[@]}")
}

project_from_generator_log() {
    local line rest
    line="$(grep -E '^Project:' "$1" | tail -1)" || return 1
    rest="${line#Project:}"
    rest="${rest#"${rest%%[![:space:]]*}"}"
    rest="${rest#\$SCRATCHDIR/}"
    if [[ -n "${SCRATCHDIR:-}" && "$rest" == "$SCRATCHDIR"/* ]]; then
        rest="${rest#"$SCRATCHDIR"/}"
    fi
    rest="${rest%/}"
    [[ -n "$rest" ]] || return 1
    printf '%s\n' "$rest"
}

refresh_work_dir() {
    work_dir="${SCRATCHDIR}/${project}"
}

enter_work_dir() {
    refresh_work_dir
    mkdir -p "$work_dir"
    cd "$work_dir"
}

# Restore or archive orbits, ERA5, code and templates between $SCRATCHDIR and $WORKDIR, as minsarApp.bash does.
# In a subshell: minsarApp_specifics.sh is not written for set -eu, and a failed sync must not stop the run.
sync_aux_data() {
    (
        set +eu
        source "${MINSAR_HOME}/minsar/lib/minsarApp_specifics.sh"
        create_template_array "$template_file"
        platform_str="${template[${search_prefix}.platform]:-}"
        WORK_DIR="$work_dir"
        sync_aux_data_for_run "$1"
    ) || echo "sync_aux_data $1 failed"
}

link_project_dir() {
    [[ -n "${link_project_dir:-}" ]] || return 0
    PYTHONPATH="$MINSAR_HOME" python3 - <<PY
from pathlib import Path
from minsar.utils.isce3_project_data import link_project_dir as link_project

for dest in link_project(Path(${work_dir@Q}), ${link_project_dir@Q}, dolphin_dir=${cli_dolphin_dir@Q}):
    print(f"Linked: {dest} -> {dest.resolve()}")
PY
}

log_app_command() {
    local echo_stdout=true
    if [[ "${1:-}" == "--file-only" ]]; then
        echo_stdout=false
        shift
    fi
    local dests=("$@")
    local arg
    local simplified_args=()
    local banner line dest real seen_real
    local -a seen=()
    for arg in "${original_args[@]}"; do
        if [[ -n "${SCRATCHDIR:-}" && "$arg" == "$SCRATCHDIR"* ]]; then
            simplified_args+=("\$SCRATCHDIR${arg#$SCRATCHDIR}")
        elif [[ -n "${SAMPLESDIR:-}" && "$arg" == "$SAMPLESDIR"* ]]; then
            simplified_args+=("\$SAMPLESDIR${arg#$SAMPLESDIR}")
        elif [[ -n "${TE:-}" && "$arg" == "$TE"* ]]; then
            simplified_args+=("\$TE${arg#$TE}")
        elif [[ -n "${TEMPLATES:-}" && "$arg" == "$TEMPLATES"* ]]; then
            simplified_args+=("\$TE${arg#$TEMPLATES}")
        else
            simplified_args+=("$arg")
        fi
    done
    banner="#############################################################################################"
    line="$(date +"%Y%m%d:%H-%M") * ${cli_command_aoi:-${SCRIPT_NAME} ${simplified_args[*]}}"
    if [[ "$echo_stdout" == true ]]; then
        echo "$banner"
        echo "$line"
    fi
    for dest in "${dests[@]}"; do
        mkdir -p "$dest"
        real="$(cd "$dest" && pwd -P)"
        seen_real=false
        if ((${#seen[@]} > 0)); then
            for seen_path in "${seen[@]}"; do
                if [[ "$seen_path" == "$real" ]]; then
                    seen_real=true
                    break
                fi
            done
        fi
        [[ "$seen_real" == true ]] && continue
        seen+=("$real")
        echo "$banner" >> "${real}/log"
        echo "$line" >> "${real}/log"
    done
}

write_log_line() {
    local line="$1"
    shift
    local dest real seen_real
    local -a seen=()
    for dest in "$@"; do
        mkdir -p "$dest"
        real="$(cd "$dest" && pwd -P)"
        seen_real=false
        if ((${#seen[@]} > 0)); then
            for seen_path in "${seen[@]}"; do
                if [[ "$seen_path" == "$real" ]]; then
                    seen_real=true
                    break
                fi
            done
        fi
        [[ "$seen_real" == true ]] && continue
        seen+=("$real")
        echo "$line" >> "${real}/log"
    done
}

[[ -f "$GENERATOR" ]] || die "create_isce3_runfiles.py not found: $GENERATOR"
[[ -f "$RUNNER" ]] || die "run_isce3_workflow.bash not found: $RUNNER"

app_start=""
app_end=""
app_dostep=""
backend=""
dry_run=false
no_run=false
explicit_data_type=false
explicit_dolphin_mode=false
sleep_time=""
link_project_dir=""
cli_dolphin_dir="dolphin"
positionals=()
gen_args=()
gen_step_args=()
cli_template_options=()
cli_resolution=""
original_args=("$@")
cli_command_aoi="${MINSAR_CLI_COMMAND_AOI:-}"
unset MINSAR_CLI_COMMAND_AOI
export MINSAR_RUN_START_EPOCH="${MINSAR_RUN_START_EPOCH:-$(date +%s)}"

if [[ "${1-}" != "-h" && "${1-}" != "--help" ]]; then
    minsar_single_node_dispatch minsarIsce3App.bash minsarIsce3App_singleNode "$@"
fi

# AOI and NAME, or NAME and --asf.frame: minsarapp_aoi_entry.py writes the template in $TE, then reruns this script on it.
aoi_and_name=false
name_and_frame=false
[[ -n "${1-}" && -n "${2-}" && "$1" != --* && "$1" != -h && ! -f "$1" && "$1" != *.template && "$2" != -* ]] && aoi_and_name=true
[[ -n "${1-}" && "$1" != -* && ! -f "$1" && "$1" != *.template && " ${*:2} " =~ \ --(asf\.)?frame[=\ ] ]] && name_and_frame=true
if $aoi_and_name || $name_and_frame; then
    export MINSAR_APP_BASH="${BASH_SOURCE[0]}"
    exec python3 "${MINSAR_HOME}/minsar/scripts/minsarapp_aoi_entry.py" "$@"
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            print_help
            exit 0
            ;;
        --start)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            app_start="$2"
            shift 2
            ;;
        --end|--stop)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            app_end="$2"
            shift 2
            ;;
        --dostep)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            app_dostep="$2"
            shift 2
            ;;
        --backend)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            backend="$2"
            shift 2
            ;;
        --phase)
            die "do not pass --phase; omit --start/--dostep for all run files, or pass --start/--dostep to limit generation and execution"
            ;;
        --dolphin-dir)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            cli_dolphin_dir="$2"
            gen_args+=("$1" "$2")
            shift 2
            ;;
        --single-node)
            shift
            ;;
        --walltime)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            shift 2
            ;;
        --sleep)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            [[ "$2" =~ ^[0-9]+$ ]] || die "$1 must be a non-negative integer"
            sleep_time="$2"
            shift 2
            ;;
        --dry-run)
            dry_run=true
            gen_args+=("$1")
            shift
            ;;
        --mintpy.*|--minsar.*|--miaplpy.*|--topsStack.*|--stripmapStack.*|--alos2Stack.*|--asf.*|--dolphin.*)
            [[ $# -ge 2 ]] || die "$1 requires a value"
            cli_template_options+=("${1#--}" "$2")
            shift 2
            ;;
        --start-date|--end-date)
            [[ -n "${2:-}" && "$2" != -* ]] || die "$1 requires YYYYMMDD, YYYY-MM-DD or auto"
            [[ "$2" =~ ^([0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2}|auto)$ ]] || die "$1 requires YYYYMMDD, YYYY-MM-DD or auto, got $2"
            [[ "$1" == --start-date ]] && date_key=asf.startDate || date_key=asf.endDate
            cli_template_options=("$date_key" "${2//-/}" "${cli_template_options[@]}")
            shift 2
            ;;
        --no-run)
            no_run=true
            shift
            ;;
        --run)
            die "do not pass --run; ${SCRIPT_NAME} submits via run_isce3_workflow.bash"
            ;;
        --disp)
            die "use --disp-S1 or --data-type disp-s1, not --disp"
            ;;
        --dataset|--dataset=*)
            die "use --data-type, not --dataset"
            ;;
        --preset|--window-preset)
            die "use --half-window-preset, not $1"
            ;;
        --copy-dolphin-inputs)
            die "removed --copy-dolphin-inputs; inputs are always symlinked"
            ;;
        --work-directory|--work-dir)
            die "use --dolphin-dir, not --work-directory"
            ;;
        --tropo-method)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            cli_template_options+=("dolphin.troposphericDelay.method" "$2")
            gen_args+=("$1" "$2")
            shift 2
            ;;
        --tropo-missing)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            cli_template_options+=("dolphin.troposphericDelay.missingDates" "$2")
            gen_args+=("$1" "$2")
            shift 2
            ;;
        --iono-method)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            cli_template_options+=("dolphin.ionosphericDelay.method" "$2")
            gen_args+=("$1" "$2")
            shift 2
            ;;
        --whole-frame)
            cli_template_options+=("minsar.download" "whole-frame")
            gen_args+=("$1")
            shift
            ;;
        --download)
            die "--download is no longer an option: use --whole-frame for the whole frame (default: the AOI only)"
            ;;
        --parallel)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            cli_template_options+=("minsar.downloadParallel" "$2")
            gen_args+=("$1" "$2")
            shift 2
            ;;
        --unwrap-method)
            [[ -n "${2:-}" && "$2" != --* ]] || die "$1 requires a value"
            cli_template_options+=("dolphin.unwrap.method" "$2")
            gen_args+=("$1" "$2")
            shift 2
            ;;
        --resolution)
            [[ $# -ge 2 && "$2" != -* ]] || die "$1 requires vvfine, vfine, fine, coarse or vcoarse"
            cli_resolution="$2"
            shift 2
            ;;
        --stride)
            [[ $# -ge 3 ]] || die "$1 requires Y X"
            cli_template_options+=("dolphin.strides" "$2,$3")
            gen_args+=("$1" "$2" "$3")
            shift 3
            ;;
        -[0-9]*:*,*)
            # AOI with a southern latitude
            positionals+=("$1")
            shift
            ;;
        -?*|--*)
            if is_flag "$1"; then
                case "$1" in
                    --safe|--cslc|--disp-S1)
                        explicit_data_type=true
                        ;;
                esac
                gen_args+=("$1")
                shift
            elif is_consume_two "$1"; then
                [[ -n "${2:-}" && "$2" != --* && -n "${3:-}" && "$3" != --* ]] || die "$1 requires Y X"
                gen_args+=("$1" "$2" "$3")
                shift 3
            elif is_consume_one "$1"; then
                case "$1" in
                    --data-type|--safe|--cslc|--disp-S1)
                        explicit_data_type=true
                        ;;
                    --dolphin-mode)
                        explicit_dolphin_mode=true
                        ;;
                    --link-project-dir)
                        link_project_dir="$2"
                        ;;
                esac
                if [[ -n "${2:-}" && "$2" != --* ]]; then
                    gen_args+=("$1" "$2")
                    shift 2
                else
                    gen_args+=("$1")
                    shift
                fi
            else
                die "unknown option: $1"
            fi
            ;;
        *)
            positionals+=("$1")
            shift
            ;;
    esac
done

[[ "${#positionals[@]}" -eq 1 && -f "${positionals[0]}" ]] || die "pass a MinSAR template, AOI and NAME, or NAME and --asf.frame"
if [[ -n "$app_dostep" && ( -n "$app_start" || -n "$app_end" ) ]]; then
    die "--dostep cannot be combined with --start or --end"
fi
[[ -n "$app_dostep" ]] && app_dostep="$(normalize_step "$app_dostep")"
[[ -n "$app_start" ]] && app_start="$(normalize_step "$app_start")"
[[ -n "$app_end" ]] && app_end="$(normalize_step "$app_end")"
template_file="$(cd "$(dirname "${positionals[0]}")" && pwd)/$(basename "${positionals[0]}")"
project="$(basename "$template_file" .template)"
# --stack: the parent made the GSLCs (NISAR: dolphin_wrapped links them)
if [[ " ${gen_args[*]} " == *" --stack "* && -z "$app_start" && -z "$app_dostep" ]]; then
    app_start="dolphin_wrapped"
fi

[[ -n "${SCRATCHDIR:-}" ]] || die "SCRATCHDIR is not set; source setup/environment.bash"
refresh_work_dir
resolve_dataset
require_known_step "$app_dostep" "--dostep"
require_known_step "$app_start" "--start"
require_known_step "$app_end" "--end"
if [[ ${#dataset_notes[@]} -gt 0 ]]; then
    echo "Inferred ${dataset_notes[*]} from ${project}"
fi

build_gen_step_args
filter_gen_args_for_steps

enter_work_dir
# A --single-node submission has already logged the command
if [[ -z "${MINSAR_COMMAND_LOGGED:-}" ]]; then
    log_app_command "$work_dir"
fi

# As in minsarApp.bash: custom options only on a template an AOI run just wrote; CLI options last.
if [[ -n "$cli_command_aoi" ]]; then
    custom_out="$(python3 "${MINSAR_HOME}/minsar/utils/custom_template_options.py" apply "$template_file")" || exit 1
    if [[ -n "$custom_out" ]]; then
        write_log_line "$(date +"%Y%m%d:%H-%M") * custom_template_options.py apply $(basename "$template_file")" "$work_dir"
        printf '%s\n' "$custom_out" | tee -a "$work_dir/log"
    fi
fi
if [[ -n "$cli_resolution" ]]; then
    write_log_line "$(date +"%Y%m%d:%H-%M") * set_template_looks.py $(basename "$template_file") --resolution $cli_resolution" "$work_dir"
    "${MINSAR_HOME}/minsar/scripts/set_template_looks.py" "$template_file" --resolution "$cli_resolution" || exit 1
fi
if [[ ${#cli_template_options[@]} -gt 0 ]]; then
    write_log_line "$(date +"%Y%m%d:%H-%M") * set_template_options.py $(basename "$template_file") ${cli_template_options[*]}" "$work_dir"
    "${MINSAR_HOME}/minsar/utils/set_template_options.py" -- "$template_file" "${cli_template_options[@]}" || exit 1
fi
# whole frames: MintPy takes looks on the 80 m GUNWs unless the template sets them
if grep -Eq '^[[:space:]]*minsar\.download[[:space:]]*=[[:space:]]*whole-frame' "$template_file"; then
    "${MINSAR_HOME}/minsar/utils/set_template_options.py" --unset-only -- "$template_file" mintpy.multilook.ystep 2 mintpy.multilook.xstep 2 mintpy.multilook.method mean || exit 1
fi

if [[ -n "$sleep_time" && "$dry_run" != true ]]; then
    echo "sleeping $sleep_time secs before starting ..."
    sleep "$sleep_time"
fi

echo "Running: create_isce3_runfiles.py ${template_file} ${gen_args[*]} ${gen_step_args[*]}"
gen_out="$(mktemp)"
trap 'rm -f "$gen_out"' EXIT
PYTHONUNBUFFERED=1 "$GENERATOR" "$template_file" "${gen_args[@]}" "${gen_step_args[@]}" 2>&1 | tee "$gen_out"
if resolved="$(project_from_generator_log "$gen_out")"; then
    project="$resolved"
fi
if [[ "$work_dir" != "${SCRATCHDIR}/${project}" ]]; then
    enter_work_dir
    link_project_dir
    [[ -n "${MINSAR_COMMAND_LOGGED:-}" ]] || log_app_command --file-only "$work_dir"
fi
if [[ "$dry_run" == true ]]; then
    build_run_step_args
    echo "Would run: run_isce3_workflow.bash ${ISCE3_RUN_DIR_NAME} ${run_step_args[*]}"
    exit 0
fi
if [[ "$no_run" == true ]]; then
    echo "Skipping run_isce3_workflow.bash (--no-run)"
    exit 0
fi

enter_work_dir

run_args=()
[[ -n "$backend" ]] && run_args+=(--backend "$backend")
[[ -d "$work_dir/$ISCE3_RUN_DIR_NAME" ]] || die "$ISCE3_RUN_DIR_NAME not found under $work_dir"
build_run_step_args
run_args+=("${run_step_args[@]}")
sync_aux_data restore
echo "Running: run_isce3_workflow.bash ${ISCE3_RUN_DIR_NAME} ${run_args[*]}"
write_log_line "$(date +"%Y%m%d:%H-%M") * run_isce3_workflow.bash ${ISCE3_RUN_DIR_NAME} ${run_args[*]}" "$work_dir"
"$RUNNER" "$ISCE3_RUN_DIR_NAME" "${run_args[@]}"
sync_aux_data archive
print_insarmaps_log_summary_if_ingested
