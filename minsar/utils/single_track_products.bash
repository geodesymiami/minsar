#!/usr/bin/env bash
# single_track_products.bash
# Download products for one LOS track (no asc/desc pair): geocode, optional GeoPackage,
# data_files.txt, download_commands.txt, insarmaps.log and overlay pages in <site>/<mintpy|miaplpy...>[_DS]_<asc|desc>/, upload.

set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

source ${SCRIPT_DIR}/../lib/utils.sh
# platforms_defaults.bash (pulled in by utils.sh when bootstrapping) overwrites SCRIPT_DIR
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source ${SCRIPT_DIR}/../lib/horzvert_timeseries_utils.sh

if [[ "$1" == "--help" || "$1" == "-h" ]]; then
    helptext="
usage: $SCRIPT_NAME [-h] DIR_OR_FILE [--ref-lalo LAT LON] [--lat-step S] [--dataset DS] [--save-qgis | --save-qgis-all] [--no-upload]

Geocodes one LOS time series (if radar-coded), writes data_files.txt and download_commands.txt
(wget lines) into <site>/<processing dir>[_DS]_<asc|desc>/ and uploads that dir to Jetstream.

options:
  -h, --help                       show this help
  --ref-lalo LAT LON               re-reference the input (also LAT,LON)
  --lat-step S                     geocode latitude step for radar-coded input (default 0.0008)
  --dataset DS                     HE5 in a directory: PS, DS, filtDS, filt*DS, geo
  --save-qgis, --save_qgis         GeoPackage for the geocoded .he5
  --save-qgis-all, --save_qgis_all GeoPackage also for the radar-coded .he5
  --no-upload                      skip Jetstream upload

Examples:
  $SCRIPT_NAME TamboraAlos2D25/mintpy_56_10_201502_202503 --save-qgis
  $SCRIPT_NAME TamboraAlos2D25/mintpy_56_10_201502_202503 --save-qgis-all --no-upload
  $SCRIPT_NAME LengaiSenD152/miaplpy_202504_202610 --ref-lalo -2.72185 35.94679 --lat-step 0.0002 --dataset DS --save-qgis
"
    printf "$helptext"
    exit 0
fi

WORK_DIR="$PWD"
echo "$(date +"%Y%m%d:%H-%M") * $SCRIPT_NAME $*" >> "$WORK_DIR/log"

ref_lalo=()
lat_step=""
dataset=""
save_qgis_mode="off"
upload_flag=1
positional=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --ref-lalo)
            shift
            while [[ $# -gt 0 && "$1" != --* && ${#ref_lalo[@]} -lt 2 ]]; do
                ref_lalo+=("$1")
                shift
                [[ "${ref_lalo[0]}" == *,* ]] && break
            done
            ;;
        --lat-step)
            [[ $# -lt 2 ]] && { echo "Error: --lat-step requires a value" >&2; exit 1; }
            lat_step="$2"
            shift 2
            ;;
        --dataset)
            [[ $# -lt 2 ]] && { echo "Error: --dataset requires a value" >&2; exit 1; }
            dataset="$2"
            shift 2
            ;;
        --save-qgis|--save_qgis)
            [[ "$save_qgis_mode" != "off" ]] && { echo "Error: use only one of --save-qgis or --save-qgis-all" >&2; exit 1; }
            save_qgis_mode="geo"
            shift
            ;;
        --save-qgis-all|--save_qgis_all)
            [[ "$save_qgis_mode" != "off" ]] && { echo "Error: use only one of --save-qgis or --save-qgis-all" >&2; exit 1; }
            save_qgis_mode="all"
            shift
            ;;
        --no-upload)
            upload_flag=0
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

if [[ ${#positional[@]} -ne 1 ]]; then
    echo "Error: exactly one DIR_OR_FILE is required (got ${#positional[@]})" >&2
    exit 1
fi

REF_LAT=""
REF_LON=""
if [[ ${#ref_lalo[@]} -eq 1 ]]; then
    IFS=',' read -r REF_LAT REF_LON <<< "${ref_lalo[0]}"
elif [[ ${#ref_lalo[@]} -eq 2 ]]; then
    REF_LAT="${ref_lalo[0]}"
    REF_LON="${ref_lalo[1]}"
fi
num_re='^-?[0-9]+\.?[0-9]*$'
if [[ ${#ref_lalo[@]} -gt 0 ]] && ! [[ "$REF_LAT" =~ $num_re && "$REF_LON" =~ $num_re ]]; then
    echo "Error: --ref-lalo requires numeric lat,lon (e.g. --ref-lalo 36.87 25.94)" >&2
    exit 1
fi
if [[ -n "$lat_step" ]] && ! [[ "$lat_step" =~ ^[0-9]*\.?[0-9]+$ ]]; then
    echo "Error: --lat-step must be a positive number (got '$lat_step')" >&2
    exit 1
fi
case "$dataset" in
    ""|PS|DS|filtDS|"filt*DS"|geo) ;;
    *) echo "Error: --dataset '$dataset' not valid. Allowed: PS, DS, filtDS, filt*DS, geo" >&2; exit 1 ;;
esac

if ! DIR_OR_FILE=$(hv_append_youngest_network_dir "${positional[0]}"); then exit 1; fi
FILE=$(resolve_he5_or_dataset "$DIR_OR_FILE" "$dataset")
if ! FILE=$(hv_he5_radar_los_path "$FILE"); then exit 1; fi
if ! FILE=$(hv_promote_short_he5_to_corner_filename "$(realpath "$FILE")"); then exit 1; fi
FILE=$(realpath "$FILE")
echo "Input: $FILE"

orbit_direction=$(HV_HE5="$FILE" python3 -c "import os; from mintpy.utils import readfile; print(readfile.read_attribute(os.environ['HV_HE5']).get('ORBIT_DIRECTION', ''))")
case "${orbit_direction,,}" in
    asc*) orbit_suffix="asc" ;;
    desc*) orbit_suffix="desc" ;;
    *) echo "Error: ORBIT_DIRECTION not ASCENDING/DESCENDING in $FILE (got '$orbit_direction')" >&2; exit 1 ;;
esac

dataset_token=$(hv_dataset_token_from_name "$FILE")
PROJECT_DIR=$(get_base_projectname "$DIR_OR_FILE")
method_dir=$(hv_extract_processing_method_dir "$DIR_OR_FILE" || true)
[[ -z "$method_dir" ]] && method_dir="mintpy"
[[ -n "$dataset_token" ]] && method_dir="${method_dir}_${dataset_token}"
PRODUCT_REL="${PROJECT_DIR}/${method_dir}_${orbit_suffix}"
PRODUCT_DIR="${WORK_DIR}/${PRODUCT_REL}"
mkdir -p "$PRODUCT_DIR"
echo "$(date +"%Y%m%d:%H-%M") * $SCRIPT_NAME ${positional[*]}" >> "$PRODUCT_DIR/log"
echo "Product dir: $PRODUCT_REL"

if [[ -n "$REF_LAT" ]]; then
    reference_point_hdfeos5.bash "$FILE" --ref-lalo "$REF_LAT" "$REF_LON"
fi

GEO=$(hv_geo_product_path "$FILE")
if ! hv_he5_is_geocoded "$FILE"; then
    lat_step="${lat_step:-0.0008}"
    if [[ -n "$REF_LAT" ]]; then
        lalo_ref_lat="$REF_LAT"
    else
        lalo_ref_lat=$(HV_HE5="$FILE" python3 -c "import os; from mintpy.utils import readfile; print(readfile.read_attribute(os.environ['HV_HE5'])['REF_LAT'])")
    fi
    lon_step=$(compute_lon_step "$lalo_ref_lat" "$lat_step")
    if need_geocode "$FILE" "$GEO" "$lat_step" "$lon_step"; then
        geocode.py "$FILE" --lalo-step "$lat_step" "$lon_step"
    fi
elif [[ -n "$lat_step" ]]; then
    echo "Input is already geocoded; --lat-step ignored"
fi

if [[ "$save_qgis_mode" != "off" ]]; then
    hv_save_qgis_he5 "$GEO"
    if [[ "$save_qgis_mode" == "all" && "$GEO" != "$FILE" ]]; then
        hv_save_qgis_he5 "$FILE"
    fi
fi

hv_finish_single_track_run "$PRODUCT_DIR" "$FILE" "$GEO" "$save_qgis_mode" "$upload_flag" "$PRODUCT_DIR"
echo "Wrote $PRODUCT_REL/download_commands.txt"
