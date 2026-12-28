#!/usr/bin/env bash
set -eo pipefail

SCRIPT_NAME=$(basename "$0")

usage() {
    cat <<EOF
usage: $SCRIPT_NAME [-h] [--restore] [--max-age DAYS] [--dry-run] DIR [DIR ...]

Sync dirs (aux data, code, templates; paths relative to \$SCRATCHDIR) between
\$SCRATCHDIR (working copies) and \$WORKDIR (permanent archive), to survive scratch
purges. Archive copies new and changed files; restore copies only files missing on
\$SCRATCHDIR. With --max-age, a dir is skipped if it was synced in
that direction less than DAYS ago (marker .last_archive in the \$WORKDIR dir,
.last_restore in the \$SCRATCHDIR dir). The backup of another MinSAR installation
(a different git clone at the same path) is not restored, and the next archive
replaces it (deletes its files). Does nothing when \$WORKDIR is \$SCRATCHDIR
or inside it.

options:
  -h, --help        show this help
  --restore         copy \$WORKDIR/DIR to \$SCRATCHDIR/DIR (default: \$SCRATCHDIR to \$WORKDIR)
  --max-age DAYS    skip a dir synced less than DAYS ago
  --dry-run         list files that would be copied

Examples:
  $SCRIPT_NAME S1orbits S1aux WEATHER
  $SCRIPT_NAME code/minsar TEMPLATES
  $SCRIPT_NAME --restore code/minsar TEMPLATES
  $SCRIPT_NAME --max-age 7 S1orbits WEATHER
  $SCRIPT_NAME --restore --max-age 7 WEATHER
  $SCRIPT_NAME --restore --dry-run S1orbits
EOF
}

restore_flag=0
dry_run_flag=0
max_age_days=""
POSITIONAL=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --restore)
            restore_flag=1
            shift
            ;;
        --max-age)
            if [[ ! "${2:-}" =~ ^[0-9]+$ ]]; then
                echo "Error: --max-age needs a whole number of days"
                exit 1
            fi
            max_age_days="$2"
            shift 2
            ;;
        --dry-run)
            dry_run_flag=1
            shift
            ;;
        -?*|--*)
            echo "Error: Unknown option: $1"
            echo "Use $SCRIPT_NAME --help for available options"
            exit 1
            ;;
        *)
            POSITIONAL+=("$1")
            shift
            ;;
    esac
done

if [[ ${#POSITIONAL[@]} -eq 0 ]]; then
    usage
    exit 1
fi
: "${SCRATCHDIR:?ERROR: SCRATCHDIR is not set}"
: "${WORKDIR:?ERROR: WORKDIR is not set}"

scratch_root=$(cd "$SCRATCHDIR" && pwd -P)
work_root=$(cd "$WORKDIR" && pwd -P)
if [[ "$work_root" == "$scratch_root" || "$work_root" == "$scratch_root"/* ]]; then
    echo "WORKDIR is SCRATCHDIR or inside it: $work_root"
    exit 0
fi

if [[ $restore_flag == "1" ]]; then
    src_root="$work_root"; dst_root="$scratch_root"; marker_name=".last_restore"
else
    src_root="$scratch_root"; dst_root="$work_root"; marker_name=".last_archive"
fi

rsync_opts=(-a --exclude=.last_archive --exclude=.last_restore --exclude=.sync.lock --exclude=__pycache__ --exclude='*.pyc')
# restore fills purged files only; archive also carries edited code to \$WORKDIR
if [[ $restore_flag == "1" ]]; then
    rsync_opts+=(--ignore-existing)
else
    rsync_opts+=(--update)
fi
[[ $dry_run_flag == "1" ]] && rsync_opts+=(-n -v)

# True when both are MinSAR clones without a common reflog entry; a purged or empty reflog does not count as different
other_installation() {
    local log_a="$1/.git/logs/HEAD" log_b="$2/.git/logs/HEAD"
    [[ -f "$1/minsar/bin/minsarApp.bash" || -f "$2/minsar/bin/minsarApp.bash" ]] || return 1
    [[ -s "$log_a" && -s "$log_b" ]] || return 1
    ! grep -Fxq -f "$log_a" "$log_b"
}

status=0
for dir in "${POSITIONAL[@]}"; do
    src="$src_root/$dir"
    dst="$dst_root/$dir"
    marker="$dst/$marker_name"

    if [[ ! -d "$src" ]]; then
        echo "Source directory does not exist: $src"
        continue
    fi
    dir_opts=("${rsync_opts[@]}")
    replace_flag=0
    if other_installation "$src" "$dst"; then
        if [[ $restore_flag == "1" ]]; then
            echo "$dir: not restored, backup is from another installation: $src"
            continue
        fi
        replace_flag=1
        # deleting first: an interrupted replacement still has the old reflog and is repeated
        dir_opts=()
        for opt in "${rsync_opts[@]}"; do [[ "$opt" == "--update" ]] || dir_opts+=("$opt"); done
        dir_opts+=(--delete-before)
        echo "$dir: replacing the backup of another installation: $dst"
    fi
    if [[ $replace_flag == "0" && -n "$max_age_days" && -f "$marker" && -n $(find "$marker" -mmin -$((max_age_days * 1440)) 2>/dev/null) ]]; then
        echo "$dir: synced less than $max_age_days days ago ($marker)"
        continue
    fi

    mkdir -p "$dst"
    exec 9>"$dst/.sync.lock"
    # flock is node-local on Lustre (localflock) and missing on macOS
    if command -v flock >/dev/null && ! flock -n 9; then
        echo "$dir: another sync is running ($dst/.sync.lock)"
        exec 9>&-
        continue
    fi

    echo "$(date '+%Y-%m-%d %H:%M:%S') rsync ${dir_opts[*]} $src/ $dst/"
    if rsync "${dir_opts[@]}" "$src/" "$dst/"; then
        [[ $dry_run_flag == "1" ]] || touch "$marker"
    else
        echo "Error: rsync failed for $dir"
        status=1
    fi
    exec 9>&-
done
exit $status
