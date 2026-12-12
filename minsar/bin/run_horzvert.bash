#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    helptext="
usage: run_horzvert.bash STEM[.template] ... [horzvert options]

Run horzvert_timeseries.bash --submit for every asc/desc pair of the datasets, in \$SCRATCHDIR.

Takes the dataset names of run_minsar.bash. A SenA and a SenD name with the same project form a pair.
The reference point is horzvert.refLalo of the [<project>Sen] section of the custom options file, else of [<project>]
(e.g. [CerroAzulSen] or [CerroAzul] for CerroAzulSenA106 and qCerroAzulSenD128). Options go to every horzvert call.
Pairs run one after the other; a failed pair does not stop the others. At the end it lists the overlay URL of each product.

A log line for this command and for each horzvert command is appended to \$TE/log.

options:
  -h, --help       show this help

Examples:
  run_horzvert.bash CerroAzulSenA106 CerroAzulSenD128
  run_horzvert.bash qHawaiiSenA124 qHawaiiPunaSenA124 qHawaiiKilaueaSenA124 qHawaiiSenD87 qHawaiiPunaSenD87 qHawaiiKilaueaSenD87
  run_horzvert.bash AlcedoSenA106 AlcedoSenD128 CerroAzulSenA106 CerroAzulSenD128 --dataset DS,filt*DS --lat-step 0.0002
"
    echo "$helptext"
    exit 0
fi

if [[ $# -lt 1 ]]; then
    echo "Error: give the dataset names. Use $SCRIPT_NAME --help." >&2
    exit 1
fi

: "${TE:?ERROR: TE is not set}"
: "${SCRATCHDIR:?ERROR: SCRATCHDIR is not set}"

LOG="$TE/log"
{
    echo "#############################################################################################"
    echo "$(date +"%Y%m%d:%H-%M") * $SCRIPT_NAME $*"
} | tee -a "$LOG"

planner="${SCRIPT_DIR}/../utils/custom_template_options.py"
plan_out="$(python3 "$planner" horzvert-plan "$@")" || exit 1
mapfile -t commands <<< "$plan_out"

cd "$SCRATCHDIR" || exit 1
failed=()
product_dirs=()
cmd_output="$(pwd)/tmp_run_horzvert_$$_${RANDOM}.log"
trap 'rm -f "$cmd_output"' EXIT
for cmd in "${commands[@]}"; do
    echo "$(date +"%Y%m%d:%H-%M") * $cmd" | tee -a "$LOG"
    eval "$cmd" | tee "$cmd_output" || failed+=("$cmd")
    product_dir="$(sed -n 's/^Product dir: //p' "$cmd_output" | tail -1)"
    [[ -n "$product_dir" ]] && product_dirs+=("$product_dir")
done

echo ""
echo "#########################"
echo "Data produced by $SCRIPT_NAME :"
for dir in "${product_dirs[@]}"; do
    if [[ -s "$dir/urls.log" ]]; then
        head -1 "$dir/urls.log"
    else
        echo "$dir (no urls.log)"
    fi
done

if [[ ${#failed[@]} -gt 0 ]]; then
    printf 'Failed: %s\n' "${failed[@]}" | tee -a "$LOG"
    exit 1
fi
