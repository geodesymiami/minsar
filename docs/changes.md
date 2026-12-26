# Changes per version tag

Newest first. Rules for tags: [README_versioning.md](README_versioning.md). All commits between two tags: `git log --oneline v0.19.0..v0.20.0`.

## Unreleased

`minsarApp.bash --sarvey` runs SARvey after MiaplPy (`--sarvey-subset` for part of the area); `--chunks` and the opposite-orbit leftovers are removed. NISAR MintPy runs correct the ionosphere with the GUNW phase screens, repair or exclude bad pairs and end with a lat/lon `.he5` for insarmaps. `horzvert_timeseries.bash` accepts DISP-S1 and NISAR dolphin products, and `run_minsar.bash` and `run_minsarIsce3.py` now work the same way. The azimuth angle in dolphin `.he5` files of SAFE and NISAR data had the wrong sign, which flipped the horizontal of horzvert: rewrite these files with `dolphin2he5.py` and rerun horzvert.

Main files: `minsar/bin/minsarApp.bash`, `minsar/bin/minsarIsce3App.bash`, `minsar/bin/run_minsar.bash`, `minsar/bin/horzvert_timeseries.bash`, `minsar/utils/nisar_iono_repair.py`, `minsar/scripts/mintpy_utm2he5.py`, `minsar/utils/dolphin_he5_utils.py`

## v0.20.0 (2026-12-21)

MintPy updated and the overlays in `additions/mintpy` merged with it: UTM scene footprint in `save_hdfeos5.py`, time axis for the coherence matrix in `plot_network.py`. The previous overlay versions are kept as `*_v0.19.0.py`, and `UPSTREAM.md` explains how to merge and fall back.

Main files: `additions/mintpy/save_hdfeos5.py`, `additions/mintpy/plot_network.py`, `additions/mintpy/view.py`, `additions/mintpy/UPSTREAM.md`

## v0.19.0 (2026-12-21)

`minsarIsce3App.bash` runs MintPy on NISAR GUNWs, and gets `--whole-frame`, `--stack PARENT` for NISAR, split-spectrum ionosphere and `dolphin.deramp`. New backscatter viewer, NISAR coverage heatmap and insarmaps dataset listing and removal. Timed-out single-node jobs are resubmitted, purged files are restored from `$WORKDIR`, and dolphin and MiaplPy names carry the ministack size.

Main files: `minsar/src/minsar/cli/create_isce3_runfiles.py`, `minsar/utils/nisar_download.py`, `minsar/utils/dolphin_iono.py`, `minsar/utils/nisar_heatmap.py`, `minsar/scripts/create_backscatter_viewer.py`, `minsar/scripts/update_single_node_jobfile.py`

## v0.18.0 (2026-12-18)

NISAR `--resolution` presets (vvfine to vcoarse) set dolphin strides and half-window, and `asf.frame` takes a list of frames. Burst download excludes dates by their real AOI coverage instead of the burst count, which dropped usable dates.

Main files: `minsar/utils/nisar_download.py`, `minsar/scripts/set_template_looks.py`, `minsar/scripts/burst_download.bash`, `minsar/scripts/check_burst_stack_coverage.py`, `minsar/lib/minsarApp_specifics.sh`

## v0.17.0 (2026-12-16)

`minsarApp.bash --resolution vfine|fine|coarse` sets ALOS-2 looks and the matching MiaplPy window. First NISAR GSLC processing with dolphin in `minsarIsce3App.bash --platform nisar`, including frame merging, GUNW ionospheric correction and download retries. Missing OPERA TROPO dates no longer stop a run.

Main files: `minsar/utils/nisar_download.py`, `minsar/utils/nisar_gslc.py`, `minsar/utils/dolphin_iono.py`, `minsar/utils/dolphin_tropo.py`, `minsar/src/minsar/cli/create_isce3_runfiles.py`, `minsar/bin/minsarApp.bash`

## v0.16.0 (2026-12-13)

Dolphin products get a tropospheric correction in the he5 step, from OPERA TROPO (default) or ERA5 through RAiDER (`--tropo-method`). RAiDER is installed in its own conda environment.

Main files: `minsar/utils/dolphin_tropo.py`, `minsar/utils/dolphin_he5_utils.py`, `minsar/utils/dolphin2he5.py`, `setup/install_raider_env.bash`

## v0.15.0 (2026-12-13)

`--single-node` and `--walltime` run a whole `minsarApp.bash` or `minsarIsce3App.bash` command, or all datasets of `run_minsar.bash`, as one job on one node, with steps sized for its cores and memory. New `run_minsarIsce3.py` for several ISCE3 datasets. WHIRLWIND is the default dolphin unwrapper, and orbits come from the ASF S3 bucket.

Main files: `minsar/scripts/submit_single_node_job.py`, `minsar/utils/node_resources.py`, `minsar/bin/run_workflow.bash`, `minsar/src/minsar/cli/run_isce3_workflow.bash`, `minsar/bin/run_minsarIsce3.py`, `minsar/bin/run_download_orbits_asf.bash`

## v0.14.0 (2026-12-12)

`minsarIsce3App.bash` takes an AOI and template keys as `minsarApp.bash` does (`minsar.aoi`, `dolphin.subset.lalo`), and `--stack PARENT` reuses the GSLCs of another project. The ISCE3 repositories are pinned in `setup/isce3_repos.cfg`.

Main files: `minsar/bin/minsarIsce3App.bash`, `minsar/src/minsar/cli/create_isce3_runfiles.py`, `minsar/scripts/minsarapp_aoi_entry.py`, `setup/install_sweets_env.bash`, `setup/isce3_repos.cfg`

## v0.13.0 (2026-12-12)

Burst downloads run up to 20 dates at once on compute nodes. New `run_horzvert.bash` for the ascending/descending pairs of a `run_minsar.bash` list, new keys `minsar.downloadMethod` and `topsStack.subswath = auto`. `CUSTOM_OPTIONS_FILE` is renamed to `CUSTOM_TEMPLATE_OPTIONS`.

Main files: `minsar/scripts/burst_download.bash`, `minsar/bin/run_horzvert.bash`, `minsar/bin/horzvert_timeseries.bash`, `minsar/utils/custom_template_options.py`

## v0.12.0 (2026-12-11)

`minsar.aoi` is the one area option for download and ISCE; it replaces `topsStack.boundingBox`, `alos2Stack.boundingBox` and `--mintpy-subset`, so old templates need editing. `--stack` also works for Sentinel-1, and the `alos2Stack` keys are simplified (`subswath`, `ionosphere`).

Main files: `minsar/scripts/set_minsar_aoi.py`, `minsar/scripts/link_sentinel1_stack.py`, `minsar/scripts/get_alos2_swaths.py`, `minsar/utils/process_utilities.py`, `minsar/bin/minsarApp.bash`

## v0.11.0 (2026-12-10)

ALOS-2 templates record the frame selected from the coverage in `asf.frame`. AOI runs write their templates to `$TE`; `$ATE`/`AUTO_TEMPLATES` is removed. Unpacking is repeated on "Input/output error", which ISCE skipped silently.

Main files: `minsar/scripts/get_sar_coverage.py`, `minsar/scripts/create_template.py`, `minsar/scripts/retry_on_output_string.bash`, `minsar/bin/run_minsar.bash`, `additions/mintpy/utils/plot.py`

## v0.10.0 (2026-12-09)

Orbits, S1 auxiliary files and ERA5 data live on `$SCRATCHDIR` and are synced with `$WORKDIR` by `minsarApp.bash`. `--download-node {login,job}` works for all platforms, and `--download-method` is reduced to slc, burst, burst2safe and ssara-*.

Main files: `minsar/utils/sync_aux_data.bash`, `minsar/bin/minsarApp.bash`, `minsar/lib/minsarApp_specifics.sh`, `setup/environment.bash`

## v0.9.1 (2026-12-07)

ALOS-2 `cullOffsets` falls back to the unculled offsets when too few are left, as over water. Also `--stack PROJECT` for MiaplPy on an existing ALOS-2 stack, `--crop-azimuth`, MiaplPy per ScanSAR swath, and first NISAR GUNW processing with MintPy.

Main files: `additions/isce2/components/isceobj/Alos2Proc/Alos2ProcPublic.py`, `minsar/scripts/link_alos2_stack.py`, `minsar/scripts/crop_alos2_dates.py`, `minsar/scripts/check_alos2_swath_aoi.py`, `minsar/bin/horzvert_timeseries.bash`

## v0.9.0 (2026-12-05)

MintPy processes all that ISCE processed in ALOS-2 AOI runs, as for Sentinel-1; `--mintpy-subset` limits it to the AOI (replaced in v0.12.0).

Main files: `minsar/lib/minsarApp_specifics.sh`, `minsar/bin/minsarApp.bash`, `minsar/defaults/processing_Alos2.template`

## v0.8.1 (2026-12-05)

The MiaplPy SHP window for ALOS-2 is 7 range x 25 azimuth, to fit the pixel shape.

Main files: `minsar/defaults/processing_Alos2.template`

## v0.8.0 (2026-12-05)

Requested walltimes come from measured runs; they were up to 14 times too long. MiaplPy works on ALOS-2 stacks, `--frame` selects ALOS-2 frames, and the local backend of `run_workflow.bash` detects failing tasks.

Main files: `minsar/defaults/job_defaults.cfg`, `minsar/scripts/prep_alos2_slc_for_miaplpy.py`, `additions/miaplpy/load_ifgram.py`, `additions/miaplpy/load_slc_geometry.py`, `minsar/bin/run_workflow.bash`

## v0.7.0 (2026-12-03)

Tasks per node are computed from the memory measured in earlier runs, and each run records its own use. WHIRLWIND is the default MiaplPy unwrapper, a Sentinel-1 stack without ESD points is rerun with geometry coregistration, and `single_track_products.bash` makes products for one track.

Main files: `minsar/utils/memory_units.py`, `minsar/defaults/job_defaults.cfg`, `minsar/scripts/summarize_resource_usage.py`, `minsar/scripts/aggregate_resource_usage.py`, `minsar/utils/single_track_products.bash`

## v0.6.1 (2026-11-30)

`get_sar_coverage.py` finds all ALOS-2 orbits again; the ASF query returned Sentinel-1 granules. Also ALOS-2 ionosphere correction and network options in the template. The overlay viewer moved to insarmaps.

Main files: `minsar/scripts/get_sar_coverage.py`, `minsar/utils/alos2_run_files.py`, `minsar/html/overlay.html`

## v0.6.0 (2026-11-29)

MiaplPy directory and he5 names carry the SHP window, and looks and dates in all names are joined with hyphens.

Main files: `minsar/lib/minsarApp_specifics.sh`, `minsar/lib/horzvert_timeseries_utils.sh`, `additions/mintpy/save_hdfeos5.py`

## v0.5.1 (2026-11-29)

ALOS-2 multi-frame stacks no longer crash on the frame offset (regression in ISCE2 2.6.4). Existing Sentinel-1 stacks are updated with new dates instead of being wiped, any template option can be given as `--key value`, and search options are named `asf.*`.

Main files: `additions/isce2/contrib/stack/alosStack/estimate_frame_offset.py`, `minsar/scripts/check_stack_completeness.py`, `minsar/scripts/check_burst_files.py`, `minsar/utils/set_template_options.py`, `minsar/bin/minsarApp.bash`

## v0.5.0 (2026-11-25)

First tagged version. The version comes from git tags, and `minsarApp.bash --version` reports it with the versions of the dependencies.

Main files: `minsar/scripts/minsar_version.bash`, `minsar/scripts/tag_version.bash`, `docs/README_versioning.md`
