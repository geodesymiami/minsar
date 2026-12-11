#!/usr/bin/env bash
# Create a MinSAR template for the opposite Sentinel pass (orbit label) from an existing template.
# Uses minsar.aoi (last non-commented), else mintpy.subset.lalo, else miaplpy.subset.lalo, then
# get_sar_coverage.py --select to find asc/desc labels and relative orbits.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GET_SAR_COVERAGE="${SCRIPT_DIR}/get_sar_coverage.py"

usage() {
    cat <<'EOF'
Usage: create_opposite_orbit_template.bash [options] TEMPLATE_PATH

Copy TEMPLATE_PATH into the output directory and rename the basename so the orbit label
matches the complementary pass (asc vs desc) for the same AOI. Updates asf.relativeOrbit
to the opposite pass relative orbit number, and asf.frame for ALOS-2.

Options:
  --outdir DIR       Output directory (default: $TEMPLATES, or $TE if TEMPLATES is unset)
  --platform P       Single platform for get_sar_coverage.py --select (default: S1)
  --start-date DATE  YYYYMMDD or YYYY-MM-DD passed to get_sar_coverage.py --select
  --end-date DATE    YYYYMMDD or YYYY-MM-DD passed to get_sar_coverage.py --select

Environment:
  TEMPLATES / TE — used for default --outdir when --outdir is omitted

After a successful write, opposite_orbit.txt is written in the current working directory
(typically the MinSAR project / WORK_DIR) with one line: absolute path to the new template.

Example:
  create_opposite_orbit_template.bash $TE/ChilesSenA120.template
EOF
}

die() {
    echo "create_opposite_orbit_template.bash: $*" >&2
    exit 1
}

# Last non-commented assignment value for KEY (literal, e.g. miaplpy.subset.lalo) in FILE.
last_active_key_value() {
    local file="$1"
    local KEY="$2"
    awk -v KEY="$KEY" '
    function ltrim(s) { sub(/^[[:space:]]+/, "", s); return s }
    {
        raw = $0
        if (ltrim(raw) ~ /^#/) next
        t = ltrim(raw)
        if (index(t, KEY) != 1) next
        rest = substr(t, length(KEY) + 1)
        if (rest !~ /^[[:space:]]*=/) next
        sub(/^[[:space:]]*=[[:space:]]*/, "", rest)
        sub(/#.*/, "", rest)
        sub(/[[:space:]]+$/, "", rest)
        last = rest
    }
    END { print last }
    ' "$file"
}

# True if two paths refer to the same directory (string match or realpath).
_dirs_same() {
    local a="${1%/}" b="${2%/}"
    [[ "$a" == "$b" ]] && return 0
    if command -v realpath >/dev/null 2>&1 && [[ -d "$a" ]] && [[ -d "$b" ]]; then
        [[ "$(realpath "$a")" == "$(realpath "$b")" ]]
        return $?
    fi
    return 1
}

# Print WROTE line: prefer $TEMPLATES or $TE in the message when outdir matches.
print_wrote_line() {
    local outdir="$1" out_base="$2"
    if [[ -n "${TEMPLATES:-}" ]] && _dirs_same "$outdir" "$TEMPLATES"; then
        printf 'WROTE $TEMPLATES/%s.template\n' "$out_base"
        return
    fi
    if [[ -n "${TE:-}" ]] && _dirs_same "$outdir" "$TE"; then
        printf 'WROTE $TE/%s.template\n' "$out_base"
        return
    fi
    printf 'WROTE %s/%s.template\n' "${outdir%/}" "$out_base"
}

outdir=""
platform="S1"
start_date=""
end_date=""
template_path=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --outdir)
            [[ $# -ge 2 ]] || die "--outdir requires an argument"
            outdir="$2"
            shift 2
            ;;
        --platform)
            [[ $# -ge 2 ]] || die "--platform requires an argument"
            platform="$2"
            shift 2
            ;;
        --start-date)
            [[ $# -ge 2 ]] || die "--start-date requires an argument"
            start_date="$2"
            shift 2
            ;;
        --end-date)
            [[ $# -ge 2 ]] || die "--end-date requires an argument"
            end_date="$2"
            shift 2
            ;;
        -*)
            die "unknown option: $1"
            ;;
        *)
            [[ -z "$template_path" ]] || die "extra argument: $1"
            template_path="$1"
            shift
            ;;
    esac
done

[[ -n "$template_path" ]] || { usage >&2; die "TEMPLATE_PATH is required"; }
[[ -f "$template_path" ]] || die "not a file: $template_path"
[[ -f "$GET_SAR_COVERAGE" ]] || die "missing: $GET_SAR_COVERAGE"

if [[ -z "$outdir" ]]; then
    if [[ -n "${TEMPLATES:-}" ]]; then
        outdir="$TEMPLATES"
    elif [[ -n "${TE:-}" ]]; then
        outdir="$TE"
    else
        die "set TEMPLATES or TE (or pass --outdir)"
    fi
fi

subset=""
for area_key in minsar.aoi mintpy.subset.lalo miaplpy.subset.lalo; do
    subset="$(last_active_key_value "$template_path" "$area_key")"
    [[ -n "$subset" && "$subset" != "auto" && "$subset" != "no" ]] && break
    subset=""
done
[[ -n "$subset" ]] || die "no minsar.aoi in $template_path"

sar_args=("$subset" --platform "$platform" --flight-dir both --select)
[[ -n "$start_date" ]] && sar_args+=(--start-date "$start_date")
[[ -n "$end_date" ]] && sar_args+=(--end-date "$end_date")
echo "Running get_sar_coverage.py ${sar_args[*]} ..."
asc_frame=""
desc_frame=""
# shellcheck disable=SC1090
eval "$(python3 "$GET_SAR_COVERAGE" "${sar_args[@]}")"

[[ -n "${asc_label:-}" && -n "${desc_label:-}" ]] || die "get_sar_coverage.py did not set asc_label/desc_label (check AOI and platform)"
[[ -n "${asc_relorbit:-}" && -n "${desc_relorbit:-}" ]] || die "get_sar_coverage.py did not set asc_relorbit/desc_relorbit"

base="$(basename "$template_path" .template)"
opposite_label=""
opposite_relorbit=""
opposite_frame=""
if [[ "$base" == *"$asc_label"* ]]; then
    out_base="${base//${asc_label}/${desc_label}}"
    opposite_label="$desc_label"
    opposite_relorbit="$desc_relorbit"
    opposite_frame="$desc_frame"
elif [[ "$base" == *"$desc_label"* ]]; then
    out_base="${base//${desc_label}/${asc_label}}"
    opposite_label="$asc_label"
    opposite_relorbit="$asc_relorbit"
    opposite_frame="$asc_frame"
else
    die "basename $base.template does not contain asc_label=$asc_label or desc_label=$desc_label"
fi

[[ "$out_base" != "$base" ]] || die "could not substitute orbit label in basename (base=$base opposite=$opposite_label)"

mkdir -p "$outdir"
out_file="${outdir}/${out_base}.template"
cp -f "$template_path" "$out_file"

# Update relativeOrbit on non-comment lines (first number after =); asf.frame follows the orbit (ALOS-2).
tmp="${out_file}.$$"
awk -v rorb="$opposite_relorbit" -v frame="$opposite_frame" '
    /^[[:space:]]*#/ { print; next }
    frame != "" && /^[[:space:]]*asf\.frame[[:space:]]*=/ { next }
    /^[[:space:]]*(asf|ssaraopt)\.relativeOrbit[[:space:]]*=/ {
        sub(/=[[:space:]]*[0-9]+/, "= " rorb)
        print
        if (frame != "") print "asf.frame                            = " frame
        next
    }
    { print }
' "$out_file" >"$tmp"
mv -f "$tmp" "$out_file"

# Record path in the caller's project directory (current working dir, e.g. WORK_DIR).
_opposite_record="$out_file"
if command -v realpath >/dev/null 2>&1; then
    _opposite_record=$(realpath "$out_file")
else
    _opposite_record="$(cd "$(dirname "$out_file")" && pwd)/$(basename "$out_file")"
fi
printf '%s\n' "$_opposite_record" > "${PWD}/opposite_orbit.txt"

print_wrote_line "$outdir" "$out_base"
