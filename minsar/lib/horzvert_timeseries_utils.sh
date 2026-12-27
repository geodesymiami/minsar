# horzvert_timeseries_utils.sh
# Sourced by minsar/bin/horzvert_timeseries.bash and reference_point_hdfeos5.bash.
#
# Map a resolved geo_*.he5 path to its sibling radar-coded S1*.he5 when present.
# Horzvert must re-reference and geocode from radar LOS; geo-only inputs without
# a sibling are rejected.

# If path is a directory that does not already end in network_*, and it
# contains network_* subdirectories, return the youngest one (newest mtime).
# Files, paths that already end in network_*, and directories with no
# network_* child (mintpy, etc.) are returned unchanged.
# A miaplpy* directory with no network_* child is an error.
hv_append_youngest_network_dir() {
    local path base youngest d nd_saved
    path=$(hv_strip_trailing_slashes "$1")
    if [[ -z "$path" || -f "$path" || ! -d "$path" ]]; then
        printf '%s' "$path"
        return 0
    fi
    base=$(basename "$path")
    if [[ "$base" == network_* ]]; then
        printf '%s' "$path"
        return 0
    fi
    nd_saved=$(shopt -p nullglob || true)
    shopt -s nullglob
    youngest=""
    for d in "$path"/network_*/; do
        [[ -d "$d" ]] || continue
        d="${d%/}"
        if [[ -z "$youngest" || "$d" -nt "$youngest" ]]; then
            youngest="$d"
        fi
    done
    eval "$nd_saved"
    if [[ -n "$youngest" ]]; then
        printf '%s' "$youngest"
        return 0
    fi
    if [[ "$base" == miaplpy || "$base" == miaplpy_* ]]; then
        echo "Error: no network_* directory under $path" >&2
        return 1
    fi
    printf '%s' "$path"
}

# A project dir (basename not mintpy*, miaplpy* or network_*) becomes the dir
# holding its youngest .he5: miaplpy*/network_*/, mintpy*/ or dolphin*/timeseries/ per TYPE.
# TYPE auto: the first of miaplpy, mintpy, dolphin with an .he5.
# A dolphin* dir becomes its timeseries/ subdir.
# Other paths are returned unchanged.
hv_youngest_product_dir() {
    local path type base pattern youngest nd_saved
    local -a he5_files=() patterns=()
    path=$(hv_strip_trailing_slashes "$1")
    type="$2"
    if [[ -z "$path" || -f "$path" || ! -d "$path" ]]; then
        printf '%s' "$path"
        return 0
    fi
    base=$(basename "$path")
    if [[ "$base" == mintpy* || "$base" == miaplpy* || "$base" == network_* ]]; then
        printf '%s' "$path"
        return 0
    fi
    if [[ "$base" == dolphin* && -d "$path/timeseries" ]]; then
        printf '%s' "$path/timeseries"
        return 0
    fi
    if [[ "$base" == timeseries && "$(basename "$(dirname "$path")")" == dolphin* ]]; then
        printf '%s' "$path"
        return 0
    fi
    case "$type" in
        dolphin) patterns=("dolphin*/timeseries/*.he5") ;;
        miaplpy) patterns=("miaplpy*/network_*/*.he5") ;;
        mintpy)  patterns=("mintpy*/*.he5") ;;
        auto)    patterns=("miaplpy*/network_*/*.he5" "mintpy*/*.he5" "dolphin*/timeseries/*.he5") ;;
        *) echo "Error: unknown product type: $type" >&2; return 1 ;;
    esac
    nd_saved=$(shopt -p nullglob || true)
    shopt -s nullglob
    for pattern in "${patterns[@]}"; do
        he5_files=("$path"/$pattern)
        [[ ${#he5_files[@]} -gt 0 ]] && break
    done
    eval "$nd_saved"
    if [[ ${#he5_files[@]} -eq 0 ]]; then
        echo "Error: no ${patterns[*]} under $path" >&2
        return 1
    fi
    youngest=$(ls -t "${he5_files[@]}" | head -1)
    dirname "$youngest" | tr -d '\n'
}

# Strip trailing slashes so a file path like foo.he5/ is treated as a file.
# Bash [[ -f foo.he5/ ]] is false even when foo.he5 exists, which would send
# the path into directory HE5 selection and fail.
hv_strip_trailing_slashes() {
    local p="$1"
    while [[ -n "$p" && "$p" != "/" && "$p" == */ ]]; do
        p="${p%/}"
    done
    printf '%s' "$p"
}

# User-facing path: $SCRATCHDIR/relative/... when under SCRATCHDIR, else absolute.
hv_scratchdir_display_path() {
    local path="$1"
    local abs_dir scratch_abs rel

    [[ -z "$path" ]] && return 0
    abs_dir=$(realpath "$path" 2>/dev/null || echo "$path")
    abs_dir="${abs_dir%/}/"

    if [[ -n "${SCRATCHDIR:-}" ]]; then
        scratch_abs=$(realpath "$SCRATCHDIR" 2>/dev/null || (cd "$SCRATCHDIR" && pwd))
        scratch_abs="${scratch_abs%/}/"
        if [[ "$abs_dir" == "$scratch_abs"* ]]; then
            rel="${abs_dir#$scratch_abs}"
            printf '$SCRATCHDIR/%s' "$rel"
            return 0
        fi
    fi
    printf '%s' "$abs_dir"
}

# Append one run_workflow-style line to log in the given directory.
hv_append_dir_log() {
    local dir="$1"
    local line="$2"
    local abs_dir

    [[ -z "$line" || -z "$dir" ]] && return 0
    abs_dir=$(realpath "$dir" 2>/dev/null || echo "$dir")
    [[ -d "$abs_dir" ]] && echo "$line" >> "${abs_dir}/log"
}

# Overwrite commands.bash with this horzvert_timeseries.bash invocation.
hv_write_commands_bash() {
    local dest="$1"
    shift
    local ts cmd_line arg

    [[ -n "$dest" ]] || return 0
    mkdir -p "$(dirname "$dest")"
    ts=$(date +"%Y%m%d:%H-%M")
    cmd_line="horzvert_timeseries.bash"
    for arg in "$@"; do
        cmd_line+=" $(printf '%q' "$arg")"
    done
    {
        echo '#!/usr/bin/env bash'
        echo "# ${ts}"
        echo "$cmd_line"
    } > "$dest"
    chmod +x "$dest"
}

# Print "In $SCRATCHDIR/..." then "Running: ..." and log to that directory's log.
hv_announce_command() {
    local work_dir="$1"
    local cmd_line="$2"
    local ts

    [[ -z "$work_dir" || -z "$cmd_line" ]] && return 0
    ts=$(date +"%Y%m%d:%H-%M")
    echo "In $(hv_scratchdir_display_path "$work_dir")"
    echo "Running: $cmd_line"
    hv_append_dir_log "$work_dir" "${ts} + ${cmd_line}"
}

hv_he5_radar_los_path() {
    local f="$1"
    local dir base radar

    [[ -z "$f" ]] && {
        echo "hv_he5_radar_los_path: empty path" >&2
        return 1
    }
    dir=$(dirname "$f")
    base=$(basename "$f")

    if [[ "$base" == geo_* ]]; then
        radar="${dir}/${base#geo_}"
        if [[ -f "$radar" ]]; then
            echo "$radar"
            return 0
        fi
        echo "hv_he5_radar_los_path: geo HE5 has no sibling radar file: $f (expected $radar)" >&2
        return 1
    fi

    echo "$f"
    return 0
}

# Move newer short HE5 onto long corner-suffix path when save_hdfeos5.py wrote a short name.
_hv_promote_merge_newer_short_onto_long() {
    local f="$1" short_sibling="$2"
    if [[ -f "$short_sibling" && "$short_sibling" -nt "$f" ]]; then
        echo "hv_promote_short_he5_to_corner_filename: moving updated $(basename "$short_sibling") -> $(basename "$f")" >&2
        rm -f "$f"
        if ! mv "$short_sibling" "$f"; then
            echo "hv_promote_short_he5_to_corner_filename: mv failed: $short_sibling -> $f" >&2
            return 1
        fi
    fi
    echo "$f"
    return 0
}

# If directory contains both a short-name HE5 and a long-name variant with corner suffix,
# reference_point_hdfeos5.bash + save_hdfeos5.py often update only the short basename
# (metadata + --update --suffix; corner segments are not in the output name). Unify by
# moving the updated short file onto the long corner-suffix path when they are siblings.
# Handles MiaplPy (…_miaplpy_…_filt*DS) and MintPy (…_mintpy_… with no dataset suffix).
hv_promote_short_he5_to_corner_filename() {
    local f dir base prefix suffix c n_matches picked longpath
    local long_prefix long_suffix short_sibling mintpy_prefix

    f="$1"
    [[ -n "$f" ]] || {
        echo "hv_promote_short_he5_to_corner_filename: empty path" >&2
        return 1
    }
    [[ -f "$f" ]] || {
        echo "hv_promote_short_he5_to_corner_filename: not a file: $f" >&2
        return 1
    }

    dir=$(dirname "$f")
    base=$(basename "$f" .he5)

    # --- MiaplPy: long form with corner suffix + optional filt*DS suffix ---
    long_prefix=""
    long_suffix=""
    if [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_miaplpy[-_0-9]*_[0-9]{8}-[0-9]{8})_[NS][^_]+_[NS][^_]+_[NS][^_]+_[NS][^_]+_(filt.*DS|filtSingDS)(_[^_]+)?$ ]]; then
        long_prefix="${BASH_REMATCH[1]}"
        long_suffix="${BASH_REMATCH[2]}${BASH_REMATCH[3]}"
    elif [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_miaplpy[-_0-9]*_[0-9]{8}-XXXXXXXX)_[NS][^_]+_[NS][^_]+_[NS][^_]+_[NS][^_]+_(filt.*DS|filtSingDS)(_[^_]+)?$ ]]; then
        long_prefix="${BASH_REMATCH[1]}"
        long_suffix="${BASH_REMATCH[2]}${BASH_REMATCH[3]}"
    fi
    if [[ -n "$long_prefix" && -n "$long_suffix" ]]; then
        short_sibling="${dir}/${long_prefix}_${long_suffix}.he5"
        _hv_promote_merge_newer_short_onto_long "$f" "$short_sibling"
        return $?
    fi

    # --- MintPy: long form with corner suffix (no filt*DS token) ---
    mintpy_prefix=""
    if [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_mintpy[-_0-9]*_[0-9]{8})-(XXXXXXXX)_[NS][^_]+_[NS][^_]+_[NS][^_]+_[NS][^_]+$ ]]; then
        mintpy_prefix="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
    elif [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_mintpy[-_0-9]*_[0-9]{8}-[0-9]{8})_[NS][^_]+_[NS][^_]+_[NS][^_]+_[NS][^_]+$ ]]; then
        mintpy_prefix="${BASH_REMATCH[1]}"
    fi
    if [[ -n "$mintpy_prefix" ]]; then
        for short_sibling in \
            "${dir}/${mintpy_prefix}.he5" \
            "${dir}/${mintpy_prefix}_XXXXXXXX.he5"; do
            if [[ -f "$short_sibling" && "$short_sibling" -nt "$f" ]]; then
                _hv_promote_merge_newer_short_onto_long "$f" "$short_sibling"
                return $?
            fi
        done
        echo "$f"
        return 0
    fi

    # Corner-suffix basename without a matching promote rule: leave as-is.
    if [[ "$base" =~ _miaplpy[-_0-9]*_[0-9]{8}-[0-9]{8}_[NS] ]] || [[ "$base" =~ _miaplpy[-_0-9]*_[0-9]{8}-XXXXXXXX_[NS] ]]; then
        echo "$f"
        return 0
    fi
    if [[ "$base" =~ _mintpy[-_0-9]*_[0-9]{8}-(XXXXXXXX|[0-9]{8})_[NS] ]]; then
        echo "$f"
        return 0
    fi

    # --- MiaplPy: short form only ---
    prefix=""
    suffix=""
    if [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_miaplpy[-_0-9]*_[0-9]{8}-[0-9]{8})_(filt.*DS|filtSingDS)(_[^_]+)?$ ]]; then
        prefix="${BASH_REMATCH[1]}"
        suffix="${BASH_REMATCH[2]}${BASH_REMATCH[3]}"
    elif [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_miaplpy[-_0-9]*_[0-9]{8}-XXXXXXXX)_(filt.*DS|filtSingDS)(_[^_]+)?$ ]]; then
        prefix="${BASH_REMATCH[1]}"
        suffix="${BASH_REMATCH[2]}${BASH_REMATCH[3]}"
    fi
    if [[ -n "$prefix" && -n "$suffix" && "$base" == "${prefix}_${suffix}" ]]; then
        n_matches=0
        picked=""
        for c in "$dir/${prefix}_"[NS]*"_${suffix}.he5"; do
            [[ -f "$c" ]] || continue
            n_matches=$((n_matches + 1))
            picked="$c"
        done
        if [[ $n_matches -gt 0 ]]; then
            if [[ $n_matches -gt 1 ]]; then
                echo "hv_promote_short_he5_to_corner_filename: warning: ${n_matches} matches for ${prefix}_N*_${suffix}.he5; using $(basename "$picked")" >&2
            fi
            longpath="$picked"
            if [[ "$(realpath "$f" 2>/dev/null || echo "$f")" != "$(realpath "$longpath" 2>/dev/null || echo "$longpath")" ]]; then
                echo "hv_promote_short_he5_to_corner_filename: moving updated $(basename "$f") -> $(basename "$longpath")" >&2
                rm -f "$longpath"
                if ! mv "$f" "$longpath"; then
                    echo "hv_promote_short_he5_to_corner_filename: mv failed: $f -> $longpath" >&2
                    return 1
                fi
                echo "$longpath"
                return 0
            fi
        fi
    fi

    # --- MintPy: short form only (no corner segments) ---
    mintpy_prefix=""
    if [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_mintpy[-_0-9]*_[0-9]{8})-(XXXXXXXX)$ ]]; then
        mintpy_prefix="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
    elif [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_mintpy[-_0-9]*_[0-9]{8})-([0-9]{8})$ ]]; then
        mintpy_prefix="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
    elif [[ "$base" =~ ^([A-Za-z0-9]+_[^_]+_[^_]+_mintpy[-_0-9]*_[0-9]{8}-XXXXXXXX)_XXXXXXXX$ ]]; then
        mintpy_prefix="${BASH_REMATCH[1]}"
    fi
    if [[ -n "$mintpy_prefix" && ( "$base" == "$mintpy_prefix" || "$base" == "${mintpy_prefix}_XXXXXXXX" ) ]]; then
        n_matches=0
        picked=""
        for c in "$dir/${mintpy_prefix}_"[NS]*.he5; do
            [[ -f "$c" ]] || continue
            n_matches=$((n_matches + 1))
            picked="$c"
        done
        if [[ $n_matches -gt 0 ]]; then
            if [[ $n_matches -gt 1 ]]; then
                echo "hv_promote_short_he5_to_corner_filename: warning: ${n_matches} matches for ${mintpy_prefix}_N*.he5; using $(basename "$picked")" >&2
            fi
            longpath="$picked"
            if [[ "$(realpath "$f" 2>/dev/null || echo "$f")" != "$(realpath "$longpath" 2>/dev/null || echo "$longpath")" ]]; then
                echo "hv_promote_short_he5_to_corner_filename: moving updated $(basename "$f") -> $(basename "$longpath")" >&2
                rm -f "$longpath"
                if ! mv "$f" "$longpath"; then
                    echo "hv_promote_short_he5_to_corner_filename: mv failed: $f -> $longpath" >&2
                    return 1
                fi
                echo "$longpath"
                return 0
            fi
        fi
    fi

    echo "$f"
    return 0
}

# Backward-compatible alias (MiaplPy-only name retained for callers and tests).
hv_promote_miaplpy_short_he5_to_corner_filename() {
    hv_promote_short_he5_to_corner_filename "$@"
}

# Print False | login_node | compute_node (via minsar.utils.system_utils).
hv_are_we_on_slurm_system() {
    python3 -c 'from minsar.utils.system_utils import are_we_on_slurm_system; r = are_we_on_slurm_system(); print(r if r else "False")'
}

# True when we should wrap a script-style run file as one SLURM .job (HPC login, not already in a job).
hv_should_use_slurm_jobfile() {
    if declare -F minsar_should_use_slurm_jobfile >/dev/null 2>&1; then
        minsar_should_use_slurm_jobfile
        return
    fi
    local status
    status=$(hv_are_we_on_slurm_system 2>/dev/null || echo "False")
    [[ "$status" == "login_node" && -z "${SLURM_JOB_ID:-}" ]]
}

# True on the Jetstream / insarmaps host that serves HDF5EOS (do not upload to self).
hv_is_on_data_server() {
    local host_s host_f remote
    [[ "${PLATFORM_NAME:-}" == "jetstream" ]] && return 0
    [[ "${HOSTNAME:-}" == "perfectly-elegant-tapir" ]] && return 0
    [[ "${HOSTNAME:-}" =~ ^insarmaps[123]$ ]] && return 0
    host_s=$(hostname -s 2>/dev/null || hostname)
    host_f=$(hostname -f 2>/dev/null || hostname)
    [[ "$host_s" == "perfectly-elegant-tapir" ]] && return 0
    remote="${REMOTEHOST_DATA:-}"
    if [[ -n "$remote" ]]; then
        [[ "$host_s" == "$remote" || "$host_f" == "$remote" ]] && return 0
    fi
    return 1
}

# filtDS, PS, DS, or empty from an HE5, gpkg, or sidecar basename.
# filt*DS is tested before DS so ..._filtDS is not treated as DS.
hv_dataset_token_from_name() {
    local base="$1"
    base=$(basename "$base")
    base="${base%.he5}"
    base="${base%.hvparams}"
    base="${base%.gpkg}"
    base="${base%.h5}"
    base="${base%.txt}"
    if [[ "$base" == *filt* && "$base" == *DS* ]]; then
        printf '%s' filtDS
        return 0
    fi
    if [[ "$base" == *PS* ]]; then
        printf '%s' PS
        return 0
    fi
    if [[ "$base" == *DS* ]]; then
        printf '%s' DS
        return 0
    fi
    printf '%s' ''
}

# Shared token of two inputs. Errors when one is DS and the other is filtDS.
hv_dataset_token_for_inputs() {
    local t1 t2
    t1=$(hv_dataset_token_from_name "$1")
    t2=$(hv_dataset_token_from_name "$2")
    if [[ "$t1" != "$t2" ]]; then
        echo "Error: dataset tokens differ: $(basename "$1") (${t1:-none}) vs $(basename "$2") (${t2:-none})" >&2
        return 1
    fi
    printf '%s' "$t1"
}

# True when an insarmaps URL's startDataset belongs to this token.
hv_url_matches_dataset_token() {
    local line="$1"
    local token="$2"
    local dataset
    [[ "$line" =~ startDataset=([^&[:space:]]+) ]] || return 1
    dataset=$(hv_dataset_token_from_name "${BASH_REMATCH[1]}")
    [[ "$dataset" == "$token" ]]
}

# Drop this dataset's URLs from insarmaps.log and keep every other dataset.
hv_prune_insarmaps_log() {
    local log_file="$1"
    local token="$2"
    local line tmp
    [[ -f "$log_file" ]] || return 0
    tmp=$(mktemp)
    while IFS= read -r line || [[ -n "$line" ]]; do
        if hv_url_matches_dataset_token "$line" "$token"; then
            continue
        fi
        printf '%s\n' "$line"
    done < "$log_file" > "$tmp"
    mv "$tmp" "$log_file"
}

# Newest vert or horz HE5 whose basename token matches. kind is vert or horz.
hv_newest_product_he5() {
    local outdir="$1"
    local kind="$2"
    local token="${3-}"
    local f newest="" nd_saved
    [[ -d "$outdir" ]] || return 0
    nd_saved=$(shopt -p nullglob || true)
    shopt -s nullglob
    for f in "$outdir"/*${kind}*.he5; do
        [[ -f "$f" ]] || continue
        [[ "$(hv_dataset_token_from_name "$f")" == "$token" ]] || continue
        if [[ -z "$newest" || "$f" -nt "$newest" ]]; then
            newest="$f"
        fi
    done
    eval "$nd_saved"
    printf '%s' "$newest"
}

# Remove only this dataset's vert/horz HE5 and .hvparams. Other tokens stay.
hv_remove_dataset_products() {
    local outdir="$1"
    local token="$2"
    local f nd_saved
    [[ -d "$outdir" ]] || return 0
    nd_saved=$(shopt -p nullglob || true)
    shopt -s nullglob
    for f in "$outdir"/*vert*.he5 "$outdir"/*horz*.he5 "$outdir"/*.hvparams; do
        [[ -e "$f" ]] || continue
        [[ "$(hv_dataset_token_from_name "$f")" == "$token" ]] || continue
        rm -f "$f"
    done
    eval "$nd_saved"
}

# Rewrite data_files.txt: drop this token's previous paths, keep the other dataset.
# header is the comment line. Remaining args are this run's paths.
hv_merge_data_files() {
    local data_files="$1"
    local token="$2"
    local header="$3"
    shift 3
    local -a fresh=("$@")
    local -a kept=()
    local line
    if [[ -f "$data_files" ]]; then
        while IFS= read -r line || [[ -n "$line" ]]; do
            [[ -z "$line" || "$line" == \#* ]] && continue
            [[ "$(hv_dataset_token_from_name "$line")" == "$token" ]] && continue
            kept+=("$line")
        done < "$data_files"
    fi
    {
        printf '%s\n' "$header"
        if [[ ${#kept[@]} -gt 0 ]]; then
            printf '%s\n' "${kept[@]}"
        fi
        if [[ ${#fresh[@]} -gt 0 ]]; then
            printf '%s\n' "${fresh[@]}"
        fi
    } > "$data_files"
}

# Rewrite insarmaps.log start lat/lon to the vert product and disable flyToDatasetCenter.
# When HV_DATASET_TOKEN is set, only that dataset's URLs are rewritten.
hv_normalize_insarmaps_coordinates() {
    local log_file="$1"
    local vert_lat vert_lon line tmp

    [[ -f "$log_file" ]] || return 0
    echo "Normalizing coordinates in insarmaps.log to use vert coordinates..."
    if [[ ! -v HV_DATASET_TOKEN ]]; then
        vert_lat=$(grep "vert" "$log_file" | head -n 1 | cut -d/ -f5)
        vert_lon=$(grep "vert" "$log_file" | head -n 1 | cut -d/ -f6)
        echo "Using vert coordinates: $vert_lat, $vert_lon"
        sed -i.bak -E "s|(/start/)[^/]+/[^/]+/|\1${vert_lat}/${vert_lon}/|" "$log_file"
        sed -i.bak -E "s|flyToDatasetCenter=true|flyToDatasetCenter=false|g" "$log_file"
        rm -f "${log_file}.bak"
        echo "Updated all coordinates in insarmaps.log and disabled flyToDatasetCenter"
        return 0
    fi

    vert_lat=""
    vert_lon=""
    while IFS= read -r line || [[ -n "$line" ]]; do
        hv_url_matches_dataset_token "$line" "$HV_DATASET_TOKEN" || continue
        [[ "$line" == *vert* ]] || continue
        vert_lat=$(printf '%s' "$line" | cut -d/ -f5)
        vert_lon=$(printf '%s' "$line" | cut -d/ -f6)
        break
    done < "$log_file"
    if [[ -z "$vert_lat" || -z "$vert_lon" ]]; then
        echo "No vert URL for dataset token '${HV_DATASET_TOKEN}' in $log_file"
        return 0
    fi
    echo "Using vert coordinates: $vert_lat, $vert_lon"
    tmp=$(mktemp)
    while IFS= read -r line || [[ -n "$line" ]]; do
        if hv_url_matches_dataset_token "$line" "$HV_DATASET_TOKEN"; then
            line=$(printf '%s' "$line" | sed -E "s|(/start/)[^/]+/[^/]+/|\\1${vert_lat}/${vert_lon}/|")
            line=${line//flyToDatasetCenter=true/flyToDatasetCenter=false}
        fi
        printf '%s\n' "$line"
    done < "$log_file" > "$tmp"
    mv "$tmp" "$log_file"
    echo "Updated coordinates for dataset token '${HV_DATASET_TOKEN}' in insarmaps.log"
}

hv_data_files_contains() {
    local data_files="$1"
    local path="$2"
    [[ -f "$data_files" ]] && grep -qxF "$path" "$data_files"
}

# Geometry file for save_qgis.py (-g): geocoded HDFEOS use self; radar uses inputs/geometryRadar.h5.
hv_geom_for_save_qgis_he5() {
    local he5="$1"
    local dir base

    [[ -n "$he5" && -f "$he5" ]] || return 1
    dir=$(dirname "$he5")
    base=$(basename "$he5")

    if [[ "$base" == geo_* || "$base" == *vert* || "$base" == *horz* ]] || hv_he5_is_geocoded "$he5"; then
        echo "$he5"
        return 0
    fi
    if [[ -f "${dir}/inputs/geometryRadar.h5" ]]; then
        echo "${dir}/inputs/geometryRadar.h5"
        return 0
    fi
    echo "$he5"
    return 0
}

# Ensure MinSAR patched save_qgis (HDFEOS .he5) is linked into MintPy (install_additions.bash step).
hv_ensure_minsar_save_qgis_links() {
    local mh="${MINSAR_HOME:-}"
    local mod cli mintpy_src

    if [[ -z "$mh" ]]; then
        mh="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
    fi
    mod="${mh}/additions/mintpy/save_qgis.py"
    cli="${mh}/additions/mintpy/cli/save_qgis.py"
    mintpy_src="${mh}/tools/MintPy/src/mintpy"
    [[ -f "$mod" && -f "$cli" && -d "${mintpy_src}/cli" ]] || return 1
    ln -sf "$mod" "${mintpy_src}/save_qgis.py"
    ln -sf "$cli" "${mintpy_src}/cli/save_qgis.py"
    return 0
}

# save_qgis.py wrapper: MinSAR HDFEOS-aware save_qgis; always pass -g.
hv_save_qgis_he5() {
    local he5="$1"
    local geom

    [[ -n "$he5" && -f "$he5" ]] || {
        echo "hv_save_qgis_he5: missing .he5: $he5" >&2
        return 1
    }
    geom=$(hv_geom_for_save_qgis_he5 "$he5") || return 1
    if ! hv_ensure_minsar_save_qgis_links; then
        echo "hv_save_qgis_he5: MinSAR save_qgis additions not found (MINSAR_HOME=$MINSAR_HOME)" >&2
        return 1
    fi
    save_qgis.py "$he5" -g "$geom"
}

# Print geo if save_qgis.py takes an estimated HV_SAVE_QGIS_MAX_SECONDS or less for all files together, else off.
HV_SAVE_QGIS_MAX_SECONDS=60
hv_save_qgis_auto_mode() {
    python3 - "$HV_SAVE_QGIS_MAX_SECONDS" "$@" <<'PY'
import sys

import h5py
import numpy as np

max_seconds = float(sys.argv[1])
seconds = 0
for he5 in sys.argv[2:]:
    with h5py.File(he5, "r") as f:
        grid = f["HDFEOS/GRIDS/timeseries"]
        num_dates = grid["observation/displacement"].shape[0]
        num_points = np.count_nonzero(grid["quality/mask"][:])
    # Fit to runs with 3e3 to 1.3e6 points and 12 to 297 dates (Stampede3 skx, Dec 2026)
    seconds += 4 + 0.3e-6 * num_points * (num_dates + 20)

mode = "geo" if seconds <= max_seconds else "off"
print(f"GeoPackage export: estimated {seconds:.0f} s, limit {max_seconds:.0f} s: {'on' if mode == 'geo' else 'off'}", file=sys.stderr)
print(mode)
PY
}

hv_append_gpkg_for_he5() {
    local data_files="$1"
    local he5_path="$2"
    local gpkg_path="${he5_path%.he5}.gpkg"
    local r_he5 r_gpkg
    [[ -z "$he5_path" || "$he5_path" != *.he5 ]] && return 0
    if [[ ! -f "$he5_path" ]]; then
        echo "Error: --save-qgis expected .he5 missing: $he5_path" >&2
        return 1
    fi
    if [[ ! -f "$gpkg_path" ]]; then
        echo "Error: --save-qgis expected GeoPackage missing: $gpkg_path" >&2
        return 1
    fi
    r_he5=$(hv_data_files_relpath "$he5_path")
    r_gpkg=$(hv_data_files_relpath "$gpkg_path")
    hv_data_files_contains "$data_files" "$r_he5" || echo "$r_he5" >> "$data_files"
    hv_data_files_contains "$data_files" "$r_gpkg" || echo "$r_gpkg" >> "$data_files"
}

# Upload product dir to Jetstream unless this host is the data server.
hv_maybe_upload_horzvert_dir() {
    local product_dir="$1"
    if hv_is_on_data_server; then
        echo "Skipping Jetstream upload (on data server)"
        return 0
    fi
    echo ""
    echo "##############################################"
    echo "Uploading $product_dir to Jetstream"
    upload_data_products.py "$product_dir"
}

# Locate insarmaps.log near an HE5 (same dir, pic/, parent, parent/pic/).
hv_find_insarmaps_log_for_he5() {
    local he5="$1"
    local dir parent
    [[ -n "$he5" && -f "$he5" ]] || return 1
    dir=$(dirname "$he5")
    parent=$(dirname "$dir")
    local candidate
    for candidate in \
        "${dir}/insarmaps.log" \
        "${dir}/pic/insarmaps.log" \
        "${parent}/insarmaps.log" \
        "${parent}/pic/insarmaps.log"; do
        if [[ -f "$candidate" ]]; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

# Last http(s) URL line from an insarmaps.log (empty if none).
hv_last_insarmaps_url() {
    local log_file="$1"
    [[ -f "$log_file" ]] || return 1
    grep -E '^https?://' "$log_file" | tail -1
}

# Relative path for data_files.txt (under $SCRATCHDIR when possible).
hv_data_files_relpath() {
    local path="$1"
    local abs
    [[ -z "$path" ]] && return 0
    abs=$(realpath "$path" 2>/dev/null || echo "$path")
    hv_runfile_path "$abs"
}

# Copy the overlay's redirect pages (to insarmaps' /overlay/<folder>) into product dir and write urls.log.
hv_write_overlay_and_urls() {
    local outdir="$1"
    local horzvert_rel="$2"
    local lib_dir html_source origin urls_log

    [[ -n "$outdir" && -d "$outdir" ]] || return 1
    lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    html_source="${lib_dir}/../html"
    cp "$html_source/overlay.html" "$outdir/"
    cp "$html_source/matrix.html" "$outdir/"
    cp "$outdir/overlay.html" "$outdir/index.html"
    urls_log="${outdir}/urls.log"
    if write_insarmaps_framepage_urls.py "${horzvert_rel:-$outdir}" --outdir "${horzvert_rel:-$outdir}"; then
        return 0
    fi
    # Fallback when message_rsmas / env is incomplete: the overlay's URL on the host insarmaps.log names.
    origin=$(grep -m1 -oE '^[[:space:]]*https?://[^/[:space:]?#]+' "$outdir/insarmaps.log" 2>/dev/null | tr -d '[:space:]' || true)
    if [[ -n "$origin" ]]; then
        echo "${origin}/overlay/${horzvert_rel:-$(basename "$outdir")}" > "$urls_log"
        echo "Warning: write_insarmaps_framepage_urls.py failed; wrote fallback $urls_log" >&2
        return 0
    fi
    echo "Warning: write_insarmaps_framepage_urls.py failed; no URL in $outdir/insarmaps.log for urls.log" >&2
    return 0
}

# When --no-insarmaps: build product insarmaps.log from last URL in asc/desc logs.
hv_assemble_insarmaps_log_from_inputs() {
    local outdir="$1"
    local radar1="$2"
    local radar2="$3"
    local log_file url found=0
    local out_log="${outdir}/insarmaps.log"

    : > "$out_log"
    for he5 in "$radar1" "$radar2"; do
        [[ -n "$he5" && -f "$he5" ]] || continue
        log_file=$(hv_find_insarmaps_log_for_he5 "$he5") || continue
        url=$(hv_last_insarmaps_url "$log_file") || continue
        [[ -z "$url" ]] && continue
        echo "$url" >> "$out_log"
        found=1
        echo "Using last URL from $log_file"
    done
    if [[ $found -eq 0 ]]; then
        rm -f "$out_log"
        return 1
    fi
    return 0
}

# Set refPointLat/refPointLon in the URLs of insarmaps.log to the reference point of the vert product. The overlay
# takes it from there for all datasets; without it each is shown relative to its own reference point.
# When HV_DATASET_TOKEN is set, only that dataset's URLs are changed.
hv_set_insarmaps_reference_point() {
    local log_file="$1" vert="$2"
    local ref line tmp
    [[ -f "$log_file" ]] || return 0
    ref=$(python3 -c "import h5py, sys; a = h5py.File(sys.argv[1], 'r').attrs; print('&refPointLat=%.5f&refPointLon=%.5f' % (float(a['REF_LAT']), float(a['REF_LON'])))" "$vert") || return 1
    tmp=$(mktemp)
    while IFS= read -r line || [[ -n "$line" ]]; do
        if [[ "$line" == *startDataset=* ]] && { [[ ! -v HV_DATASET_TOKEN ]] || hv_url_matches_dataset_token "$line" "$HV_DATASET_TOKEN"; }; then
            line=$(sed -E 's/&refPointL(at|on)=[^&]*//g' <<< "$line")"$ref"
        fi
        printf '%s\n' "$line"
    done < "$log_file" > "$tmp"
    mv "$tmp" "$log_file"
}

# Write data_files.txt, InsarMaps HTML/urls, download commands; optionally upload.
# Args: OUTDIR LAT_STEP LON_STEP RADAR1 RADAR2 INGEST_INSARMAPS INGEST_LOS SAVE_QGIS DO_UPLOAD HORZVERT_REL
hv_finish_horzvert_run() {
    local outdir="$1"
    local lat_step="$2"
    local lon_step="$3"
    local radar1="$4"
    local radar2="$5"
    local ingest_insarmaps="$6"
    local ingest_los="$7"
    local save_qgis="$8"
    local do_upload="$9"
    local horzvert_rel="${10}"
    local data_files vert horz geo1 geo2
    local r_vert r_horz r_radar1 r_radar2 r_geo1 r_geo2

    outdir=$(realpath "$outdir")
    if [[ -n "${SCRATCHDIR:-}" && -d "$SCRATCHDIR" ]]; then
        cd "$SCRATCHDIR"
    fi

    vert="${VERT:-}"
    horz="${HORZ:-}"
    if [[ -z "$vert" || ! -f "$vert" ]]; then
        if [[ -v HV_DATASET_TOKEN ]]; then
            vert=$(hv_newest_product_he5 "$outdir" vert "$HV_DATASET_TOKEN")
        else
            vert=$(ls -t "$outdir"/*vert*.he5 2>/dev/null | head -1 || true)
        fi
    fi
    if [[ -z "$horz" || ! -f "$horz" ]]; then
        if [[ -v HV_DATASET_TOKEN ]]; then
            horz=$(hv_newest_product_he5 "$outdir" horz "$HV_DATASET_TOKEN")
        else
            horz=$(ls -t "$outdir"/*horz*.he5 2>/dev/null | head -1 || true)
        fi
    fi
    if [[ -z "$vert" || -z "$horz" || ! -f "$vert" || ! -f "$horz" ]]; then
        echo "Error: missing *vert*/*horz*.he5 under $outdir" >&2
        return 1
    fi
    vert=$(realpath "$vert")
    horz=$(realpath "$horz")
    if ! radar1=$(hv_promote_short_he5_to_corner_filename "$(realpath "$radar1")"); then return 1; fi
    if ! radar2=$(hv_promote_short_he5_to_corner_filename "$(realpath "$radar2")"); then return 1; fi
    radar1=$(realpath "$radar1")
    radar2=$(realpath "$radar2")
    geo1=$(hv_geo_product_path "$radar1") || return 1
    geo2=$(hv_geo_product_path "$radar2") || return 1
    geo1=$(realpath "$geo1" 2>/dev/null || echo "$geo1")
    geo2=$(realpath "$geo2" 2>/dev/null || echo "$geo2")

    r_vert=$(hv_data_files_relpath "$vert")
    r_horz=$(hv_data_files_relpath "$horz")
    r_radar1=$(hv_data_files_relpath "$radar1")
    r_radar2=$(hv_data_files_relpath "$radar2")
    r_geo1=$(hv_data_files_relpath "$geo1")
    r_geo2=$(hv_data_files_relpath "$geo2")

    data_files="$outdir/data_files.txt"
    local -a fresh_paths=()
    fresh_paths+=("$r_vert" "$r_horz" "$r_radar1")
    if [[ "$radar1" != "$radar2" ]]; then
        fresh_paths+=("$r_radar2")
    fi
    if [[ "$geo1" != "$radar1" && -f "$geo1" ]]; then
        fresh_paths+=("$r_geo1")
    fi
    if [[ "$geo2" != "$radar2" && "$geo2" != "$geo1" && -f "$geo2" ]]; then
        fresh_paths+=("$r_geo2")
    fi
    if [[ -v HV_DATASET_TOKEN ]]; then
        hv_merge_data_files "$data_files" "$HV_DATASET_TOKEN" \
            "# geocode-lalo-step $lat_step $lon_step" "${fresh_paths[@]}"
    else
        {
            echo "# geocode-lalo-step $lat_step $lon_step"
            printf '%s\n' "${fresh_paths[@]}"
        } > "$data_files"
    fi
    if [[ "$save_qgis" != "off" && -n "$save_qgis" ]]; then
        hv_append_gpkg_for_he5 "$data_files" "$vert" || return 1
        hv_append_gpkg_for_he5 "$data_files" "$horz" || return 1
        hv_append_gpkg_for_he5 "$data_files" "$geo1" || return 1
        hv_append_gpkg_for_he5 "$data_files" "$geo2" || return 1
        if [[ "$save_qgis" == "all" ]]; then
            hv_append_gpkg_for_he5 "$data_files" "$radar1" || return 1
            hv_append_gpkg_for_he5 "$data_files" "$radar2" || return 1
        fi
    fi

    # Always write download_commands.txt from data_files.txt.
    create_data_download_commands.py "$data_files"

    if [[ "$ingest_insarmaps" == "1" ]]; then
        hv_normalize_insarmaps_coordinates "$outdir/insarmaps.log"
        hv_set_insarmaps_reference_point "$outdir/insarmaps.log" "$vert" || return 1
        echo ""
        echo "##############################################"
        echo "Write InsarMaps HTML / urls"
        hv_write_overlay_and_urls "$outdir" "${horzvert_rel:-$outdir}"
        if [[ -f "$outdir/urls.log" ]]; then
            echo "insarmaps frames created:"
            cat "$outdir/urls.log"
        fi
    elif hv_assemble_insarmaps_log_from_inputs "$outdir" "$radar1" "$radar2"; then
        hv_set_insarmaps_reference_point "$outdir/insarmaps.log" "$vert" || return 1
        echo ""
        echo "##############################################"
        echo "Write InsarMaps HTML / urls from existing asc/desc insarmaps.log"
        hv_write_overlay_and_urls "$outdir" "${horzvert_rel:-$outdir}"
        if [[ -f "$outdir/urls.log" ]]; then
            echo "insarmaps frames created:"
            cat "$outdir/urls.log"
        fi
    else
        echo "No asc/desc insarmaps.log URLs found; skipping overlay.html / urls.log"
    fi

    if [[ "$do_upload" == "1" ]]; then
        hv_maybe_upload_horzvert_dir "${horzvert_rel:-$outdir}"
    fi
}

# Path for run_horzvert2timeseries: under $SCRATCHDIR → relative; else absolute.
hv_runfile_path() {
    local path="$1"
    local abs scratch_abs

    [[ -z "$path" ]] && return 0
    abs=$(realpath "$path" 2>/dev/null || echo "$path")
    if [[ -n "${SCRATCHDIR:-}" ]]; then
        scratch_abs=$(realpath "$SCRATCHDIR" 2>/dev/null || (cd "$SCRATCHDIR" && pwd))
        scratch_abs="${scratch_abs%/}"
        if [[ "$abs" == "$scratch_abs"/* ]]; then
            printf '%s' "${abs#$scratch_abs/}"
            return 0
        fi
    fi
    printf '%s' "$abs"
}

# mintpy/miaplpy path component from a file or directory (e.g. miaplpy_202001_202410).
hv_extract_processing_method_dir() {
    local path="$1"
    local dir
    [[ -z "$path" ]] && return 1
    dir="$([ -f "$path" ] && dirname "$path" || echo "$path")"
    echo "$dir" | tr '/' '\n' | grep -E '^(mintpy|miaplpy)(_|$)' | head -1
}

# Comparable period length for a processing-method dir name (months or days).
# Matches trailing _YYYYMM-YYYYMM or _YYYYMMDD-YYYYMMDD (e.g. miaplpy_7-24_Big1_201504-202608).
# Bare mintpy/miaplpy (no dates) → 0 so dated names win when picking the longer span.
hv_processing_method_dir_span() {
    local name="$1"
    local s e sm em sd ed

    if [[ "$name" =~ _([0-9]{6})-([0-9]{6})$ ]]; then
        s="${BASH_REMATCH[1]}"
        e="${BASH_REMATCH[2]}"
        sm=$((10#${s:0:4} * 12 + 10#${s:4:2}))
        em=$((10#${e:0:4} * 12 + 10#${e:4:2}))
        echo $((em - sm))
        return 0
    fi
    if [[ "$name" =~ _([0-9]{8})-([0-9]{8})$ ]]; then
        s="${BASH_REMATCH[1]}"
        e="${BASH_REMATCH[2]}"
        sd=$(date -d "${s:0:4}-${s:4:2}-${s:6:2}" +%s 2>/dev/null || true)
        ed=$(date -d "${e:0:4}-${e:4:2}-${e:6:2}" +%s 2>/dev/null || true)
        if [[ -n "$sd" && -n "$ed" ]]; then
            echo $(((ed - sd) / 86400))
            return 0
        fi
        echo $((10#$e - 10#$s))
        return 0
    fi
    echo 0
}

# Among two input paths, keep the mintpy/miaplpy dir covering the longer period.
# Example: miaplpy_202001_202412 vs miaplpy_202001_202410 → miaplpy_202001_202412
hv_longest_processing_method_dir() {
    local path1="$1"
    local path2="$2"
    local d1 d2 s1 s2

    d1=$(hv_extract_processing_method_dir "$path1" || true)
    d2=$(hv_extract_processing_method_dir "$path2" || true)
    [[ -z "$d1" && -z "$d2" ]] && {
        echo "mintpy"
        return 0
    }
    [[ -z "$d1" ]] && {
        echo "$d2"
        return 0
    }
    [[ -z "$d2" || "$d1" == "$d2" ]] && {
        echo "$d1"
        return 0
    }
    s1=$(hv_processing_method_dir_span "$d1")
    s2=$(hv_processing_method_dir_span "$d2")
    if ((s1 >= s2)); then
        echo "$d1"
    else
        echo "$d2"
    fi
}

# Product dir name of two dolphin .he5 files, one per track pair and common period:
# dolphin_vfine_ms15_A47_D127_20260530-20261208 (ascending first). Empty if not both are dolphin.
hv_dolphin_product_dirname() {
    local file1="$1" file2="$2" start_date="$3" end_date="$4" period="$5"
    [[ "$file1" == *dolphin*/timeseries/* && "$file2" == *dolphin*/timeseries/* ]] || return 0
    if [[ -n "$period" ]]; then
        start_date="${period%%:*}"
        end_date="${period##*:}"
    fi
    python3 - "$file1" "$file2" "$start_date" "$end_date" <<'PY'
import os
import sys

import h5py

files, start, end = sys.argv[1:3], sys.argv[3], sys.argv[4]
tracks, first, last = [], [start], [end or '99999999']
for name in files:
    with h5py.File(name, 'r') as f:
        direction, orbit = f.attrs['ORBIT_DIRECTION'][0].upper(), int(f.attrs['relative_orbit'])
        dates = [d.decode() for d in f['HDFEOS/GRIDS/timeseries/observation/date'][:]]
    tracks.append((direction, orbit))
    first.append(min(dates))
    last.append(max(dates))
if max(first) > min(last):
    sys.exit(f'Error: no common period: {max(first)} to {min(last)}')
subdir = os.path.basename(os.path.dirname(os.path.dirname(os.path.realpath(files[0]))))
print('_'.join([subdir] + [f'{d}{o}' for d, o in sorted(tracks)] + [f'{max(first)}-{min(last)}']))
PY
}

# True when HE5 is geocoded (MintPy: Y_FIRST present, or COORDINATES=GEO).
hv_he5_is_geocoded() {
    local he5="$1"
    [[ -n "$he5" && -f "$he5" ]] || return 1
    HV_HE5="$he5" python3 - <<'PY'
import os
import sys

from mintpy.utils import readfile

try:
    atr = readfile.read_attribute(os.environ["HV_HE5"])
except Exception:
    sys.exit(1)
coords = str(atr.get("COORDINATES", "") or "").upper()
sys.exit(0 if coords == "GEO" or "Y_FIRST" in atr else 1)
PY
}

# Geo product path for horzvert: already-geocoded file as-is; else dirname/geo_<basename>.
hv_geo_product_path() {
    local f="$1"
    local dir base

    [[ -n "$f" ]] || {
        echo "hv_geo_product_path: empty path" >&2
        return 1
    }
    dir=$(dirname "$f")
    base=$(basename "$f")
    if [[ "$base" == geo_* ]]; then
        echo "$f"
        return 0
    fi
    if hv_he5_is_geocoded "$f"; then
        echo "$f"
        return 0
    fi
    echo "${dir}/geo_${base}"
    return 0
}

# Exit 0 if radar must be geocoded (missing geo, radar newer, or posting mismatch).
# Already-geocoded inputs (Y_FIRST / COORDINATES=GEO) never need geocode.py.
need_geocode() {
    local radar="$1"
    local geo="$2"
    local lat_step="${3:-}"
    local lon_step="${4:-}"
    if hv_he5_is_geocoded "$radar"; then
        return 1
    fi
    [[ ! -f "$geo" ]] && return 0
    [[ "$radar" -nt "$geo" ]] && return 0
    if [[ -n "$lat_step" && -n "$lon_step" ]]; then
        hv_he5_posting_matches "$geo" "$lat_step" "$lon_step" && return 1
        return 0
    fi
    return 1
}

# True when HE5 Y_STEP/X_STEP match lat/lon step (sign ignored).
hv_he5_posting_matches() {
    local he5="$1"
    local lat_step="$2"
    local lon_step="$3"
    HV_HE5="$he5" HV_LAT_STEP="$lat_step" HV_LON_STEP="$lon_step" python3 - <<'PY'
import os
import sys

from mintpy.utils import readfile

he5 = os.environ["HV_HE5"]
try:
    atr = readfile.read_attribute(he5)
    y_step = abs(float(atr["Y_STEP"]))
    x_step = abs(float(atr["X_STEP"]))
    lat_step = abs(float(os.environ["HV_LAT_STEP"]))
    lon_step = abs(float(os.environ["HV_LON_STEP"]))
except Exception:
    sys.exit(1)
sys.exit(0 if abs(y_step - lat_step) <= 1e-8 and abs(x_step - lon_step) <= 1e-8 else 1)
PY
}

# Wait for background PIDs; fail if any exited non-zero (set -e friendly).
hv_wait_pids() {
    local pid status=0
    for pid in "$@"; do
        wait "$pid" || status=1
    done
    return "$status"
}

# Print the ingest_insarmaps.bash commands in ./log newer than every file in HV_INGESTED_AFTER (run file,
# input .he5): the ingests that this run completed before a timeout. Prints nothing if it is unset.
hv_completed_ingests() {
    local file stamp cutoff=""
    [[ -v HV_INGESTED_AFTER && -f log ]] || return 0
    for file in "${HV_INGESTED_AFTER[@]}"; do
        stamp=$(date -r "$file" +%Y%m%d:%H-%M) || return 1
        [[ "$stamp" > "$cutoff" ]] && cutoff="$stamp"
    done
    CUTOFF="$cutoff" awk '$2 == "*" && $3 == "ingest_insarmaps.bash" && $1 > ENVIRON["CUTOFF"] {sub(/^[^ ]+ \* /, ""); print}' log
}

# Run ingest_insarmaps.bash and, when it is completed, append the same command line to scratch_log (SCRATCHDIR/log).
# Skips an ingest that hv_completed_ingests lists.
# Usage: hv_ingest_insarmaps_logged SCRATCH_LOG [ingest_insarmaps.bash args...]
# Call from product dir cwd so ingest writes insarmaps.log next to overlay.html.
hv_ingest_insarmaps_logged() {
    local scratch_log="$1"
    shift
    local log_cmd="ingest_insarmaps.bash" arg

    for arg in "$@"; do
        log_cmd+=" $(printf '%q' "$arg")"
    done
    if grep -qxF -- "ingest_insarmaps.bash $*" <<< "$(hv_completed_ingests)"; then
        echo "Already ingested: $1"
        return 0
    fi
    ingest_insarmaps.bash "$@" || return
    if [[ -n "$scratch_log" ]]; then
        mkdir -p "$(dirname "$scratch_log")"
        echo "$(date +%Y%m%d:%H-%M) * ${log_cmd}" >> "$scratch_log"
    fi
}

# URL of an asc/desc .he5 that is already in insarmaps: from ./insarmaps.log or the insarmaps.log files
# of its directory up to its project directory. Empty if there is none or the server does not have the dataset.
hv_ingested_url_of_he5() {
    local he5="$1"
    local name dir url origin i
    local -a logs=(insarmaps.log)
    name=$(basename "$he5" .he5)
    dir=$(dirname "$he5")
    for i in 1 2 3; do
        logs+=("$dir/insarmaps.log" "$dir/pic/insarmaps.log")
        dir=$(dirname "$dir")
    done
    url=$(cat "${logs[@]}" 2>/dev/null | grep -E "startDataset=${name}(&|$)" | tail -1 || true)
    [[ -n "$url" ]] || return 0
    origin=$(grep -oE '^https?://[^/]+' <<< "$url") || return 0
    curl -sf -m 30 -o /dev/null "$origin/recolor/$name" && echo "$url"
    return 0
}

# Add the URL of an asc/desc .he5 to ./insarmaps.log, or ingest it if URL is empty.
# Usage: hv_add_los_to_insarmaps URL SCRATCH_LOG HE5 [ingest_insarmaps.bash args...]
hv_add_los_to_insarmaps() {
    local url="$1" name
    shift
    if [[ -z "$url" ]]; then
        hv_ingest_insarmaps_logged "$@"
        return
    fi
    name=$(basename "$2" .he5)
    echo "Already in insarmaps: $name"
    grep -qE "startDataset=${name}(&|$)" insarmaps.log 2>/dev/null || echo "$url" >> insarmaps.log
}

# Reference the files of the GeoPackage export to one point.
# Usage: hv_reference_for_qgis LAT LON VERT HORZ HE5...  (radar-coded files before their geocoded ones)
hv_reference_for_qgis() {
    local lat="$1" lon="$2" vert="$3" horz="$4" he5 previous=""
    shift 4
    for he5 in "$@"; do
        [[ "$he5" == "$previous" ]] && continue
        reference_point_hdfeos5.bash "$he5" --ref-lalo "$lat" "$lon" || return 1
        previous="$he5"
        # horz/vert do not depend on the reference point of the inputs: keep them newer, for the cache check
        if [[ "$he5" -nt "$vert" || "$he5" -nt "$horz" ]]; then
            touch "$vert" "$horz"
        fi
    done
}

# Write script-style run file run_horzvert2timeseries (may contain & / wait).
# Paths under $SCRATCHDIR are written relative (cwd = $SCRATCHDIR when the run file runs).
# Required: HV_RUN_FILE, HV_RADAR1, HV_RADAR2, HV_REF_LAT, HV_REF_LON, HV_OUTDIR
# Optional: HV_CACHE_HIT=0|1, HV_GEOCODE_ARGS, HV_PY_SUFFIX, HV_COMPUTE_PARALLEL=1|0,
#           HV_INGEST_PARALLEL=0|1, HV_INGEST_INSARMAPS=1|0, HV_INGEST_LOS=1|0,
#           HV_INGEST_WORKERS_OPTS (string), HV_GEOM_FILE_ARGS, HV_DATASET_OPT1, HV_DATASET_OPT2,
#           HV_SAVE_QGIS=off|auto|geo|all  (geo: vert/horz + geo asc/desc; all: + radar asc/desc;
#           auto: geo or off, decided in the run file from the product size),
#           HV_UPLOAD=0 (upload deferred to login node after job; do not set 1),
#           HV_GEOCODE_LAT_STEP, HV_GEOCODE_LON_STEP, HV_FORCE=0|1,
#           HV_DATASET_TOKEN (DS, filtDS, PS, or empty for MintPy)
hv_write_run_horzvert2timeseries() {
    local run_file="${HV_RUN_FILE:?}"
    local radar1="${HV_RADAR1:?}"
    local radar2="${HV_RADAR2:?}"
    local ref_lat="${HV_REF_LAT:?}"
    local ref_lon="${HV_REF_LON:?}"
    local outdir="${HV_OUTDIR:?}"
    local cache_hit="${HV_CACHE_HIT:-0}"
    local geocode_args="${HV_GEOCODE_ARGS:-}"
    local py_suffix="${HV_PY_SUFFIX:-}"
    local compute_parallel="${HV_COMPUTE_PARALLEL:-1}"
    local ingest_parallel="${HV_INGEST_PARALLEL:-0}"
    local ingest_insarmaps="${HV_INGEST_INSARMAPS:-1}"
    local ingest_los="${HV_INGEST_LOS:-1}"
    local save_qgis="${HV_SAVE_QGIS:-off}"
    local do_upload="${HV_UPLOAD:-0}"
    local lat_step="${HV_GEOCODE_LAT_STEP:-}"
    local lon_step="${HV_GEOCODE_LON_STEP:-}"
    local force="${HV_FORCE:-0}"
    local workers_opts="${HV_INGEST_WORKERS_OPTS:-}"
    local geom_args="${HV_GEOM_FILE_ARGS:-}"
    local ds1="${HV_DATASET_OPT1:-}"
    local ds2="${HV_DATASET_OPT2:-}"
    local dataset_token="${HV_DATASET_TOKEN-}"
    local geo1 geo2 r_radar1 r_radar2 r_geo1 r_geo2 r_outdir
    local q_radar1 q_radar2 q_geo1 q_geo2 q_outdir amp=""
    local utils_sh abs_outdir abs_radar1 abs_radar2 abs_geo1 abs_geo2 abs_scratch_log
    local q_abs_outdir q_abs_radar1 q_abs_radar2 q_abs_geo1 q_abs_geo2 q_scratch_log q_abs_run_file

    utils_sh="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/horzvert_timeseries_utils.sh"

    mkdir -p "$(dirname "$run_file")" "$outdir"
    [[ "$ingest_parallel" == "1" ]] && amp=" &"

    geo1=$(hv_geo_product_path "$radar1") || return 1
    geo2=$(hv_geo_product_path "$radar2") || return 1
    r_radar1=$(hv_runfile_path "$radar1")
    r_radar2=$(hv_runfile_path "$radar2")
    r_geo1=$(hv_runfile_path "$geo1")
    r_geo2=$(hv_runfile_path "$geo2")
    r_outdir=$(hv_runfile_path "$outdir")
    q_radar1=$(printf '%q' "$r_radar1")
    q_radar2=$(printf '%q' "$r_radar2")
    q_geo1=$(printf '%q' "$r_geo1")
    q_geo2=$(printf '%q' "$r_geo2")
    q_outdir=$(printf '%q' "$r_outdir")

    # Absolute paths for ingest after cd into the product dir.
    abs_outdir=$(realpath "$outdir" 2>/dev/null || echo "$outdir")
    abs_radar1=$(realpath "$radar1" 2>/dev/null || echo "$radar1")
    abs_radar2=$(realpath "$radar2" 2>/dev/null || echo "$radar2")
    abs_geo1=$(realpath "$geo1" 2>/dev/null || echo "$geo1")
    abs_geo2=$(realpath "$geo2" 2>/dev/null || echo "$geo2")
    q_abs_outdir=$(printf '%q' "$abs_outdir")
    q_abs_radar1=$(printf '%q' "$abs_radar1")
    q_abs_radar2=$(printf '%q' "$abs_radar2")
    q_abs_geo1=$(printf '%q' "$abs_geo1")
    q_abs_geo2=$(printf '%q' "$abs_geo2")
    abs_scratch_log=""
    if [[ -n "${SCRATCHDIR:-}" ]]; then
        abs_scratch_log="$(realpath "$SCRATCHDIR" 2>/dev/null || echo "$SCRATCHDIR")/log"
    fi
    q_scratch_log=$(printf '%q' "$abs_scratch_log")
    q_abs_run_file=$(printf '%q' "$(realpath "$run_file")")

    {
        echo '#!/usr/bin/env bash'
        echo 'set -euo pipefail'
        echo "source $(printf '%q' "$utils_sh")"
        echo "HV_DATASET_TOKEN=$(printf '%q' "$dataset_token")"
        if [[ -n "${SCRATCHDIR:-}" ]]; then
            echo "cd $(printf '%q' "$(realpath "$SCRATCHDIR" 2>/dev/null || echo "$SCRATCHDIR")")"
        fi
        echo ""

        if [[ "$cache_hit" != "1" ]]; then
            echo "need_geocode1=0"
            echo "need_geocode2=0"
            if [[ "$force" == "1" ]]; then
                # --force re-geocodes radar inputs only; already-geocoded files stay as-is.
                echo "hv_he5_is_geocoded ${q_radar1} || need_geocode1=1"
                echo "hv_he5_is_geocoded ${q_radar2} || need_geocode2=1"
            else
                echo "need_geocode ${q_radar1} ${q_geo1} $(printf '%q' "$lat_step") $(printf '%q' "$lon_step") && need_geocode1=1"
                echo "need_geocode ${q_radar2} ${q_geo2} $(printf '%q' "$lat_step") $(printf '%q' "$lon_step") && need_geocode2=1"
            fi
            echo ""
            if [[ "$compute_parallel" == "1" ]]; then
                echo "pids=()"
                echo "if [[ \$need_geocode1 -eq 1 ]]; then"
                echo "  geocode.py ${q_radar1} ${geocode_args} &"
                echo "  pids+=(\"\$!\")"
                echo "fi"
                echo "if [[ \$need_geocode2 -eq 1 ]]; then"
                echo "  geocode.py ${q_radar2} ${geocode_args} &"
                echo "  pids+=(\"\$!\")"
                echo "fi"
                echo "if [[ \${#pids[@]} -gt 0 ]]; then"
                echo "  hv_wait_pids \"\${pids[@]}\" || exit 1"
                echo "fi"
            else
                echo "if [[ \$need_geocode1 -eq 1 ]]; then"
                echo "  geocode.py ${q_radar1} ${geocode_args}"
                echo "fi"
                echo "if [[ \$need_geocode2 -eq 1 ]]; then"
                echo "  geocode.py ${q_radar2} ${geocode_args}"
                echo "fi"
            fi
            echo ""
            echo "horzvert_timeseries.py ${q_geo1} ${q_geo2}${py_suffix}${geom_args}"
            echo "wait"
            echo ""
        fi

        if [[ "$save_qgis" != "off" || "$ingest_insarmaps" == "1" ]]; then
            echo "VERT=\$(hv_newest_product_he5 ${q_outdir} vert \"\$HV_DATASET_TOKEN\")"
            echo "HORZ=\$(hv_newest_product_he5 ${q_outdir} horz \"\$HV_DATASET_TOKEN\")"
            echo "if [[ -z \"\$VERT\" || -z \"\$HORZ\" || ! -f \"\$VERT\" || ! -f \"\$HORZ\" ]]; then"
            echo "  echo \"Error: missing *vert*/*horz*.he5 under ${q_outdir}\" >&2"
            echo "  exit 1"
            echo "fi"
            echo "VERT=\$(realpath \"\$VERT\")"
            echo "HORZ=\$(realpath \"\$HORZ\")"
        fi

        if [[ "$save_qgis" == "auto" ]]; then
            echo "SAVE_QGIS=\$(hv_save_qgis_auto_mode \"\$VERT\" \"\$HORZ\" ${q_abs_geo1} ${q_abs_geo2})"
        else
            echo "SAVE_QGIS=$(printf '%q' "$save_qgis")"
        fi
        if [[ "$save_qgis" != "off" ]]; then
            local q_ref_files="${q_abs_geo1} ${q_abs_geo2}"
            [[ "$save_qgis" == "all" ]] && q_ref_files="${q_abs_radar1} ${q_abs_geo1} ${q_abs_radar2} ${q_abs_geo2}"
            echo 'if [[ "$SAVE_QGIS" != "off" ]]; then'
            echo "  hv_reference_for_qgis $(printf '%q' "$ref_lat") $(printf '%q' "$ref_lon") \"\$VERT\" \"\$HORZ\" ${q_ref_files}"
            echo '  hv_save_qgis_he5 "$VERT"'
            echo '  hv_save_qgis_he5 "$HORZ"'
            echo "  hv_save_qgis_he5 ${q_abs_geo1}"
            echo "  hv_save_qgis_he5 ${q_abs_geo2}"
            echo 'fi'
            if [[ "$save_qgis" == "all" ]]; then
                echo "hv_save_qgis_he5 ${q_abs_radar1}"
                echo "hv_save_qgis_he5 ${q_abs_radar2}"
            fi
            echo ""
        fi

        if [[ "$ingest_insarmaps" == "1" ]]; then
            # Cd into product dir so ingest writes insarmaps.log next to overlay.html.
            # Drop only this dataset's previous URLs; keep the other dataset. A restart keeps the URLs
            # of the ingests it skips.
            # Also append command lines to SCRATCHDIR/log via hv_ingest_insarmaps_logged.
            echo "cd ${q_abs_outdir}"
            if [[ "$ingest_los" == "1" ]]; then
                echo "LOS1_URL=\$(hv_ingested_url_of_he5 ${q_abs_radar1})"
                echo "LOS2_URL=\$(hv_ingested_url_of_he5 ${q_abs_radar2})"
            fi
            echo "HV_INGESTED_AFTER=(${q_abs_run_file} ${q_abs_radar1} ${q_abs_radar2})"
            echo "[[ -n \"\$(hv_completed_ingests)\" ]] || hv_prune_insarmaps_log insarmaps.log \"\$HV_DATASET_TOKEN\""
            echo "hv_ingest_insarmaps_logged ${q_scratch_log} \"\$VERT\" ${workers_opts}${amp}"
            echo "hv_ingest_insarmaps_logged ${q_scratch_log} \"\$HORZ\" ${workers_opts}${amp}"
            if [[ "$ingest_los" == "1" ]]; then
                if [[ -n "$ds1" ]]; then
                    echo "hv_add_los_to_insarmaps \"\$LOS1_URL\" ${q_scratch_log} ${q_abs_radar1} --dataset $(printf '%q' "$ds1") ${workers_opts}${amp}"
                else
                    echo "hv_add_los_to_insarmaps \"\$LOS1_URL\" ${q_scratch_log} ${q_abs_radar1} ${workers_opts}${amp}"
                fi
                if [[ -n "$ds2" ]]; then
                    echo "hv_add_los_to_insarmaps \"\$LOS2_URL\" ${q_scratch_log} ${q_abs_radar2} --dataset $(printf '%q' "$ds2") ${workers_opts}${amp}"
                else
                    echo "hv_add_los_to_insarmaps \"\$LOS2_URL\" ${q_scratch_log} ${q_abs_radar2} ${workers_opts}${amp}"
                fi
            fi
            if [[ "$ingest_parallel" == "1" ]]; then
                echo "wait"
            fi
        fi

        echo ""
        echo "hv_finish_horzvert_run ${q_abs_outdir} $(printf '%q' "$lat_step") $(printf '%q' "$lon_step") \\"
        echo "  ${q_abs_radar1} ${q_abs_radar2} \\"
        echo "  $(printf '%q' "$ingest_insarmaps") $(printf '%q' "$ingest_los") \"\$SAVE_QGIS\" \\"
        echo "  $(printf '%q' "$do_upload") ${q_outdir}"
        # The run is complete: running the file again ingests everything
        echo "touch ${q_abs_run_file}"
    } > "$run_file"

    chmod +x "$run_file"
}

# Write horzvert_timeseries.job next to the run file via job_submission.py.
# Optional: $3=queue, $4=walltime (or HV_QUEUE / HV_WALLTIME).
hv_write_horzvert_jobfile() {
    local run_file="$1"
    local job_name="${2:-horzvert_timeseries}"
    local queue="${3:-${HV_QUEUE:-}}"
    local walltime="${4:-${HV_WALLTIME:-}}"
    local work_dir
    local cmd_args

    [[ -f "$run_file" ]] || {
        echo "hv_write_horzvert_jobfile: missing $run_file" >&2
        return 1
    }
    work_dir=$(dirname "$run_file")
    cmd_args=(--from-file "$(basename "$run_file")" --job-name "$job_name")
    [[ -n "$queue" ]] && cmd_args+=(--queue "$queue")
    [[ -n "$walltime" ]] && cmd_args+=(--walltime "$walltime")
    (
        cd "$work_dir"
        create_horzvert_runfile_job.py "${cmd_args[@]}"
    )
}

# Print the overlay's URL (insarmaps' /overlay/<folder>) after horzvert run (urls.log or latest job stdout).
hv_print_horzvert_overlay_url() {
    local product_dir="$1"
    local urls_log url f

    [[ -n "$product_dir" && -d "$product_dir" ]] || return 0
    product_dir=$(realpath "$product_dir" 2>/dev/null || echo "$product_dir")

    urls_log="${product_dir}/urls.log"
    if [[ -f "$urls_log" ]]; then
        url=$(grep -E '/overlay/' "$urls_log" | grep -v 'layout=matrix' | head -1 || true)
        if [[ -n "$url" ]]; then
            echo ""
            echo "Data at:"
            echo "$url"
            return 0
        fi
    fi

    for f in \
        "${product_dir}/horzvert_timeseries_"*.o \
        "${product_dir}/stdout_horzvert_timeseries/horzvert_timeseries_"*.o; do
        [[ -f "$f" ]] || continue
        url=$(grep -E '^https?://' "$f" | grep '/overlay/' | grep -v 'layout=matrix' | tail -1 || true)
        if [[ -n "$url" ]]; then
            echo ""
            echo "Data at:"
            echo "$url"
            return 0
        fi
    done
    return 0
}

# Execute script-style run file: bash locally, or JOB_SUBMIT .job + run_workflow --jobfile.
# Optional: $3=queue, $4=walltime, $5=product_dir, $6=do_upload, $7=backend (local|slurm).
# Jetstream upload (upload_data_products.py) runs here after success, not inside the SLURM job body.
hv_run_or_submit_script() {
    local run_file="$1"
    local job_name="${2:-horzvert_timeseries}"
    local queue="${3:-${HV_QUEUE:-}}"
    local walltime="${4:-${HV_WALLTIME:-}}"
    local product_dir="${5:-${HV_HORZVERT_DIR:-}}"
    local do_upload="${6:-${HV_DO_UPLOAD:-0}}"
    local backend="${7:-${HV_BACKEND:-}}"
    local job_file work_dir

    [[ -f "$run_file" ]] || {
        echo "hv_run_or_submit_script: missing $run_file" >&2
        return 1
    }
    work_dir=$(dirname "$run_file")

    if [[ -z "$backend" ]]; then
        if hv_should_use_slurm_jobfile; then
            backend="slurm"
        else
            backend="local"
        fi
    fi

    if [[ "$backend" == "slurm" ]]; then
        hv_write_horzvert_jobfile "$run_file" "$job_name" "$queue" "$walltime"
        job_file="${work_dir}/${job_name}.job"
        [[ -f "$job_file" ]] || {
            echo "hv_run_or_submit_script: jobfile not created: $job_file" >&2
            return 1
        }
        echo "Submitting via run_workflow.bash --jobfile $job_file"
        run_workflow.bash --jobfile "$job_file" || return 1
        hv_print_horzvert_overlay_url "$work_dir"
    else
        echo "Running locally: bash $run_file"
        bash "$run_file" || return 1
    fi

    if [[ "$do_upload" == "1" && -n "$product_dir" ]]; then
        hv_maybe_upload_horzvert_dir "$product_dir"
    fi
}

# Resolve a path to a specific .he5 file.
# If path is a file (trailing slashes ignored), return it. If a directory, use
# PlotData's get_eos5_file (selects newest .he5 by mtime; globs path/*.he5 if
# path contains mintpy or network, otherwise path/mintpy/*.he5).
# get_eos5_file prints "HDF5EOS file used: ..." then the path; use only the last line.
# TODO: copy get_eos5_file into minsar to remove PlotData dependency.
resolve_he5() {
    local path
    path=$(hv_strip_trailing_slashes "$1")
    if [[ -f "$path" ]]; then
        echo "$path"
    else
        python3 -c "from plotdata.helper_functions import get_eos5_file; print(get_eos5_file('$path'))" | tail -1
    fi
}

# Return 0 if the basename of file matches dataset type (PS, DS, filtDS, filt*DS, geo). Same logic as ingest_insarmaps.bash.
file_matches_dataset() {
    local file="$1"
    local ds_type="$2"
    local base
    base=$(basename "$file")
    case "$ds_type" in
        geo)
            [[ "$base" != *"DS"* && "$base" != *"PS"* ]]
            ;;
        PS)
            [[ "$base" == *"PS"* ]]
            ;;
        DS)
            [[ "$base" == *"DS"* && "$base" != *"filt"* ]]
            ;;
        filtDS|filt*DS)
            [[ "$base" == *"DS"* && "$base" == *"filt"* ]]
            ;;
        *)
            return 1
            ;;
    esac
}

# Resolve one path to a .he5 file.
# File (trailing slashes ignored): use it as-is, even if --dataset is set.
# Directory: pick the youngest .he5 matching --dataset, or the default newest HE5.
resolve_he5_or_dataset() {
    local path ds
    path=$(hv_strip_trailing_slashes "$1")
    ds="$2"
    if [[ -f "$path" ]]; then
        echo "$path"
        return
    fi
    if [[ -n "$ds" && -d "$path" ]]; then
        local ds_type
        ds_type=$(echo "$ds" | cut -d',' -f1 | xargs)
        local all_he5
        all_he5=($(ls -t "$path"/*.he5 2>/dev/null))
        if [[ ${#all_he5[@]} -eq 0 ]]; then
            echo "Error: No .he5 files found in directory: $path" >&2
            exit 1
        fi
        local f
        for f in "${all_he5[@]}"; do
            if file_matches_dataset "$f" "$ds_type"; then
                echo "$f"
                return
            fi
        done
        echo "Error: No .he5 file matching --dataset '$ds_type' in directory: $path" >&2
        exit 1
    fi
    resolve_he5 "$path"
}

# Compute LON_STEP from LAT_STEP and reference latitude.
# Same formula as horzvert_timeseries.py geocode_timeseries():
#   lon_step = abs(round(lat_step / cos(radians(ref_lat)), 5))
# TODO: copy find_longitude_degree into minsar to remove PlotData dependency.
compute_lon_step() {
    local ref_lat="$1"
    local lat_step="$2"
    python3 -c "from plotdata.helper_functions import find_longitude_degree; print(find_longitude_degree($ref_lat, $lat_step))"
}

# Y_STEP and X_STEP of a geocoded HE5 (absolute values, space separated).
hv_he5_lalo_step() {
    HV_HE5="$1" python3 - <<'PY2'
import os

from mintpy.utils import readfile

atr = readfile.read_attribute(os.environ["HV_HE5"])
print(abs(float(atr["Y_STEP"])), abs(float(atr["X_STEP"])))
PY2
}

# Write data_files.txt, download_commands.txt and insarmaps.log + overlay pages (from the input's insarmaps.log) for one LOS track; optionally upload.
# Args: OUTDIR RADAR GEO SAVE_QGIS(off|geo|all) DO_UPLOAD UPLOAD_DIR
hv_finish_single_track_run() {
    local outdir="$1"
    local radar="$2"
    local geo="$3"
    local save_qgis="$4"
    local do_upload="$5"
    local upload_dir="$6"
    local data_files lalo_step
    local -a paths=()

    outdir=$(realpath "$outdir")
    radar=$(realpath "$radar")
    geo=$(realpath "$geo")
    if [[ -n "${SCRATCHDIR:-}" && -d "$SCRATCHDIR" ]]; then
        cd "$SCRATCHDIR"
    fi

    paths+=("$(hv_data_files_relpath "$radar")")
    [[ "$geo" != "$radar" ]] && paths+=("$(hv_data_files_relpath "$geo")")
    lalo_step=$(hv_he5_lalo_step "$geo") || return 1

    data_files="$outdir/data_files.txt"
    {
        echo "# geocode-lalo-step $lalo_step"
        printf '%s\n' "${paths[@]}"
    } > "$data_files"
    if [[ "$save_qgis" != "off" ]]; then
        hv_append_gpkg_for_he5 "$data_files" "$geo" || return 1
        if [[ "$save_qgis" == "all" ]]; then
            hv_append_gpkg_for_he5 "$data_files" "$radar" || return 1
        fi
    fi

    create_data_download_commands.py "$data_files"

    if hv_assemble_insarmaps_log_from_inputs "$outdir" "$radar" ""; then
        hv_write_overlay_and_urls "$outdir" "$(hv_runfile_path "$outdir")"
        if [[ -f "$outdir/urls.log" ]]; then
            echo "insarmaps frames created:"
            cat "$outdir/urls.log"
        fi
    else
        echo "No insarmaps.log found for $(basename "$radar"); skipping overlay.html / urls.log"
    fi

    if [[ "$do_upload" == "1" ]]; then
        hv_maybe_upload_horzvert_dir "$upload_dir"
    fi
}
