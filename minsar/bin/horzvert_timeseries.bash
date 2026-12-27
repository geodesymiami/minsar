#!/usr/bin/env bash
# horzvert_timeseries.bash
# Resolves paths, writes script-style run_horzvert2timeseries, optionally executes it.
#
# Flow:
#   Step 0: Parse options and resolve file paths (files as-is; a project dir
#           gets its miaplpy/mintpy/dolphin dir with the youngest *.he5; a miaplpy dir
#           that does not end in network_* gets the youngest network_* dir;
#           dirs -> radar S1*.he5)
#   Step 0b: Cache check (skip compute steps in run file when fresh)
#   Write: <site>/<mintpy|miaplpy[_YYYYMM_YYYYMM][_DS|_filtDS|_PS]>/run_horzvert2timeseries
#          and commands.bash (this invocation).
#          (longer of the two input periods; geocode & wait; horzvert_timeseries.py; wait;
#          ref and GeoPackage export; ingest). Default stops here.
#   --submit: execute run file. Backend (auto|local|slurm) chooses how:
#             local → bash run file; slurm → run_workflow.bash --jobfile.
#             auto → slurm on HPC login, else local.
#             Upload (upload_data_products.py) runs after successful execution, not inside the job.
#
# Run file may contain & / wait — not for LAUNCHER (script-style, like smallbaseline_wrapper.job).

set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

source ${SCRIPT_DIR}/../lib/utils.sh
# platforms_defaults.bash (pulled in by utils.sh when bootstrapping) overwrites SCRIPT_DIR
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source ${SCRIPT_DIR}/../lib/horzvert_timeseries_utils.sh

# Dependencies: utils.sh, horzvert_timeseries_utils.sh, reference_point_hdfeos5.bash,
#   geocode.py, horzvert_timeseries.py, ingest_insarmaps.bash, create_horzvert_runfile_job.py,
#   run_workflow.bash, write_insarmaps_framepage_urls.py, create_data_download_commands.py,
#   upload_data_products.py.

# Check whether a .he5 file is geocoded (Y_FIRST or COORDINATES=GEO).
# Returns 0 (true) if geocoded, 1 (false) if radar-coded.
is_geocoded() {
    hv_he5_is_geocoded "$1"
}

# First path segment that matches a sensor token (e.g. SantoriniSenA29 from SantoriniSenA29/miaplpy/.../).
hv_mother_sensor_dir() {
    local file_path="$1"
    local patterns=("Alos2A" "Alos2D" "NisarA" "NisarD" "SenA" "SenD" "CskA" "CskD" "TsxA" "TsxD" "AlosA" "AlosD")
    local segment
    while IFS= read -r -d '/' segment; do
        [[ -z "$segment" ]] && continue
        for pattern in "${patterns[@]}"; do
            if [[ "$segment" == *"$pattern"* ]]; then
                echo "$segment"
                return 0
            fi
        done
    done <<< "${file_path}/"
    local stripped="${file_path#/}"
    stripped="${stripped%/}"
    [[ -n "$stripped" ]] && echo "${stripped%%/*}"
}

# Absolute path to dataset "mother" directory (WORK_DIR-relative or existing dir).
hv_resolve_mother_abs() {
    local name="$1"
    [[ -z "$name" ]] && return 1
    if [[ -d "$name" ]]; then
        (cd "$name" && pwd)
        return 0
    fi
    if [[ -n "${WORK_DIR:-}" && -d "$WORK_DIR/$name" ]]; then
        (cd "$WORK_DIR/$name" && pwd)
        return 0
    fi
    realpath "$name" 2>/dev/null || echo "${WORK_DIR:-.}/$name"
}

# True if string looks like a sensor dataset dir (SantoriniSenA29, ChilesSenD142, ...).
hv_mother_name_is_plausible() {
    local n="$1"
    [[ -z "$n" || "$n" == *"/"* ]] && return 1
    [[ "$n" == *"SenA"* || "$n" == *"SenD"* || "$n" == *"Alos"* || "$n" == *"Csk"* || "$n" == *"Tsx"* || "$n" == *"Nisar"* ]]
}

# Mother project name for an .he5 used with geocode (path text, resolved file path, file's directory, or PWD).
hv_resolve_mother_name_for_he5_path() {
    local f="$1"
    local m dir_here abs_f d
    [[ -z "$f" ]] && return 1

    m=$(hv_mother_sensor_dir "$f")
    if hv_mother_name_is_plausible "$m"; then
        echo "$m"
        return 0
    fi

    abs_f=$(realpath "$f" 2>/dev/null)
    if [[ -n "$abs_f" ]]; then
        m=$(hv_mother_sensor_dir "$abs_f")
        if hv_mother_name_is_plausible "$m"; then
            echo "$m"
            return 0
        fi
    fi

    d=$(dirname "$f")
    if [[ -d "$d" ]]; then
        dir_here=$(cd "$d" && pwd)
        m=$(hv_mother_sensor_dir "$dir_here")
        if hv_mother_name_is_plausible "$m"; then
            echo "$m"
            return 0
        fi
    fi
    if [[ -n "${WORK_DIR:-}" && "$d" != "." && -d "$WORK_DIR/$d" ]]; then
        dir_here=$(cd "$WORK_DIR/$d" && pwd)
        m=$(hv_mother_sensor_dir "$dir_here")
        if hv_mother_name_is_plausible "$m"; then
            echo "$m"
            return 0
        fi
    fi

    m=$(hv_mother_sensor_dir "$PWD")
    if hv_mother_name_is_plausible "$m"; then
        echo "$m"
        return 0
    fi
    echo ""
}

# Append geocode.py log line only to the project dir that owns this .he5 path.
append_hv_geocode_log_for_file() {
    local file_path="$1"
    local line="$2"
    local mother_name mother_abs
    [[ -z "$line" ]] && return 0
    mother_name=$(hv_resolve_mother_name_for_he5_path "$file_path")
    [[ -z "$mother_name" ]] && return 0
    mother_abs=$(hv_resolve_mother_abs "$mother_name")
    [[ -n "$mother_abs" && -d "$mother_abs" ]] && echo "$line" >> "${mother_abs}/log"
}

# Append one line to each input dataset log (same style as run_workflow.bash: date + script ...).
append_hv_to_project_logs() {
    local line="$1"
    [[ -z "$line" ]] && return 0
    [[ -n "${HV_PROJECT_ABS:-}" && -d "$HV_PROJECT_ABS" ]] && echo "$line" >> "${HV_PROJECT_ABS}/log"
    [[ -n "${HV_MOTHER1_ABS:-}" && -d "$HV_MOTHER1_ABS" ]] && echo "$line" >> "${HV_MOTHER1_ABS}/log"
    if [[ -n "${HV_MOTHER2_ABS:-}" && -d "$HV_MOTHER2_ABS" && "$HV_MOTHER2_ABS" != "$HV_MOTHER1_ABS" ]]; then
        echo "$line" >> "${HV_MOTHER2_ABS}/log"
    fi
}

# One product directory per --dataset token. DS,filt*DS runs DS, then filt*DS.
hv_dispatch_dataset_list() {
    local ds_list="$1"
    shift
    local -a orig=("$@")
    local t status=0 any=0
    local -a tokens=()
    IFS=',' read -ra tokens <<< "$ds_list"
    for t in "${tokens[@]}"; do
        t=$(echo "$t" | xargs)
        [[ -z "$t" ]] && continue
        any=1
        local -a args=()
        local skip=0
        local a
        for a in "${orig[@]}"; do
            if [[ "$skip" == 1 ]]; then
                skip=0
                continue
            fi
            if [[ "$a" == "--dataset" ]]; then
                args+=(--dataset "$t")
                skip=1
                continue
            fi
            args+=("$a")
        done
        echo ""
        echo "##############################################"
        echo "Dataset: $t"
        if ! ( horzvert_timeseries_main "${args[@]}" ); then
            echo "Error: dataset $t failed" >&2
            status=1
        fi
    done
    if [[ "$any" != 1 ]]; then
        echo "Error: --dataset list is empty" >&2
        return 1
    fi
    return "$status"
}

# Parse this body before running it. --submit blocks until the job finishes,
# and a save of this file during that wait must not be read as the next command.
horzvert_timeseries_main() {
local -a hv_cmdline=("$@")
if [[ "$1" == "--help" || "$1" == "-h" ]]; then
    helptext="
Usage: $SCRIPT_NAME <project_dir_or_file1> <project_dir_or_file2> [--ref-lalo LAT LON] [options]

Write run_horzvert2timeseries, commands.bash (and on SLURM login, horzvert_timeseries.job). With --submit, run or submit.
Products go to <site>/<period> for DS, <site>/<period>_<token> for filtDS and PS,
<site>/<dolphin dir>_<tracks>_<common period> for dolphin.

A miaplpy directory that does not already end in network_* uses the youngest
network_* subdirectory (newest modification time). A path that already ends
in network_* is used as given. A project directory (e.g. AlcedoSenA106) uses
the miaplpy*/network_* directory with the youngest *.he5, or the mintpy*
directory if it has no miaplpy results, or dolphin*/timeseries if it has neither.

Options:
      --miaplpy                       For project arguments, search only miaplpy*/network_*
      --mintpy                        For project arguments, search only mintpy*
      --dolphin                       For project arguments, search only dolphin*/timeseries
                                      (default: the first of miaplpy, mintpy, dolphin with an .he5)
      --dataset TYPE                  .he5 type: PS, DS, filtDS, filt*DS, geo (default for miaplpy dirs: DS). Comma-separated runs each type.
      -g, --geom-file FILE1 FILE2     Geometry files for horzvert_timeseries.py
      --mask-thresh FLOAT             Coherence mask threshold (default: 0.55)
      --ref-lalo LAT LON              Reference point of horz/vert, the insarmaps overlay and the GeoPackages;
                                      also LAT,LON or --ref-lalo=LAT,LON. The asc/desc .he5 are only
                                      re-referenced for the GeoPackage export.
                                      (default: horzvert.refLalo of the [<project>Sen] section (else [<project>]) of \$CUSTOM_TEMPLATE_OPTIONS)
      --lat-step FLOAT                Latitude step for geocoding (default: 0.0008; lon from --ref-lalo) (0.0002 for 22.7 m azimuth resolution)
      --lalo-step LAT LON             Lat and lon step for geocoding (default: 0.0008 and lon from --ref-lalo)
      --horz-az-angle FLOAT           Horizontal azimuth angle (default: 90)
      --window-size INT               Reference-point window (default: 3)
      --intervals INT                 Interval block index (default: 2)
      --start-date YYYYMMDD           Start date
      --end-date YYYYMMDD             End date
      --period YYYYMMDD:YYYYMMDD      Date period
      --force                         Recompute even if cached horz/vert are up to date
      --clean                         Remove this dataset's cached *vert*/*horz*.he5 and .hvparams
      --no-ingest-los                 Leave the asc/desc .he5 out of insarmaps.log
                                      (default: use their insarmaps dataset, ingest only if there is none)
      --no-insarmaps                  Skip ingest_insarmaps.bash
      --no-parallel                   Run geocode sequentially (lower memory)
      --ingest-parallel               Run ingest lines in parallel (& / wait)
      --save-qgis, --save_qgis        Export GeoPackage for geo asc/desc + vert/horz (.he5); add to download_commands.txt
                                      (default: only if the export takes an estimated 1 minute or less)
      --no-save-qgis                  No GeoPackage export
      --save-qgis-all, --save_qgis_all  Like --save-qgis plus radar asc/desc LOS .he5 (six products total)
      --queue NAME                    SLURM queue for .job (default: \$QUEUENAME)
      --walltime HH:MM[:SS]           SLURM walltime for .job (default: from job_defaults.cfg)
      --backend BACKEND               auto, local, or slurm (default: auto)
      --submit                        Execute now (local bash, or run_workflow --jobfile when backend=slurm)
      --upload                        Upload to Jetstream after --submit completes (default on Stampede/Mac)
      --no-upload                     Skip Jetstream upload
      --sleep SECS                    sleep seconds before running
      --num-workers N                 ingest_insarmaps step 1 workers (insarmaps_ingester.py; not needed; default: 1)
      --mbtiles-num-workers N         ingest_insarmaps mbtiles workers (default: 6)
      --debug                         set -x

Examples:
$SCRIPT_NAME CerroAzulSenA106/miaplpy_202501_202610 CerroAzulSenD128/miaplpy_202501_202610 --submit
$SCRIPT_NAME AlcedoSenA106 AlcedoSenD128 --miaplpy --lat-step 0.0002 --ref-lalo -0.39912 -91.13622 --submit
$SCRIPT_NAME ChilesSenD142/mintpy ChilesSenA120/mintpy --ref-lalo 0.649 -77.878
$SCRIPT_NAME hvGalapagosSenD128/mintpy hvGalapagosSenA106/mintpy --ref-lalo -0.81 -91.190 --no-insarmaps
$SCRIPT_NAME hvGalapagosSenD128/miaplpy/network_single_reference hvGalapagosSenA106/miaplpy/network_single_reference --ref-lalo -0.81 -91.190 --no-ingest-los
$SCRIPT_NAME FernandinaSenD128/miaplpy/network_delaunay_4 FernandinaSenA106/miaplpy/network_delaunay_4 --ref-lalo -0.415 -91.543 --submit
$SCRIPT_NAME LengaiSenA130/miaplpy_202504_202610 LengaiSenD152/miaplpy_202504_202610 --ref-lalo -2.72185 35.94679 --lat-step 0.0002 --dataset DS --submit
$SCRIPT_NAME LengaiSenA130/miaplpy_202504_202610 LengaiSenD152/miaplpy_202504_202610 --ref-lalo -2.72185 35.94679 --dataset DS,filt*DS --submit
$SCRIPT_NAME LaPalmaSenA60/miaplpy/network_delaunay_4 LaPalmaSenD169/miaplpy/network_delaunay_4 --ref-lalo 28.60562 -17.90023 --submit
$SCRIPT_NAME LaPalmaSenA60/miaplpy/network_delaunay_4 LaPalmaSenD169/miaplpy/network_delaunay_4 --ref-lalo 28.60562 -17.90023 --save-qgis-all --submit
$SCRIPT_NAME HotSpringsBigNisarA47 HotSpringsBigNisarD127 --dolphin --ref-lalo 35.96484 -83.18202 --start-date 20260530 --end-date 20261208 --submit
$SCRIPT_NAME LaPalmaRecentSenA60/miaplpy/network_delaunay_4 LaPalmaRecentSenD169/miaplpy/network_delaunay_4 --ref-lalo 28.60562 -17.90023 --submit --sleep 30
$SCRIPT_NAME LaPalmaRecentSenA60/miaplpy_202201_202606/network_delaunay_4 LaPalmaRecentSenD169/miaplpy_202501_202606/network_delaunay_4 --ref-lalo 28.60562 -17.90023 --submit --upload
$SCRIPT_NAME MyvatnSenA45/miaplpy/network_delaunay_4/S1_asc_045.he5 MyvatnSenD9/miaplpy/network_delaunay_4/S1_desc_009.he5/ --ref-lalo 65.61436 -16.87585 --submit
$SCRIPT_NAME EtnaSenA44/miaplpy_Big1_202001_202412/network_delaunay_4/ EtnaSenD124/miaplpy_Big1_202001_202412/network_delaunay_4/ --ref-lalo 37.807 15.179 --lat-step 0.0004 --dataset filt*DS --queue pvc --walltime 4:00:00 --submit
$SCRIPT_NAME EtnaSenA44/miaplpy_Big1_202001_202412/network_delaunay_4/ EtnaSenD124/miaplpy_Big1_202001_202412/network_delaunay_4/ --ref-lalo 37.807 15.179 --lat-step 0.0004 --dataset filt*DS --backend local --submit
    "
    printf "$helptext"
    exit 0
fi

# Log file in the directory where script is invoked (current working directory)
WORK_DIR="$PWD"
LOG_FILE="$WORK_DIR/log"
# Full command line before option parsing (for dataset log files under each sensor dir)
HV_INVOCATION_CMDLINE="$*"

echo "##############################################" | tee -a "$LOG_FILE"
echo "$(date +"%Y%m%d:%H-%M") * $SCRIPT_NAME $*" | tee -a "$LOG_FILE"

# Initialize option parsing variables (lowercase)
debug_flag=0
force_flag=0
clean_flag=0
ingest_los_flag=1
ingest_insarmaps_flag=1
compute_parallel_flag=1
ingest_parallel_flag=0
save_qgis_mode=""
product_type=""
submit_flag=0
upload_flag=1
upload_explicit=0
positional=()

# Default values for options (lowercase - local/temporary variables)
geom_file=()
mask_thresh=""
ref_lalo=()
dataset=""
lat_step=""
lalo_step=()
horz_az_angle=""
window_size=""
intervals=""
start_date=""
stop_date=""
period=""
num_workers=1
mbtiles_num_workers=6
sleep_time=""
queue=""
walltime=""
backend="auto"

# Parse command line arguments
while [[ $# -gt 0 ]]
do
    key="$1"

    case $key in
        -g|--geom-file)
            geom_file=("$2" "$3")
            shift 3
            ;;
        --mask-thresh)
            mask_thresh="$2"
            shift 2
            ;;
        --ref-lalo=*)
            ref_lalo=("${key#*=}")
            shift
            ;;
        --ref-lalo)
            shift
            ref_lalo=()
            if [[ "$1" == *,* ]]; then
                ref_lalo=("$1")
            else
                ref_lalo=("$1" "$2")
                shift
            fi
            shift
            ;;
        --dataset)
            dataset="$2"
            shift 2
            ;;
        --lat-step)
            lat_step="$2"
            shift 2
            ;;
        --lalo-step)
            lalo_step=("$2" "$3")
            shift 3
            ;;
        --horz-az-angle)
            horz_az_angle="$2"
            shift 2
            ;;
        --window-size)
            window_size="$2"
            shift 2
            ;;
        --intervals)
            intervals="$2"
            shift 2
            ;;
        --start-date)
            start_date="$2"
            shift 2
            ;;
        --end-date)
            stop_date="$2"
            shift 2
            ;;
        --period)
            period="$2"
            shift 2
            ;;
        --force)
            force_flag=1
            shift
            ;;
        --clean)
            clean_flag=1
            shift
            ;;
        --no-ingest-los)
            ingest_los_flag=0
            shift
            ;;
        --no-insarmaps)
            ingest_insarmaps_flag=0
            shift
            ;;
        --no-parallel)
            compute_parallel_flag=0
            shift
            ;;
        --ingest-parallel)
            ingest_parallel_flag=1
            shift
            ;;
        --save-qgis-all|--save_qgis_all)
            [[ -n "$save_qgis_mode" ]] && {
                echo "Error: use only one of --save-qgis or --save-qgis-all" >&2
                exit 1
            }
            save_qgis_mode="all"
            shift
            ;;
        --save-qgis|--save_qgis)
            [[ -n "$save_qgis_mode" ]] && {
                echo "Error: use only one of --save-qgis or --save-qgis-all" >&2
                exit 1
            }
            save_qgis_mode="geo"
            shift
            ;;
        --no-save-qgis|--no_save_qgis)
            [[ -n "$save_qgis_mode" ]] && {
                echo "Error: use only one of --save-qgis, --save-qgis-all or --no-save-qgis" >&2
                exit 1
            }
            save_qgis_mode="off"
            shift
            ;;
        --miaplpy|--mintpy|--dolphin)
            [[ -n "$product_type" ]] && {
                echo "Error: use only one of --miaplpy, --mintpy or --dolphin" >&2
                exit 1
            }
            product_type="${key#--}"
            shift
            ;;
        --submit|-s)
            submit_flag=1
            shift
            ;;
        --queue)
            [[ $# -lt 2 ]] && { echo "Error: --queue requires a queue name" >&2; exit 1; }
            queue="$2"
            shift 2
            ;;
        --walltime)
            [[ $# -lt 2 ]] && { echo "Error: --walltime requires HH:MM or HH:MM:SS" >&2; exit 1; }
            walltime="$2"
            shift 2
            ;;
        --backend)
            [[ $# -lt 2 ]] && { echo "Error: --backend requires auto, local, or slurm" >&2; exit 1; }
            backend="$2"
            shift 2
            ;;
        --upload)
            [[ $upload_flag == "0" && $upload_explicit == "1" ]] && {
                echo "Error: use only one of --upload or --no-upload" >&2
                exit 1
            }
            upload_flag=1
            upload_explicit=1
            shift
            ;;
        --no-upload)
            [[ $upload_explicit == "1" && $upload_flag == "1" ]] && {
                echo "Error: use only one of --upload or --no-upload" >&2
                exit 1
            }
            upload_flag=0
            upload_explicit=1
            shift
            ;;
        --sleep=*)
            sleep_time="${key#--sleep=}"
            shift
            ;;
        --sleep)
            [[ $# -lt 2 ]] && { echo "Error: --sleep requires a non-negative integer (seconds)" >&2; exit 1; }
            sleep_time="$2"
            shift 2
            ;;
        --num-workers=*)
            num_workers="${key#--num-workers=}"
            shift
            ;;
        --num-workers)
            [[ $# -lt 2 ]] && { echo "Error: --num-workers requires a positive integer" >&2; exit 1; }
            num_workers="$2"
            shift 2
            ;;
        --mbtiles-num-workers=*)
            mbtiles_num_workers="${key#--mbtiles-num-workers=}"
            shift
            ;;
        --mbtiles-num-workers)
            [[ $# -lt 2 ]] && { echo "Error: --mbtiles-num-workers requires a positive integer" >&2; exit 1; }
            mbtiles_num_workers="$2"
            shift 2
            ;;
        --debug)
            debug_flag=1
            shift
            ;;
        -?*|--*)
            echo "Error: Unknown option: $1"
            echo "Use $SCRIPT_NAME --help for available options"
            exit 1
            ;;
        *)
            positional+=("$1")
            shift
            ;;
    esac
done

# DS,filt*DS is two runs. Each single-token call below keeps today's path.
if [[ "$dataset" == *,* ]]; then
    hv_dispatch_dataset_list "$dataset" "${hv_cmdline[@]}" || exit 1
    exit 0
fi

set -- "${positional[@]}"

_validate_positive_int_opt() {
    local opt_name="$1" val="$2"
    [[ "$val" =~ ^[1-9][0-9]*$ ]] || {
        echo "Error: $opt_name must be a positive integer (got '$val')" >&2
        exit 1
    }
}
_validate_nonneg_int_opt() {
    local opt_name="$1" val="$2"
    [[ "$val" =~ ^[0-9]+$ ]] || {
        echo "Error: $opt_name must be a non-negative integer (got '$val')" >&2
        exit 1
    }
}
_validate_positive_int_opt "--num-workers" "$num_workers"
_validate_positive_int_opt "--mbtiles-num-workers" "$mbtiles_num_workers"
[[ -n "$sleep_time" ]] && _validate_nonneg_int_opt "--sleep" "$sleep_time"
if [[ -n "$walltime" ]]; then
    if ! [[ "$walltime" =~ ^[0-9]+:[0-9]{2}(:[0-9]{2})?$ ]]; then
        echo "Error: --walltime must be HH:MM or HH:MM:SS (got '$walltime')" >&2
        exit 1
    fi
fi
if [[ "$backend" != "auto" && "$backend" != "local" && "$backend" != "slurm" ]]; then
    echo "Error: --backend must be auto, local, or slurm (got '$backend')" >&2
    exit 1
fi
if [[ "$backend" == "auto" ]]; then
    if hv_should_use_slurm_jobfile; then
        backend="slurm"
    else
        backend="local"
    fi
fi
echo "Backend: $backend"
ingest_workers_opts=(--num-workers "$num_workers" --mbtiles-num-workers "$mbtiles_num_workers")

if [[ -n "$sleep_time" ]]; then
    echo "sleeping $sleep_time secs before starting ..."
    sleep "$sleep_time"
fi

# Validate --ref-lalo type if provided
validate_ref_lalo() {
    local arr=("$@")
    [[ ${#arr[@]} -eq 0 ]] && return 0
    local lat lon
    if [[ ${#arr[@]} -eq 1 ]]; then
        [[ "${arr[0]}" != *","* ]] && { echo "Error: --ref-lalo must be LAT,LON or LAT LON (e.g. --ref-lalo 36.87,25.94)"; exit 1; }
        IFS=',' read -ra parts <<< "${arr[0]}"
        [[ ${#parts[@]} -ne 2 ]] && { echo "Error: --ref-lalo must be LAT,LON or LAT LON"; exit 1; }
        lat=$(echo "${parts[0]}" | xargs)
        lon=$(echo "${parts[1]}" | xargs)
    else
        lat=$(echo "${arr[0]}" | xargs)
        lon=$(echo "${arr[1]}" | xargs)
    fi
    if ! [[ "$lat" =~ ^-?[0-9]+\.?[0-9]*$ ]] || ! [[ "$lon" =~ ^-?[0-9]+\.?[0-9]*$ ]]; then
        echo "Error: --ref-lalo requires numeric lat,lon (e.g. --ref-lalo 36.87 25.94)"
        exit 1
    fi
}
[[ -z "$save_qgis_mode" ]] && save_qgis_mode="auto"

# Without --ref-lalo: horzvert.refLalo of the [<project>Sen] section (else [<project>]) of the custom options file
if [[ ${#ref_lalo[@]} -eq 0 && ${#positional[@]} -ge 1 ]]; then
    hv_first_dataset=$(hv_mother_sensor_dir "${positional[0]}")
    if [[ "$hv_first_dataset" =~ ^(.+)Sen[AD]T?[0-9]+$ ]]; then
        hv_ref_out=$(python3 "${SCRIPT_DIR}/../utils/custom_template_options.py" ref-lalo "${BASH_REMATCH[1]}") || exit 1
        read -ra ref_lalo <<< "$hv_ref_out"
        echo "--ref-lalo ${ref_lalo[*]} (horzvert.refLalo of ${BASH_REMATCH[1]}Sen)"
    fi
fi

validate_ref_lalo "${ref_lalo[@]}"

if [[ ${#ref_lalo[@]} -eq 0 ]]; then
    echo "Error: --ref-lalo is required. Use LAT,LON or LAT LON (see $SCRIPT_NAME --help)"
    exit 1
fi

# Validate --dataset if provided (same allowed values as ingest_insarmaps.bash)
validate_dataset() {
    local ds="$1"
    [[ -z "$ds" ]] && return 0
    IFS=',' read -ra tokens <<< "$ds"
    for t in "${tokens[@]}"; do
        t=$(echo "$t" | xargs)
        [[ -z "$t" ]] && continue
        case "$t" in
            PS|DS|geo) ;;
            filtDS|filt*DS) ;;
            *)
                echo "Error: --dataset '$t' not valid. Allowed: PS, DS, filtDS, filt*DS, geo"
                exit 1
                ;;
        esac
    done
}
[[ -n "$dataset" ]] && validate_dataset "$dataset"

# Check for required positional arguments
if [[ ${#positional[@]} -lt 2 ]]; then
    echo "Error: Two input files are required"
    echo "Usage: $SCRIPT_NAME <dir_or_file1> <dir_or_file2> [options]"
    echo "Use --help for more information"
    exit 1
fi

DIR_OR_FILE1="${positional[0]}"
DIR_OR_FILE2="${positional[1]}"

# miaplpy_YYYYMM_YYYYMM (no network_* at the end) -> youngest network_* child.
_hv_resolve_input_dir() {
    local original="$1"
    local stripped
    local product_dir
    stripped=$(hv_strip_trailing_slashes "$original")
    if ! product_dir=$(hv_youngest_product_dir "$original" "${product_type:-auto}"); then
        exit 1
    fi
    if [[ "$product_dir" != "$stripped" ]]; then
        echo "Using dir: $product_dir"
        stripped="$product_dir"
    fi
    if ! REPLY=$(hv_append_youngest_network_dir "$product_dir"); then
        exit 1
    fi
    if [[ "$REPLY" != "$stripped" ]]; then
        echo "Using network dir: $REPLY"
    fi
}
_hv_resolve_input_dir "$DIR_OR_FILE1"
DIR_OR_FILE1="$REPLY"
_hv_resolve_input_dir "$DIR_OR_FILE2"
DIR_OR_FILE2="$REPLY"
unset -f _hv_resolve_input_dir

if [[ -z "$dataset" ]] && [[ "$(basename "$DIR_OR_FILE1")" == network_* || "$(basename "$DIR_OR_FILE2")" == network_* ]]; then
    dataset="DS"
fi

ORIGINAL_DIR="$PWD"
PROJECT_DIR=$(get_base_projectname "$DIR_OR_FILE1")
HV_PROJECT_ABS="$ORIGINAL_DIR/$PROJECT_DIR"
mkdir -p "$HV_PROJECT_ABS"
{
    echo "##############################################"
    echo "$(date +"%Y%m%d:%H-%M") * $SCRIPT_NAME ${HV_INVOCATION_CMDLINE}"
} >> "${HV_PROJECT_ABS}/log"

HV_MOTHER1_NAME=$(hv_mother_sensor_dir "$DIR_OR_FILE1")
HV_MOTHER2_NAME=$(hv_mother_sensor_dir "$DIR_OR_FILE2")
HV_MOTHER1_ABS=$(hv_resolve_mother_abs "$HV_MOTHER1_NAME")
HV_MOTHER2_ABS=$(hv_resolve_mother_abs "$HV_MOTHER2_NAME")
_ts_proj="$(date +"%Y%m%d:%H-%M")"
append_hv_to_project_logs "${_ts_proj} + horzvert_timeseries.bash ${HV_INVOCATION_CMDLINE}"

if [[ ${#positional[@]} -gt 2 ]]; then
    echo "Warning: Unknown parameters provided: ${positional[@]:2}"
    echo "These will be ignored"
fi

[[ $debug_flag == "1" ]] && set -x

# Parse ref_lalo into separate lat/lon variables
REF_LAT=""
REF_LON=""
if [[ ${#ref_lalo[@]} -eq 1 ]]; then
    IFS=',' read -ra _parts <<< "${ref_lalo[0]}"
    REF_LAT="${_parts[0]}"
    REF_LON="${_parts[1]}"
elif [[ ${#ref_lalo[@]} -eq 2 ]]; then
    REF_LAT="${ref_lalo[0]}"
    REF_LON="${ref_lalo[1]}"
fi

###############################################################################
# Step 0: Resolve file paths
###############################################################################
echo ""
echo "##############################################"
echo "Step 0: Resolve file paths"

FILE1=$(resolve_he5_or_dataset "$DIR_OR_FILE1" "$dataset")
FILE2=$(resolve_he5_or_dataset "$DIR_OR_FILE2" "$dataset")

echo "FILE1 (resolved): $FILE1"
echo "FILE2 (resolved): $FILE2"

# Use sibling radar S1*.he5 when resolution returned geo_*.he5 (re-ref + geocode are radar-first).
if ! FILE1=$(hv_he5_radar_los_path "$FILE1"); then exit 1; fi
if ! FILE2=$(hv_he5_radar_los_path "$FILE2"); then exit 1; fi
echo "FILE1 (pipeline input): $FILE1"
echo "FILE2 (pipeline input): $FILE2"
if hv_he5_is_geocoded "$FILE1"; then
    echo "FILE1 is already geocoded (Y_FIRST/COORDINATES); will skip geocode.py"
else
    echo "FILE1 is radar-coded; geocode.py will write geo_$(basename "$FILE1") if needed"
fi
if hv_he5_is_geocoded "$FILE2"; then
    echo "FILE2 is already geocoded (Y_FIRST/COORDINATES); will skip geocode.py"
else
    echo "FILE2 is radar-coded; geocode.py will write geo_$(basename "$FILE2") if needed"
fi

if ! HV_DATASET_TOKEN=$(hv_dataset_token_for_inputs "$FILE1" "$FILE2"); then
    exit 1
fi
if [[ -n "$HV_DATASET_TOKEN" ]]; then
    echo "Dataset token: $HV_DATASET_TOKEN"
else
    echo "Dataset token: (none)"
fi

# Output directory (used for --clean, cache check, and finish).
# Longer mintpy/miaplpy period among the two inputs (must match horzvert_timeseries.py).
# A filtDS or PS token is appended so it does not share the DS directory.
#   EtnaSenA44/.../miaplpy_Big1_201504_202608 + EtnaSenD124/.../miaplpy_Big1_201504_202607
#   → Etna/miaplpy_Big1_201504_202608
#   qqCerroAzulSenA106/.../miaplpy_202501_202610 + token DS
#   → qqCerroAzul/miaplpy_202501_202610 (filtDS → miaplpy_202501_202610_filtDS)
if ! dolphin_dir=$(hv_dolphin_product_dirname "$FILE1" "$FILE2" "$start_date" "$stop_date" "$period"); then
    exit 1
fi
processing_method_dir="${dolphin_dir:-$(hv_longest_processing_method_dir "$DIR_OR_FILE1" "$DIR_OR_FILE2")}"
# Inputs outside a mintpy, miaplpy or dolphin directory (DISP-S1): the Python script needs the directory
explicit_outdir="$dolphin_dir"
if [[ -z "$(hv_extract_processing_method_dir "$DIR_OR_FILE1" || true)$(hv_extract_processing_method_dir "$DIR_OR_FILE2" || true)" ]]; then
    explicit_outdir="$processing_method_dir"
fi
if [[ -n "$HV_DATASET_TOKEN" && "$HV_DATASET_TOKEN" != "DS" ]]; then
    processing_method_dir="${processing_method_dir}_${HV_DATASET_TOKEN}"
fi
HORZVERT_DIR="${PROJECT_DIR}/${processing_method_dir}"
outdir_opt=""
[[ -n "$explicit_outdir" ]] && outdir_opt=" --outdir $(printf '%q' "$ORIGINAL_DIR/$HORZVERT_DIR")"
echo "Product dir: $HORZVERT_DIR"
mkdir -p "$ORIGINAL_DIR/$HORZVERT_DIR"
{
    echo "##############################################"
    echo "$(date +"%Y%m%d:%H-%M") * $SCRIPT_NAME ${HV_INVOCATION_CMDLINE}"
} >> "${ORIGINAL_DIR}/${HORZVERT_DIR}/log"
hv_write_commands_bash "${ORIGINAL_DIR}/${HORZVERT_DIR}/commands.bash" "${hv_cmdline[@]}"
echo "Wrote ${HORZVERT_DIR}/commands.bash"

hv_clean_cached_products() {
    local outdir="$1"
    [[ -d "$outdir" ]] || return 0
    echo "Removing cached horz/vert products for dataset ${HV_DATASET_TOKEN:-<none>} in: $outdir"
    hv_remove_dataset_products "$outdir" "$HV_DATASET_TOKEN"
}

hv_python_option_suffix() {
    local suffix=""
    [[ -n "$mask_thresh" ]] && suffix="$suffix --mask-thresh $mask_thresh"
    [[ -n "$REF_LAT" && -n "$REF_LON" ]] && suffix="$suffix --ref-lalo $REF_LAT $REF_LON"
    [[ -n "$lat_step" ]] && suffix="$suffix --lat-step $lat_step"
    [[ -n "$horz_az_angle" ]] && suffix="$suffix --horz-az-angle $horz_az_angle"
    [[ -n "$window_size" ]] && suffix="$suffix --window-size $window_size"
    [[ -n "$intervals" ]] && suffix="$suffix --intervals $intervals"
    [[ -n "$start_date" ]] && suffix="$suffix --start-date $start_date"
    [[ -n "$stop_date" ]] && suffix="$suffix --end-date $stop_date"
    [[ -n "$period" ]] && suffix="$suffix --period $period"
    [[ $force_flag == "1" ]] && suffix="$suffix --force"
    suffix="$suffix$outdir_opt"
    echo "$suffix"
}

if [[ $clean_flag == "1" ]]; then
    hv_clean_cached_products "$ORIGINAL_DIR/$HORZVERT_DIR"
fi

CACHE_HIT=0
if [[ $force_flag == "0" ]]; then
    echo ""
    echo "##############################################"
    echo "Step 0b: Check cached horz/vert products"
    FILE1_ABS=$(realpath "$FILE1")
    FILE2_ABS=$(realpath "$FILE2")
    CACHE_CMD="horzvert_timeseries.py --check-cache-only \"$FILE1_ABS\" \"$FILE2_ABS\"$(hv_python_option_suffix)"
    hv_announce_command "$ORIGINAL_DIR/$HORZVERT_DIR" "$CACHE_CMD"
    if eval "$CACHE_CMD"; then
        # Require products under this run's HORZVERT_DIR (not a legacy bare miaplpy/ only).
        if compgen -G "$ORIGINAL_DIR/$HORZVERT_DIR"/*vert*.he5 > /dev/null \
            && compgen -G "$ORIGINAL_DIR/$HORZVERT_DIR"/*horz*.he5 > /dev/null; then
            CACHE_HIT=1
            echo "Cached horz/vert products are up to date; skipping geocode and compute in run file."
        else
            echo "Python cache reported a hit, but no *vert*/*horz*.he5 under $HORZVERT_DIR; will recompute there."
        fi
    fi
fi

###############################################################################
# Build geocode args and write run_horzvert2timeseries
###############################################################################
DEFAULT_LAT_STEP="0.0008"
GEOCODE_LAT_STEP=""
GEOCODE_LON_STEP=""
GEOCODE_LALO_ARGS=""
if [[ ${#lalo_step[@]} -eq 2 ]]; then
    GEOCODE_LAT_STEP="${lalo_step[0]}"
    GEOCODE_LON_STEP="${lalo_step[1]}"
    GEOCODE_LALO_ARGS="--lalo-step ${GEOCODE_LAT_STEP} ${GEOCODE_LON_STEP}"
elif [[ -n "$lat_step" ]]; then
    GEOCODE_LAT_STEP="$lat_step"
    GEOCODE_LON_STEP=$(compute_lon_step "${REF_LAT:-0}" "$lat_step")
    GEOCODE_LALO_ARGS="--lalo-step $GEOCODE_LAT_STEP $GEOCODE_LON_STEP"
else
    GEOCODE_LAT_STEP="$DEFAULT_LAT_STEP"
    GEOCODE_LON_STEP=$(compute_lon_step "${REF_LAT:-0}" "$DEFAULT_LAT_STEP")
    GEOCODE_LALO_ARGS="--lalo-step $GEOCODE_LAT_STEP $GEOCODE_LON_STEP"
fi

get_ingest_dataset_opt() {
    local path="$1"
    local abs_path he5_basename=""
    if [[ "$path" == /* ]]; then
        abs_path="$path"
    else
        abs_path="$ORIGINAL_DIR/$path"
    fi
    if [[ -f "$abs_path" && "$abs_path" == *.he5 ]]; then
        he5_basename=$(basename "$abs_path")
    elif [[ -d "$abs_path" ]]; then
        he5_basename=$(basename "$(ls -t "$abs_path"/*.he5 2>/dev/null | head -n 1)")
    fi
    [[ -z "$he5_basename" ]] && return
    if [[ "$he5_basename" == *"PS"* ]]; then
        echo "PS"
    elif [[ "$he5_basename" == *"filt"* && "$he5_basename" == *"DS"* ]]; then
        echo "filt*DS"
    elif [[ "$he5_basename" == *"DS"* ]]; then
        echo "DS"
    fi
}

HV_RUN_DIR="$ORIGINAL_DIR/$HORZVERT_DIR"
HV_RUN_FILE="$HV_RUN_DIR/run_horzvert2timeseries"
mkdir -p "$HV_RUN_DIR"

# Canonicalize short vs corner-suffix HE5 names before writing literal paths into the run file.
if ! FILE1=$(hv_promote_short_he5_to_corner_filename "$(realpath "$FILE1")"); then exit 1; fi
if ! FILE2=$(hv_promote_short_he5_to_corner_filename "$(realpath "$FILE2")"); then exit 1; fi
FILE1=$(realpath "$FILE1")
FILE2=$(realpath "$FILE2")

GEOM_FILE_ARGS=""
if [[ ${#geom_file[@]} -eq 2 ]]; then
    GEOM_FILE_ARGS=" --geom-file $(printf '%q' "${geom_file[0]}") $(printf '%q' "${geom_file[1]}")"
fi

HV_RUN_FILE="$HV_RUN_FILE" \
HV_RADAR1="$FILE1" \
HV_RADAR2="$FILE2" \
HV_REF_LAT="$REF_LAT" \
HV_REF_LON="$REF_LON" \
HV_OUTDIR="$ORIGINAL_DIR/$HORZVERT_DIR" \
HV_CACHE_HIT="$CACHE_HIT" \
HV_GEOCODE_ARGS="$GEOCODE_LALO_ARGS" \
HV_PY_SUFFIX="$(hv_python_option_suffix)" \
HV_COMPUTE_PARALLEL="$compute_parallel_flag" \
HV_INGEST_PARALLEL="$ingest_parallel_flag" \
HV_INGEST_INSARMAPS="$ingest_insarmaps_flag" \
HV_INGEST_LOS="$ingest_los_flag" \
HV_SAVE_QGIS="$save_qgis_mode" \
HV_UPLOAD="0" \
HV_GEOCODE_LAT_STEP="$GEOCODE_LAT_STEP" \
HV_GEOCODE_LON_STEP="$GEOCODE_LON_STEP" \
HV_FORCE="$force_flag" \
HV_INGEST_WORKERS_OPTS="${ingest_workers_opts[*]}" \
HV_GEOM_FILE_ARGS="$GEOM_FILE_ARGS" \
HV_DATASET_OPT1="$(get_ingest_dataset_opt "$FILE1")" \
HV_DATASET_OPT2="$(get_ingest_dataset_opt "$FILE2")" \
HV_DATASET_TOKEN="$HV_DATASET_TOKEN" \
hv_write_run_horzvert2timeseries

# Materialize .job envelope when using SLURM backend (even without --submit).
if [[ "$backend" == "slurm" ]]; then
    hv_write_horzvert_jobfile "$HV_RUN_FILE" "horzvert_timeseries" "$queue" "$walltime" || true
fi

if [[ $submit_flag == "0" ]]; then
    echo ""
    echo "Wrote $HV_RUN_FILE"
    if [[ $upload_explicit == "1" && $upload_flag == "1" ]]; then
        if ! compgen -G "$ORIGINAL_DIR/$HORZVERT_DIR"/*vert*.he5 > /dev/null; then
            echo "Error: --upload: no *vert*.he5 under $HORZVERT_DIR (run with --submit first)" >&2
            exit 1
        fi
        hv_maybe_upload_horzvert_dir "$HORZVERT_DIR"
        exit 0
    fi
    echo ""
    echo "Re-run with --submit to execute."
    exit 0
fi

echo ""
echo "##############################################"
echo "Executing run_horzvert2timeseries --submit backend=$backend"
append_hv_to_project_logs "$(date +'%Y%m%d:%H-%M') + bash/run_workflow run_horzvert2timeseries"
hv_run_or_submit_script "$HV_RUN_FILE" "horzvert_timeseries" "$queue" "$walltime" "$HORZVERT_DIR" "$upload_flag" "$backend"
exit 0
}

horzvert_timeseries_main "$@"
