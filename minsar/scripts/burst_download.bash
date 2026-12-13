#!/usr/bin/env bash
#
# burst_download.bash — Download ASF bursts and run burst2stack per date
#
# Runs asf_download.sh --print to get burst listing, parses it for dates,
# writes one burst2stack command per date, and runs them in parallel via xargs.
#
# Prerequisites: Run generate_download_command.py first so download_burst2safe.sh
# and burst2stack_cmd.sh exist in the work directory.
#
# Usage:
#   burst_download.bash [--work-dir DIR] [--slc-dir DIR] [--parallel N] [--dates-at-once N] [--skip-listing] [--no-check-bursts-includeAOI] [--help]
#

set -e

SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

usage() {
    echo "Usage: $SCRIPT_NAME [OPTIONS]"
    echo ""
    echo "Download ASF bursts and run burst2stack per date (parallel)."
    echo ""
    echo "Options:"
    echo "  --relativeOrbit N     Relative orbit number (standalone mode)"
    echo "  --intersectsWith POL  AOI polygon, e.g. 'Polygon((W S, E S, E N, W N, W S))' (standalone mode)"
    echo "  --start-date DATE     Start date YYYY-MM-DD (default: 2000-01-01)"
    echo "  --end-date DATE       End date YYYY-MM-DD (default: 2099-12-31)"
    echo "  --exclude-season WIN  Exclude recurring MMDD-MMDD window, e.g. 1005-0320"
    echo "  --aoi S:N,W:E         AOI for the coverage checks and pruning (default: the --intersectsWith extent)"
    echo "  --work-dir DIR        Work directory (default: .)"
    echo "  --slc-dir DIR         SLC directory (default: SLC)"
    echo "  --dir DIR             Same as --slc-dir"
    echo "  --parallel N          Most bursts in download at once (default: 200, on a login node 30)"
    echo "  --dates-at-once N     Most burst2stack runs (dates) at once (default: 20); fewer when"
    echo "                        --parallel / median bursts-per-date is smaller"
    echo "  --skip-listing        Skip asf_download --print; use existing asf_burst_listing.txt"
    echo "  --no-check-bursts-includeAOI  Skip check_if_bursts_includeAOI.py and AOI pruning"
    echo "  --no-check-subswath-coverage  Skip subswath/burst-count repair after burst2stack"
    echo "  --help, -h            Show this help"
    echo ""
    echo "Example:"
    echo "  $SCRIPT_NAME --relativeOrbit 36 --intersectsWith='Polygon((25.32 36.33, 25.49 36.33, 25.49 36.49, 25.32 36.49, 25.32 36.33))' --start-date 2014-10-01 --end-date 2015-12-31 --parallel 30 --dir SLC"
    echo "  $SCRIPT_NAME --relativeOrbit 35 --intersectsWith='Polygon((-121.84 36.2, -121.8 36.2, -121.8 36.28, -121.84 36.28, -121.84 36.2))' --start-date 2016-01-01 --end-date 2026-04-10 --exclude-season 1005-0320 --dir SLC"
    echo ""
    echo "Template mode: run generate_download_command.py first. Standalone: pass --relativeOrbit and --intersectsWith."
    exit 0
}

work_dir="."
slc_dir="SLC"
parallel=""
dates_at_once=20
skip_listing=0
skip_check_include_aoi=0
skip_check_subswath_coverage=0
relative_orbit=""
intersects_with=""
start_date="2000-01-01"
end_date="2099-12-31"
exclude_season=""
aoi_sn_we=""

# Parse options
while [[ $# -gt 0 ]]; do
    case "$1" in
        --work-dir)
            [[ $# -lt 2 ]] && { echo "Error: --work-dir requires an argument" >&2; exit 1; }
            work_dir="$2"
            shift 2
            ;;
        --slc-dir|--dir)
            [[ $# -lt 2 ]] && { echo "Error: $1 requires an argument" >&2; exit 1; }
            slc_dir="$2"
            shift 2
            ;;
        --relativeOrbit=*)
            relative_orbit="${1#--relativeOrbit=}"
            shift
            ;;
        --relativeOrbit)
            [[ $# -lt 2 ]] && { echo "Error: --relativeOrbit requires an argument" >&2; exit 1; }
            relative_orbit="$2"
            shift 2
            ;;
        --intersectsWith=*)
            intersects_with="${1#--intersectsWith=}"
            shift
            ;;
        --intersectsWith)
            [[ $# -lt 2 ]] && { echo "Error: --intersectsWith requires an argument" >&2; exit 1; }
            intersects_with="$2"
            shift 2
            ;;
        --start-date=*)
            start_date="${1#--start-date=}"
            shift
            ;;
        --start-date)
            [[ $# -lt 2 ]] && { echo "Error: --start-date requires an argument" >&2; exit 1; }
            start_date="$2"
            shift 2
            ;;
        --end-date=*)
            end_date="${1#--end-date=}"
            shift
            ;;
        --end-date)
            [[ $# -lt 2 ]] && { echo "Error: --end-date requires an argument" >&2; exit 1; }
            end_date="$2"
            shift 2
            ;;
        --exclude-season=*)
            exclude_season="${1#--exclude-season=}"
            shift
            ;;
        --exclude-season)
            [[ $# -lt 2 ]] && { echo "Error: --exclude-season requires an argument" >&2; exit 1; }
            exclude_season="$2"
            shift 2
            ;;
        --aoi=*)
            aoi_sn_we="${1#--aoi=}"
            shift
            ;;
        --aoi)
            [[ $# -lt 2 ]] && { echo "Error: --aoi requires an argument" >&2; exit 1; }
            aoi_sn_we="$2"
            shift 2
            ;;
        --parallel)
            [[ $# -lt 2 ]] && { echo "Error: --parallel requires an argument" >&2; exit 1; }
            parallel="$2"
            shift 2
            ;;
        --dates-at-once)
            [[ $# -lt 2 ]] && { echo "Error: --dates-at-once requires an argument" >&2; exit 1; }
            dates_at_once="$2"
            shift 2
            ;;
        --skip-listing)
            skip_listing=1
            shift
            ;;
        --no-check-bursts-includeAOI)
            skip_check_include_aoi=1
            shift
            ;;
        --no-check-subswath-coverage)
            skip_check_subswath_coverage=1
            shift
            ;;
        --help|-h)
            usage
            ;;
        -*)
            echo "Error: unknown option: $1" >&2
            exit 1
            ;;
        *)
            echo "Error: unexpected argument: $1" >&2
            exit 1
            ;;
    esac
done

cd "$work_dir" || { echo "Error: cannot cd to $work_dir" >&2; exit 1; }
exclude_season_opt=()
if [[ -n "$exclude_season" ]]; then
    exclude_season_opt=( "--exclude-season=$exclude_season" )
fi

# AOI extension loop: when burst2stack fails with "Products from swaths * do not overlap"
AOI_EXTENSION_INIT=0.01      # degrees per step (~1 km at mid-latitudes)
AOI_EXTENSION_MAX=0.05       # max total extension
AOI_EXTENSION_ITER_MAX=5     # max iterations
AOI_EXTENSION_INIT=0.1      # degrees per step (~1 km at mid-latitudes)
AOI_EXTENSION_MAX=0.5       # max total extension
AOI_EXTENSION_ITER_MAX=20     # max iterations

# Lon-only extension for partial subswath coverage (small AOI on IW boundary)
LON_EXTENSION_INIT=0.02
LON_EXTENSION_MAX=0.15
LON_EXTENSION_ITER_MAX=10

standalone_mode=0
if [[ -n "$relative_orbit" && -n "$intersects_with" ]]; then
    standalone_mode=1
fi

if [[ $standalone_mode -eq 0 ]]; then
    if [[ ! -f download_burst2safe.sh ]]; then
        echo "Error: download_burst2safe.sh not found in $work_dir. Run generate_download_command.py first, or pass --relativeOrbit and --intersectsWith." >&2
        exit 1
    fi
    if [[ ! -f burst2stack_cmd.sh ]]; then
        echo "Error: burst2stack_cmd.sh not found in $work_dir. Run generate_download_command.py first, or pass --relativeOrbit and --intersectsWith." >&2
        exit 1
    fi
fi

mkdir -p "$slc_dir"

# download_timing.txt: one block per run, also when the run ends early
timing_since=$(date +%s)
timing_written=0
write_download_timing() {
    [[ $timing_written -eq 1 ]] && return 0
    timing_written=1
    write_burst_download_timing.py "$slc_dir" --since "$timing_since" || true
}
trap write_download_timing EXIT

# Login nodes are shared: keep the burst requests in flight low there
if [[ -z "$parallel" ]]; then
    [[ "$(hostname)" == *login* ]] && parallel=30 || parallel=200
fi

# 1. Run ASF listing (unless --skip-listing)
if [[ $skip_listing -eq 0 ]]; then
    echo "Running asf_download.sh --print to populate $slc_dir/asf_burst_listing.txt ..."
    if [[ $standalone_mode -eq 1 ]]; then
        # Standalone: build asf_download command from options
        asf_download.sh --processingLevel=BURST --relativeOrbit="$relative_orbit" \
            --intersectsWith="$intersects_with" --platform=SENTINEL-1A,SENTINEL-1B,SENTINEL-1C,SENTINEL-1D \
            --start="$start_date" --end="$end_date" --parallel="$parallel" --dir="$slc_dir" \
            "${exclude_season_opt[@]}" --print \
            > "$slc_dir/asf_burst_listing.txt"
    else
        # Template mode: execute first asf_download line from download_burst2safe.sh
        first_line=$(grep 'asf_download' download_burst2safe.sh | head -1)
        if [[ -n "$exclude_season" ]]; then
            first_line="$first_line --exclude-season=$exclude_season"
        fi
        eval "$first_line"
    fi
fi

if [[ ! -s "$slc_dir/asf_burst_listing.txt" ]]; then
    echo "Error: $slc_dir/asf_burst_listing.txt is missing or empty. Run without --skip-listing." >&2
    exit 1
fi

# 2. Parse listing for unique dates (portable: no grep -oP, no date -d)
# Data lines start with YYYY-MM-DD
dates=$(grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}' "$slc_dir/asf_burst_listing.txt" 2>/dev/null | \
    sed -E 's/^([0-9]{4}-[0-9]{2}-[0-9]{2}).*/\1/' | sort -u)

if [[ -z "$dates" ]]; then
    echo "Error: no date lines found in $slc_dir/asf_burst_listing.txt" >&2
    exit 1
fi

if [[ -n "$exclude_season" ]]; then
    dates_filtered=$(python3 -c "
import sys
from minsar.utils.exclude_season import parse_exclude_season, iso_date_to_date, date_in_exclude_season
start_mmdd, end_mmdd = parse_exclude_season(sys.argv[1])
for token in sys.argv[2:]:
    d = iso_date_to_date(token)
    if not date_in_exclude_season(d, start_mmdd, end_mmdd):
        print(token)
" "$exclude_season" $dates)
    dates="$dates_filtered"
fi

if [[ -z "$dates" ]]; then
    echo "All dates were excluded by --exclude-season=$exclude_season. Nothing to run."
    exit 0
fi

# Median bursts per date: one large date must not slow every date down
median_bursts=$(grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}' "$slc_dir/asf_burst_listing.txt" 2>/dev/null | \
    sed -E 's/^([0-9]{4}-[0-9]{2}-[0-9]{2}).*/\1/' | sort | uniq -c | awk '{print $1}' | sort -n | \
    awk '{v[NR]=$1} END {print (NR ? v[int((NR+1)/2)] : 1)}')

# 3. Get burst2stack args: rel_orbit and extent
if [[ $standalone_mode -eq 1 ]]; then
    rel_orbit="$relative_orbit"
    # Convert intersectsWith polygon to extent W S E N via Python
    extent=$(python3 -c "
import sys
from minsar.utils.process_utilities import convert_intersects_string_to_extent_string
_, ext = convert_intersects_string_to_extent_string(sys.argv[1])
print(' '.join(str(x) for x in ext))
" "$intersects_with")
else
    burst2stack_line=$(grep 'burst2stack' burst2stack_cmd.sh | head -1)
    rel_orbit=$(echo "$burst2stack_line" | sed -E 's/.*--rel-orbit[= ]([^ ]+).*/\1/')
    extent=$(echo "$burst2stack_line" | sed -E 's/.*--extent[= ]([^ ]+ [^ ]+ [^ ]+ [^ ]+).*/\1/')
fi

if [[ -z "$rel_orbit" || -z "$extent" ]]; then
    echo "Error: could not get rel_orbit or extent (standalone: check --relativeOrbit/--intersectsWith; template: check burst2stack_cmd.sh)" >&2
    exit 1
fi

extent_orig="$extent"   # Store for AOI extension loop (extend from original each iteration)
# topsStack.subswath lists swaths: the extent is widened in longitude, the checks use the AOI
[[ -n "$aoi_sn_we" ]] && bbox_sn_we="$aoi_sn_we"

# 3b. Drop curated problem dates (minsar/exclusions/exclude_acquisitions.csv): platform+orbit+lat S:N
# Sentinel-1 burst listing always uses the S1 family; skip rows keyed as S1.
dates_before_exclude="$dates"
dates=$(python3 -c "
import sys
from minsar.utils.exclude_acquisitions import filter_iso_dates
platform, rel_orbit = sys.argv[1], int(sys.argv[2])
extent = sys.argv[3:7]
iso_dates = sys.argv[7:]
kept, skipped = filter_iso_dates(iso_dates, platform, rel_orbit, extent)
if skipped:
    print(
        'Excluded acquisitions (see minsar/exclusions/exclude_acquisitions.csv): '
        + ', '.join(skipped),
        file=sys.stderr,
    )
for d in kept:
    print(d)
" S1 "$rel_orbit" $extent $dates)
if [[ -n "$dates_before_exclude" && -z "$dates" ]]; then
    echo "All dates were excluded by exclude_acquisitions.csv. Nothing to run."
    exit 0
fi

# 3c. Drop dates with degraded burst synchronisation (MPC disclaimer #273; window defined in remove_problem_data.py)
dates_before_exclude="$dates"
dates=$(python3 -c "
import sys
from minsar.scripts.remove_problem_data import _in_window, _timestamp_from_filename
listing, iso_dates = sys.argv[1], sys.argv[2:]
affected = set()
with open(listing) as f:
    for line in f:
        fields = line.split(', ')
        if len(fields) > 1 and line[:10] in iso_dates and _in_window(_timestamp_from_filename(fields[1])):
            affected.add(line[:10])
if affected:
    print('Excluded acquisitions (degraded burst synchronisation, MPC disclaimer #273): ' + ', '.join(sorted(affected)), file=sys.stderr)
for d in iso_dates:
    if d not in affected:
        print(d)
" "$slc_dir/asf_burst_listing.txt" $dates)
if [[ -n "$dates_before_exclude" && -z "$dates" ]]; then
    echo "All dates are in the degraded burst synchronisation window. Nothing to run."
    exit 0
fi

# 4. Write run_burst2stack (one burst2stack per date)
# burst2stack needs --end-date = start + 1 day (exclusive end)
run_file="$slc_dir/run_burst2stack"
: > "$run_file"

for d in $dates; do
    end_date=$(python3 -c "
from datetime import datetime, timedelta
d = datetime.strptime('$d', '%Y-%m-%d')
print((d + timedelta(days=1)).strftime('%Y-%m-%d'))
")
    d_compact=$(echo "$d" | tr -d '-')
    echo "burst2stack --rel-orbit $rel_orbit --start-date $d --end-date $end_date --extent $extent --keep-files --all-anns --pols VV 2> burst2stack_${d_compact}.e" >> "$run_file"
done

echo "Wrote $run_file with $(wc -l < "$run_file" | tr -d ' \n') burst2stack commands."

# 4a. Remove incomplete SAFEs (SLURM restart: timeout mid-write)
# check_SAFE_completeness.py removes SAFEs missing manifest, a manifest-listed file (scratch purge), annotation XML, or a measurement TIFF
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "$SCRIPT_DIR/check_SAFE_completeness.py" ]]; then
    python3 "$SCRIPT_DIR/check_SAFE_completeness.py" "$slc_dir" || true
elif command -v check_SAFE_completeness.py &>/dev/null; then
    check_SAFE_completeness.py "$slc_dir" || true
else
    echo "Warning: check_SAFE_completeness.py not found; skipping incomplete-SAFE removal." >&2
fi

# 4a2. Remove truncated burst *.tiff/*.xml (SLURM timeout mid-download); burst2safe reuses any existing file
if [[ -f "$SCRIPT_DIR/check_burst_files.py" ]]; then
    python3 "$SCRIPT_DIR/check_burst_files.py" "$slc_dir" || true
elif command -v check_burst_files.py &>/dev/null; then
    check_burst_files.py "$slc_dir" || true
else
    echo "Warning: check_burst_files.py not found; skipping burst file check." >&2
fi

# 4b. Filter run_burst2stack: remove lines for dates that already have a complete SAFE
count_before=$(wc -l < "$run_file" | tr -d ' \n')
skipped_dates=()
for safe in "$slc_dir"/*.SAFE; do
    [[ -d "$safe" ]] || continue
    date_str=$(basename "$safe" .SAFE | sed -E 's/.*([0-9]{4})([0-9]{2})([0-9]{2})T.*/\1-\2-\3/')
    [[ "$date_str" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || continue
    if grep -q -- "--start-date $date_str " "$run_file"; then
        skipped_dates+=( "$date_str" )
    fi
    grep -v -- "--start-date $date_str " "$run_file" > "${run_file}.tmp" && mv "${run_file}.tmp" "$run_file"
done

if [[ ! -s "$run_file" ]]; then
    echo "All dates already have SAFEs. Nothing to run."
    exit 0
fi

if [[ ${#skipped_dates[@]} -gt 0 ]]; then
    echo "After filtering: $(wc -l < "$run_file" | tr -d ' \n') burst2stack commands remaining (skipped ${#skipped_dates[@]} date(s) that already have complete SAFEs: ${skipped_dates[*]})."
fi

# 4c. Write vertex.txt with ASF Vertex URL for the first date to download
first_burst2stack_line=$(head -1 "$run_file")
first_date=$(echo "$first_burst2stack_line" | sed -E 's/.*--start-date ([0-9]{4}-[0-9]{2}-[0-9]{2}) .*/\1/')
if [[ "$first_date" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
    UTILS_DIR="$(cd "$SCRIPT_DIR/../utils" && pwd)"
    first_end_date=$(python3 -c "
from datetime import datetime, timedelta
d = datetime.strptime('$first_date', '%Y-%m-%d')
print((d + timedelta(days=1)).strftime('%Y-%m-%d'))
")
    "$UTILS_DIR/burst2stack2vertex.bash" burst2stack \
        --rel-orbit "$rel_orbit" --start-date "$first_date" --end-date "$first_end_date" \
        --extent $extent | tee "$slc_dir/vertex.txt"
    cp "$slc_dir/vertex.txt" vertex.txt
    echo "Wrote vertex.txt and $slc_dir/vertex.txt (ASF Vertex URL for first download date $first_date)."
fi

# 5. Compute parallelism
# A date takes ~40 s at ASF almost independent of its burst count, so up to --dates-at-once dates
# run together; --parallel caps the burst requests in flight.
num_parallel=$(( parallel / median_bursts ))
(( num_parallel > dates_at_once )) && num_parallel=$dates_at_once
(( num_parallel < 1 )) && num_parallel=1
echo "$num_parallel" > "$work_dir/num_parallel.txt"
echo "num_parallel=$num_parallel (dates at once; median bursts per date: $median_bursts, --parallel $parallel, --dates-at-once $dates_at_once)"
echo "Running burst2stack with -P $num_parallel ..."
xargs -P "$num_parallel" -I {} bash -c "cd \"$work_dir/$slc_dir\" && {}" < "$run_file" || true

# 7. Post-run verification and retry (Option A)
failures_file="$slc_dir/burst2stack_failures.txt"
rerun_file="$slc_dir/run_burst2stack_rerun"
: > "$failures_file"

_get_burst2stack_error() {
    local date_str="$1"
    local d_compact="${date_str//-/}"
    local errfile="$slc_dir/burst2stack_${d_compact}.e"
    if [[ -f "$errfile" && -s "$errfile" ]]; then
        local err_line
        err_line=$(grep -E 'ValueError:|Error:' "$errfile" | tail -1 2>/dev/null)
        [[ -z "$err_line" ]] && err_line=$(tail -1 "$errfile" 2>/dev/null)
        if [[ -n "$err_line" ]]; then
            echo "$err_line" | head -c 120
        else
            echo "(empty stderr)"
        fi
    else
        echo "(no stderr file)"
    fi
}

_verify_and_build_rerun() {
    local run_f="$1"
    local fail_f="$2"
    local rerun_f="$3"
    local reason_suffix="$4"
    : > "$rerun_f"
    while IFS= read -r line; do
        [[ -z "$line" ]] && continue
        date_from_line=$(echo "$line" | sed -E 's/.*--start-date ([0-9]{4}-[0-9]{2}-[0-9]{2}) .*/\1/')
        [[ "$date_from_line" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || continue
        has_safe=0
        for safe in "$slc_dir"/*.SAFE; do
            [[ -d "$safe" ]] || continue
            safe_date=$(basename "$safe" .SAFE | sed -E 's/.*([0-9]{4})([0-9]{2})([0-9]{2})T.*/\1-\2-\3/')
            if [[ "$safe_date" == "$date_from_line" ]]; then
                has_safe=1
                break
            fi
        done
        if [[ $has_safe -eq 0 ]]; then
            err_summary=$(_get_burst2stack_error "$date_from_line")
            echo "$date_from_line  $reason_suffix; $err_summary" >> "$fail_f"
            echo "$line" >> "$rerun_f"
        fi
    done < "$run_f"
}

# AOI extension: detect "Products from swaths * do not overlap" in failures
_has_overlap_errors() {
    [[ -f "$failures_file" ]] && grep -q "Products from swaths" "$failures_file" 2>/dev/null && grep -q "do not overlap" "$failures_file" 2>/dev/null
}

_extract_overlap_failed_dates() {
    if [[ ! -f "$failures_file" ]]; then
        return
    fi
    grep "Products from swaths" "$failures_file" 2>/dev/null | grep "do not overlap" | sed -E 's/^([0-9]{4}-[0-9]{2}-[0-9]{2}).*/\1/' | sort -u
}

# Extend extent (W S E N) by buffer_deg; output extent on line 1, polygon on line 2
_extend_extent_and_polygon() {
    local extent_str="$1"
    local buf="$2"
    python3 -c "
import sys
w, s, e, n = [float(x) for x in sys.argv[1].split()]
b = float(sys.argv[2])
w -= b; s -= b; e += b; n += b
extent = ' '.join(str(x) for x in [w, s, e, n])
polygon = f'Polygon(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))'
print(extent)
print(polygon)
" "$extent_str" "$buf"
}

# Re-fetch ASF burst listing with extended AOI polygon
_refetch_listing_with_extended_aoi() {
    local polygon="$1"
    local listing="${2:-$slc_dir/asf_burst_listing.txt}"
    echo "Re-fetching burst listing with extended AOI ..."
    if [[ $standalone_mode -eq 1 ]]; then
        asf_download.sh --processingLevel=BURST --relativeOrbit="$relative_orbit" \
            --intersectsWith="$polygon" --platform=SENTINEL-1A,SENTINEL-1B,SENTINEL-1C,SENTINEL-1D \
            --start="$start_date" --end="$end_date" --parallel="$parallel" --dir="$slc_dir" \
            "${exclude_season_opt[@]}" --print \
            > "$listing"
    else
        first_line=$(grep 'asf_download' download_burst2safe.sh | head -1)
        mod_cmd=$(python3 -c "
import re, sys
line = sys.argv[1]
poly = sys.argv[2]
out_path = sys.argv[3]
new_line = re.sub(r\"--intersectsWith='[^']*'\", \"--intersectsWith='\" + poly + \"'\", line)
new_line = re.sub(r'>[^\\s]+asf_burst_listing\\.txt', '>' + out_path, new_line)
print(new_line)
" "$first_line" "$polygon" "$listing")
        if [[ -n "$exclude_season" ]]; then
            mod_cmd="$mod_cmd --exclude-season=$exclude_season"
        fi
        eval "$mod_cmd"
    fi
}

# Run check_SAFE_completeness again (remove any incomplete SAFEs from main pass)
if [[ -f "$SCRIPT_DIR/check_SAFE_completeness.py" ]]; then
    python3 "$SCRIPT_DIR/check_SAFE_completeness.py" "$slc_dir" || true
elif command -v check_SAFE_completeness.py &>/dev/null; then
    check_SAFE_completeness.py "$slc_dir" || true
fi

_verify_and_build_rerun "$run_file" "$failures_file" "$rerun_file" "no SAFE produced"

# One retry pass for failed dates
if [[ -s "$rerun_file" ]]; then
    num_rerun=$(wc -l < "$rerun_file" | tr -d ' \n')
    echo "Retrying $num_rerun failed date(s) ..."
    xargs -P "$num_parallel" -I {} bash -c "cd \"$work_dir/$slc_dir\" && {}" < "$rerun_file" || true
    # Remove incomplete SAFEs from retry pass so re-verify correctly flags failures
    if [[ -f "$SCRIPT_DIR/check_SAFE_completeness.py" ]]; then
        python3 "$SCRIPT_DIR/check_SAFE_completeness.py" "$slc_dir" || true
    elif command -v check_SAFE_completeness.py &>/dev/null; then
        check_SAFE_completeness.py "$slc_dir" || true
    fi
    # Re-verify after retry; rebuild failures_file and rerun_file with only still-failed dates
    : > "$failures_file"
    _verify_and_build_rerun "$rerun_file" "$failures_file" "${rerun_file}.tmp" "no SAFE produced (retry)"
    mv "${rerun_file}.tmp" "$rerun_file"
fi

# AOI extension loop: if "Products from swaths * do not overlap", extend AOI and retry
aoi_extension_log="$slc_dir/burst2stack_aoi_extension.log"
total_extension=0
iteration=0
while _has_overlap_errors && [[ $iteration -lt $AOI_EXTENSION_ITER_MAX ]] && \
      [[ $(echo "$total_extension $AOI_EXTENSION_MAX" | awk '{print ($1 < $2)}') -eq 1 ]]; do
    if [[ $skip_listing -eq 1 ]]; then
        echo "Error: AOI extension requires re-fetching listing. Re-run without --skip-listing." >&2
        exit 1
    fi

    [[ $iteration -eq 0 ]] && : > "$aoi_extension_log"
    iteration=$((iteration + 1))
    total_extension=$(echo "$total_extension $AOI_EXTENSION_INIT" | awk '{printf "%.4f", $1 + $2}')
    echo "AOI extension attempt $iteration: extending by $AOI_EXTENSION_INIT deg (total $total_extension)"

    ext_output=$(_extend_extent_and_polygon "$extent_orig" "$total_extension")
    extent=$(echo "$ext_output" | head -1)
    extended_polygon=$(echo "$ext_output" | tail -1)
    _refetch_listing_with_extended_aoi "$extended_polygon"

    overlap_dates=$(_extract_overlap_failed_dates)
    echo "iteration=$iteration total_extension=$total_extension extent=$extent dates=$(echo $overlap_dates | tr '\n' ' ')" >> "$aoi_extension_log"
    : > "$rerun_file"
    for d in $overlap_dates; do
        end_d=$(python3 -c "
from datetime import datetime, timedelta
d = datetime.strptime('$d', '%Y-%m-%d')
print((d + timedelta(days=1)).strftime('%Y-%m-%d'))
")
        d_compact=$(echo "$d" | tr -d '-')
        echo "burst2stack --rel-orbit $rel_orbit --start-date $d --end-date $end_d --extent $extent --keep-files --all-anns --pols VV 2> burst2stack_${d_compact}.e" >> "$rerun_file"
    done

    if [[ ! -s "$rerun_file" ]]; then
        echo "Warning: no overlap-failed dates to retry after re-fetch." >&2
        break
    fi

    echo "Running burst2stack for $(wc -l < "$rerun_file" | tr -d ' \n') overlap-failed date(s) with extended AOI ..."
    xargs -P "$num_parallel" -I {} bash -c "cd \"$work_dir/$slc_dir\" && {}" < "$rerun_file" || true

    if [[ -f "$SCRIPT_DIR/check_SAFE_completeness.py" ]]; then
        python3 "$SCRIPT_DIR/check_SAFE_completeness.py" "$slc_dir" || true
    elif command -v check_SAFE_completeness.py &>/dev/null; then
        check_SAFE_completeness.py "$slc_dir" || true
    fi

    # Preserve non-overlap failures; rebuild overlap failures from rerun
    non_overlap_failures=$(grep -v "Products from swaths" "$failures_file" 2>/dev/null || true)
    : > "$failures_file"
    [[ -n "$non_overlap_failures" ]] && echo "$non_overlap_failures" >> "$failures_file"
    _verify_and_build_rerun "$rerun_file" "$failures_file" "${rerun_file}.tmp" "no SAFE produced (AOI ext $iteration)"
    mv "${rerun_file}.tmp" "$rerun_file"
done

if _has_overlap_errors; then
    echo "Error: 'Products from swaths * do not overlap' still present after $iteration AOI extension(s) (max $AOI_EXTENSION_MAX deg). See $failures_file." >&2
    exit 1
fi

_bbox_sn_we_from_extent() {
    python3 -c "
import sys
w, s, e, n = [float(x) for x in sys.argv[1].split()]
print(f'{s}:{n},{w}:{e}')
" "$1"
}

_remove_slc_products_for_ymd() {
    local ymd="$1"
    [[ "$ymd" =~ ^[0-9]{8}$ ]] || return 0
    shopt -s nullglob
    for f in "$slc_dir"/*"${ymd}"T*; do
        rm -rf "$f"
    done
    shopt -u nullglob
}

_log_removed_bursts_missing() {
    local line="$1"
    local reason="${2:-}"
    line="$(echo "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    [[ "$line" =~ ^[0-9]{8} ]] || return 0
    local ymd="${line:0:8}"
    if [[ "$line" != *missing=* ]]; then
        line="${ymd} missing=unknown"
    fi
    local log_file="$slc_dir/removed_bursts_missing.txt"
    if [[ -f "$log_file" ]] && grep -q "^${ymd} " "$log_file" 2>/dev/null; then
        return 0
    fi
    if [[ -n "$reason" ]]; then
        echo "$line  # $reason" >> "$log_file"
    else
        echo "$line" >> "$log_file"
    fi
}

_remove_dates_from_coverage_file() {
    local file="$1"
    local reason="$2"
    [[ -f "$file" && -s "$file" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        local ymd
        ymd="$(echo "$line" | sed -E 's/^([0-9]{8}).*/\1/')"
        [[ "$ymd" =~ ^[0-9]{8}$ ]] || continue
        echo "Removing SLC products for date $ymd ($reason)"
        _log_removed_bursts_missing "$line" "$reason"
        _remove_slc_products_for_ymd "$ymd"
    done < "$file"
}

# Lines of the missing-subswath file whose missing IW has no burst of that date in LISTING
_dates_without_asf_bursts() {
    local missing_file="$1"
    local listing="$2"
    python3 -c "
import re, sys
listed = {}
for line in open(sys.argv[2]):
    m = re.match(r'(\d{4})-(\d{2})-(\d{2})T.*_IW([123])_', line)
    if m:
        listed.setdefault(''.join(m.group(1, 2, 3)), set()).add('IW' + m.group(4))
for line in open(sys.argv[1]):
    m = re.match(r'(\d{8})\s+missing=(\S+)', line)
    if m and not set(m.group(2).split(',')) & listed.get(m.group(1), set()):
        print(line.strip())
" "$missing_file" "$listing"
}

_extract_coverage_dates() {
    local file="$1"
    [[ -f "$file" ]] || return 0
    grep -E '^[0-9]{8}' "$file" 2>/dev/null | sed -E 's/^([0-9]{8}).*/\1/' | sort -u
}

_extend_extent_lon_only() {
    local extent_str="$1"
    local buf="$2"
    python3 -c "
import sys
w, s, e, n = [float(x) for x in sys.argv[1].split()]
b = float(sys.argv[2])
w -= b
e += b
extent = ' '.join(str(x) for x in [w, s, e, n])
polygon = f'Polygon(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))'
print(extent)
print(polygon)
" "$extent_str" "$buf"
}

_write_burst2stack_rerun_for_dates() {
    local extent_use="$1"
    local out_file="$2"
    shift 2
    local d ymd end_d d_compact
    : > "$out_file"
    for d in "$@"; do
        [[ -z "$d" ]] && continue
        if [[ "$d" =~ ^[0-9]{8}$ ]]; then
            ymd="$d"
            d="${d:0:4}-${d:4:2}-${d:6:2}"
        else
            ymd=$(echo "$d" | tr -d '-')
        fi
        end_d=$(python3 -c "
from datetime import datetime, timedelta
d = datetime.strptime('$d', '%Y-%m-%d')
print((d + timedelta(days=1)).strftime('%Y-%m-%d'))
")
        d_compact=$(echo "$d" | tr -d '-')
        echo "burst2stack --rel-orbit $rel_orbit --start-date $d --end-date $end_d --extent $extent_use --keep-files --all-anns --pols VV 2> burst2stack_${d_compact}.e" >> "$out_file"
    done
}

_run_burst2stack_rerun_file() {
    local rerun_f="$1"
    [[ -s "$rerun_f" ]] || return 0
    echo "Running burst2stack for $(wc -l < "$rerun_f" | tr -d ' \n') date(s) from $rerun_f ..."
    xargs -P "$num_parallel" -I {} bash -c "cd \"$work_dir/$slc_dir\" && {}" < "$rerun_f" || true
    if [[ -f "$SCRIPT_DIR/check_SAFE_completeness.py" ]]; then
        python3 "$SCRIPT_DIR/check_SAFE_completeness.py" "$slc_dir" || true
    elif command -v check_SAFE_completeness.py &>/dev/null; then
        check_SAFE_completeness.py "$slc_dir" || true
    fi
}

extent_stack="$extent"
missing_subswath_file="$slc_dir/dates_missing_subswath.txt"
inconsistent_burst_file="$slc_dir/dates_inconsistent_burst_count.txt"
extra_azimuth_file="$slc_dir/dates_extra_azimuth_bursts.txt"
unfixable_subswath_file="$slc_dir/dates_unfixable_partial_swath.txt"

# 9–11. Subswath coverage audit, lon-only repair, azimuth/burst-count homogenization
if [[ "$skip_check_subswath_coverage" -eq 0 ]]; then
    if [[ -z "${bbox_sn_we:-}" ]]; then
        bbox_sn_we=$(_bbox_sn_we_from_extent "$extent_orig") || {
            echo "ERROR: could not derive bbox from extent '$extent_orig' for subswath coverage check." >&2
            exit 1
        }
    fi

    echo "Running check_burst_stack_coverage.py on $slc_dir ..."
    if command -v check_burst_stack_coverage.py &>/dev/null; then
        check_burst_stack_coverage.py "$bbox_sn_we" "$slc_dir" || true
    elif [[ -f "$SCRIPT_DIR/check_burst_stack_coverage.py" ]]; then
        python3 "$SCRIPT_DIR/check_burst_stack_coverage.py" "$bbox_sn_we" "$slc_dir" || true
    else
        echo "Warning: check_burst_stack_coverage.py not found; skipping subswath coverage check." >&2
    fi

    _run_coverage_check() {
        if command -v check_burst_stack_coverage.py &>/dev/null; then
            check_burst_stack_coverage.py "$bbox_sn_we" "$slc_dir" || true
        elif [[ -f "$SCRIPT_DIR/check_burst_stack_coverage.py" ]]; then
            python3 "$SCRIPT_DIR/check_burst_stack_coverage.py" "$bbox_sn_we" "$slc_dir" || true
        fi
    }

    # A missing subswath that ASF does not have even in the widest box is a data gap: drop the
    # date now, without widening or download rounds
    asf_gap_lines=""
    if [[ -s "$missing_subswath_file" && $skip_listing -eq 0 ]]; then
        wide_polygon=$(_extend_extent_lon_only "$extent_orig" "$LON_EXTENSION_MAX" | tail -1)
        wide_listing="$slc_dir/asf_burst_listing_widest.txt"
        _refetch_listing_with_extended_aoi "$wide_polygon" "$wide_listing"
        asf_gap_lines=$(_dates_without_asf_bursts "$missing_subswath_file" "$wide_listing")
        if [[ -n "$asf_gap_lines" ]]; then
            gap_file="$slc_dir/dates_no_burst_at_asf.txt"
            echo "$asf_gap_lines" > "$gap_file"
            _remove_dates_from_coverage_file "$gap_file" "no burst of the missing subswath at ASF; excluding from stack"
            _run_coverage_check
        fi
    fi
    mapfile -t widened_ymds < <(_extract_coverage_dates "$missing_subswath_file")

    total_lon_extension=0
    lon_iteration=0
    subswath_rerun="$slc_dir/run_burst2stack_subswath_rerun"
    lon_extension_log="$slc_dir/burst2stack_lon_extension.log"
    : > "$lon_extension_log"

    while [[ -s "$missing_subswath_file" ]] && [[ $lon_iteration -lt $LON_EXTENSION_ITER_MAX ]] && \
          [[ $(echo "$total_lon_extension $LON_EXTENSION_MAX" | awk '{print ($1 < $2)}') -eq 1 ]]; do
        if [[ $skip_listing -eq 1 ]]; then
            echo "Warning: lon-only subswath repair requires re-fetching listing. Re-run without --skip-listing." >&2
            break
        fi

        lon_iteration=$((lon_iteration + 1))
        total_lon_extension=$(echo "$total_lon_extension $LON_EXTENSION_INIT" | awk '{printf "%.4f", $1 + $2}')
        echo "Lon extension attempt $lon_iteration: extending W/E by $total_lon_extension deg (lat unchanged)"

        ext_output=$(_extend_extent_lon_only "$extent_orig" "$total_lon_extension")
        extent_stack=$(echo "$ext_output" | head -1)
        extended_polygon=$(echo "$ext_output" | tail -1)
        _refetch_listing_with_extended_aoi "$extended_polygon"

        mapfile -t bad_ymds < <(_extract_coverage_dates "$missing_subswath_file")
        if [[ ${#bad_ymds[@]} -eq 0 ]]; then
            break
        fi

        for ymd in "${bad_ymds[@]}"; do
            _remove_slc_products_for_ymd "$ymd"
        done

        _write_burst2stack_rerun_for_dates "$extent_stack" "$subswath_rerun" "${bad_ymds[@]}"
        echo "iteration=$lon_iteration total_lon_extension=$total_lon_extension extent_stack=$extent_stack dates=${bad_ymds[*]}" >> "$lon_extension_log"
        _run_burst2stack_rerun_file "$subswath_rerun"

        _run_coverage_check
    done

    mapfile -t unfixed_ymds < <(_extract_coverage_dates "$missing_subswath_file")
    if [[ -s "$missing_subswath_file" ]]; then
        cp "$missing_subswath_file" "$unfixable_subswath_file"
        echo "Warning: partial subswath coverage remains after $lon_iteration lon extension(s). See $unfixable_subswath_file." >&2
        _remove_dates_from_coverage_file "$unfixable_subswath_file" "unfixable partial subswath; excluding from stack"
        _run_coverage_check
    elif [[ -f "$unfixable_subswath_file" ]]; then
        : > "$unfixable_subswath_file"
    fi
    [[ -n "$asf_gap_lines" ]] && echo "$asf_gap_lines" >> "$unfixable_subswath_file"
    # Widening that fixed no date leaves the other dates as downloaded
    if [[ ${#unfixed_ymds[@]} -eq ${#widened_ymds[@]} ]]; then
        extent_stack="$extent"
    fi

    echo "$extent_stack" > "$slc_dir/extent_stack.txt"

    # Re-stack dates with inconsistent burst counts, and after an extent extension also dates with
    # extra along-track bursts. Without an extension the re-stack would repeat the same download.
    extent_final="$extent_stack"
    mapfile -t trim_ymds < <(
        {
            _extract_coverage_dates "$inconsistent_burst_file"
            if [[ "$extent_final" != "$extent_orig" ]]; then
                _extract_coverage_dates "$extra_azimuth_file"
            fi
        } | sort -u
    )

    if [[ ${#trim_ymds[@]} -gt 0 ]]; then
        echo "Re-stacking ${#trim_ymds[@]} date(s) with extent_final=$extent_final (homogenize burst count / trim azimuth extras) ..."
        for ymd in "${trim_ymds[@]}"; do
            _remove_slc_products_for_ymd "$ymd"
        done
        trim_rerun="$slc_dir/run_burst2stack_trim_rerun"
        _write_burst2stack_rerun_for_dates "$extent_final" "$trim_rerun" "${trim_ymds[@]}"
        _run_burst2stack_rerun_file "$trim_rerun"
        _run_coverage_check
    fi

    # Still fewer bursts than the modal stack after homogenization: ASF has no extra
    # bursts in the AOI — drop these dates (same cleanup path as partial subswath).
    if [[ -s "$inconsistent_burst_file" ]]; then
        echo "Warning: burst count still inconsistent after homogenization; excluding date(s) from stack. See $inconsistent_burst_file" >&2
        while IFS= read -r line || [[ -n "$line" ]]; do
            ymd="$(echo "$line" | sed -E 's/^([0-9]{8}).*/\1/')"
            [[ "$ymd" =~ ^[0-9]{8}$ ]] || continue
            if ! grep -q "^${ymd} " "$unfixable_subswath_file" 2>/dev/null; then
                echo "${ymd} missing=inconsistent_burst_count" >> "$unfixable_subswath_file"
            fi
        done < "$inconsistent_burst_file"
        _remove_dates_from_coverage_file "$inconsistent_burst_file" "inconsistent burst count after homogenization"
        : > "$inconsistent_burst_file"
        _run_coverage_check
    fi

    if command -v check_file_size.py &>/dev/null || [[ -f "$SCRIPT_DIR/check_file_size.py" ]]; then
        size_check_rc=0
        if [[ -f "$SCRIPT_DIR/check_file_size.py" ]]; then
            python3 "$SCRIPT_DIR/check_file_size.py" "$slc_dir" || size_check_rc=$?
        else
            check_file_size.py "$slc_dir" || size_check_rc=$?
        fi
        if [[ $size_check_rc -ne 0 ]]; then
            echo "Warning: check_file_size.py reported burst-count outliers after subswath coverage repair (exit $size_check_rc)." >&2
        fi
    fi
fi

if [[ -s "$failures_file" ]]; then
    num_fail=$(wc -l < "$failures_file" | tr -d ' \n')
    echo "Done. $num_fail date(s) failed (see $failures_file)."
    if [[ -s "$rerun_file" ]]; then
        echo "To rerun: xargs -P $num_parallel -I {} bash -c 'cd $slc_dir && {}' < $rerun_file"
    fi
else
    echo "Done."
fi

# before the pruning removes burst GeoTIFFs (their size is the GB column)
write_download_timing

# 12. AOI coverage pruning: after all burst2stack runs completed, drop dates whose
# burst GeoTIFF footprints do not fully cover the AOI bbox.
#
if [[ "$skip_check_include_aoi" -eq 0 ]]; then
    # Prune against the user's original AOI (extent_orig), not burst2stack --extent after
    # overlap-extension. Extension widens --extent for stacking only; burst footprints
    # need not cover the padded margin.
    #
    # This writes $slc_dir/dates_not_including_AOI.txt (one YYYYMMDD per line) and then
    # removes matching paths under $slc_dir (GeoTIFFs + SAFEs) by deleting *${ymd}T*.
    if [[ -z "${bbox_sn_we:-}" ]]; then
        bbox_sn_we=$(_bbox_sn_we_from_extent "$extent_orig") || {
            echo "ERROR: could not derive bbox from extent '$extent_orig' for AOI pruning." >&2
            exit 1
        }
    fi

    check_if_bursts_includeAOI.py "$bbox_sn_we" "$slc_dir"/*.tif* || true
    ndates_file="$slc_dir/dates_not_including_AOI.txt"
    if [[ -f "$ndates_file" ]]; then
        shopt -s nullglob
        while IFS= read -r line || [[ -n "$line" ]]; do
            ymd="$(echo "$line" | tr -d '[:space:]')"
            [[ -z "$ymd" ]] && continue
            [[ "$ymd" =~ ^[0-9]{8}$ ]] || continue
            echo "Removing products for date $ymd (AOI not fully covered)"
            for f in "$slc_dir"/*"${ymd}"T*; do
                rm -rf "$f"
            done
        done < "$ndates_file"
        shopt -u nullglob
    fi
fi
