#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

echo "sourcing ${SCRIPT_DIR}/../lib/minsarApp_specifics.sh ..."
echo "sourcing ${SCRIPT_DIR}/../lib/utils.sh ..."
source ${SCRIPT_DIR}/../lib/minsarApp_specifics.sh
source ${SCRIPT_DIR}/../lib/utils.sh

if [[ "$1" == "--help" || "$1" == "-h" ]]; then
helptext="                                                                       \n\
  Examples:                                                                      \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template                             \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --dostep dem                \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start  ifgram            \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start jobfiles --mintpy --miaplpy\n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --no-insarmaps              \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start ifgram --isce-start 5  \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start ifgram --isce-start 5 --isce-stop 6  \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start ifgram --isce-step 5 \n\
      minsarApp.bash  \$SAMPLESDIR/unittestGalapagosSenD128.template --azimuth-looks 10 --range-looks 40 --isce-start looks  \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start miaplpy --miaplpy-start 6         \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start miaplpy --miaplpy-start 6 --miaplpy-stop 6 \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --start miaplpy --miaplpy-step 6     \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --miaplpy-stop 1     \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --delta-lat 0.1       \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --miaplpy --suffix    \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --clean-start       \n\
      minsarApp.bash  \$TE/GalapagosSenDT128.template --queue pvc --single-node --walltime 24:00:00  \n\
                                                                                 \n\
  Processing steps (start/end/dostep): \n\
   Command line options for steps processing with names are chosen from the following list: \n\
                                                                                 \n\
   ['download', 'preprocess', 'dem', 'jobfiles', 'ifgram', 'mintpy', 'miaplpy']      \n\
                                                                                 \n\
   --upload    [--no-upload]    upload data products to jetstream (default)      \n\
   --insarmaps [--no-insarmaps] ingest into insarmaps (default is yes for mintpy no for miaplpy)  \n\
   --backscatter [--no-backscatter] backscatter viewer in pic/backscatter (default) \n\
                                                                                 \n\
   --start STEP          start processing at the named step [default: download]. \n\
   --end STEP, --stop STEP                                                       \n\
   --dostep STEP         run processing at the named step only                   \n\
   --download-method {slc, burst, burst2safe, ssara-bash, ssara-python}  full SLCs into SLC (ALOS-2: SLC_ORIG, each granule unpacked after its download), bursts into BURST (default: minsar.downloadMethod, else burst, for ALOS-2 slc) \n\
   --download-node {login, job}  login: download in this shell, job: download as a job (default: login for slc, job for burst); timing in <download dir>/download_timing.txt \n\
   --delta-lat [DEG]     download larger error (default 0; bare --delta-lat: 0.2) \n\
   --minsar.excludeDates | --exclude-dates DATES  exclude YYYYMMDD scenes (comma-separated; merges with template) \n\
   --start-date DATE | --end-date DATE   YYYYMMDD, YYYY-MM-DD or auto. Dates of the stage where processing starts; the omitted side keeps the template value \n\
                         download to ifgram: asf.startDate/endDate (TSX, CSK: ssaraopt); --start miaplpy: miaplpy.load.*; --start mintpy: mintpy.network.* \n\
   --<key> VALUE         write any mintpy.*, miaplpy.*, minsar.*, topsStack.*, stripmapStack.*, alos2Stack.* or asf.* option into the template (key names are checked) \n\
   --miaplpy.load.startDate | endDate DATE  YYYYMMDD or auto; sets only the MiaplPy load window; the other load date keeps the template value \n\
   --range-looks N | --azimuth-looks N   write the number of looks into the template (topsStack or alos2Stack by platform) \n\
                         also --rangeLooks, --topsStack.rangeLooks, --alos2Stack.rangeLooks (same for azimuth) \n\
   --resolution vfine|fine|coarse   ALOS-2 looks and MiaplPy window (range x azimuth): vfine 10x56, 7x25; fine 12x70, 10x35; coarse 20x112, 11x77 \n\
                         writes the numbers into the template; --start miaplpy: window only; the looks and window options win \n\
   --range-window N | --azimuth-window N   write the MiaplPy SHP window into the template (miaplpy.inversion.rangeWindow / azimuthWindow) \n\
   --stack PROJECT       run MiaplPy for the AOI on the processed stack of PROJECT, without an own download or ISCE run \n\
                         Sentinel-1: links reference, coreg_secondarys, merged, baselines when the stack bounding box contains the AOI \n\
                         ALOS-2: links SLC, dates_resampled, baseline when its swaths cover at least 40% of the AOI; \n\
                         otherwise links only its SLC and processes the swaths of the AOI \n\
   --force               with --stack: use the stack also when it covers only part of the AOI (ALOS-2: less than 40%) \n\
   --crop-azimuth        ALOS-2: process only the AOI latitude range plus ~15 km of the frames (alos2Stack.cropAzimuth = yes; auto crops unless alos2Stack.ionosphere = yes) \n\
   --mintpy.subset.lalo S:N,W:E   limit MintPy to this area; default: all that ISCE processed \n\
   --miaplpy.subset.lalo S:N,W:E  MiaplPy area; default: mintpy.subset.lalo, else minsar.aoi \n\
   --isce-start looks    rerun a processed dataset with other looks: starts at the first ISCE step that depends on looks \n\
                         (Sentinel-1 and ALOS-2) and writes the template looks into the existing configs / run files \n\
   --isce-stop N         last ISCE step, without MintPy. ALOS-2 default: the step before geocode; give the geocode step number to run it \n\
   --suffix [TAG | auto]   pass --suffix to ingest_insarmaps (bare --suffix: auto from minTempCoh) \n\
                                                                                 \n\
   --mintpy              use smallbaselineApp.py for time series [default]       \n\
   --miaplpy             use miaplpyApp.py; --mintpy --miaplpy runs both          \n\
   --no-mintpy --miaplpy use only miaplpyApp.py                                  \n\
                                                                                 \n\
   --no-orbit-download   don't download orbits prior to jobfile creation         \n\
                                                                                 \n\
   --sleep SECS           sleep seconds before running                           \n\
   --clean-start          rm -rf \$SCRATCHDIR/<project> then recreate work dir   \n\
                          Sentinel-1 without it: existing stack is updated with new dates \n\
   --queue NAME           SLURM queue (sets QUEUENAME. Default:  QUEUENAME from env)\n\
   --single-node          whole run as one job on one node (JOB_SUBMISSION_SCHEME=singleJob_singleNode)\n\
                          waits for the job; after a timeout it is resubmitted from the step it reached\n\
   --walltime HH:MM[:SS]  walltime of that job (Default: minsarApp_singleNode in job_defaults.cfg)\n\
   --version              print MinSAR and dependency versions (as first argument) \n\
                                                                                 \n\
For sarvey:                                                                      \n\
   --miaplpy-stop 1      to only run step 1 (load_slc_geometry.py) of miaplpy    \n\
   --miaplpy-start N     runs clean_miaplpy_from_step.bash before steps (all N)  \n\
                                                                                 \n\
Debug options:                                                                   \n\
   --debug           sets set -x                                                 \n\
   --skip-mintpy     skip mintpy processing (but runs everything else)           \n\
   --skip-miaplpy    skip miaplpy processing (but runs everything else)          \n\
   --start miaplpy --miaplpy-step 5
                                                                                 \n\
Using AOI and name as the first two arguments. create_template and minsarApp options may follow in any order.\n\
The AOI is written as minsar.aoi: it selects the bursts (Sentinel-1) or swaths (ALOS-2) to download and process, nothing is cropped.\n\
Template without minsar.aoi: it is taken from mintpy.subset.lalo, else miaplpy.subset.lalo. Subsets must lie inside minsar.aoi.\n\
ALOS-2 whole frame: --frame N --all-swaths.\n\
create_template.py --help lists the template options.\n\
--template-dir DIR    AOI mode: write the template in DIR instead of \$TE.\n\
Per-dataset keys from CUSTOM_TEMPLATE_OPTIONS are applied only to templates written by an AOI run.\n\
      minsarApp.bash 36.331:36.486,25.318:25.492 Santorini --platform S1 --flight-dir asc --quick-run 2026 --no-mintpy --miaplpy  \n\
      minsarApp.bash 4.19:4.25,9.158:9.221 par7Cameroon --platform ALOS2  \n\
      minsarApp.bash 4.19:4.25,9.158:9.221 par7Cameroon --platform ALOS2 --mintpy.subset.lalo 4.19:4.25,9.158:9.221  \n\
      minsarApp.bash 39.123:41.736,-124.514:-120.956 Eureka --platform ALOS2 --asf.relativeOrbit 170  \n\
      minsarApp.bash \$TE/par7CameroonAlos2D89.template  \n\
      minsarApp.bash 36.331:36.486,25.318:25.492 Santorini --period 20210101:20221231 --exclude-season 1101-0430 --exclude-dates 20260619 --coregistration geometry --tropo no --insarmaps-dataset DS  \n\
      minsarApp.bash \$TE/GalapagosSenDT128.template --exclude-dates 20260619 --miaplpy.load.startDate 20211201 --start jobfiles --miaplpy  \n\
      minsarApp.bash \$TE/TamboraSenD134.template --start-date 20240101 --start miaplpy  \n\
      minsarApp.bash \$TE/TamboraSenD134.template --mintpy.troposphericDelay.method no --topsStack.coregistration geometry  \n\
      minsarApp.bash -0.86:-0.81,-91.19:-91.13 qtestGalapagos --flight-dir asc,desc --start-date 20181001 --end-date 20181231 --no-mintpy --miaplpy  \n\
      minsarApp.bash -8.326:-8.194,117.942:118.069 Tambora --flight-dir desc --template-dir \$SCRATCHDIR/templates  \n
     "
    printf '%b' "$helptext"
    exit 0
fi

if [[ "$1" == "--version" ]]; then
    exec "${MINSAR_HOME}/minsar/scripts/minsar_version.bash"
fi

# AOI + project name: first create templates under $TE, then continue as template mode.
# Mixed create_template and minsarApp flags are split in minsarapp_aoi_entry.py.
# Accept AOI as first positional even when it starts with '-' (negative latitude).
# Exclude long-option invocations and template-file mode.
if [[ -n "${1-}" && -n "${2-}" && "$1" != --* && "$1" != *".template" && "$2" != -* ]]; then
  export MINSAR_APP_BASH="${BASH_SOURCE[0]}"
  exec python3 "${SCRIPT_DIR}/../scripts/minsarapp_aoi_entry.py" "$@"
fi

# after the AOI block: the job file of a --single-node run goes to the project directory, known from the template
minsar_single_node_dispatch minsarApp.bash minsarApp_singleNode "$@"

cli_command_aoi="${MINSAR_CLI_COMMAND_AOI:-}"
unset MINSAR_FIRST_ORBIT_TEMPLATE_FILE MINSAR_OPPOSITE_ORBIT_TEMPLATE MINSAR_CLI_COMMAND_AOI

PROJECT_NAME=$(basename -- "$1" | awk -F ".template" '{print $1}')
exit_status="$?"
if [[ $PROJECT_NAME == "" ]]; then
   echo "Could not compute basename for that file. Exiting. Make sure you have specified an input file as the first argument."
   exit 1
fi

template_file="$1"
if [[ $1 == $PWD ]]; then
   template_file=$TEMPLATES/$PROJECT_NAME.template
fi
export template_file

## FA 5/2026: We should move all the arg parsing up before creating WORK_DIR (and writing the log). That would make make the code clearer
clean_start_flag=0
for __minsar_argv in "$@"; do
    [[ "$__minsar_argv" == "--clean-start" ]] && clean_start_flag=1 && break
done

WORK_DIR=${SCRATCHDIR}/${PROJECT_NAME}
if [[ "$clean_start_flag" == "1" ]]; then
    echo "$(date +"%Y%m%d:%H-%M") * Removing existing project directory (--clean-start): $WORK_DIR"
    rm -rf "$WORK_DIR"
fi
mkdir -p $WORK_DIR
cd $WORK_DIR
MINSAR_RUN_START_EPOCH=$(date +%s)
export MINSAR_RUN_START_EPOCH

# create name including $TE for concise log file
template_file_dir=$(dirname "$template_file")          # create name including $TE for concise log file
if   [[ $template_file_dir == $TEMPLATES ]]; then
    template_print_name="\$TE/$(basename $template_file)"
elif [[ $template_file_dir == $SAMPLESDIR ]]; then
    template_print_name="\$SAMPLESDIR/$(basename $template_file)"
else
    template_print_name="$template_file"
fi
# A --single-node submission has already logged the command
log_target="${WORK_DIR}/log"
[[ -z "${MINSAR_COMMAND_LOGGED:-}" ]] || log_target=/dev/null
echo "#############################################################################################" | tee -a "$log_target"
# AOI runs re-exec with the template path. Log the command the user typed.
if [[ -n "${cli_command_aoi:-}" ]]; then
    log_invocation="$cli_command_aoi"
else
    log_invocation="$SCRIPT_NAME $template_print_name ${@:2}"
fi
echo "$(date +"%Y%m%d:%H-%M") * $log_invocation" | tee -a "$log_target"
cli_command=$(echo "$SCRIPT_NAME $template_print_name ${@:2}")

#Switches
chunks_flag=0
jobfiles_flag=1
stack_update_flag=0
orbit_download_flag=1

debug_flag=0
download_ECMWF_flag=1
download_ECMWgF_before_mintpy_flag=0

args=( "$@" )    # copy of command line arguments
POSITIONAL=()
cli_exclude_dates=""
cli_miaplpy_load_start=""
cli_miaplpy_load_end=""
cli_start_date=""
cli_end_date=""
cli_looks_args=()
cli_resolution=""
cli_template_options=()

# set defaults steps (insarmaps_flag and upload_flag are set to 0 if not given on command line or in template file )
download_flag=1
preprocess_flag=1
dem_flag=1
ifgram_flag=1
mintpy_flag=1
miaplpy_flag=0

download_method="burst2stack"
download_method_cli_flag=0
download_node=""
delta_lat=0
ingest_suffix_tag=""
ingest_suffix_opt=""
miaplpy_startstep=1
miaplpy_stopstep=9

# Track whether options were explicitly set on CLI
startstep_cli_flag=0
stopstep_cli_flag=0
isce_start_cli_flag=0
isce_stop_cli_flag=0
miaplpy_start_cli_flag=0
no_mintpy_cli_flag=0

skip_mintpy_flag=0
skip_miaplpy_flag=0
stack_project=""
stack_force_opt=""

srun_cmd="srun -n1 -N1 -A $JOBSCHEDULER_PROJECTNAME -p $QUEUENAME  -t 00:25:00 "
##################################

while [[ $# -gt 0 ]]
do
    key="$1"

    case $key in
        --start)
            startstep="$2"
            startstep_cli_flag=1
            shift # past argument
            shift # past value
            ;;
	--stop)
            stopstep="$2"
            stopstep_cli_flag=1
            shift
            shift
            ;;
	--dostep)
            startstep="$2"
            stopstep="$2"
            startstep_cli_flag=1
            stopstep_cli_flag=1
            shift
            shift
            ;;
        --mintpy)
            mintpy_flag=1
            shift
            ;;
        --no-mintpy)
            mintpy_flag=0
            no_mintpy_cli_flag=1
            shift
            ;;
        --isce-start)
            isce_start_cli="$2"
            isce_start_cli_flag=1
            shift
            shift
            ;;
        --isce-stop)
            ifgram_flag=1
            isce_stop_cli="$2"
            isce_stop_cli_flag=1
            shift
            shift
            ;;
        --isce-step)
            isce_start_cli="$2"
            isce_stop_cli="$2"
            isce_start_cli_flag=1
            isce_stop_cli_flag=1
            shift
            shift
            ;;
        --miaplpy)
            miaplpy_flag=1
            shift
            ;;
        --queue)
            export QUEUENAME="${MINSAR_NODE_QUEUE:-$2}"   # on a compute node: the queue of the node
            shift
            shift
            ;;
        --single-node)
            shift
            ;;
        --walltime)
            shift 2
            ;;
        --miaplpy-start)
            miaplpy_flag=1
            miaplpy_start_cli_flag=1
            miaplpy_startstep="$2"
            shift
            shift
            ;;
        --miaplpy-stop)
            miaplpy_flag=1
            miaplpy_stopstep="$2"
            shift
            shift
            ;;
        --miaplpy-step)
            miaplpy_flag=1
            miaplpy_start_cli_flag=1
            miaplpy_startstep="$2"
            miaplpy_stopstep="$2"
            shift
            shift
            ;;
        --insarmaps)
            insarmaps_flag=1
            shift
            ;;
        --no-insarmaps)
            insarmaps_flag=0
            shift
            ;;
        --upload)
            upload_flag=1
            shift
            ;;
        --no-upload)
            upload_flag=0
            shift
            ;;
        --backscatter)
            backscatter_flag=1
            shift
            ;;
        --no-backscatter)
            backscatter_flag=0
            shift
            ;;
        --no-orbit-download)
            orbit_download_flag=0
            shift
            ;;
        --sleep)
            sleep_time="$2"
            shift
            shift
            ;;
        --chunks)
            chunks_flag=1
            shift
            ;;
        --clean-start)
            shift
            ;;
        --debug)
            debug_flag=1
            shift
            ;;
        --skip-mintpy)
            skip_mintpy_flag=1
            shift
            ;;
        --skip-miaplpy)
            skip_miaplpy_flag=1
            shift
            ;;
        --stack)
            [[ $# -ge 2 && "$2" != -* ]] || { echo "Error: --stack requires a project name." >&2; exit 1; }
            stack_project="$2"
            shift 2
            ;;
        --force)
            stack_force_opt="--force"
            shift
            ;;
        --download-method)
            download_method=$2
            download_method_cli_flag=1
            shift 2
            ;;
        --download-node)
            download_node=$2
            shift 2
            ;;
        --delta-lat)
            # Consume numeric next arg if present; without arg (only --delta-lat) uses 0.2.
            if [[ $# -ge 2 ]] && [[ "$2" =~ ^-?[0-9]+(\.[0-9]+)?$ ]]; then
                delta_lat="$2"
                shift 2
            else
                delta_lat=0.2
                shift
            fi
            ;;
        --minsar.excludeDates|--exclude-dates)
            if [[ $# -lt 2 ]]; then
                echo "Error: $key requires a YYYYMMDD list (comma-separated)." >&2
                exit 1
            fi
            cli_exclude_dates="$2"
            shift 2
            ;;
        --miaplpy.load.startDate)
            if [[ $# -lt 2 || "$2" == -* ]]; then
                echo "Error: --miaplpy.load.startDate requires YYYYMMDD or auto." >&2
                exit 1
            fi
            cli_miaplpy_load_start="$2"
            shift 2
            ;;
        --miaplpy.load.endDate)
            if [[ $# -lt 2 || "$2" == -* ]]; then
                echo "Error: --miaplpy.load.endDate requires YYYYMMDD or auto." >&2
                exit 1
            fi
            cli_miaplpy_load_end="$2"
            shift 2
            ;;
        --rangeLooks|--range-looks|--topsStack.rangeLooks|--alos2Stack.rangeLooks|\
        --azimuthLooks|--azimuth-looks|--topsStack.azimuthLooks|--alos2Stack.azimuthLooks)
            [[ $# -ge 2 && "$2" != -* ]] || { echo "Error: $1 requires a number of looks." >&2; exit 1; }
            cli_looks_args+=("$1" "$2")
            shift 2
            ;;
        --all-swaths)
            echo "Error: --all-swaths was removed: use --alos2Stack.subswath \"1 2 3 4 5\" (the swaths of the scene)" >&2
            exit 1
            ;;
        --crop-azimuth)
            cli_template_options+=("alos2Stack.cropAzimuth" "yes")
            shift
            ;;
        --resolution)
            [[ $# -ge 2 && "$2" != -* ]] || { echo "Error: --resolution requires vfine, fine or coarse." >&2; exit 1; }
            cli_looks_args+=("$1" "$2")
            cli_resolution="$2"
            shift 2
            ;;
        --range-window|--azimuth-window)
            [[ $# -ge 2 && "$2" != -* ]] || { echo "Error: $1 requires a window size." >&2; exit 1; }
            [[ "$1" == "--range-window" ]] && cli_template_options+=("miaplpy.inversion.rangeWindow" "$2") || cli_template_options+=("miaplpy.inversion.azimuthWindow" "$2")
            shift 2
            ;;
        --mintpy.*|--minsar.*|--miaplpy.*|--topsStack.*|--stripmapStack.*|--alos2Stack.*|--asf.*)
            [[ $# -ge 2 ]] || { echo "Error: $1 requires a value." >&2; exit 1; }
            cli_template_options+=("${1#--}" "$2")
            shift 2
            ;;
        --start-date)
            if [[ $# -lt 2 || "$2" == -* ]]; then
                echo "Error: --start-date requires YYYYMMDD, YYYY-MM-DD or auto." >&2
                exit 1
            fi
            cli_start_date="$2"
            shift 2
            ;;
        --end-date)
            if [[ $# -lt 2 || "$2" == -* ]]; then
                echo "Error: --end-date requires YYYYMMDD, YYYY-MM-DD or auto." >&2
                exit 1
            fi
            cli_end_date="$2"
            shift 2
            ;;
        --suffix)
            if [[ $# -ge 2 ]] && [[ "$2" != -* ]]; then
                ingest_suffix_tag="$2"
                shift 2
            else
                ingest_suffix_tag="auto"
                shift
            fi
            ;;
        --template-dir|--template-dir=*)
            echo "Error: --template-dir is only for AOI mode (minsarApp.bash AOI NAME --template-dir DIR)." >&2
            exit 1
            ;;

        *)
            POSITIONAL+=("$1") # save it in an array for later
            shift # past argument
            ;;
esac
done
set -- "${POSITIONAL[@]}" # restore positional parameters

check_download_method_and_node

# Custom options go only onto templates an AOI run just wrote, not onto a template given by the user.
if [[ -n "$cli_command_aoi" ]]; then
    custom_py="${SCRIPT_DIR}/../utils/custom_template_options.py"
    custom_out="$(python3 "$custom_py" apply "$template_file")" || exit 1
    if [[ -n "$custom_out" ]]; then
        echo "$(date +"%Y%m%d:%H-%M") * python3 custom_template_options.py apply $template_print_name" | tee -a log
        printf '%s\n' "$custom_out" | tee -a log
    fi
fi

normalize_yyyymmdd() {
    local raw="$1"
    local label="$2"
    local compact="$raw"
    if [[ "$raw" == "auto" ]]; then
        printf 'auto'
        return 0
    fi
    if [[ "$raw" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
        compact="${raw//-/}"
    fi
    if [[ ! "$compact" =~ ^[0-9]{8}$ ]]; then
        echo "Error: ${label} requires YYYYMMDD, YYYY-MM-DD or auto, got ${raw}" >&2
        return 1
    fi
    if ! python3 -c 'import datetime,sys; datetime.datetime.strptime(sys.argv[1], "%Y%m%d")' "$compact"; then
        echo "Error: ${label} is not a calendar date: ${raw}" >&2
        return 1
    fi
    printf '%s' "$compact"
}

if [[ -n "$cli_exclude_dates" ]]; then
    exclude_dates_py="${SCRIPT_DIR}/../utils/template_exclude_dates.py"
    run_command "python3 ${exclude_dates_py} ${template_file} ${cli_exclude_dates} --merge"
fi
if [[ -n "$cli_start_date" ]]; then
    cli_start_date=$(normalize_yyyymmdd "$cli_start_date" "--start-date") || exit 1
fi
if [[ -n "$cli_end_date" ]]; then
    cli_end_date=$(normalize_yyyymmdd "$cli_end_date" "--end-date") || exit 1
fi
if [[ -n "$cli_miaplpy_load_start" && ! "$cli_miaplpy_load_start" =~ ^([0-9]{8}|auto)$ ]]; then
    echo "Error: --miaplpy.load.startDate requires YYYYMMDD or auto, got ${cli_miaplpy_load_start}" >&2
    exit 1
fi
if [[ -n "$cli_miaplpy_load_end" && ! "$cli_miaplpy_load_end" =~ ^([0-9]{8}|auto)$ ]]; then
    echo "Error: --miaplpy.load.endDate requires YYYYMMDD or auto, got ${cli_miaplpy_load_end}" >&2
    exit 1
fi
# --start-date/--end-date set the dates of the stage where processing starts:
# download period (default), miaplpy.load.* for --start miaplpy, mintpy.network.* for --start mintpy.
date_stage="download"
if [[ "${startstep:-}" == "mintpy" ]]; then
    date_stage="mintpy"
elif [[ "${startstep:-}" == "miaplpy" || ( "$miaplpy_start_cli_flag" == "1" && "$startstep_cli_flag" == "0" ) ]]; then
    date_stage="miaplpy"
fi
if [[ "$date_stage" == "miaplpy" ]]; then
    if [[ -n "$cli_start_date" && -n "$cli_miaplpy_load_start" && "$cli_start_date" != "$cli_miaplpy_load_start" ]]; then
        echo "Error: --start-date ${cli_start_date} and --miaplpy.load.startDate ${cli_miaplpy_load_start} differ." >&2
        exit 1
    fi
    if [[ -n "$cli_end_date" && -n "$cli_miaplpy_load_end" && "$cli_end_date" != "$cli_miaplpy_load_end" ]]; then
        echo "Error: --end-date ${cli_end_date} and --miaplpy.load.endDate ${cli_miaplpy_load_end} differ." >&2
        exit 1
    fi
    [[ -n "$cli_start_date" && -z "$cli_miaplpy_load_start" ]] && cli_miaplpy_load_start="$cli_start_date"
    [[ -n "$cli_end_date" && -z "$cli_miaplpy_load_end" ]] && cli_miaplpy_load_end="$cli_end_date"
fi
# Each date flag writes only its own key; an omitted side keeps the template value.
if [[ -n "$cli_miaplpy_load_start" ]]; then
    run_command "set_template_assignment \"${template_file}\" miaplpy.load.startDate ${cli_miaplpy_load_start}"
fi
if [[ -n "$cli_miaplpy_load_end" ]]; then
    run_command "set_template_assignment \"${template_file}\" miaplpy.load.endDate ${cli_miaplpy_load_end}"
fi
if [[ ( -n "$cli_start_date" || -n "$cli_end_date" ) && "$date_stage" != "miaplpy" ]]; then
    date_prefix="mintpy.network"
    if [[ "$date_stage" == "download" ]]; then
        create_template_array "$template_file"   # sets search_prefix (asf or ssaraopt)
        date_prefix="$search_prefix"
    fi
    if [[ -n "$cli_start_date" ]]; then
        run_command "set_template_assignment \"${template_file}\" ${date_prefix}.startDate ${cli_start_date}"
    fi
    if [[ -n "$cli_end_date" ]]; then
        run_command "set_template_assignment \"${template_file}\" ${date_prefix}.endDate ${cli_end_date}"
    fi
fi
if [[ -n "$cli_resolution" && "$date_stage" == "mintpy" ]]; then
    echo "USER ERROR: --resolution changes the ISCE looks: use --isce-start looks, not --start mintpy" >&2
    exit 1
fi
[[ -n "$cli_resolution" && "$date_stage" == "miaplpy" ]] && cli_looks_args+=("--window-only")   # ISCE does not run
[[ ${#cli_looks_args[@]} -gt 0 ]] && run_command "set_template_looks.py \"${template_file}\" ${cli_looks_args[*]}"
# Explicit --<family>.key value options are written last, so they win over the custom options file and the shortcuts.
if [[ ${#cli_template_options[@]} -gt 0 ]]; then
    run_command "set_template_options.py -- $(printf '%q ' "$template_file" "${cli_template_options[@]}")"
fi
run_command "set_minsar_aoi.py \"${template_file}\""
keep_template_date_if_unchanged "$template_file"
create_template_array "$template_file"

ingest_suffix_opt=""
[[ -n "$ingest_suffix_tag" ]] && ingest_suffix_opt="--suffix ${ingest_suffix_tag}"

product_sfx="$(get_product_suffix)"
if [[ -n "$product_sfx" ]]; then
    if [[ -n "$ingest_suffix_tag" ]]; then
        echo "Warning: minsar.product.suffix is set (${product_sfx#_}); ignoring CLI --suffix ${ingest_suffix_tag} (HE5 name already includes the product tag)" >&2
    fi
    ingest_suffix_opt=""
fi

# Refresh after possible --queue (QUEUENAME may have changed in the parse loop)
srun_cmd="srun -n1 -N1 -A $JOBSCHEDULER_PROJECTNAME -p $QUEUENAME  -t 00:25:00 "

if [[ ${#POSITIONAL[@]} -gt 1 ]]; then
    if [[ "$2" == -* ]]; then
        echo "Unknown option: $2"
    else
        echo "Unknown parameters provided: $2"
    fi
    exit 1
fi

# Validate incompatible option combinations before deriving defaults.
if [[ "$miaplpy_start_cli_flag" == "1" && "$startstep_cli_flag" == "1" && "$startstep" != "miaplpy" ]]; then
    echo "USER ERROR: Inconsistent options: --miaplpy-start requires --start miaplpy (or omit --start)." >&2
    exit 1
fi

if [[ "$isce_start_cli_flag" == "1" && "$startstep_cli_flag" == "1" && ( "$startstep" == "mintpy" || "$startstep" == "miaplpy" ) ]]; then
    echo "USER ERROR: Inconsistent options: --isce-start cannot be combined with --start $startstep." >&2
    exit 1
fi

link_stack "$stack_project" "$stack_force_opt" || exit 1

# Normalize start mode from explicit CLI ranges
if [[ "$miaplpy_start_cli_flag" == "1" && "$startstep_cli_flag" == "0" ]]; then
    startstep="miaplpy"
elif [[ "$isce_start_cli_flag" == "1" && "$startstep_cli_flag" == "0" ]]; then
    startstep="ifgram"
fi

if [[ $debug_flag == "1" ]]; then
   set -x
fi

# FA 8/2025: this should go into a function that adjusts defaults
if [[ -v template[minsar.upload_option] && "${template[minsar.upload_option]}" == "None" ]]; then
  unset 'template[minsar.upload_option]'
fi

# adjust switches according to template options if insarmaps_flag is not set
# first test if insarmaps_flag is set
if [[ ! -v insarmaps_flag ]]; then
   ## test if minsar.insarmaps_flag is set
   if [[ -n ${template[minsar.insarmaps_flag]+_} ]]; then
       if [[ ${template[minsar.insarmaps_flag]} == "True" ]]; then
           insarmaps_flag=1
       else
           insarmaps_flag=0
       fi
   else
       insarmaps_flag=0
   fi
fi

# adjust switches according to template options if upload_flag is not given on command line
if [[ ! -v upload_flag ]]; then
   if [[ -n ${template[minsar.upload_flag]+_} ]]; then
       if [[ ${template[minsar.upload_flag]} == "False" ]]; then
           upload_flag=0
       else
           upload_flag=1
       fi
   else
       upload_flag=1
   fi
fi

if [[ ! -v backscatter_flag ]]; then
   backscatter_flag=1
   [[ "${template[minsar.backscatter_flag]:-}" == "False" ]] && backscatter_flag=0
fi

if [ ! -z ${sleep_time+x} ]; then
  echo "sleeping $sleep_time secs before starting ..."
  sleep $sleep_time
fi

### get minsar variables from *template
if [[ -n ${template[minsar.insarmaps_dataset]} ]]; then
   insarmaps_dataset=${template[minsar.insarmaps_dataset]}
else
   insarmaps_dataset=geo
fi

set_download_method_from_template
if [[ -n "${template[minsar.remoteDataDir]:-}" ]]; then
    download_method="remote_data_dir"
fi

if [[ $startstep == "download" ]]; then
    download_flag=1
elif [[ $startstep == "preprocess" ]]; then
    download_flag=0
    preprocess_flag=1
elif [[ $startstep == "dem" ]]; then
    download_flag=0
    preprocess_flag=0
    dem_flag=1
elif [[ $startstep == "jobfiles" ]]; then
    download_flag=0
    preprocess_flag=0
    dem_flag=0
elif [[ $startstep == "ifgram" ]]; then
    download_flag=0
    preprocess_flag=0
    dem_flag=0
    jobfiles_flag=0
elif [[ $startstep == "mintpy" ]]; then
    download_flag=0
    preprocess_flag=0
    dem_flag=0
    jobfiles_flag=0
    ifgram_flag=0
elif [[ $startstep == "miaplpy" ]]; then
    download_flag=0
    preprocess_flag=0
    dem_flag=0
    jobfiles_flag=0
    ifgram_flag=0
    mintpy_flag=0
    miaplpy_flag=1
elif [[ $startstep != "" ]]; then
    echo "USER ERROR: startstep received value of "${startstep}". Exiting."
    exit 1
fi

if [[ $stopstep == "download" ]]; then
    preprocess_flag=0
    dem_flag=0
    jobfiles_flag=0
    ifgram_flag=0
    mintpy_flag=0
    miaplpy_flag=0
elif [[ $stopstep == "preprocess" ]]; then
    dem_flag=0
    jobfiles_flag=0
    ifgram_flag=0
    mintpy_flag=0
    miaplpy_flag=0
elif [[ $stopstep == "dem" ]]; then
    jobfiles_flag=0
    ifgram_flag=0
    mintpy_flag=0
    miaplpy_flag=0
elif [[ $stopstep == "jobfiles" ]]; then
    ifgram_flag=0
    mintpy_flag=0
    miaplpy_flag=0
elif [[ $stopstep == "ifgram" ]]; then
    mintpy_flag=0
    miaplpy_flag=0
elif [[ $stopstep == "mintpy" ]]; then
    miaplpy_flag=0
elif [[ $stopstep != "" && $stopstep != "miaplpy" ]]; then
    echo "stopstep received value of "${stopstep}". Exiting."
    exit 1
fi

# set isce_stop depending on coregistration method and workflow  (for Sentinel-1, for TSX/CSK/ENV we have --dostep ifgram but can be implemented)
if [[ ${template[topsStack.coregistration]} == "geometry" ]]; then 
    full_isce_run_stop=11
    partial_isce_run_stop=7
    if [[ ${template[topsStack.workflow]} == "slc" ]]; then
         full_isce_run_stop=8
         partial_isce_run_stop=8
    fi
else
    # for coregistration "NESD" or "auto" (default if not given)     
    full_isce_run_stop=16
    partial_isce_run_stop=12
    if [[ ${template[topsStack.workflow]} == "slc" ]]; then
         full_isce_run_stop=12
         partial_isce_run_stop=12
    fi
fi
alos2_partial_isce_run_stop=11   # rect_range_offset: last alosStack step MiaplPy needs

#############################################################
# Value only. The usual Sentinel-1 line comments ALOS2, TerraSAR-X, and COSMO-Skymed.
platform_str="${template[${search_prefix}.platform]:-}"
platform_str="${platform_str%%#*}"
platform_str="${platform_str#"${platform_str%%[![:space:]]*}"}"
platform_str="${platform_str%"${platform_str##*[![:space:]]}"}"
if [[ -z "$platform_str" ]]; then
   # assume TERRASAR-X if no platform is given (ssara_federated_query.py does not seem to work with --platform-TERRASAR-X)
   collectionName_str=$(grep collectionName $template_file | cut -d'=' -f2 || true)
   echo "$collectionName_str"
   platform_str="TERRASAR-X"
fi

if platform_is_alos2 "$platform_str"; then
    download_dir="$WORK_DIR/SLC_ORIG"
    # every granule is unpacked into SLC/YYMMDD as soon as it is downloaded (docs/download_alos2.md)
    [[ $download_method != "remote_data_dir" ]] && download_method="slc-unpack"
elif platform_is_nisar "$platform_str"; then
    set_nisar_gunw_steps
elif [[ $platform_str =~ COSMO-SKYMED|TERRASAR-X|ENVISAT ]]; then
    download_dir="$WORK_DIR/SLC_ORIG"
    # minsar.remoteDataDir (rsync) takes precedence over ssara
    [[ $download_method != "remote_data_dir" ]] && download_method="ssara-bash"
else
    # Sentinel-1: bursts in BURST, full SLCs (slc, ssara, remote) in SLC
    # download skipped and no --download-method: use what was downloaded (SLC before BURST);
    # only SAFE products count, not logs or .zip.part of an aborted download
    if [[ $download_flag == "0" && $download_method_cli_flag == "0" && $download_method != "remote_data_dir" ]]; then
        if compgen -G "$WORK_DIR/SLC/*.zip" > /dev/null || compgen -G "$WORK_DIR/SLC/*.SAFE" > /dev/null; then
            download_method="slc"
        elif compgen -G "$WORK_DIR/BURST/*" > /dev/null; then
            download_method="burst2stack"
        fi
    fi
    case "$download_method" in
        burst2safe|burst2stack)
            download_dir="$WORK_DIR/BURST"
            ;;
        *)
            download_dir="$WORK_DIR/SLC"
            ;;
    esac
fi
export MINSAR_DOWNLOAD_DIR="$download_dir"
set_default_download_node

# set preprocess_flag for Sentinel-1
if [[ $preprocess_flag == "1" && $platform_str == *"SENTINEL-1"*  ]]; then
    preprocess_flag=0
    if [[ $download_method == "burst2safe" ]]; then
        preprocess_flag=1
    fi # no preprocessing needed for burst2stack and slc
fi

# set isce_start/isce_stop from CLI + defaults
# NESD/auto full=16 partial=12; geometry full=11 partial=7 (slc workflow uses the shorter pair).
# --no-mintpy stops at partial (merge SLC). --isce-start without --isce-stop runs through full
# so a resume past the partial step (NESD 13, geometry 8) is not an inverted range.
isce_start="${isce_start_cli:-1}"
[[ "$isce_start" == "looks" ]] && { isce_start=$(update_looks_in_runfiles.py "$template_file" --print-step) || exit 1; }
if [[ "$isce_stop_cli_flag" == "1" ]]; then
    isce_stop="$isce_stop_cli"
elif [[ "$platform_str" == *"SENTINEL-1"* && "$no_mintpy_cli_flag" == "1" && "$isce_start" -le "$partial_isce_run_stop" ]]; then
    isce_stop="$partial_isce_run_stop"
elif platform_is_alos2 "$platform_str" && [[ "$no_mintpy_cli_flag" == "1" && "$isce_start" -le "$alos2_partial_isce_run_stop" ]]; then
    isce_stop="$alos2_partial_isce_run_stop"
else
    isce_stop="$full_isce_run_stop"
fi

# switch off mintpy for slc workflow, or when user explicitly limits ISCE range via --isce-stop
if [[ ${template[topsStack.workflow]} == "slc" || ${template[stripmapStack.workflow]} == "slc" || "$isce_stop_cli_flag" == "1" ]]; then
   mintpy_flag=0
elif platform_is_alos2 "$platform_str" && [[ ${template[alos2Stack.workflow]} == "slc" ]]; then
   mintpy_flag=0
fi

# Starting at ifgram or later does not need orbit download.
if [[ "$startstep" == "ifgram" || "$startstep" == "mintpy" || "$startstep" == "miaplpy" ]]; then
    orbit_download_flag=0
fi

# If endDate is explicitly set to a non-auto value, skip orbit download.
if [[ -v template[${search_prefix}.endDate] && "${template[${search_prefix}.endDate]}" != "auto" ]]; then
    orbit_download_flag=0
fi

echo "Switches: platform: <$platform_str> download_method: <$download_method> download_node: <$download_node> download_dir: <$download_dir>  chunks: <$chunks_flag>"
echo "Flags for processing steps:"
echo "download preprocess dem jobfiles ifgram mintpy miaplpy upload insarmaps"
echo "    $download_flag        $preprocess_flag       $dem_flag      $jobfiles_flag       $ifgram_flag       $mintpy_flag      $miaplpy_flag      $upload_flag       $insarmaps_flag"

echo ""
[[ "$ifgram_flag" == "1" ]] && echo "ISCE steps to process: $isce_start-$isce_stop"
[[ "$miaplpy_flag" == "1" && "$skip_miaplpy_flag" != "1" ]] && echo "MiaplPy steps to process: $miaplpy_startstep-$miaplpy_stopstep"

sleep 5

sync_aux_data_for_run restore

####################################
###       Processing Steps       ###
####################################

if [[ $download_flag == "1" ]]; then

    echo "Running.... generate_download_command.py $template_file --delta-lat $delta_lat --delta-lon 0.0"
    run_command "generate_download_command.py $template_file --delta-lat $delta_lat --delta-lon 0.0 --download-node $download_node"

    mkdir -p $download_dir

    if [[ $download_method == "burst2safe" ]]; then
        run_command "./download_burst2safe.sh  2>out_download_burst2safe.e 1>out_download_burst2safe.o"
    elif [[ "$download_method" == "burst2stack" ]]; then
        run_download_script download_burst2stack.sh
    elif [[ "$download_method" == "slc" ]]; then
        run_download_script download_slc.sh
    elif [[ "$download_method" == "slc-unpack" ]]; then
        run_download_script download_slc_unpack.sh
    elif [[ $download_method == "gunw" ]]; then
        run_command "./download_gunw.sh 2>out_download_gunw.e 1>out_download_gunw.o"
    elif [[ $download_method == "ssara-python" ]]; then
        cd $download_dir
        cmd=$(cat ../download_ssara_python.cmd)
        run_command "$cmd"
        cd ..
    elif [[ $download_method == "ssara-bash" ]]; then
        cd $download_dir
        cmd=$(cat ../download_ssara_bash.cmd)
        run_command "$cmd"
        cd ..
    elif [[ $download_method == "remote_data_dir" ]]; then
        cd $download_dir
        # FA debug note 1/2026: use -avzn for dry-run
        run_command "rsync -avz --progress --sparse ${template[minsar.remoteDataDir]} ."
        cd ..
    else
        echo "ERROR: Unknown download method <$download_method>, Exiting"
        exit 1
    fi

    # Remove S1 acquisitions affected by degraded burst sync
    if [[ $platform_str == *"SENTINEL-1"* && -d "$download_dir" ]]; then
        run_command "remove_problem_data.py $download_dir"
    fi

    # remove excluded dates
    if [[ ! -z $(grep "^minsar.excludeDates" $template_file) ]];  then
      date_string=$(grep ^minsar.excludeDates $template_file | awk -F = '{printf "%s\n",$2}')
      date_array=($(echo $date_string | tr ',' "\n"))
      echo "${date_array[@]}"

       for date in "${date_array[@]}"; do
           echo "Remove $date if exist"
           files="$download_dir/*$date*"
           echo "Removing: $files"
           rm -rf $files
       done
    fi

    # Drop dates burst_download excluded from the stack
    remove_excluded_dates_from_stack "$download_dir"
fi

# preprocess SLCs for non-Sentinel-1 platforms and burst2safe. No preprocessing needed for slc and burst2stack.
if [[ $preprocess_flag == "1" ]]; then
    if [[ $platform_str == *"SENTINEL-1"*  ]]; then
        if [[ $download_method == "burst2safe" ]]; then
            run_command "./pack_bursts.sh BURST"
        fi
    else
        if platform_is_alos2 "$platform_str"; then
            if [[ $download_method == "slc-unpack" ]] && ! compgen -G "$download_dir/*.zip" > /dev/null; then
                echo "All ALOS-2 granules were unpacked by the download job; skipping unpack_SLCs.py"
            else
                run_command "unpack_SLCs.py $download_dir --alos-stack --queue $QUEUENAME"
            fi
        else
            run_command "unpack_SLCs.py $download_dir --queue $QUEUENAME"
        fi
    fi
fi


if [[ $dem_flag == "1" ]]; then
    # Parsed template values already drop trailing comments. auto/None/empty means build DEM/.
    if platform_is_alos2 "$platform_str"; then
        demDir="${template[alos2Stack.demDir]:-}"
    elif [[ $platform_str =~ COSMO-SKYMED|TERRASAR-X|ENVISAT ]]; then
        demDir="${template[stripmapStack.demDir]:-}"
    else
        demDir="${template[topsStack.demDir]:-}"
    fi
    if [[ -n "$demDir" && "$demDir" != "auto" && "$demDir" != "None" ]]; then
       echo "Copying DEM from $demDir"
       rm -rf DEM
       if ! eval "cp -r $demDir DEM"; then
           echo "ERROR: failed to copy DEM from $demDir" >&2
           exit 1
       fi
    else
       # makeDEM
       dem_snwe_opt=$(alos2_dem_snwe_opt) || exit 1
       run_command "generate_makedem_command.py $template_file $dem_snwe_opt 2>out_generate_makedem_command.e 1>out_generate_makedem_command.o"
       run_command "cmd2jobfile.py ./makedem_sardem.sh --submit"
    fi
    if [[ "${template[minsar.zeroElevationDem]}" == "True" ]]; then
        run_command "make_zero_elevation_dem.py DEM --swap-in-place 2>out_make_zero_elevation_dem.e 1>out_make_zero_elevation_dem.o"
    fi
fi

if [[ $chunks_flag == "1" ]]; then
    # create string with minsar command options (could save options at beginning)
    set -- "${args[@]}"
    options=""
    while [[ $# -gt 0 ]]
    do
        key="$1"

        case $key in
            --start)
                options="$options --start $2"
                shift # past argument
                shift # past value
                ;;
            --stop)
                options="$options --stop $2"
                shift
                shift
                ;;
            --dostep)
                options="$options --dostep $2"
                shift
                shift
                ;;
            --mintpy)
                options="$options --mintpy"
                shift
                ;;
            --miaplpy)
                options="$options --miaplpy"
                shift
                ;;
            *)
                #POSITIONAL+=("$1") # save it in an array for later
                shift # past argument
                ;;
    esac
    done

    # generate chunk template files
    run_command "generate_chunk_template_files.py $template_file $options 2>out_generate_chunk_template_files.e 1>out_generate_chunk_template_files.o"

    echo "Submitting chunk minsar jobs:" | tee -a log
    cat $WORK_DIR/minsar_commands.txt | tee -a log
    exit_status=0
    bash $WORK_DIR/minsar_commands.txt || exit_status=$?
    if [[ $exit_status -ne 0 ]]; then
       echo "bash $WORK_DIR/minsar_commands.txt exited with a non-zero exit code ($exit_status). Exiting."
       exit 1;
    fi
    echo "Successfully submitted minsarApp.bash chunk jobs"
    exit 0
fi

if [[ $jobfiles_flag == "1" ]]; then
#############################################################
    if [[ $orbit_download_flag == "1" && $template_file == *"Sen"*  ]]; then
       # download new Sentinel-1 orbits from the ASF
       run_command "run_download_orbits_asf.bash"
    fi

    remove_excluded_dates_from_stack "$download_dir"

    pwd=`pwd`; echo "DIR: $pwd"
    reference_date_opt=""
    if [[ $platform_str == *"SENTINEL-1"* ]]; then
        # a complete existing stack is updated with the new dates; otherwise a new stack is created
        miaplpy_opt=""; [[ $miaplpy_flag == "1" ]] && miaplpy_opt="--miaplpy"
        stack_status=0
        check_stack_completeness.py "$WORK_DIR" --update --mintpy $miaplpy_opt --download-dir "$download_dir" || stack_status=$?
        # 0: complete, update; 1: incomplete, 2: no ISCE products: new stack; 3: complete, no new dates
        if [[ $stack_status == "3" ]]; then
            echo "No new data since the last run: nothing to process" | tee -a log
            exit 0
        elif [[ $stack_status != "0" ]]; then
            [[ $stack_status == "1" ]] && echo "Existing stack is incomplete, creating new stack: $WORK_DIR/missing_stack_files.txt" | tee -a log
            run_command "run_clean_dir.bash $PWD --runfiles --ifgram"
        else
            stack_update_flag=1
            stack_reference_date=$(get_reference_date)
            template_reference_date="${template[topsStack.referenceDate]:-auto}"
            if [[ "$template_reference_date" =~ ^[0-9]{8}$ && "$template_reference_date" != "$stack_reference_date" ]]; then
                echo "topsStack.referenceDate $template_reference_date differs from reference date of existing stack: $stack_reference_date" | tee -a log
                exit 1
            fi
            if [[ -f stackSentinel_options.txt ]]; then
                stack_options=$(create_runfiles.py $template_file --print-stack-options | tail -1)
                if [[ "$stack_options" != "$(cat stackSentinel_options.txt)" ]]; then
                    echo "Stack options differ from existing stack (stackSentinel_options.txt): $stack_options" | tee -a log
                    exit 1
                fi
            fi
            reference_date_opt="--reference-date $stack_reference_date"
        fi
    else
        run_command "run_clean_dir.bash $PWD --runfiles --ifgram"
    fi

    if [[ $template_file =~ (Tsx|Csk|Env) ]]; then
       BUFFOPT="PYTHONUNBUFFERED=1"
    fi
    if platform_is_alos2 "$platform_str"; then
        snwe=$(alos2_snwe_from_template) || exit 1
        run_command "get_alos2_swaths.py $snwe \"$WORK_DIR/SLC\" \"$template_file\""
    fi
    create_runfiles_status=0
    ( run_command "$BUFFOPT create_runfiles.py $template_file --jobfiles --queue $QUEUENAME $reference_date_opt" ) 2> >(tee out_create_jobfiles.e >&2) | tee out_create_jobfiles.o || create_runfiles_status=$?
    # stackSentinel.py found no date to add (new SAFE outside the date window, excluded or not covering the bbox)
    if [[ $stack_update_flag == "1" ]] && grep -q "No new acquisition found" out_create_jobfiles.o; then
        echo "No new data since the last run: nothing to process" | tee -a log
        exit 0
    fi
    [[ $create_runfiles_status == "0" ]] || exit 1
fi

# other looks for a processed dataset (--isce-start looks): write them into the existing configs / run files
if [[ ( ${#cli_looks_args[@]} -gt 0 || "${isce_start_cli:-}" == "looks" ) && $jobfiles_flag == "0" && $ifgram_flag == "1" ]]; then
    run_command "update_looks_in_runfiles.py $template_file --isce-start $isce_start"
fi

if [[ $ifgram_flag == "1" ]]; then

    remove_excluded_dates_from_stack "$download_dir"

    if [[ $template_file =~ (Tsx|Csk|Env) ]]; then
        OLD_PATH="$PATH"
        PATH="$ISCE_STACK/stripmapStack:$PATH"
        run_command "run_workflow.bash --dostep ifgram"
        PATH="$OLD_PATH"
    else
       if platform_is_alos2 "$platform_str" && [[ "$isce_stop_cli_flag" != "1" && -f "$WORK_DIR/run_files_list" ]] && [[ "$no_mintpy_cli_flag" != "1" || "$isce_start" -gt "$alos2_partial_isce_run_stop" ]]; then
           isce_stop=$(wc -l < "$WORK_DIR/run_files_list" | tr -d ' ')
           # MintPy reads the radar-coordinate files, not the *.geo files of the geocode step
           if [[ "$(tail -n 1 "$WORK_DIR/run_files_list")" == *_geocode && "$isce_start" -lt "$isce_stop" ]]; then
               isce_stop=$((isce_stop - 1))
           fi
       fi
       # run files of a stack update have fewer steps than those of a new stack
       if [[ $platform_str == *"SENTINEL-1"* && -f "$WORK_DIR/run_files_list" ]] && ! grep -q "unpack_topo_reference" "$WORK_DIR/run_files_list"; then
           stack_update_flag=1
       fi
       if [[ $stack_update_flag == "1" && "$isce_stop_cli_flag" != "1" ]]; then
           if [[ "$no_mintpy_cli_flag" == "1" ]]; then
               isce_stop=$(grep -n "merge_reference_secondary_slc" "$WORK_DIR/run_files_list" | cut -d: -f1)
           else
               isce_stop=$(wc -l < "$WORK_DIR/run_files_list" | tr -d ' ')
           fi
       fi
       workflow_status=0
       ( run_command "run_workflow.bash --start $isce_start --stop $isce_stop" ) || workflow_status=$?
       if [[ $workflow_status != "0" ]]; then
           if [[ $PROFILE_FLAG == "True" ]]; then summarize_resource_usage.py $template_file run_files || true; fi   # records the failed step
           nesd_fallback_allowed && switch_to_geometry_coregistration || { upload_failed_run_record; exit 1; }
           run_command "run_workflow.bash --start 1 --stop $isce_stop"
       fi
    fi

    if platform_is_alos2 "$platform_str"; then
        reference_date="${template[alos2Stack.referenceDate]}"
        [[ -z "$reference_date" || "$reference_date" == "auto" || "$reference_date" == "None" ]] && reference_date="${template[stripmapStack.referenceDate]}"
        [[ -z "$reference_date" || "$reference_date" == "auto" || "$reference_date" == "None" ]] && reference_date=$(basename "$(ls -d "$WORK_DIR"/SLC/[0-9][0-9][0-9][0-9][0-9][0-9] 2>/dev/null | sort | head -1)")
    else
        reference_date=$(get_reference_date)
    fi
    echo "Reference date: $reference_date" | tee reference_date_isce.txt

fi

########################
#       MintPy         #
########################
if [[ $mintpy_flag == "1" ]]; then

    mintpy_dir_name=$(get_mintpy_dir_name)

    if [[ $skip_mintpy_flag != "1" ]]; then
        if platform_is_alos2 "$platform_str"; then
            run_command "add_alos2_track_number.py $template_file"
        fi
        # an existing ifgramStack.h5 is reused by MintPy unless the stack has new pairs
        if [[ $platform_str == *"SENTINEL-1"* && ( $stack_update_flag == "1" || ! -f "$mintpy_dir_name/inputs/ifgramStack.h5" ) ]]; then
            stack_status=0
            check_stack_completeness.py "$WORK_DIR" --mintpy || stack_status=$?
            if [[ $stack_status != "0" ]]; then
                echo "Files needed by MintPy are missing: $WORK_DIR/missing_stack_files.txt" | tee -a log
                exit 1
            fi
        fi
        # regenerate jobfile with dated mintpy dir name, then run MintPy
        run_command "create_mintpy_jobfile.py $template_file $mintpy_dir_name"
        rm -f smallbaseline_wrapper*.{e,o}    # stale logs fail check_job_outputs.py
        run_command "run_workflow.bash --dostep mintpy"
    fi

    # ALOS-2: the SLCs the viewer reads are made by the MiaplPy prep job
    if [[ $backscatter_flag == "1" ]] && ! platform_is_alos2 "$platform_str"; then
        run_command "cmd2jobfile.py --submit -- create_backscatter_viewer.py $template_file --project-dir $WORK_DIR --outdir $mintpy_dir_name/pic/backscatter"
        run_command "create_html.py $mintpy_dir_name/pic"    # the MintPy job wrote index.html before the viewer existed
    fi

    # summarize profiling logs
    if [[ $PROFILE_FLAG == "True" ]]; then
        run_command "summarize_resource_usage.py $template_file SLC run_files --outdir ${mintpy_dir_name}/pic"
    fi

    ## insarmaps
    if [[ $insarmaps_flag == "1" ]]; then
        run_command "create_ingest_insarmaps_jobfile.py $mintpy_dir_name --dataset geo --quiet-summary ${ingest_suffix_opt}"

        ingest_insarmaps_jobfile=$(ls -t ingest_insar*job | head -n 1)
        run_command "run_workflow.bash --jobfile $PWD/$ingest_insarmaps_jobfile"
    fi

    # upload mintpy directory
    if [[ $upload_flag == "1" ]]; then
        run_command "upload_data_products.py $mintpy_dir_name ${template[minsar.upload_option]} --quiet-summary"
    fi

fi

########################
#       MiaplPy        #
########################
if [[ $miaplpy_flag == "1" ]]; then

    ## remove directory with reference data which should not be here ( https://github.com/geodesymiami/rsmas_insar/issues/568)
    #if [[ $template_file == *"Tsx"*  ]] || [[ $template_file == *"Csk"*  ]]; then
    #   dir=$(find merged/SLC/ -type f -path '*/referenceShelve/data.rsc' -printf '%h\n' | sed 's|/referenceShelve$||')
    #   [ -n "$dir" ] && rm -r "$dir"
    #fi

    check_linked_stack || exit 1
    miaplpy_swaths=$(get_alos2_miaplpy_swaths) || exit 1
    for miaplpy_swath in $miaplpy_swaths; do    # ALOS-2 subset over several swaths: one run per swath; else one pass ("-")
    miaplpy_dir_name=$(get_miaplpy_dir_name)
    [[ "$miaplpy_swath" != "-" ]] && miaplpy_dir_name="${miaplpy_dir_name}_swath${miaplpy_swath}"
    network_type=$(get_network_type)
    network_dir=${miaplpy_dir_name}/network_${network_type}

    if [[ $skip_miaplpy_flag != "1" ]]; then
       # remove slcStack.h5 if exist and create miaplpy jobfiles  (FA 8/25: we may want to remove entire miaplpy folder)

       # step 1 loads the SLCs
       if [[ $platform_str == *"SENTINEL-1"* && ( "$miaplpy_startstep" -eq 1 || ! -f "$miaplpy_dir_name/inputs/slcStack.h5" ) ]]; then
           stack_status=0
           check_stack_completeness.py "$WORK_DIR" --miaplpy --download-dir "$download_dir" || stack_status=$?
           if [[ $stack_status != "0" ]]; then
               echo "Files needed by MiaplPy are missing: $WORK_DIR/missing_stack_files.txt" | tee -a log
               exit 1
           fi
       fi
       # alosStack SLCs are not flattened and have no full-resolution geometry
       if platform_is_alos2 "$platform_str" && [[ "$miaplpy_startstep" -eq 1 ]]; then
           run_alos2_miaplpy_prep_job "$miaplpy_swath"
       fi
       run_command "clean_miaplpy_from_step.bash ${network_dir} --step ${miaplpy_startstep}"
       rm -f create_miaplpy_jobfiles*.{e,o}    # stale logs fail check_job_outputs.py
       run_command "create_jobfile_to_generate_miaplpy_jobfiles.py $template_file $miaplpy_dir_name"
       run_command "run_workflow.bash $template_file --jobfile $PWD/create_miaplpy_jobfiles.job"

       [[ "$miaplpy_startstep" -gt 1 ]] && check_miaplpy_attributes "$miaplpy_dir_name" "$network_dir"

       # Resize run_05 unwrap packing when start <= 5 (before unwrap).
       if [[ "$miaplpy_startstep" -le 5 ]]; then
           if [[ "$miaplpy_startstep" -eq 1 ]]; then
               run_command "run_workflow.bash $template_file --dir $miaplpy_dir_name --start 1 --stop 1"
               check_miaplpy_attributes "$miaplpy_dir_name" "$network_dir"
               run_command "resize_miaplpy_unwrap_jobfiles.py $miaplpy_dir_name"
               if [[ "$miaplpy_stopstep" != "1" ]]; then
                   run_command "run_workflow.bash $template_file --dir $miaplpy_dir_name --start 2 --stop $miaplpy_stopstep"
               fi
           else
               run_command "resize_miaplpy_unwrap_jobfiles.py $miaplpy_dir_name"
               run_command "run_workflow.bash $template_file --dir $miaplpy_dir_name --start $miaplpy_startstep --stop $miaplpy_stopstep"
           fi
       else
           run_command "run_workflow.bash $template_file --dir $miaplpy_dir_name --start $miaplpy_startstep --stop $miaplpy_stopstep"
       fi
    fi

    if [[ $platform_str == *"SENTINEL-1"* ]]; then
        run_command "flip_sign_bperp.py ${miaplpy_dir_name}/inputs/slcStack.h5"
    fi

    # create and run save_hdf5 jobfile (only when running full miaplpy through step 9)
    if [[ "$miaplpy_stopstep" == "9" ]]; then
        # Debugging / resume after outage: stale SLURM logs confuse check_job_outputs on step 10 re-run.
        if [[ "$skip_miaplpy_flag" == "1" ]]; then
            rm -f "${network_dir}/run_files/"*run_10_save_hdfeos5_radar*.{e,o}
        fi
        run_command "create_save_hdfeos5_jobfile.py  $template_file $network_dir --outdir $network_dir/run_files --outfile run_10_save_hdfeos5_radar_0 --queue $QUEUENAME"
        run_command "run_workflow.bash $template_file --dir $miaplpy_dir_name --start 10"

        [[ $backscatter_flag == "1" ]] && run_command "cmd2jobfile.py --submit -- create_backscatter_viewer.py $template_file --project-dir $WORK_DIR --outdir $network_dir/pic/backscatter"

        # create index.html with all images
        run_command "create_html.py ${network_dir}/pic"

    fi

    # summarize profiling logs
    if [[ $PROFILE_FLAG == "True" ]]; then
        run_command "summarize_resource_usage.py $template_file SLC run_files ${network_dir}/run_files --outdir ${network_dir}/pic"
    fi

    ## insarmaps
    if [[ $insarmaps_flag == "1" && "$miaplpy_stopstep" == "9" ]]; then
        run_command "create_ingest_insarmaps_jobfile.py $network_dir --dataset $insarmaps_dataset --quiet-summary ${ingest_suffix_opt}"

        # run jobfile
        ingest_insarmaps_jobfile=$(ls -t ingest_insar*job | head -n 1)
        run_command "run_workflow.bash --jobfile $PWD/$ingest_insarmaps_jobfile"

    fi

    # upload data products
    if [[ $upload_flag == "1" ]]; then
        if [[ "$miaplpy_stopstep" == "1" ]]; then
            run_command "upload_data_products.py ${miaplpy_dir_name}/inputs ${template[minsar.upload_option]} --quiet-summary"
        else
            run_command "upload_data_products.py $network_dir ${template[minsar.upload_option]} --quiet-summary"
        fi
    fi
    done

fi

sync_aux_data_for_run archive

########################
#   Summarize results
########################

echo "Yup! That's all from minsarApp.bash."
echo

echo "### Files produced: ###"

print_summary --filesize "$template_file"

print_removed_dates "$WORK_DIR"

# AOI entry: replay the invocation the user typed. Template-first: the stack command.
if [[ -n "${cli_command_aoi:-}" ]]; then
    echo
    echo "#################################"
    echo "### Command: $cli_command_aoi"
else
    echo "### Command: $cli_command"
fi
print_summary "$template_file" "$mintpy_flag" "$miaplpy_flag"

