#set -eo pipefail
###################################################################################
function create_template_array() {
mapfile -t array < <(grep -e '^asf\.' -e ^ssaraopt -e ^minsar -e ^mintpy -e ^miaplpy -e ^topsStack -e ^stripmapStack -e ^alos2Stack -e ^acquisition_mode -e ^raw_image_dir "$1")
declare -gA template
for item in "${array[@]}"; do
  #echo "item: <$item>"
  IFS='=' ; read -a arr1 <<< "$item"
  item="${arr1[1]}"
  IFS='#' ; read -a arr2 <<< "$item"
  key="${arr1[0]}"
  key=$(echo $key | tr -d ' ')
  value="${arr2[0]}"
  shopt -s extglob
  value="${value##*( )}"          # Trim leading whitespaces
  value="${value%%*( )}"          # Trim trailing whitespaces
  shopt -u extglob
  #echo "key, value: <$key> <$value>"
  if [ ! -z "$key"  ]; then
     template[$key]="$value"
  fi
unset IFS
done
set_search_prefix "$1"
}

###########################################
# True for a platform served by ASF (Sentinel-1, ALOS, NISAR).
function platform_is_asf() {
    local raw="${1:-}"
    raw="${raw%%#*}"
    raw="${raw//,/ }"
    local token
    read -r token _ <<< "$raw"
    token=$(printf '%s' "$token" | tr '[:lower:]' '[:upper:]' | tr -d '_-')
    [[ "$token" == SENTINEL1* || "$token" == S1* || "$token" == ALOS* || "$token" == NISAR* ]]
}

###########################################
# Sets search_prefix: asf for ASF platforms, ssaraopt for the ones downloaded with ssara.
function set_search_prefix() {
    local file="$1" key has_asf=0 has_ssaraopt=0 platform
    for key in "${!template[@]}"; do
        [[ "$key" == asf.* ]] && has_asf=1
        [[ "$key" == ssaraopt.* ]] && has_ssaraopt=1
    done
    if [[ $has_asf == 1 && $has_ssaraopt == 1 ]]; then
        echo "Error: both asf.* and ssaraopt.* options in $file" >&2
        exit 1
    fi
    search_prefix="asf"
    [[ $has_ssaraopt == 1 ]] && search_prefix="ssaraopt"
    platform="${template[${search_prefix}.platform]:-}"
    [[ -z "$platform" ]] && return 0
    if [[ $search_prefix == "ssaraopt" ]] && platform_is_asf "$platform"; then
        echo "Error: ssaraopt.* is not valid for ASF platform $platform (asf.* expected): $file" >&2
        echo "Fix: sed -i.bak -E 's/^([[:space:]]*)ssaraopt\./\1asf./' $file" >&2
        exit 1
    fi
    if [[ $search_prefix == "asf" ]] && ! platform_is_asf "$platform"; then
        echo "Error: asf.* is not valid for platform $platform (ssaraopt.* expected): $file" >&2
        echo "Fix: sed -i.bak -E 's/^([[:space:]]*)asf\./\1ssaraopt./' $file" >&2
        exit 1
    fi
    return 0
}

###########################################
# True only when the platform value itself is ALOS2 or ALOS-2.
# A comment that mentions ALOS2 (the usual Sentinel-1 platform line) does not match.
function platform_is_alos2() {
    local raw="${1:-}"
    raw="${raw%%#*}"
    raw="${raw#"${raw%%[![:space:]]*}"}"
    local token
    read -r token _ <<< "$raw"
    token=$(printf '%s' "$token" | tr '[:lower:]' '[:upper:]' | tr -d '-')
    [[ "$token" == "ALOS2" ]]
}

###########################################
function platform_is_nisar() {
    local raw="${1:-}"
    raw="${raw%%#*}"
    local token
    read -r token _ <<< "$raw"
    token=$(printf '%s' "$token" | tr '[:lower:]' '[:upper:]')
    [[ "$token" == "NISAR" ]]
}

###########################################
# NISAR GUNW: interferograms come from the ASF, so no SLC preprocessing, run files or ISCE steps.
function set_nisar_gunw_steps() {
    local level="${template[asf.processingLevel]:-GUNW}"
    level=$(printf '%s' "$level" | tr '[:lower:]' '[:upper:]')
    if [[ "$level" != "GUNW" && "$level" != "NONE" && "$level" != "AUTO" ]]; then
        echo "ERROR: asf.processingLevel = $level is not supported for NISAR (GUNW), Exiting" >&2
        exit 1
    fi
    if [[ $miaplpy_flag == "1" ]]; then
        echo "ERROR: MiaplPy is not available for NISAR GUNW, Exiting" >&2
        exit 1
    fi
    download_dir="$WORK_DIR/interferograms"
    download_method="gunw"
    preprocess_flag=0
    jobfiles_flag=0
    ifgram_flag=0
    backscatter_flag=0    # GUNW projects hold no SLC
}

###########################################
# mintpy_gunw, followed by the first and last GUNW date (YYYYMM-YYYYMM) for mintpyDir.addition = date.
function get_nisar_mintpy_dir_name() {
    local name="mintpy_gunw" first last
    local -a dates=()
    if [[ "${template[minsar.mintpyDir.addition]:-}" == "date" ]]; then
        mapfile -t dates < <(ls "$WORK_DIR"/interferograms/NISAR*.h5 2>/dev/null | sed -E 's/.*_([0-9]{8})T[0-9]{6}_[0-9]{8}T[0-9]{6}_([0-9]{8})T[0-9]{6}_[0-9]{8}T[0-9]{6}_.*/\1 \2/' | tr ' ' '\n' | sort -u)
        if [[ ${#dates[@]} -eq 0 ]]; then
            echo "ERROR: no NISAR*.h5 in $WORK_DIR/interferograms" >&2
            return 1
        fi
        first="${dates[0]}"; last="${dates[${#dates[@]}-1]}"
        name="${name}_${first:0:6}-${last:0:6}"
    fi
    echo "${name}$(get_product_suffix)"
}

###########################################
# south,north,west,east of the area that selects the data: minsar.aoi, else mintpy.subset.lalo, else miaplpy.subset.lalo.
function alos2_snwe_from_template() {
    local key raw=""
    for key in minsar.aoi mintpy.subset.lalo miaplpy.subset.lalo; do
        raw="${template[$key]:-}"
        raw="${raw// /}"
        [[ -n "$raw" && "$raw" != "auto" && "$raw" != "no" && "$raw" != "None" && "$raw" != "0:0,0:0" ]] && break
        raw=""
    done
    if [[ -z "$raw" ]]; then
        echo "Error: no area: set minsar.aoi" >&2
        return 1
    fi
    local lat="${raw%%,*}"
    local lon="${raw#*,}"
    printf '%s,%s\n' "${lat//:/,}" "${lon//:/,}"
}

###########################################
function set_template_assignment() {
# Replace the value on the last uncommented "KEY = VALUE" line. Keeps spacing and any trailing comment.
# Appends "KEY = VALUE" when the key is missing. Later template lines override earlier ones.
    local file="$1"
    local key="$2"
    local value="$3"
    python3 - "$file" "$key" "$value" <<'PY'
import re
import sys

path, key, value = sys.argv[1:]
with open(path, encoding="utf-8") as handle:
    text = handle.read()
pattern = re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(\S+)", re.M)
matches = list(pattern.finditer(text))

if not matches:
    if text and not text.endswith("\n"):
        text += "\n"
    updated = text + f"{key} = {value}\n"
else:
    last = matches[-1]
    updated = text[:last.start()] + last.group(1) + value + text[last.end():]
if updated != text:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(updated)
PY
}

###########################################
# An AOI rerun rewrites the template; when the result equals the template before the run, give it back its date.
# MINSAR_TEMPLATES_BEFORE_RUN (minsarapp_aoi_entry.py): lines "mtime_ns sha256 path".
function keep_template_date_if_unchanged() {
    [[ -n "${MINSAR_TEMPLATES_BEFORE_RUN:-}" ]] || return 0
    python3 - "$1" <<'PY'
import hashlib
import os
import sys

path = os.path.realpath(sys.argv[1])
for line in os.environ["MINSAR_TEMPLATES_BEFORE_RUN"].splitlines():
    mtime_ns, sha, before_path = line.split(" ", 2)
    if before_path != path:
        continue
    with open(path, "rb") as handle:
        if hashlib.sha256(handle.read()).hexdigest() == sha:
            os.utime(path, ns=(os.stat(path).st_atime_ns, int(mtime_ns)))
PY
}

###########################################
# ALOS-2 swaths that get their own MiaplPy run (miaplpy.subset.lalo over several ScanSAR swaths), e.g. "2 1".
# "-" for one run without a swath: other platforms, or the subset in one swath.
function get_alos2_miaplpy_swaths() {
    local swaths="-"
    if platform_is_alos2 "$platform_str"; then
        swaths=$(prep_alos2_slc_for_miaplpy.py "$template_file" --list-swaths) || return 1
        [[ "$swaths" == *" "* ]] || swaths="-"
    fi
    echo "$swaths"
}

###########################################
# --sarvey, --sarvey-subset, --no-miaplpy and --start/--stop sarvey against the other options, before the template is changed.
function check_sarvey_options() {
    if [[ "$no_miaplpy_cli_flag" == "1" && "$miaplpy_flag" == "1" ]]; then
        echo "USER ERROR: Inconsistent options: --no-miaplpy cannot be combined with --miaplpy or --miaplpy-start/stop/step." >&2
        exit 1
    fi
    if [[ "$no_miaplpy_cli_flag" == "1" && "$sarvey_flag" != "1" && "${startstep:-}" == "miaplpy" ]]; then
        echo "USER ERROR: Inconsistent options: --no-miaplpy cannot be combined with --start miaplpy without --sarvey." >&2
        exit 1
    fi
    if [[ "${startstep:-}" == "sarvey" && -n "$cli_start_date$cli_end_date" ]]; then
        echo "USER ERROR: --start-date and --end-date have no effect with --start sarvey: set the dates in sarvey_*/config.json." >&2
        exit 1
    fi
    if [[ -n "$sarvey_subset" && "$sarvey_flag" != "1" && "${startstep:-}" != "sarvey" && "${stopstep:-}" != "sarvey" ]]; then
        echo "USER ERROR: --sarvey-subset requires --sarvey or --start sarvey." >&2
        exit 1
    fi
    local num='-?[0-9]+(\.[0-9]+)?'
    if [[ -n "$sarvey_subset" && ! "$sarvey_subset" =~ ^$num:$num,$num:$num$ ]]; then
        echo "USER ERROR: --sarvey-subset requires S:N,W:E, got $sarvey_subset" >&2
        exit 1
    fi
}

###########################################
# SARvey reads the inputs of MiaplPy step 1: --sarvey runs MiaplPy, with --no-miaplpy only step 1.
function set_sarvey_flags() {
    [[ "${startstep:-}" == "sarvey" || "${stopstep:-}" == "sarvey" ]] && sarvey_flag=1
    if [[ "$sarvey_flag" == "1" ]]; then
        miaplpy_flag=1
        [[ "$no_miaplpy_cli_flag" == "1" ]] && miaplpy_stopstep=1
        [[ -n "${stopstep:-}" && "$stopstep" != "sarvey" ]] && sarvey_flag=0
    fi
    return 0
}

###########################################
# SARvey, insarmaps ingest and upload for each MiaplPy directory of the run.
function run_sarvey_steps() {
    local swaths swath miaplpy_dir sarvey_dir suffix suffix_opt="" subset_opt
    # the product suffix is not in the SARvey dataset name; "auto" is a MiaplPy coherence tag
    suffix="${product_sfx#_}"
    [[ -z "$suffix" && "$ingest_suffix_tag" != "auto" ]] && suffix="$ingest_suffix_tag"
    [[ -n "$suffix" ]] && suffix_opt="--suffix $suffix"

    swaths=$(get_alos2_miaplpy_swaths) || exit 1
    for swath in $swaths; do
        miaplpy_dir=$(get_miaplpy_dir_name)
        [[ "$swath" != "-" ]] && miaplpy_dir="${miaplpy_dir}_swath${swath}"
        sarvey_dir="sarvey${miaplpy_dir#miaplpy}"
        subset_opt=""
        if [[ -n "$sarvey_subset" ]]; then
            sarvey_dir+="_${sarvey_subset//[:,]/_}"
            subset_opt=" --subset $sarvey_subset --outdir $sarvey_dir"
        fi

        run_command "cmd2jobfile.py --submit -- run_sarvey.bash $miaplpy_dir$subset_opt"
        if [[ $insarmaps_flag == "1" ]]; then
            run_command "cmd2jobfile.py --submit -- sarvey2insarmaps.py $sarvey_dir/outputs/p1_ts.h5 $suffix_opt"
        fi
        if [[ $upload_flag == "1" ]]; then
            run_command "upload_data_products.py $sarvey_dir ${template[minsar.upload_option]} --quiet-summary"
        fi
    done
}

###########################################
# --stack PROJECT: MiaplPy for the AOI on the processed stack of PROJECT. $2: --force or empty.
# ALOS-2: links the alosStack when its swaths cover miaplpy.subset.lalo (start at miaplpy), else its SLCs
# (start at dem, no download; the swaths of the AOI are processed).
# Sentinel-1: links reference, coreg_secondarys, merged and baselines of the topsStack (start at miaplpy).
function link_stack() {
    local status=0 platform="${template[${search_prefix}.platform]:-}"
    if [[ -z "$1" ]]; then
        # without --stack the ISCE steps would write into the linked project
        if [[ -L merged ]]; then
            echo "USER ERROR: $(basename "$PWD") uses the stack of $(basename "$(dirname "$(readlink merged)")"): give --stack." >&2
            return 1
        fi
        return 0
    fi
    if platform_is_alos2 "$platform"; then
        link_alos2_stack.py "$template_file" "$1" $2 || status=$?
        case "$status" in
            0) startstep="miaplpy" ;;
            3) startstep="dem"; miaplpy_flag=1 ;;
            *) return 1 ;;
        esac
    elif [[ "${platform^^}" == *SENTINEL-1* ]]; then
        link_sentinel1_stack.py "$template_file" "$1" $2 || return 1
        startstep="miaplpy"
    else
        echo "USER ERROR: --stack is for ALOS-2 and Sentinel-1 only." >&2
        return 1
    fi
}

###########################################
# Projects made with --stack: the linked stack or SLCs must still exist (a rerun reads them).
function check_linked_stack() {
    local name
    for name in dates_resampled SLC merged; do
        if [[ -L "$name" && ! -e "$name" ]]; then
            echo "Processed stack not available: $(readlink "$name")"
            echo "Process this area fully: minsarApp.bash $template_file --clean-start"
            return 1
        fi
    done
}

###########################################
# ALOS-2: DEM over the swaths to process (whole frame length), not only the AOI, so every processed pixel has a height.
# Prints --snwe=S,N,W,E for generate_makedem_command.py, or nothing for other platforms.
function alos2_dem_snwe_opt() {
    platform_is_alos2 "$platform_str" || return 0
    local snwe dem_snwe
    snwe=$(alos2_snwe_from_template) || return 1
    dem_snwe=$(get_alos2_swaths.py "$snwe" "$WORK_DIR/SLC" "$template_file" --dem-snwe | tail -1) || return 1
    echo "--snwe=$dem_snwe"
}

###########################################
# Stop before the long MiaplPy steps if an attribute needed by save_hdfeos5.py is missing. $1: miaplpy dir, $2: network dir.
function check_miaplpy_attributes() {
    local files="$1/inputs/slcStack.h5 $1/inputs/geometryRadar.h5"
    local file
    for file in "$2/inputs/ifgramStack.h5" "$2/timeseries.h5"; do
        [[ -f "$file" ]] && files+=" $file"
    done
    run_command "add_missing_attributes.py --check --template $template_file $files"
}

###########################################
# Flattened SLCs and geometry for MiaplPy, as a job (writes about 1 GB per date for a large subset). $1: swath or "-".
function run_alos2_miaplpy_prep_job() {
    local swath_opt=""
    [[ "$1" != "-" ]] && swath_opt=" --swath $1"
    printf '#!/usr/bin/env bash\nset -eo pipefail\nprep_alos2_slc_for_miaplpy.py %s%s\n' "$template_file" "$swath_opt" > prep_alos2_slc_for_miaplpy.sh
    chmod +x prep_alos2_slc_for_miaplpy.sh
    run_command "cmd2jobfile.py ./prep_alos2_slc_for_miaplpy.sh --submit"
}

###########################################
# Reference lat/lon for horzvert (and similar): prefer minsar.reference.lalo, else
# mintpy.reference.lalo, else empty minsar key. Uses global associative array
# `template` (populate with create_template_array first).
function get_ref_lalo_from_template_file() {
    if [[ -n "${template[minsar.reference.lalo]:-}" ]]; then
        printf '%s' "${template[minsar.reference.lalo]}"
    elif [[ -n "${template[mintpy.reference.lalo]:-}" ]]; then
        printf '%s' "${template[mintpy.reference.lalo]}"
    else
        printf '%s' "${template[minsar.reference.lalo]:-}"
    fi
}

###########################################
# Canonical directory path when *dir exists*, else basename passed through.
function _minsar_abbrev_resolve_dir() {
    local d="$1"
    if [[ -d "$d" ]]; then
        (cd "$d" && pwd) || printf '%s\n' "$d"
    else
        printf '%s\n' "$d"
    fi
}

###########################################
# Append "length|prefix|replacement_marker" rows for abbreviation (internal).
function _minsar_abbrev_collect_row() {
    local -n _rows_ref=$1
    local raw="$2"
    local marker="$3"
    local p c
    [[ -z "$raw" ]] && return 0
    for p in "$raw" "$(_minsar_abbrev_resolve_dir "$raw")"; do
        [[ -n "$p" ]] || continue
        _rows_ref+=( "$((${#p}))|${p}|${marker}" )
    done
}

###########################################
# Shorten absolute paths using MinSAR env dirs (matches run_command logging style).
#
# abbrev_path [--help|-h]
# abbrev_path [--] STRING [...]
#
# STRING may be multiple words (e.g. a full command): they are joined with spaces.
# Replaces prefixes (when set): SCRATCHDIR → \$SCRATCHDIR, SAMPLESDIR → \$SAMPLESDIR,
# TE → \$TE, TEMPLATES → \$TE (same display convention as minsarApp log lines).
function abbrev_path() {
    case "${1:-}" in
        --help|-h)
            printf '%s\n' \
                'abbrev_path -- shorten absolute paths in a STRING for logs and replay text.' \
                'Display-only; same prefix rules as run_command() for minsarApp bash log lines.' \
                '' \
                'Usage:' \
                '  abbrev_path [--help|-h]' \
                '  abbrev_path [--] STRING [...]' \
                '' \
                '  All words after optional -- are joined with one space (whole command lines are ok).' \
                '  Output is for display only -- do not feed it to open files or nested minsarApp;' \
                '  keep real paths in template_file / readonly AOI variables.' \
                '' \
                'Environment directory prefixes (when non-empty, longest match wins first):' \
                '  SCRATCHDIR → $SCRATCHDIR' \
                '  TE         → $TE' \
                '  TEMPLATES  → $TE   (minsarApp logs use $TE even when TEMPLATES≠TE string)' \
                '  SAMPLESDIR → $SAMPLESDIR' \
                '' \
                'If a prefix path exists on disk, (cd dir && pwd) is also tried so symlink vs' \
                'absolute forms still abbreviate.' \
                '' \
                'Example:' \
                '  TE=/tmp/t SCRATCHDIR=/tmp/s abbrev_path "minsarApp.bash /tmp/t/GalapagosSenDT128.template --start miaplpy"' \
                '' \
                '  minsar/scripts/abbrev_path.bash [--help] STRING ...'
            return 0
            ;;
    esac

    if [[ "${1:-}" == -- ]]; then
        shift
    fi
    if [[ $# -eq 0 ]]; then
        printf 'abbrev_path: expected STRING (try abbrev_path --help).\n' >&2
        return 2
    fi

    local s="$*" out
    local -a rows=()

    _minsar_abbrev_collect_row rows "${SCRATCHDIR:-}" '$SCRATCHDIR'
    _minsar_abbrev_collect_row rows "${SAMPLESDIR:-}" '$SAMPLESDIR'
    _minsar_abbrev_collect_row rows "${TE:-}" '$TE'
    # TEMPLATES uses $TE label in logs; avoid duplicate TE row when paths are identical strings.
    if [[ -n "${TEMPLATES:-}" && "${TEMPLATES:-}" != "${TE:-}" ]]; then
        _minsar_abbrev_collect_row rows "${TEMPLATES}" '$TE'
    fi

    if [[ ${#rows[@]} -eq 0 ]]; then
        printf '%s\n' "$s"
        return 0
    fi

    out="$s"
    local sorted
    sorted=$(LC_ALL=C sort -t '|' -k1,1nr <<< "$(printf '%s\n' "${rows[@]}")") || sorted=""

    declare -A _abbr_seen_pref=()
    local line rest pref marker
    while IFS= read -r line; do
        [[ -z "$line" ]] && continue
        rest="${line#*|}"
        pref="${rest%%|*}"
        marker="${rest#*|}"
        [[ -z "$pref" ]] && continue
        if [[ -n "${_abbr_seen_pref[$pref]:-}" ]]; then
            continue
        fi
        _abbr_seen_pref[$pref]=1
        [[ "$out" != *"${pref}"* ]] && continue
        out="${out//$pref/$marker}"
    done <<< "$sorted"

    printf '%s\n' "$out"
    return 0
}

###########################################
# Human-readable file size as "448 MB" / "16 GB" (logical size: GNU --apparent-size, else du -h fallback).
function _minsar_he5_filesize_readable() {
    local f="$1"
    local line sz num suf
    [[ -f "$f" ]] || { printf '%s\n' "?"; return 0; }
    if ! line=$(du -h --apparent-size "$f" 2>/dev/null); then
        line=$(LC_ALL=C du -h "$f" 2>/dev/null) || { printf '%s\n' "?"; return 0; }
    fi
    sz=$(printf '%s' "$line" | awk '{ print $1 }')
    num="${sz%%[KkMmGgTtPp]*}"
    suf="${sz#"$num"}"
    suf=$(printf '%s' "$suf" | LC_ALL=C tr '[:lower:]' '[:upper:]')
    suf="${suf%I*}"
    case "${suf}" in
        K|KB) printf '%s KB' "${num}" ;;
        M|MB) printf '%s MB' "${num}" ;;
        G|GB) printf '%s GB' "${num}" ;;
        T|TB) printf '%s TB' "${num}" ;;
        P|PB) printf '%s PB' "${num}" ;;
        *)    printf '%s' "${sz}" ;;
    esac
}

###########################################
function _minsar_print_he5_path_colon_size() {
    local f
    for f in "$@"; do
        [[ -f "$f" ]] || continue
        printf '%s : %s\n' "$f" "$(_minsar_he5_filesize_readable "$f")"
    done
}

###########################################
# Under WORK_DIR with cwd set there: MiaplPy network_* directory (basename), or empty.
function _minsar_footer_guess_network_dir() {
    local nd_saved
    nd_saved=$(shopt -p nullglob || true)
    shopt -s nullglob
    local -a m=( miaplpy_*/network_* )
    eval "${nd_saved}"
    if [[ ${#m[@]} -eq 0 ]]; then
        printf ''
        return 0
    fi
    LC_ALL=C printf '%s\n' "${m[@]}" | LC_ALL=C sort | head -n1
}

###########################################
# Tail count for upload/insarmaps footer: both pipelines append one URL each.
function _minsar_summary_log_tail_n() {
    local mintpy_flag="${1:-0}"
    local miaplpy_flag="${2:-0}"
    if [[ "$mintpy_flag" == "1" && "$miaplpy_flag" == "1" ]]; then
        echo 2
    else
        echo 1
    fi
}

###########################################
# 0 when no session epoch is set, or the file mtime is after minsarApp started.
function _minsar_updated_this_run() {
    local f="$1"
    local epoch="${MINSAR_RUN_START_EPOCH:-}"
    local mtime
    [[ -e "$f" ]] || return 1
    [[ -z "$epoch" ]] && return 0
    mtime=$(stat -c %Y "$f" 2>/dev/null || echo 0)
    [[ "$mtime" -gt "$epoch" ]]
}

###########################################
# Print log tail when the file exists and was updated since minsarApp started.
function _minsar_print_summary_log_if_updated() {
    local label="$1"
    local log_file="$2"
    local session_start_epoch="${3:-}"
    local tail_n="$4"
    local log_mtime

    [[ -f "$log_file" ]] || return 0
    if [[ -n "$session_start_epoch" ]]; then
        log_mtime=$(stat -c %Y "$log_file" 2>/dev/null || echo 0)
        if [[ "$log_mtime" -le "$session_start_epoch" ]]; then
            return 0
        fi
    fi
    echo "${label}:"
    tail -n "$tail_n" "$log_file"
    echo
}

###########################################
# Dates check_job_outputs.py dropped from the stack, e.g. "3 dates removed: 20260508, 20260520, 20260601".
function print_removed_dates() {
    local removed_file="$1/run_files/removed_dates.txt"
    local dates
    [[ -f "$removed_file" ]] || return 0
    mapfile -t dates < <(grep -oE 'removing [0-9]{8}\b' "$removed_file" | awk '{print $2}' | sort -u)
    [[ ${#dates[@]} -gt 0 ]] || return 0
    local list
    list=$(printf '%s, ' "${dates[@]}")
    echo "${#dates[@]} dates removed: ${list%, }"
}

###########################################
# Resolve PROJECT WORK_DIR from print_summary argv: directory path, or *.template → $SCRATCHDIR/<basename-project>.
function _print_summary_work_dir_from_arg() {
    local arg="$1"
    if [[ -z "$arg" ]]; then
        printf 'print_summary: missing WORK_DIR or *.template path.\n' >&2
        return 2
    fi
    if [[ -d "$arg" ]]; then
        cd "$arg" && pwd || return 2
        return 0
    fi
    if [[ "$arg" == *.template ]]; then
        if [[ -z "${SCRATCHDIR:-}" ]]; then
            printf 'print_summary: SCRATCHDIR must be set to resolve a *.template path.\n' >&2
            return 2
        fi
        local pn
        pn=$(basename -- "$arg" | awk -F ".template" '{print $1}')
        if [[ -z "$pn" ]]; then
            printf 'print_summary: could not derive project name from template path.\n' >&2
            return 2
        fi
        printf '%s/%s\n' "$(cd "${SCRATCHDIR}" && pwd)" "$pn"
        return 0
    fi
    printf 'print_summary: not a directory and not *.template path: %q\n' "$arg" >&2
    return 2
}

###########################################
# Summary for one stack: pass a MinSAR *.template file or explicit PROJECT WORK_DIR.
#
# Usage:
#   print_summary [--help|-h]
#   print_summary --filesize TEMPLATE_OR_WORK_DIR
#   print_summary TEMPLATE_OR_WORK_DIR [MINTPY_FLAG MIAPLPY_FLAG]
function _print_summary_is_pipeline_flag() {
    [[ "$1" == "0" || "$1" == "1" ]]
}

function print_summary() {
    local want_filesize=0
    local mintpy_flag=0
    local miaplpy_flag=0
    local target=""

    case "${1:-}" in
        --help|-h)
            printf '%s\n' \
                "Usage: print_summary --filesize TEMPLATE_OR_WORK_DIR" \
                "       print_summary TEMPLATE_OR_WORK_DIR [MINTPY_FLAG MIAPLPY_FLAG]" \
                "       print_summary [--help|-h]" \
                "" \
                "Summarize ONE MinSAR project tree, identified by either:" \
                "  • WORK_DIR directory path, or" \
                "  • path ending in .template → WORK_DIR is \"\$SCRATCHDIR/<name before .template>\" (same as minsarApp.bash)." \
                "" \
                "  --filesize   HDF-EOS *.he5 paths and sizes (mintpy/ and inferred miaplpy_*/network_*/)." \
                "  MINTPY_FLAG MIAPLPY_FLAG   optional trailing 0/1; both 1 → tail -2 on upload/insarmaps logs, else tail -1." \
                "                             Omitted → both treated as 0 (tail -1)." \
                "  Log tails only if updated since MINSAR_RUN_START_EPOCH (when set)." \
                "" \
                "Example:" \
                '  print_summary --filesize "$TE/myproject087.template"' \
                '  print_summary "$TE/myproject087.template" 1 1' \
                '  print_summary "$TE/myproject087.template"' \
                ""
            return 0
            ;;
        --filesize)
            want_filesize=1
            shift
            if [[ $# -ne 1 ]]; then
                printf 'print_summary: --filesize requires exactly one TEMPLATE_OR_WORK_DIR argument.\n' >&2
                return 2
            fi
            target="$1"
            ;;
        *)
            if [[ $# -eq 1 ]]; then
                target="$1"
            elif [[ $# -eq 3 ]] && _print_summary_is_pipeline_flag "$2" && _print_summary_is_pipeline_flag "$3"; then
                target="$1"
                mintpy_flag="$2"
                miaplpy_flag="$3"
            else
                printf 'print_summary: expected TEMPLATE_OR_WORK_DIR, or TEMPLATE_OR_WORK_DIR MINTPY_FLAG MIAPLPY_FLAG (see --help).\n' >&2
                return 2
            fi
            ;;
    esac

    if [[ -z "$target" ]]; then
        printf 'print_summary: missing TEMPLATE_OR_WORK_DIR argument (see --help).\n' >&2
        return 2
    fi
    if [[ "$target" == --* ]]; then
        printf 'print_summary: unknown option %q (see --help).\n' "$target" >&2
        return 2
    fi

    local wd
    wd=$(_print_summary_work_dir_from_arg "$target") || return 2

    local network_dir nd_saved_nullglob
    local -a mintpy_he5 net_he5 all_he5

    (
        cd "$wd" || {
            printf 'print_summary: cannot cd to %q\n' "$wd" >&2
            exit 2
        }

        network_dir="$(_minsar_footer_guess_network_dir)"

        # Products from this run only (mtime after MINSAR_RUN_START_EPOCH). Dated dirs
        # are mintpy_*/ and miaplpy_*/network_*/, not a literal mintpy/ directory.
        nd_saved_nullglob=$(shopt -p nullglob || true)
        shopt -s nullglob
        mintpy_he5=()
        for d in mintpy mintpy_*; do
            [[ -d "$d" ]] || continue
            for f in "$d"/*.he5 "$d"/*.HE5; do
                _minsar_updated_this_run "$f" || continue
                mintpy_he5+=("$f")
            done
        done
        net_he5=()
        for d in miaplpy_*/network_*; do
            [[ -d "$d" ]] || continue
            for f in "$d"/*.he5 "$d"/*.HE5; do
                _minsar_updated_this_run "$f" || continue
                net_he5+=("$f")
            done
        done
        eval "${nd_saved_nullglob}"

        if [[ ${#mintpy_he5[@]} -gt 0 || ${#net_he5[@]} -gt 0 ]]; then
            mapfile -t all_he5 < <(printf '%s\n' "${mintpy_he5[@]}" "${net_he5[@]}" | LC_ALL=C sort -u)
        else
            all_he5=()
        fi

        if [[ "$want_filesize" -eq 1 ]]; then
            if [[ ${#all_he5[@]} -gt 0 ]]; then
                _minsar_print_he5_path_colon_size "${all_he5[@]}"
                echo
            fi
        else
            local session_start_epoch="${MINSAR_RUN_START_EPOCH:-}"
            local tail_n insarmaps_log ingest_data_dir

            # shown on every run on this work dir, not only the one that switched
            if [[ -f coregistration_switch.log ]]; then
                echo "### $(head -n1 coregistration_switch.log), see coregistration_switch.log"
                echo
            fi
            tail_n=$(_minsar_summary_log_tail_n "$mintpy_flag" "$miaplpy_flag")

            _minsar_print_summary_log_if_updated "upload.log" "upload.log" "$session_start_epoch" "$tail_n"

            # Project insarmaps.log is appended on every ingest. A stale
            # miaplpy_*/network_*/pic/insarmaps.log must not hide that file.
            insarmaps_log=""
            if [[ -f insarmaps.log ]] && _minsar_updated_this_run insarmaps.log; then
                insarmaps_log="insarmaps.log"
            fi
            if [[ -z "$insarmaps_log" ]]; then
                ingest_data_dir="$network_dir"
                [[ -z "$ingest_data_dir" ]] && ingest_data_dir=$(ls -td mintpy mintpy_* 2>/dev/null | head -1 || true)
                if [[ -n "$ingest_data_dir" ]]; then
                    insarmaps_log=$(minsar_insarmaps_log_path "$ingest_data_dir" "$wd" 2>/dev/null || true)
                fi
                [[ -z "$insarmaps_log" && -f insarmaps.log ]] && insarmaps_log="insarmaps.log"
            fi
            if [[ -n "$insarmaps_log" ]]; then
                _minsar_print_summary_log_if_updated "insarmaps.log" "$insarmaps_log" "$session_start_epoch" "$tail_n"
            fi
        fi
    )
}

###########################################
# --download-method and --download-node as given on the command line; burst is burst2stack internally.
function check_download_method_and_node() {
    if [[ $download_method_cli_flag == "1" ]]; then
        case "$download_method" in
            slc|burst2safe|ssara-bash|ssara-python) ;;
            burst) download_method="burst2stack" ;;
            *)
                echo "ERROR: Unknown download method <$download_method> (slc, burst, burst2safe, ssara-bash, ssara-python), Exiting"
                exit 1
                ;;
        esac
    fi
    if [[ -n $download_node && $download_node != "login" && $download_node != "job" ]]; then
        echo "ERROR: Unknown download node <$download_node> (login, job), Exiting"
        exit 1
    fi
}

###########################################
# minsar.downloadMethod in the template, unless --download-method is given
function set_download_method_from_template() {
    local value="${template[minsar.downloadMethod]:-auto}"
    [[ $download_method_cli_flag == "1" || $value == "auto" ]] && return 0
    download_method="$value"
    download_method_cli_flag=1
    check_download_method_and_node
}

###########################################
# Full SLCs download on the login node, bursts in a job. burst2safe: where the bursts are packed.
function set_default_download_node() {
    [[ -n $download_node ]] && return 0
    case "$download_method" in
        slc|slc-unpack) download_node="login" ;;
        *) download_node="job" ;;
    esac
}

###########################################
# login: run the download script in this shell; job: submit it and wait.
function run_download_script() {
    local script="$1"
    local name="${script%.sh}"
    if [[ $download_node == "login" ]]; then
        run_command "./$script 2>out_$name.e 1>out_$name.o"
    else
        run_command "cmd2jobfile.py ./$script --submit"
    fi
}

###########################################
function run_command() {
    local cmd="$*"

    # Replace long paths with shorter variable references for logging
    local log_cmd="$cmd"
    if [[ -n "$SCRATCHDIR" ]]; then
        log_cmd="${log_cmd//$SCRATCHDIR/\$SCRATCHDIR}"
    fi
    if [[ -n "$TE" ]]; then
        log_cmd="${log_cmd//$TE/\$TE}"
    fi
    if [[ -n "$SAMPLESDIR" ]]; then
        log_cmd="${log_cmd//$SAMPLESDIR/\$SAMPLESDIR}"
    fi

    echo "Running.... $cmd"
    echo "$(date +"%Y%m%d:%H-%M") * $log_cmd" | tee -a log
    eval "$cmd"
    local exit_status="$?"
    if [[ $exit_status -ne 0 ]]; then
        echo "$cmd exited with a non-zero exit code (exit code: $exit_status). Exiting."
        exit 1;
    fi
}

###########################################
function list_merged_slc_yyyymmdd_dates() {
# Print sorted YYYYMMDD acquisition directory names under merged/SLC (or $1), one per line.
# 6-digit YYMMDD names (ALOS-2 SLC/) are printed as 20YYMMDD.
# Skips non-date dirs (e.g. ex0101-0630 quarantine folders from exclude_season_slc.py).
    local slc_dir="${1:-merged/SLC}"
    local name d
    if [[ ! -d "$slc_dir" ]]; then
        return 1
    fi
    for d in "$slc_dir"/*; do
        [[ -d "$d" ]] || continue
        name=$(basename "$d")
        if [[ "$name" =~ ^[0-9]{8}$ ]]; then
            echo "$name"
        elif [[ "$name" =~ ^[0-9]{6}$ ]]; then
            echo "20$name"    # ALOS-2 stacks name SLC dirs YYMMDD
        fi
    done | sort
}

###########################################
function get_exclude_season_suffix() {
# If template[${search_prefix:-asf}.excludeSeason] is set as MMDD-MMDD, echo "_exMMDD-MMDD"; else echo "".
# Used by get_miaplpy_dir_name / get_mintpy_dir_name. Does not scan merged/SLC.
    local season="${template[${search_prefix:-asf}.excludeSeason]:-}"
    season="${season#"${season%%[![:space:]]*}"}"
    season="${season%"${season##*[![:space:]]}"}"
    if [[ -z "$season" || "$season" == "auto" ]]; then
        echo ""
        return 0
    fi
    if [[ "$season" =~ ^[0-9]{4}-[0-9]{4}$ ]]; then
        echo "_ex${season}"
    else
        echo ""
    fi
}

###########################################
function get_product_suffix() {
# Extra tag from minsar.product.suffix for miaplpy/mintpy dirs and HE5 names.
# auto/no/empty -> ""; coherenceThreshold -> _065 from minTempCoh; else _TAG.
    local raw="${template[minsar.product.suffix]:-}"
    local key coh tag
    raw="${raw#"${raw%%[![:space:]]*}"}"
    raw="${raw%"${raw##*[![:space:]]}"}"
    raw="${raw#_}"
    raw="${raw%_}"
    key=$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')
    if [[ -z "$key" || "$key" == "auto" || "$key" == "no" ]]; then
        echo ""
        return 0
    fi
    if [[ "$key" == "coherencethreshold" ]]; then
        coh="${template[miaplpy.timeseries.minTempCoh]:-}"
        if [[ -z "$coh" || "$coh" == "auto" ]]; then
            coh="${template[mintpy.networkInversion.minTempCoh]:-}"
        fi
        if [[ -z "$coh" || "$coh" == "auto" ]]; then
            coh="0.5"
        fi
        tag=$(python3 -c "v=float('${coh}'); print(f'{int(round(v*100)):03d}')")
        echo "_${tag}"
        return 0
    fi
    echo "_${raw}"
}

###########################################
function list_slcstack_load_dates() {
# Dates under merged/SLC (or $1) that MiaplPy would load into slcStack.h5.
# Same window as additions/miaplpy/utils.py: include date if
#   date >= miaplpy.load.startDate (when set and not auto)
#   date <= miaplpy.load.endDate   (when set and not auto)
    local slc_dir="${1:-merged/SLC}"
    [[ -z "${1:-}" && ! -d "$slc_dir" && -d SLC ]] && slc_dir="SLC"    # ALOS-2 stacks have SLC/ only
    local start_bound="${template[miaplpy.load.startDate]:-}"
    local end_bound="${template[miaplpy.load.endDate]:-}"
    local d
    [[ "$start_bound" == "auto" ]] && start_bound=""
    [[ "$end_bound" == "auto" ]] && end_bound=""
    while IFS= read -r d; do
        [[ -n "$d" ]] || continue
        if [[ -n "$start_bound" && "$d" -lt "$start_bound" ]]; then
            continue
        fi
        if [[ -n "$end_bound" && "$d" -gt "$end_bound" ]]; then
            continue
        fi
        echo "$d"
    done < <(list_merged_slc_yyyymmdd_dates "$slc_dir")
}

###########################################
function get_date_str() {
# YYYYMM-YYYYMM from first/last SLC date that would be loaded into slcStack.h5.
    local start_date end_date date_str
    local -a dates=()
    mapfile -t dates < <(list_slcstack_load_dates)
    if [[ ${#dates[@]} -eq 0 ]]; then
        echo "ERROR: no merged/SLC dates in miaplpy.load.startDate/endDate window" >&2
        return 1
    fi
    start_date="${dates[0]}"
    end_date="${dates[-1]}"
    date_str="${start_date:0:6}-${end_date:0:6}"
    echo "$date_str"
}

###########################################
function get_mintpy_date_str() {
# Like get_date_str, also clipped by mintpy.network.startDate/endDate (YYYYMMDD; auto or no: no clip).
    local net_start="${template[mintpy.network.startDate]:-}" net_end="${template[mintpy.network.endDate]:-}" d
    local -a dates=() kept=()
    mapfile -t dates < <(list_slcstack_load_dates)
    for d in "${dates[@]}"; do
        [[ "$net_start" =~ ^[0-9]{8}$ && "$d" < "$net_start" ]] && continue
        [[ "$net_end" =~ ^[0-9]{8}$ && "$d" > "$net_end" ]] && continue
        kept+=("$d")
    done
    if [[ ${#kept[@]} -eq 0 ]]; then
        echo "ERROR: no merged/SLC dates in the miaplpy.load and mintpy.network date windows" >&2
        return 1
    fi
    echo "${kept[0]:0:6}-${kept[-1]:0:6}"
}

###########################################
function get_miaplpy_dir_name() {
# miaplpy_<ministackSize>-<azimuthWindow>-<rangeWindow> (get_miaplpy_params_str), followed by date, lalo or name per miaplpyDir.addition; nothing for 'auto'
# save_hdfeos5.py reads the ministack size and window for the he5 name from this directory name.
# Appends _exMMDD-MMDD when excludeSeason is set (template only; not from disk).
# Appends get_product_suffix (minsar.product.suffix) after that.
date_str=$(get_date_str)
if [ -z ${template[minsar.miaplpyDir.addition]} ] || [ ${template[minsar.miaplpyDir.addition]} == "auto" ]; then
   miaplpy_dir_name=miaplpy_$(get_miaplpy_params_str)
elif [ ${template[minsar.miaplpyDir.addition]} == "date" ]; then
   miaplpy_dir_name=miaplpy_$(get_miaplpy_params_str)_${date_str}
elif [ ${template[minsar.miaplpyDir.addition]} == "lalo" ]; then
   if  [ ! -z ${template[miaplpy.subset.lalo]} ]; then
       subset_lalo="${template[miaplpy.subset.lalo]}"
   elif [ ! -z ${template[mintpy.subset.lalo]} ]; then
       subset_lalo="${template[mintpy.subset.lalo]}"
   else
       echo "ERROR: No subset.lalo given -- Exiting"
   fi
   IFS=',' ; read -a lalo_array <<< "$subset_lalo"
   IFS=':' ; read -a lat_array <<< "${lalo_array[0]}"
   IFS=':' ; read -a lon_array <<< "${lalo_array[1]}"
   lat_min=${lat_array[0]}
   lat_max=${lat_array[1]}
   lon_min=${lon_array[0]}
   lon_max=${lon_array[1]}
   lalo_str=$(printf "%.2f_%.2f_%.2f_%.2f\n" "$lat_min" "$lat_max" "$lon_min" "$lon_max")
   miaplpy_dir_name="miaplpy_$(get_miaplpy_params_str)_${lalo_str}_$date_str"
else
   miaplpy_dir_name=miaplpy_$(get_miaplpy_params_str)_"${template[minsar.miaplpyDir.addition]}"_${date_str}
fi
unset IFS
echo "${miaplpy_dir_name}$(get_exclude_season_suffix)$(get_product_suffix)"
}
###########################################
function cfg_value() {
# Value of KEY in a "key = value" cfg FILE (last occurrence).
awk -F= -v key="$2" '{k=$1; gsub(/[ \t]/,"",k)} k==key {v=$2; gsub(/[ \t]/,"",v); print v}' "$1" | tail -1
}
###########################################
function get_miaplpy_params_str() {
# <ministackSize>-<azimuthWindow>-<rangeWindow> for the MiaplPy directory name; auto or unset gives the default of miaplpyApp_auto.cfg.
local ministack="${template[miaplpy.inversion.ministackSize]:-auto}"
if [[ "$ministack" == "auto" || "$ministack" == "None" ]]; then
    ministack=$(cfg_value "${MINSAR_HOME}/additions/miaplpy/miaplpyApp_auto.cfg" "miaplpy.inversion.ministackSize")
fi
echo "${ministack}-$(get_miaplpy_window_str)"
}
###########################################
function get_miaplpy_window_str() {
# <azimuthWindow>-<rangeWindow> of the MiaplPy SHP search, for the MiaplPy directory name.
# auto or unset gives the default of miaplpyApp_auto.cfg.
local name value azimuth range
for name in azimuthWindow rangeWindow; do
    value="${template[miaplpy.inversion.${name}]:-auto}"
    if [[ "$value" == "auto" || "$value" == "None" ]]; then
        value=$(cfg_value "${MINSAR_HOME}/additions/miaplpy/miaplpyApp_auto.cfg" "miaplpy.inversion.${name}")
    fi
    [[ "$name" == "azimuthWindow" ]] && azimuth="$value" || range="$value"
done
echo "${azimuth}-${range}"
}
###########################################
function get_looks_str() {
# <azimuthLooks>-<rangeLooks> of the ISCE stack, for the MintPy directory name.
# auto or unset gives the default from minsar_template_defaults.cfg.
local prefix="topsStack" azimuth range name value
if platform_is_alos2 "${template[asf.platform]:-}"; then
    prefix="alos2Stack"
elif [[ -z "${template[topsStack.azimuthLooks]:-}${template[topsStack.rangeLooks]:-}" && -n "${template[stripmapStack.azimuthLooks]:-}${template[stripmapStack.rangeLooks]:-}" ]]; then
    prefix="stripmapStack"
fi
for name in azimuthLooks rangeLooks; do
    value="${template[${prefix}.${name}]:-auto}"
    if [[ "$value" == "auto" || "$value" == "None" ]]; then
        value=$(cfg_value "${MINSAR_HOME}/minsar/defaults/minsar_template_defaults.cfg" "${prefix}.${name}")
    fi
    [[ "$name" == "azimuthLooks" ]] && azimuth="$value" || range="$value"
done
echo "${azimuth}-${range}"
}
###########################################
function get_mintpy_dir_name() {
# mintpy_<azimuthLooks>-<rangeLooks> (get_looks_str), followed by date, lalo or name per mintpyDir.addition; nothing for 'auto'
# save_hdfeos5.py reads the looks for the he5 name from this directory name.
# Appends _exMMDD-MMDD when excludeSeason is set (template only; not from disk).
# Appends get_product_suffix (minsar.product.suffix) after that.
if platform_is_nisar "${template[asf.platform]:-}"; then
    get_nisar_mintpy_dir_name
    return
fi
date_str=$(get_mintpy_date_str)
if [ -z ${template[minsar.mintpyDir.addition]} ] || [ ${template[minsar.mintpyDir.addition]} == "auto" ]; then
   mintpy_dir_name=mintpy_$(get_looks_str)
elif [ ${template[minsar.mintpyDir.addition]} == "date" ]; then
   mintpy_dir_name=mintpy_$(get_looks_str)_${date_str}
elif [ ${template[minsar.mintpyDir.addition]} == "lalo" ]; then
   if [ ! -z ${template[mintpy.subset.lalo]} ]; then
       subset_lalo="${template[mintpy.subset.lalo]}"
   elif [ ! -z ${template[minsar.aoi]} ]; then
       subset_lalo="${template[minsar.aoi]}"
   else
       echo "ERROR: No subset.lalo given -- Exiting"
   fi
   IFS=',' ; read -a lalo_array <<< "$subset_lalo"
   IFS=':' ; read -a lat_array <<< "${lalo_array[0]}"
   IFS=':' ; read -a lon_array <<< "${lalo_array[1]}"
   lat_min=${lat_array[0]}
   lat_max=${lat_array[1]}
   lon_min=${lon_array[0]}
   lon_max=${lon_array[1]}
   lalo_str=$(printf "%.2f_%.2f_%.2f_%.2f\n" "$lat_min" "$lat_max" "$lon_min" "$lon_max")
   mintpy_dir_name="mintpy_$(get_looks_str)_${lalo_str}_$date_str"
else
   mintpy_dir_name=mintpy_$(get_looks_str)_"${template[minsar.mintpyDir.addition]}"_${date_str}
fi
unset IFS
echo "${mintpy_dir_name}$(get_exclude_season_suffix)$(get_product_suffix)"
}
###########################################
function get_network_type {
# get single_reference or delaunay_4 ect. from template file
network_type=${template[miaplpy.interferograms.networkType]}
if [[ $network_type == "auto" ]] || [[ -z "$network_type" ]];   then
      network_type=single_reference                  # default of MiaplPy
fi
if [[ $network_type == "sequential" ]];  then
   if [[ ! -z $(grep "^miaplpy.interferograms.connNum" $template_file) ]];  then
      connection_number=$(grep -E "^miaplpy.interferograms.connNum" $template_file | awk -F= '{print $2}' |  awk -F# '{print $1}' | xargs  )
   else
      connection_number=3                            # default of MiaplPy
   fi
   network_type=${network_type}_${connection_number}
fi
if [[ $network_type == "delaunay" ]];  then
   if [ ! -z $(grep "^miaplpy.interferograms.delaunayBaselineRatio" $template_file) ] &&  [ ! ${template[miaplpy.interferograms.delaunayBaselineRatio]} == "auto" ]; then
      delaunay_baseline_ratio=$(grep -E "^miaplpy.interferograms.delaunayBaselineRatio" $template_file | awk -F= '{print $2}' |  awk -F# '{print $1}' | xargs  )
   else
      delaunay_baseline_ratio=4                            # default of MiaplPy
   fi
   network_type=${network_type}_${delaunay_baseline_ratio}
fi
echo $network_type
}

#####################################################################
# NESD -> geometry fallback is for a new Sentinel-1 stack only: a stack update keeps the
# coregistration of the existing stack, and --isce-stop step numbers differ between the methods.
function nesd_fallback_allowed() {
    [[ "$platform_str" == *"SENTINEL-1"* ]] || return 1
    [[ "${template[topsStack.coregistration]:-}" != "geometry" ]] || return 1
    [[ "$stack_update_flag" != "1" && "$isce_stop_cli_flag" != "1" ]]
}

#####################################################################
# After a failed NESD run: returns 1 unless ESD found no points. Otherwise records the switch in
# coregistration_switch.log, recreates the run files with geometry and sets isce_stop.
function switch_to_geometry_coregistration() {
    local esd_phrase="No points left for reliable ESD estimate"
    local switch_log="$WORK_DIR/coregistration_switch.log"
    local num_failed num_pairs record
    local -a failed_pairs

    grep -qs "$esd_phrase" "$WORK_DIR"/out_run_*_pairs_misreg.e || return 1

    # the clean step removes the job outputs, so the failed pairs are saved first
    mapfile -t failed_pairs < <(grep -ls "$esd_phrase" "$WORK_DIR"/run_files/run_*_pairs_misreg_*.e | grep -oE '[0-9]{8}_[0-9]{8}' | sort -u)
    num_failed=${#failed_pairs[@]}
    num_pairs=$(cat "$WORK_DIR"/run_files/run_*_pairs_misreg 2>/dev/null | wc -l | tr -d ' ')
    record="$(date +"%Y%m%d:%H-%M") switched to coregistration geometry: NESD failed for $num_failed of $num_pairs pairs ($esd_phrase)"
    printf '%s\n' "$record" "${failed_pairs[@]}" > "$switch_log"
    echo "$record" | tee -a "$WORK_DIR/log"

    run_command "set_template_options.py $template_file topsStack.coregistration geometry"
    create_template_array "$template_file"
    run_command "run_clean_dir.bash $PWD --runfiles --ifgram"
    run_command "create_runfiles.py $template_file --jobfiles --queue $QUEUENAME"

    if [[ "${template[topsStack.workflow]:-}" == "slc" ]]; then
        isce_stop=8
    elif [[ "$no_mintpy_cli_flag" == "1" ]]; then
        isce_stop=7
    else
        isce_stop=11
    fi
}

#####################################################################
function get_reference_date(){
   reference_date=( $(xmllint --xpath 'string(/productmanager_name/component[@name="instance"]/component[@name="bursts"]/component[@name="burst1"]/property[@name="burststartutc"]/value)' \
                    reference/IW*.xml | cut -d ' ' -f 1 | sed "s|-||g") )
   echo $reference_date
}

#####################################################################
# Burst count for one topsStack IW* directory (geom_reference, coreg_secondarys, or overlap).
# Same priority everywhere: geometry rasters first, then burst products/metadata.
function _minsar_count_bursts_one_iw_dir() {
    local d="$1"
    local c
    [[ -d "$d" ]] || { printf '%s\n' 0; return; }
    c=$(ls "$d"/hgt*rdr 2>/dev/null | wc -l | tr -d '[:space:]')
    [[ "${c:-0}" -gt 0 ]] && { printf '%s\n' "$c"; return; }
    c=$(ls "$d"/lat_*.rdr 2>/dev/null | wc -l | tr -d '[:space:]')
    [[ "${c:-0}" -gt 0 ]] && { printf '%s\n' "$c"; return; }
    c=$(ls "$d"/burst*xml 2>/dev/null | wc -l | tr -d '[:space:]')
    [[ "${c:-0}" -gt 0 ]] && { printf '%s\n' "$c"; return; }
    c=$(ls "$d"/range_*.off.xml 2>/dev/null | wc -l | tr -d '[:space:]')
    [[ "${c:-0}" -gt 0 ]] && { printf '%s\n' "$c"; return; }
    c=$(ls "$d"/burst_*.slc 2>/dev/null | wc -l | tr -d '[:space:]')
    [[ "${c:-0}" -gt 0 ]] && { printf '%s\n' "$c"; return; }
    printf '%s\n' 0
}

#####################################################################
function countbursts(){
                   local subswath date total icount reference_date total_geom
                   local -a array iwdirs

                   # geom_reference and coreg_secondarys: identical per-IW* counting (see _minsar_count_bursts_one_iw_dir)
                   array=()
                   total_geom=0
                   while IFS= read -r subswath; do
                       [[ -d "$subswath" ]] || continue
                       icount=$(_minsar_count_bursts_one_iw_dir "$subswath")
                       array+=("$icount")
                       total_geom=$((total_geom + icount))
                   done < <(ls -d geom_reference/IW* 2>/dev/null | sort -V)

                   reference_date=$(get_reference_date)
                   echo "geom_reference/$reference_date   #of_bursts: $total_geom   ${array[*]}"

                   for date in coreg_secondarys/*; do
                       [[ -d "$date" ]] || continue
                       iwdirs=()
                       while IFS= read -r subswath; do
                           iwdirs+=("$subswath")
                       done < <(ls -d "$date"/IW* 2>/dev/null | sort -V)
                       if [[ ${#iwdirs[@]} -eq 0 ]] || [[ ! -d "${iwdirs[0]:-}" ]]; then
                           iwdirs=()
                           while IFS= read -r subswath; do
                               iwdirs+=("$subswath")
                           done < <(ls -d "$date"/overlap/IW* 2>/dev/null | sort -V)
                       fi
                       array=()
                       total=0
                       for subswath in "${iwdirs[@]}"; do
                           [[ -d "$subswath" ]] || continue
                           icount=$(_minsar_count_bursts_one_iw_dir "$subswath")
                           array+=("$icount")
                           total=$((total + icount))
                       done
                       # 1-burst: ISCE may write only overlap (IW1_top.xml, IW1_bottom.xml), no burst_01.slc.xml
                       if [[ "$total" -eq 0 ]] && [[ -d "$date/overlap" ]]; then
                           if [[ -d "$date/overlap/IW1" ]] || [[ -f "$date/overlap/IW1_top.xml" ]] || [[ -f "$date/overlap/IW1_bottom.xml" ]]; then
                               total=1
                               array=(1)
                           fi
                       fi
                       echo "$date #of_bursts: $total   ${array[*]}"
                   done
                   }
#####################################################################
function check_bursts(){
   # FA 8/2025: This  function does not properly calculate number_of_dates_with_less_or_equal_bursts_than_reference and number_of_dates_with_less_bursts_than_reference for example when reference has most bursts
   # determine whether to select new reference date
   #countbursts | tr '/' ' ' | sort -k 1 | sort -k 2 | sort -k 4 -s | sed 's/ /\//' > number_of_bursts_sorted.txt
   #countbursts | tr '/' ' ' | sort -k4,4nr | sed 's/ /\//' > number_of_bursts_sorted.txt
   countbursts | awk '{$1=$1}1' OFS='\t' | sort -k4,4r -k1,1r > number_of_bursts_sorted.txt
   number_of_dates_with_less_or_equal_bursts_than_reference=$(grep -n reference number_of_bursts_sorted.txt | cut -f1 -d:)
      echo "Number of dates with less or equal bursts than reference: $number_of_dates_with_less_or_equal_bursts_than_reference"
   number_of_dates_with_less_bursts_than_reference=$(( $number_of_dates_with_less_or_equal_bursts_than_reference - 1 ))
      echo "Number of dates with less bursts than reference: $number_of_dates_with_less_bursts_than_reference"
   number_of_dates=$(wc -l < number_of_bursts_sorted.txt)
       echo "Total number of dates: $number_of_dates"
   percentage_of_dates_with_less_bursts_than_reference=$(echo "scale=2; $number_of_dates_with_less_bursts_than_reference / $number_of_dates * 100"  | bc)
       echo "Percentage of dates with less bursts than reference: $percentage_of_dates_with_less_bursts_than_reference"
   percentage_of_dates_allowed_to_exclude=1
   percentage_of_dates_allowed_to_exclude=3  # FA 12 Mar 2022: changed to 1 %
   tmp=$(echo "$percentage_of_dates_allowed_to_exclude $number_of_dates" | awk '{printf "%f", $1 / 100 * $2}')
   number_of_dates_allowed_to_exclude="${tmp%.*}"

   new_reference_date=$(head -$((number_of_dates_allowed_to_exclude+1))  number_of_bursts_sorted.txt | tail -1 | awk '{print $1}' | cut -d'/' -f2)

   if [[ $(echo "$percentage_of_dates_with_less_bursts_than_reference > $percentage_of_dates_allowed_to_exclude"  | bc -l ) -eq 1 ]] && [[ $new_reference_date != $reference_date ]] ; then
      new_reference_flag=1
   else
      new_reference_flag=0
   fi

   echo "#########################################">> log 
   echo "Number of dates with less bursts than reference: $number_of_dates_with_less_bursts_than_reference">> log
   echo "Total number of dates: $number_of_dates">> log
   echo "Percentage of dates with less bursts than reference: $percentage_of_dates_with_less_bursts_than_reference">> log
   echo "# head -$number_of_dates_with_less_or_equal_bursts_than_reference  number_of_bursts_sorted.txt:">> log
   head -"$number_of_dates_with_less_or_equal_bursts_than_reference" number_of_bursts_sorted.txt>> log
   echo "new_reference_flag, new_reference_date: $new_reference_flag $new_reference_date">> log

   echo "$new_reference_flag $new_reference_date"
}
# Function: shorten_path
# Usage: shorten_path <template_file>
# Description:
#   Replaces the full directory path of a given template file with
#   a variable reference ($TE or $SAMPLESDIR) if the file resides
#   in one of those directories. Otherwise, returns the full path.
shorten_path() {
    local template_file="$1"
    local template_file_dir
    template_file_dir=$(dirname "$template_file")

    if [[ "$template_file_dir" == "$TEMPLATES" ]]; then
        echo "\$TE/$(basename "$template_file")"
    elif [[ "$template_file_dir" == "$SAMPLESDIR" ]]; then
        echo "\$SAMPLESDIR/$(basename "$template_file")"
    else
        echo "$template_file"
    fi
}
###########################################
###########################################
###########################################

generate_create_isce_jobfiles_script() {
    # Call: generate_prepare_isce_script <template_file>
    local template_file="$1"
    local output_script="run_create_isce_jobfiles.bash"

    template_file=$(shorten_path "$template_file")

    printf "#!/usr/bin/env bash\n" > "$output_script"

    printf "\n# ORIGINAL COMMAND:  BUFOPT in last line ommitted\n" >> "$output_script"
    printf "# if [[ \$template_file == *\"Tsx\"* ]] || [[ \$template_file == *\"Csk\"* ]]; then\n" >> "$output_script"
    printf "#     BUFFOPT=\"PYTHONUNBUFFERED=1\"\n" >> "$output_script"
    printf "# fi\n" >> "$output_script"
    printf "# ( run_command \"\$BUFFOPT create_runfiles.py \$template_file --jobfiles --queue \$QUEUENAME\" ) 2>out_create_jobfiles.e | tee out_create_jobfiles.o\n" >> "$output_script"

    echo "create_runfiles.py $template_file --jobfiles --queue \$QUEUENAME 2>out_create_jobfiles.e >out_create_jobfiles.o" >> "$output_script"

    chmod +x "$output_script"
}

generate_mintpy_script() {
    # Call: generate_mintpy_script <template_file> <processing_dir>
    local template_file="$1"
    local processing_dir="$2"
    local output_script="run_mintpy.bash"
    
    template_file=$(shorten_path "$template_file")

    printf "#!/usr/bin/env bash\n" > "$output_script"
    printf "\n# create and run smallbasline_wrapper.job\n" >> "$output_script"
    printf "create_mintpy_jobfile.py $template_file $processing_dir\n" >> "$output_script"
    printf "run_workflow.bash $template_file --jobfile ${PWD}/smallbaseline_wrapper.job\n\n" >> "$output_script"

    chmod +x "$output_script"
}

generate_miaplpy_script() {
    # Call: generate_miaplpy_script <template_file>
    local template_file="$1"
    local output_script="run_miaplpy.bash"

    template_file=$(shorten_path "$template_file")

    printf "#!/usr/bin/env bash\n" > "$output_script"
    
    
    printf "\n# create and run miaplpyApp.job\n" >> "$output_script"
    printf "create_miaplpyApp_jobfile.py $template_file $miaplpy_dir_name --queue $QUEUENAME\n" >> "$output_script"
    printf "run_workflow.bash $template_file --jobfile ${PWD}/miaplpyApp.job\n" >> "$output_script"
    
    printf "\n# run miaplpy jobfiles\n" >> "$output_script"
    printf "run_workflow.bash $template_file --dostep miaplpy --dir $miaplpy_dir_name\n" >> "$output_script"
    
    printf "\n# create and run run_10_save_hdfeos5_radar.job\n" >> "$output_script"
    printf "create_save_hdfeos5_jobfile.py  $template_file $network_dir --outdir $network_dir/run_files --outfile run_10_save_hdfeos5_radar_0 --queue $QUEUENAME\n" >> "$output_script"
    printf "run_workflow.bash $template_file --dir $miaplpy_dir_name --start 10\n" >> "$output_script"
    
    printf "\n# create index.html containing images\n" >> "$output_script"
    printf "create_html.py ${network_dir}/pic\n\n" >> "$output_script"

    chmod +x "$output_script"
}

generate_insarmaps_script() {
    # Call: generate_insarmaps_script <template_file> <data_dir> <dataset>
    local template_file="$1"
    local data_dir="$2"
    local dataset="$3"
    local output_script="run_insarmaps.bash"

    template_file=$(shorten_path "$template_file")

    printf "#!/usr/bin/env bash\n" > "$output_script"
    printf "\n# create and run insarmaps.job\n" >> "$output_script"
    printf "create_insarmaps_jobfile.py $data_dir --dataset $dataset\n" >> "$output_script"
    printf "run_workflow.bash $template_file --jobfile ${PWD}/insarmaps.job\n\n" >> "$output_script"

    chmod +x "$output_script"
}

generate_upload_script() {
    # Call: generate_upload_script <data_dir> [<option>]
    local dir="$1"
    local option="${2:-}"
    local output_script="run_upload.bash"
    
    printf "#!/usr/bin/env bash" > "$output_script"
    printf "\n# run upload_data_products.py\n" >> "$output_script"
    printf "upload_data_products.py $dir $option\n\n" >> "$output_script"

    chmod +x "$output_script"
}

###########################################
# Remove date from run_files from start_run_file onward (bash equivalent of remove_date_from_run_files.py).
# Prints the number of run files changed.
function _remove_date_from_run_files_bash() {
    local run_files_dir="$1"
    local date="$2"
    local start_run_file="$3"
    local num_changed=0
    if [[ -d "$run_files_dir" ]]; then
        local run_file
        while IFS= read -r run_file; do
            [[ -n "$run_file" ]] || continue
            local base step
            base="$(basename "$run_file")"
            step="${base#run_}"
            step="${step%%_*}"
            step=$((10#$step))
            [[ "$step" -lt "$start_run_file" ]] && continue
            if grep -q "$date" "$run_file"; then
                grep -v "$date" "$run_file" > "${run_file}.tmp" || true
                if [[ -s "${run_file}.tmp" ]]; then
                    mv "${run_file}.tmp" "$run_file"
                else
                    rm -f "${run_file}.tmp" "$run_file" "${run_file}.job"
                fi
                num_changed=$((num_changed + 1))
            fi
        done < <(find "$run_files_dir" -maxdepth 1 -type f -name 'run_[0-9][0-9]_*' \
            ! -name '*.job' ! -name '*.o' ! -name '*.e' ! -name '*.time_log' ! -name '*error_matches*' \
            ! -regex '.*/run_[0-9][0-9]_.*_[0-9]{8}_.*' | sort -V)
    fi
    echo "$num_changed"
}

###########################################
# Delete what is left of the dates in <download_dir>/dates_excluded_from_stack.txt (written by
# burst_download.bash): SLC products, stack directories, configs, baselines and run_files lines.
# Prints a line only for a date that still had something to delete.
function remove_excluded_dates_from_stack() {
    local slc_dir="${1:-SLC}"
    local excluded_file="$slc_dir/dates_excluded_from_stack.txt"
    [[ -s "$excluded_file" ]] || return 0
    local -a stack_date_dirs=(secondarys coreg_secondarys coarse_interferograms interferograms merged)
    local line ymd reason d f
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[0-9]{8} ]] || continue
        ymd="${line:0:8}"
        reason="$(echo "${line:8}" | awk '{print $1}')"
        local -a removed_from=()
        local -a paths=()
        shopt -s nullglob
        paths=("$slc_dir"/*"${ymd}"T*)
        (( ${#paths[@]} > 0 )) && removed_from+=("$slc_dir")
        for d in "${stack_date_dirs[@]}"; do
            if [[ -d "$d/$ymd" ]]; then
                paths+=("$d/$ymd")
                removed_from+=("$d")
            fi
        done
        local -a matches
        for d in configs baselines; do
            matches=("$d"/*"${ymd}"*)
            if (( ${#matches[@]} > 0 )); then
                paths+=("${matches[@]}")
                removed_from+=("$d")
            fi
        done
        matches=(run_files/run_*_"${ymd}"_*.{e,o,time_log} run_files/stdout_run_04_fullBurst_geo2rdr/*"${ymd}"*)
        (( ${#matches[@]} > 0 )) && paths+=("${matches[@]}")
        shopt -u nullglob
        for f in "${paths[@]}"; do
            rm -rf "$f"
        done
        if [[ "$(_remove_date_from_run_files_bash run_files "$ymd" 2)" != "0" ]]; then
            removed_from+=("run_files")
        fi
        if (( ${#removed_from[@]} > 0 )); then
            echo "Removed $ymd from ${removed_from[*]} ($reason, see $excluded_file)"
        fi
    done < "$excluded_file"
}

###########################################
# Aux data dirs a run reads: orbits for Sentinel-1, ERA5 unless tropospheric correction is off.
function aux_data_dirs_for_run() {
    local dirs=()
    if [[ "$platform_str" == *"SENTINEL-1"* ]]; then
        dirs+=(S1orbits S1aux)
    fi
    if [[ "${template[mintpy.troposphericDelay.method]:-auto}" != "no" ]]; then
        dirs+=(WEATHER)
    fi
    echo "${dirs[*]}"
}

###########################################
# Code and templates dirs, relative to $SCRATCHDIR, backed up so jobs survive scratch purges.
function install_dirs_for_run() {
    local scratch_root dir abs dirs=()
    scratch_root=$(cd "$SCRATCHDIR" && pwd -P)
    for dir in "$MINSAR_HOME" "$TEMPLATES"; do
        abs=$(cd "$dir" 2>/dev/null && pwd -P) || continue
        [[ "$abs" == "$scratch_root"/* ]] && dirs+=("${abs#"$scratch_root"/}")
    done
    echo "${dirs[*]}"
}

###########################################
# Foreground sync_aux_data.bash, with a message for each directory that takes more than 5 s.
# $1: log file, $2: restore or archive, $3: --max-age days, then the directories.
function sync_aux_data_with_notice() {
    local log="$1" mode="$2" max_age="$3" dir notice_pid restore_opt="" message="Archiving %s to $WORKDIR"
    shift 3
    [[ "$mode" == "restore" ]] && restore_opt="--restore" && message="Restoring missing files of %s from $WORKDIR"
    : > "$log"
    for dir in "$@"; do
        # the sleep outlives a killed notice and must not hold stdout
        ( sleep 5 > /dev/null 2>&1; printf "$message, may take several minutes: %s\n" "$dir" "$log" ) &
        notice_pid=$!
        sync_aux_data.bash $restore_opt --max-age "$max_age" "$dir" >> "$log" 2>&1 || echo "sync_aux_data.bash failed for $dir: $log"
        kill "$notice_pid" 2>/dev/null || true
        wait "$notice_pid" 2>/dev/null || true
    done
}

###########################################
# restore: $WORKDIR -> $SCRATCHDIR. Install dirs block (purged code must be back before jobs start,
# at most every 3 days because scanning miniforge3 is slow); aux dirs run in the background.
# archive: $SCRATCHDIR -> $WORKDIR, blocking inside a SLURM job (background processes are killed at
# job end). Each dir is archived at most every 7 days.
function sync_aux_data_for_run() {
    local mode="$1" aux_dirs install_dirs
    local log="$WORK_DIR/out_sync_aux_data_${mode}.log"
    aux_dirs=$(aux_data_dirs_for_run)
    install_dirs=$(install_dirs_for_run)
    if [[ "$mode" == "restore" ]]; then
        if [[ -n "$install_dirs" ]]; then
            sync_aux_data_with_notice "$WORK_DIR/out_sync_install_restore.log" restore 3 $install_dirs
        fi
        [[ -n "$aux_dirs" ]] && nohup sync_aux_data.bash --restore --max-age 7 $aux_dirs > "$log" 2>&1 &
        return 0
    fi
    local dirs="$aux_dirs $install_dirs"
    [[ -z "${dirs// /}" ]] && return 0
    if [[ -n "${SLURM_JOB_ID:-}" ]]; then
        sync_aux_data_with_notice "$log" archive 7 $dirs
    else
        nohup sync_aux_data.bash --max-age 7 $dirs > "$log" 2>&1 &
    fi
    return 0
}

###########################################
# walltimes_memory.log of a failed ISCE run goes to the data server as <project>/failed_run/pic
function upload_failed_run_record() {
    [[ "${PROFILE_FLAG:-}" == "True" && "${upload_flag:-0}" == "1" && -f walltimes_memory.log ]] || return 0
    mkdir -p failed_run/pic
    cp walltimes_memory.log failed_run/pic/
    upload_data_products.py failed_run/pic --quiet-summary || true
}
