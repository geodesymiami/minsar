#!/usr/bin/env bash
set -eo pipefail

MINSAR_HOME="${MINSAR_HOME:-$PWD}"
IGNORE_MINTPY_DRIFT=0

usage() {
    cat <<'EOF'
usage: install_additions.bash [-h] [--ignore-mintpy-drift]

Install MinSAR additions (symlinks into tools/MintPy, MiaplPy, ISCE, SNAPHU).

options:
  -h, --help              Show this help
  --ignore-mintpy-drift   Install MintPy symlinks even when *_orig.py pins
                          differ from tools/MintPy HEAD (does not change additions/)

Examples:
  ./setup/install_additions.bash
  ./setup/install_additions.bash --ignore-mintpy-drift
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --ignore-mintpy-drift)
            IGNORE_MINTPY_DRIFT=1
            shift
            ;;
        -?*|--*)
            echo "Error: Unknown option: $1" >&2
            echo "Use install_additions.bash --help for available options" >&2
            exit 1
            ;;
        *)
            echo "Error: Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

###  Install SNAPHU #################
if [[ -x tools/snaphu-v2.0.7/bin/snaphu ]]; then
    echo "skip SNAPHU build (exists)"
else
    wget --no-check-certificate https://web.stanford.edu/group/radar/softwareandlinks/sw/snaphu/snaphu-v2.0.7.tar.gz -P tools
    tar -xvf tools/snaphu-v2.0.7.tar.gz -C tools
    perl -pi -e 's/\/usr\/local/\$(PWD)\/snaphu-v2.0.7/g' tools/snaphu-v2.0.7/src/Makefile
    [[ "$(uname)" == "Linux" ]] && perl -pi -e 's/-arch\s+\S+\s+//g' tools/snaphu-v2.0.7/src/Makefile
    make -C tools/snaphu-v2.0.7/src
fi

### Adding not-commited MintPy fixes
drift_args=()
[[ "$IGNORE_MINTPY_DRIFT" -eq 1 ]] && drift_args+=(--ignore-mintpy-drift)
python3 "$MINSAR_HOME/minsar/utils/check_mintpy_overlay_drift.py" --minsar-home "$MINSAR_HOME" "${drift_args[@]}"

ln -sf $MINSAR_HOME/additions/mintpy/plot_network.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/prep_isce.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/diff.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/save_hdfeos5.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/cli/save_hdfeos5.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli
ln -sf $MINSAR_HOME/additions/mintpy/hdfeos5_geocode_helper.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/cli/geocode.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli
ln -sf $MINSAR_HOME/additions/mintpy/cli/geocode_orig.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli
ln -sf $MINSAR_HOME/additions/mintpy/save_explorer.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/cli/save_explorer.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli
ln -sf $MINSAR_HOME/additions/mintpy/save_qgis.py $MINSAR_HOME/tools/MintPy/src/mintpy
ln -sf $MINSAR_HOME/additions/mintpy/cli/save_qgis.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli
ln -sf $MINSAR_HOME/additions/mintpy/view.py $MINSAR_HOME/tools/MintPy/src/mintpy/view.py
ln -sf $MINSAR_HOME/additions/mintpy/cli/view.py $MINSAR_HOME/tools/MintPy/src/mintpy/cli/view.py
ln -sf $MINSAR_HOME/additions/mintpy/utils/web_basemap.py $MINSAR_HOME/tools/MintPy/src/mintpy/utils/web_basemap.py
ln -sf $MINSAR_HOME/additions/mintpy/utils/isce_utils.py $MINSAR_HOME/tools/MintPy/src/mintpy/utils/isce_utils.py
ln -sf $MINSAR_HOME/additions/mintpy/utils/plot.py $MINSAR_HOME/tools/MintPy/src/mintpy/utils/plot.py

### Adding not-committed MiaplPy fixes
ln -sf $MINSAR_HOME/additions/miaplpy/prep_slc_isce.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/prep_slc_isce.py
ln -sf $MINSAR_HOME/additions/miaplpy/unwrap_ifgram.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/unwrap_ifgram.py
ln -sf $MINSAR_HOME/additions/miaplpy/unwrap_ifgram_whirlwind.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/unwrap_ifgram_whirlwind.py
ln -sf $MINSAR_HOME/additions/miaplpy/load_ifgram.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/load_ifgram.py
ln -sf $MINSAR_HOME/additions/miaplpy/load_slc_geometry.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/load_slc_geometry.py
ln -sf $MINSAR_HOME/additions/miaplpy/utils.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/objects/utils.py
ln -sf $MINSAR_HOME/additions/miaplpy/miaplpyApp_auto.cfg $MINSAR_HOME/tools/MiaplPy/src/miaplpy/defaults/miaplpyApp_auto.cfg
ln -sf $MINSAR_HOME/additions/miaplpy/miaplpyApp.cfg $MINSAR_HOME/tools/MiaplPy/src/miaplpy/defaults/miaplpyApp.cfg
ln -sf $MINSAR_HOME/additions/miaplpy/miaplpyApp.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/miaplpyApp.py
ln -sf $MINSAR_HOME/additions/miaplpy/generate_temporal_coherence.py $MINSAR_HOME/tools/MiaplPy/src/miaplpy/generate_temporal_coherence.py

### Adding ISCE fixes ###
if [[ "$(uname)" == "Linux" ]]; then
python_version="python$(tools/miniforge3/envs/minsar/bin/python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
ISCE_HOME="$MINSAR_HOME/tools/miniforge3/envs/minsar/lib/$python_version/site-packages/isce"
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/FilterAndCoherence.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/FilterAndCoherence.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/stripmapStack/prepRawCSK.py  $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/stripmapStack/prepRawCSK.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/stripmapStack/unpackFrame_TSX.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/stripmapStack/unpackFrame_TSX.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/demUtils/demstitcher/DemStitcher.py "$ISCE_HOME/components/contrib/demUtils/DemStitcher.py"
ln -sf $MINSAR_HOME/additions/isce2/components/isceobj/Sensor/TOPS/Sentinel1.py "$ISCE_HOME/components/isceobj/Sensor/TOPS/Sentinel1.py"
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/mergeBursts.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/mergeBursts.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/generateIgram.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/generateIgram.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/overlap_withDEM.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/overlap_withDEM.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/estimateRangeMisreg.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/estimateRangeMisreg.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/estimateAzimuthMisreg.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/estimateAzimuthMisreg.py
# TEMPORARY (isce2<2.6.4): Copernicus Data Space fetchOrbit. REMOVE when conda-lock pins isce2>=2.6.4.
ln -sf "$MINSAR_HOME/tools/isce2/contrib/stack/topsStack/fetchOrbit.py" "$MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/fetchOrbit.py"
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/stripmapStack/unpackFrame_ENV_raw.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/stripmapStack
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/stripmapStack/unpackFrame_ENV.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/stripmapStack
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/stripmapStack/referenceStackCopy.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/stripmapStack
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/alosStack/create_cmds.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/alosStack/create_cmds.py
# cullOffsets: fall back to unculled offsets instead of raising when too few offsets are left
ln -sf $MINSAR_HOME/additions/isce2/components/isceobj/Alos2Proc/Alos2ProcPublic.py "$ISCE_HOME/components/isceobj/Alos2Proc/Alos2ProcPublic.py"
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/alosStack/compute_baseline.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/alosStack/compute_baseline.py
# multi-frame stacks: isce2>=2.6.4 frameOffset() needs the frame sensing start
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/alosStack/estimate_frame_offset.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/alosStack/estimate_frame_offset.py
# whirlwind as unwrap method (alos2Stack.unwMethod, topsStack.unwMethod)
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/alosStack/unwrap_whirlwind.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/alosStack/unwrap_whirlwind.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/unwrap.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/unwrap.py
ln -sf $MINSAR_HOME/additions/isce2/contrib/stack/topsStack/stackSentinel.py $MINSAR_HOME/tools/miniforge3/envs/minsar/share/isce2/topsStack/stackSentinel.py
fi

echo "Running of install_additions.bash DONE"
