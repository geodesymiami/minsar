#!/usr/bin/env bash
#############################################################
# download latest orbits from ASF
set -uo pipefail

# Orbit source: s3 (ASF bucket, default) or s1qc (ASF s1qc mirror, stopped updating 2026-12-03).
# Switch with --source or by exporting SENTINEL_ORBIT_SOURCE.
ORBIT_SOURCE="${SENTINEL_ORBIT_SOURCE:-s3}"
S3_BUCKET_URL="https://s1-orbits.s3.us-west-2.amazonaws.com"
S1QC_URL="https://s1qc.asf.alaska.edu"
SATELLITES=(S1A S1B S1C S1D)

show_help() {
    cat <<HELP
usage: ${0##*/} [-h] [--source s3|s1qc]

Downloads the POEORB orbits of this year and the RESORB orbits of this and the
previous month into \$SENTINEL_ORBITS.

options:
  -h, --help          show this help
  --source SOURCE     s3 (${S3_BUCKET_URL}) or s1qc (${S1QC_URL}); default: \$SENTINEL_ORBIT_SOURCE, else s3

Examples:
  ${0##*/}
  ${0##*/} --source s1qc
HELP
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h)
      show_help
      exit 0
      ;;
    --source)
      ORBIT_SOURCE="${2:-}"
      shift 2
      ;;
    *)
      echo "Error: Unknown argument '$1'" >&2
      show_help
      exit 1
      ;;
  esac
done

case "$ORBIT_SOURCE" in
  s3)   POE_URL="$S3_BUCKET_URL/AUX_POEORB"; RES_URL="$S3_BUCKET_URL/AUX_RESORB" ;;
  s1qc) POE_URL="$S1QC_URL/aux_poeorb";      RES_URL="$S1QC_URL/aux_resorb" ;;
  *)    echo "Error: --source must be s3 or s1qc, got '$ORBIT_SOURCE'" >&2; exit 1 ;;
esac

echo "Preparing to download latest poe and res orbits from $ORBIT_SOURCE..."
cd $SENTINEL_ORBITS
rm -f failed_poe.txt failed_res.txt ASF_poeorb_latest.txt ASF_resorb_latest.txt

year=$(date +%Y)
current_month=$(date +%Y%m)
previous_month=$(date -d'-1 month' +%Y%m)

MAX_RETRIES=$((24*60))  # retry 1 day every 60 seconds
SLEEP_SECONDS=60
attempt=0

# Prints the orbit file names in the S3 bucket that start with prefix (e.g. AUX_RESORB/S1C_OPER_AUX_RESORB_OPOD_202612).
s3_list() {
    local prefix="$1" token="" response
    local args
    while :; do
        args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$prefix")
        [[ -n "$token" ]] && args+=(--data-urlencode "continuation-token=$token")
        response=$(curl --silent --fail --max-time 120 -G "${args[@]}" "$S3_BUCKET_URL/") || return 1
        grep -o '<Key>[^<]*</Key>' <<<"$response" | sed -e 's|<Key>[^/]*/||' -e 's|</Key>||'
        grep -q '<IsTruncated>true</IsTruncated>' <<<"$response" || break
        token=$(grep -o '<NextContinuationToken>[^<]*' <<<"$response" | sed 's|<NextContinuationToken>||')
    done
}

# Writes the file names to download into ASF_poeorb.txt and ASF_resorb.txt.
list_orbits() {
    local sat month
    if [[ "$ORBIT_SOURCE" == s3 ]]; then
        : > ASF_poeorb.txt; : > ASF_resorb.txt
        for sat in "${SATELLITES[@]}"; do
            s3_list "AUX_POEORB/${sat}_OPER_AUX_POEORB_OPOD_${year}" >> ASF_poeorb.txt || return 1
            for month in "$current_month" "$previous_month"; do
                s3_list "AUX_RESORB/${sat}_OPER_AUX_RESORB_OPOD_${month}" >> ASF_resorb.txt || return 1
            done
        done
    else
        curl --ftp-ssl-reqd --silent --use-ascii --ftp-method nocwd --list-only "$POE_URL/" > ASF_poeorb_listing.txt || return 1
        curl --ftp-ssl-reqd --silent --use-ascii --ftp-method nocwd --list-only "$RES_URL/" > ASF_resorb_listing.txt || return 1
        awk '{print substr($0,10,77)}' ASF_poeorb_listing.txt | grep "$year" > ASF_poeorb.txt
        awk '{print substr($0,10,77)}' ASF_resorb_listing.txt | grep "$current_month\|$previous_month" > ASF_resorb.txt
    fi
}

#############################################################
# Step 1: download listings
#############################################################
while (( attempt < MAX_RETRIES )); do
    if (( attempt > 0 )); then
        echo "=== Attempt $((attempt+1)) at $(date) ==="
    fi
    list_orbits && break
    echo "Orbit listing failed, retrying in $SLEEP_SECONDS secs..."
    sleep "$SLEEP_SECONDS"
    ((attempt++))
done

############################################################
# Step 2: generate download script that uses wget
#############################################################
write_download_script() {
    local url="$1" failed_file="$2"
    awk -v url="$url" -v failed="$failed_file" 'NF {printf "if ! test -f %s; then wget -c %s/%s || echo %s >> %s; fi\n", $1, url, $1, $1, failed}'
}
sort -u ASF_poeorb.txt | write_download_script "$POE_URL" failed_poe.txt > ASF_poeorb_latest.txt
sort -u ASF_resorb.txt | write_download_script "$RES_URL" failed_res.txt > ASF_resorb_latest.txt

############################################################
# Step 3: Start wget download
#############################################################
echo "Downloading poe and res orbits: running bash ASF_poeorb_latest.txt, ASF_resorb_latest.txt in orbit directory  $SENTINEL_ORBITS  ..."
while (( attempt < MAX_RETRIES )); do
    bash ASF_poeorb_latest.txt
    bash ASF_resorb_latest.txt

    #############################################################
    # Step 4: Check if downloads failed
    #############################################################
    if [[ ! -s failed_poe.txt && ! -s failed_res.txt ]]; then
        echo "All orbit files downloaded successfully."
        break
    else
        echo "Some downloads failed. Retrying in $SLEEP_SECONDS seconds..."
        # Rebuild download scripts only with failed files
        if [[ -s failed_poe.txt ]]; then
            awk -v url="$POE_URL" '{printf "wget -c %s/%s || echo %s >> failed_poe.txt\n", url, $1, $1}' failed_poe.txt > ASF_poeorb_latest.txt
        else
            : > ASF_poeorb_latest.txt
        fi
        if [[ -s failed_res.txt ]]; then
            awk -v url="$RES_URL" '{printf "wget -c %s/%s || echo %s >> failed_res.txt\n", url, $1, $1}' failed_res.txt > ASF_resorb_latest.txt
        else
            : > ASF_resorb_latest.txt
        fi
        rm -f failed_poe.txt failed_res.txt
        sleep "$SLEEP_SECONDS"
        ((attempt++))
    fi
done

if (( attempt == MAX_RETRIES )); then
    echo "ERROR: Orbit download failed after 1 day of retries." >&2
    exit 28
fi
cd -
