#!/usr/bin/env bash
set -eo pipefail

SCRIPT_NAME="$(basename "$0")"
WAIT_SECONDS=30

show_help() {
    cat <<EOF
usage: $SCRIPT_NAME [-h] [--wait SECONDS] STRING MAX_ATTEMPTS COMMAND [ARGS...]

Runs COMMAND and repeats it while its output contains STRING. Only the output of the last attempt is passed on.

options:
  -h, --help        show this help
  --wait SECONDS    pause before a repeat (default: $WAIT_SECONDS)

Examples:
  $SCRIPT_NAME "Input/output error" 3 SentinelWrapper.py -c configs/config_secondary_20260517
  $SCRIPT_NAME --wait 60 "Input/output error" 2 SentinelWrapper.py -c configs/config_reference
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            show_help
            exit 0
            ;;
        --wait)
            WAIT_SECONDS="$2"
            [[ "$WAIT_SECONDS" =~ ^[0-9]+$ ]] || { echo "Error: --wait needs an integer: $WAIT_SECONDS"; exit 1; }
            shift 2
            ;;
        -?*)
            echo "Error: Unknown option: $1"
            echo "Use $SCRIPT_NAME --help for available options"
            exit 1
            ;;
        *)
            break
            ;;
    esac
done

if [[ $# -lt 3 ]]; then
    show_help
    exit 1
fi

SEARCH_STRING="$1"
MAX_ATTEMPTS="$2"
shift 2
[[ "$MAX_ATTEMPTS" =~ ^[1-9][0-9]*$ ]] || { echo "Error: MAX_ATTEMPTS needs a positive integer: $MAX_ATTEMPTS"; exit 1; }

TEMP_DIR="$(pwd)/tmp_retry_$$_${RANDOM}"
mkdir -p "$TEMP_DIR"
trap 'rm -rf "$TEMP_DIR"' EXIT

attempt=1
while true; do
    status=0
    "$@" > "$TEMP_DIR/stdout" 2> "$TEMP_DIR/stderr" || status=$?

    string_found=0
    if grep -qF -- "$SEARCH_STRING" "$TEMP_DIR/stdout" "$TEMP_DIR/stderr"; then
        string_found=1
    fi

    if [[ "$string_found" == "0" || "$attempt" -ge "$MAX_ATTEMPTS" ]]; then
        break
    fi
    attempt=$((attempt + 1))
    sleep "$WAIT_SECONDS"
done

cat "$TEMP_DIR/stdout"
cat "$TEMP_DIR/stderr" >&2

if [[ "$attempt" -gt 1 && "$string_found" == "0" ]]; then
    echo "repeated $((attempt - 1)) time(s) after read failure"
fi

if [[ "$string_found" == "1" && "$status" == "0" ]]; then
    status=1
fi
exit "$status"
