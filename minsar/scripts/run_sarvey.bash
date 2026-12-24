#!/usr/bin/env bash
set -eo pipefail

SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"
DEFAULT_CONFIG="$MINSAR_HOME/minsar/defaults/sarvey_step2_config.json"

if [[ "$1" == "--help" || "$1" == "-h" ]]; then
cat <<'EOF'
usage: run_sarvey.bash [-h] MIAPLPY_DIR

Runs SARvey steps 0-2 on the slcStack.h5 and geometryRadar.h5 of MIAPLPY_DIR/inputs.
Writes sarvey_<rest of the MIAPLPY_DIR name>/outputs/p1_ts.h5 next to MIAPLPY_DIR.
An existing config.json is used, else minsar/defaults/sarvey_step2_config.json is copied.

options:
  -h, --help     show this help

Examples:
  run_sarvey.bash miaplpy_7-24_202604-202608
EOF
    exit 0
fi

POSITIONAL=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        -?*|--*)
            echo "$SCRIPT_NAME: Error: Unknown option: $1" >&2
            echo "Use $SCRIPT_NAME --help for available options" >&2
            exit 1
            ;;
        *)
            POSITIONAL+=("$1")
            shift
            ;;
    esac
done
[[ ${#POSITIONAL[@]} -eq 1 ]] || { echo "$SCRIPT_NAME: Error: one MIAPLPY_DIR required" >&2; exit 1; }

miaplpy_dir="${POSITIONAL[0]%/}"
miaplpy_name="$(basename "$miaplpy_dir")"
[[ "$miaplpy_name" == miaplpy* ]] || { echo "$SCRIPT_NAME: Error: not a miaplpy directory: $miaplpy_dir" >&2; exit 1; }
for file in slcStack.h5 geometryRadar.h5; do
    [[ -f "$miaplpy_dir/inputs/$file" ]] || { echo "$SCRIPT_NAME: Error: file not found: $miaplpy_dir/inputs/$file" >&2; exit 1; }
done

sarvey_dir="$(dirname "$miaplpy_dir")/sarvey${miaplpy_name#miaplpy}"
mkdir -p "$sarvey_dir"
cd "$sarvey_dir"
if [[ -e inputs && ! -L inputs ]]; then
    echo "$SCRIPT_NAME: Error: not a link: $PWD/inputs" >&2
    exit 1
fi
ln -sfn "../$miaplpy_name/inputs" inputs
[[ -f config.json ]] || cp "$DEFAULT_CONFIG" config.json

echo "$(date +"%Y%m%d:%H-%M") * sarvey -f config.json 0 2" | tee -a log
# check_job_outputs.py finds a failure by the text " Error", the job itself exits 0
sarvey -f config.json 0 2 || { echo "$SCRIPT_NAME: Error: sarvey exit status $?" >&2; exit 1; }
[[ -f outputs/p1_ts.h5 ]] || { echo "$SCRIPT_NAME: Error: file not found: $PWD/outputs/p1_ts.h5" >&2; exit 1; }
