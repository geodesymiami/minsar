# minsarIsce3App.bash

`minsarIsce3App.bash` is the user command for ISCE3 SAFE, CSLC, and DISP-S1 processing. It always identifies the dataset the same way as `create_isce3_runfiles.py`: a MinSAR template, or AOI plus project name (and `--flight-dir` when the first argument is an AOI). Science flags alone are invalid.

Work directory is `$SCRATCHDIR/<project>` from that template stem or AOI name. AOI `HawaiiPuna` becomes `HawaiiPunaSenD87`, `HawaiiPunaCSLCSenD87`, `HawaiiPunaCSLCOperaSenD87` (`--dolphin-mode opera`), or `HawaiiPunaDISPSenD87` from `--data-type` / `--dolphin-mode` and `--flight-dir`. The app writes ISCE3 run/job files under `run_files_isce3/`, then runs `run_isce3_workflow.bash run_files_isce3` from the project directory. `upload` is the last step (run file only, no SLURM job; `.he5` and `insarmaps.log`). A full run ends at `upload`. `--dostep` stops at that step; use `--dostep upload` or `--end upload` to upload existing products.

Optional alias: `run_isce3.bash` → `minsarIsce3App.bash`.

AOI mode versus template mode, examples for both apps and all sensors, and download parallelism: [README.md](./README.md), section 2.

Use `--start-date` / `--end-date` for dates. `--start` / `--end` / `--dostep` are processing steps (not dates).

## Commands

```bash
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode opera --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset dry --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type disp-s1 --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --start-date 20170101 --end-date 20211231
minsarIsce3App.bash 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --dolphin-mode opera --half-window-preset dry --start-date 20170101 --end-date 20211231
```

```bash
create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212 --phase download
create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212 --phase dolphin --dolphin-dir dolphin_interp --unwrap-options.run-interpolation true
create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --start-date 20170101 --end-date 20211231
```

## One job on one node

```bash
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --start-date 20220101 --end-date 20241212 --queue pvc --single-node
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --start-date 20220101 --end-date 20241212 --queue pvc --single-node --walltime 24:00:00
run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 AlcedoSenD128 --queue pvc --single-node
```

`--single-node` on a login node submits the command as one job; on a compute node the run is local and sized for that node (COMPASS tasks, dolphin workers, unwrap jobs). The resource record is `<dolphin dir>/pic/walltimes_memory.log`. Details: `README_memory.md`, "Runs on one node". `run_minsarIsce3.py --wall-time` is now `--walltime`, and `--queue` alone no longer submits a job.

## What the app passes to the generator

| App command | Generator step args | Run files written | Then `run_isce3_workflow.bash run_files_isce3` |
|---|---|---|---|
| template only (no `--start` / `--dostep`) | `--start download --end upload` | all, starting at download (SLCs not required yet) | `--start download --end upload` |
| `--start download` | `--start download --end upload` | from download through upload | same range |
| `--start dolphin_wrapped` | `--start dolphin_wrapped --end upload` | from that step through `upload` | same range |
| `--dostep disp_s1_process` | `--dostep disp_s1_process` | that step only | that step only |
| `--dostep dolphin_2_he5` / `dolphin2he5` | `--dostep dolphin_2_he5` | `dolphin_2_he5` only | that step only |
| `--dostep upload` | `--dostep upload` | `run_NN_upload` only | that run file (no `.job`) |

The app passes the same workflow step flags to `create_isce3_runfiles.py` (`--start`, `--end`, `--dostep`) that it uses for `run_isce3_workflow.bash`. Dates use `--start-date` / `--end-date` only. The generator writes run files only for the requested steps. Inferred `--data-type` / `--dolphin-mode` are not forwarded unless you set them explicitly; the generator infers them from the project name.

Dolphin science steps (`dolphin_wrapped`, `disp_s1_process`, …) write `{DIR}_config.yaml` from on-disk CSLCs/GSLCs and fail with “run `--start download` first” when those files are missing. `dolphin_2_he5` and `ingest_insarmaps` do not need CSLCs. Dolphin science flags (`--half-window`, `--unwrap-options.*`, …) are omitted when the requested range does not include dolphin science steps.

Legacy `create_isce3_runfiles.py --phase download|dolphin|post|all` still works for direct generator calls. Do not pass `--phase` to the app.

A template or project name that contains `SAFE`, `CSLC`, `DISPS1`/`DISP`, and `Opera` sets `--data-type` and `--dolphin-mode` when those flags are omitted. `$TE/unittestHawaiiPunaCSLCOperaSenD87.template --dostep dolphin_2_he5` is CSLC opera, not the SAFE default.

DISP: `--phase download` is download plus reformat; `--phase post` is he5 plus ingest; `--dolphin-dir` does not apply. `--start reformat_disp` still runs through ingest.

## Configs before jobs

- `--phase download`: write `sweets_config.yaml` on the login node; download run files start at `sweets_download.py --config sweets_config.yaml`.
- `--phase dolphin` with CSLCs/GSLCs on disk: write `{DIR}_config.yaml` on the login node (`dolphin` → `dolphin_config.yaml`); run files are `dolphin run` / unwrap / timeseries / he5 / ingest against `DIR` (opera: `disp_s1_process` through ingest).
- `--phase post`: write he5 and ingest run files (and opera `reformat_disp`) without Dolphin YAML or CSLCs.
- `--phase all` before data exist: first Dolphin job may still run `dolphin config`.

SAFE Dolphin uses `dolphin config --slc-files` plus `dolphin run` on GSLC HDF5s (not `sweets run --starting-step 3`).

## Dolphin template options

Dolphin settings are template keys. `create_isce3_runfiles.py` reads them and puts them into the `dolphin config` command of `run_03_dolphin_wrapped`, which writes `{DIR}_config.yaml`; the unwrap, timeseries and he5 steps read that YAML.

| Key | Values | auto | Command-line shortcut |
|---|---|---|---|
| `dolphin.unwrap.method` | whirlwind, snaphu, spurt, icu, phass | whirlwind | `--unwrap-method NAME` |
| `dolphin.strides` | `Y,X` | `3,6` (30 m pixels; GSLC posting is 10 m in y, 5 m in x) | `--stride Y X` |
| `dolphin.troposphericDelay.method` | opera, era5, no | opera | `--tropo-method NAME` |
| `dolphin.troposphericDelay.missingDates` | era5, skip, stop | skip | `--tropo-missing NAME` |
| `dolphin.subset.lalo` | `S:N,W:E` | `minsar.aoi` | |

Precedence: command line (also written into the template), then the dataset's section in `$CUSTOM_TEMPLATE_OPTIONS`, then the template default. A changed key takes effect when the run files are generated again.

The HE5 method token is `dolphin` for whirlwind; another unwrapper adds its name (`dolphinSnaphu`). Like `miaplpy_7-24`, it is followed by the full window (2 × half window + 1) and the strides, azimuth-range, from the YAML: `S1_asc_106_dolphin_13-25_3-6_20260507-20260806_...he5`. The he5 attribute `unwrap_method` comes from the YAML too.

## NISAR: MintPy on the GUNWs before dolphin

NISAR steps: `download`, `mintpy`, `upload_mintpy`, `dolphin_wrapped`, `dolphin_unwrap`, `dolphin_timeseries`, `dolphin_2_he5`, `ingest_insarmaps`, `upload`.

`mintpy` runs MintPy on the GUNW pairs of the download (80 m posting), a first look before dolphin has read the 5 m GSLCs. It writes `mintpy_gunw_YYYYMM-YYYYMM` with the commands of `minsarApp.bash` (`create_mintpy_jobfile.py`). `upload_mintpy` ingests its HDF-EOS5 into insarmaps when `minsar.insarmaps_flag = True` and uploads the directory (run file only, no SLURM job). Both steps exist only with ionosphere method `gunw` and without `--stack`; `--start dolphin_wrapped` skips them, `--end upload_mintpy` stops after them.

The GUNW pairs form a chain without redundancy: the temporal coherence is 1 everywhere, `mintpy.networkInversion.minTempCoh` masks nothing, and unwrapping errors go into the time series.

MintPy's NISAR loader ignores `mintpy.multilook.*`, so `multilook_mintpy_inputs.py` takes the looks on the loaded files (`inputs/*.h5`, `waterMask.h5`) right after `load_data`; connected components and masks take the first pixel of each block. With `minsar.download = whole-frame` the app writes `mintpy.multilook.ystep = 2`, `mintpy.multilook.xstep = 2` and `mintpy.multilook.method = mean` (160 m pixels) into the template where these keys are missing or `auto`.

The GUNWs are on a UTM grid, which MintPy's hdfeos5 step and insarmaps cannot use. The job ends MintPy at `google_earth`; `mintpy_utm2he5.py` then resamples the final time series, coherences, mask, geometry and DEM error to lat/lon (`geo/geo_*.h5`), adds `relative_orbit`, frames and look side from the GUNW names, and runs `save_hdfeos5.py`: `NISAR_asc_135_mintpy_2-2_20260822-20261208.he5`, with the MintPy looks in the name (`1-1` without looks).

```bash
minsarIsce3App.bash $TE/NorthCalifF69NisarD143.template --end upload_mintpy
minsarIsce3App.bash $TE/NorthCalifF69NisarD143.template --dostep mintpy
minsarIsce3App.bash $TE/NorthCalifF69NisarD143.template --start dolphin_wrapped
```

## Tropospheric correction

The `dolphin_2_he5` step corrects the time series before it writes the he5 file. `opera` uses the OPERA L4 TROPO-ZENITH product (zenith delay from ECMWF HRES, about 9 km, every 6 hours, from 2016-01-01), read from ASF with the Earthdata login in `~/.netrc`.

1. `dolphin_tropo.py {DIR} --method opera` (sweets environment) searches ASF for the two files around each acquisition and calls `opera_utils.tropo`: `crop_tropo` reads the AOI part of each file and interpolates to the acquisition time, `apply_tropo` puts the delay on `geometry/height.tif`, projects it into the line of sight and subtracts the first date. Output: `{DIR}/tropo_opera/tropo_correction_<date>T<time>.tif` and `tropo.log`.
2. `dolphin2he5.py {DIR} --tropo-dir {DIR}/tropo_opera` re-references each correction to `timeseries/reference_point.txt` and subtracts it. The time-series GeoTIFFs stay uncorrected.

`era5` computes the zenith delay from ERA5 with RAiDER (`tools/RAiDER`, conda env `raider` from `setup/install_raider_env.bash`): `dolphin_tropo.py {DIR} --method era5` runs `calcDelays.py` once per date for a delay cube over the AOI at the acquisition time, then the same `apply_tropo`. The model files come from Copernicus CDS with `~/.cdsapirc` (about 80 s per hourly file, two per date) and are kept in `$WEATHER_DIR/RAiDER`. RAiDER serves ERA5 for dates older than 3 months; newer dates use its ERA5T model, the preliminary release of the same reanalysis. Output: `{DIR}/tropo_era5/`.

The he5 name does not change; the attribute `mintpy.troposphericDelay.method` is `opera`, `era5` or `no`, and `mintpy.troposphericDelay.weatherModel` names the model. To change the correction of an existing product: `minsarIsce3App.bash $TE/NAME.template --dostep dolphin_2_he5 --tropo-method no`.

Dates without model data (gaps in the OPERA archive, ERA5T not yet released) follow `dolphin.troposphericDelay.missingDates`:

| Value | Dates without model data |
|---|---|
| `era5` | OPERA gaps are filled with ERA5 through RAiDER (`{DIR}/tropo_opera/cropped_era5/`); dates ERA5 cannot deliver stay uncorrected |
| `skip` (default) | stay uncorrected |
| `stop` | the step stops and names the dates |

`tropo.log` lists `era5_dates` and `uncorrected_dates`; the he5 has them as `mintpy.troposphericDelay.era5Dates` and `mintpy.troposphericDelay.uncorrectedDates`, and the run ends with `Tropospheric correction: ERA5 for ...` and `Tropospheric correction: none for ...` (also in the project `log`). Without model data for the reference date, the corrections are relative to the mean delay of the other dates, so only the reference date's own delay stays in the time series. ERA5 and HRES differ by a few mm to about 1 cm, so a filled date can carry a small model bias.

The incidence angle for the projection is derived from `los_east.tif` and `los_north.tif`; `local_incidence_angle.tif` is relative to the terrain slope.

## `--dolphin-dir`

Compare forwarded science flags to the source YAML (`--from-dolphin-dir`, default `dolphin/` + `dolphin_config.yaml`) to find the layer to start from. Only `--dolphin-dir` changes the work directory; without it the source directory is reused and its results are overwritten. Worker keys (`n_parallel_jobs`, `threads_per_worker`, `n_parallel_bursts`, `num_parallel_blocks`, `block_shape`) do not count as a difference.

`... --unwrap-method snaphu --dolphin-dir dolphin_snaphu --from-dolphin-dir dolphin --start dolphin_unwrap` unwraps the interferograms of `dolphin/` again into `dolphin_snaphu/`. Use `--dolphin-dir`, not `--work-directory`. A run that starts at `dolphin_2_he5` or later also takes its directory from `--dolphin-dir`: `... --dolphin-dir dolphin_complete --start dolphin_2_he5`. Leftover `--section.option` tokens go to `dolphin config`.

## Layer-aware reruns

Classify each science override; start at the earliest layer. Always run he5 and ingest on `DIR`.

| Layer | Typical keys | Inputs from `--from-dolphin-dir` (default `dolphin`) | Jobs |
|---|---|---|---|
| wrapped | `phase_linking.*`, `ps_options.*`, strides, network, `mask_file` | none | wrapped + unwrap + timeseries |
| unwrap | `unwrap_options.*` except worker counts | `interferograms/` | unwrap + timeseries |
| timeseries/mask | `apply_mask_to_timeseries`, `correlation_threshold`, `method`, `reference_point` | `interferograms/` and `unwrapped/` | timeseries |

Those trees are **symlinked** into `DIR/`. Do not link `unwrapped/` or `timeseries/` into an unwrap experiment.

## Masking options

- Top-level `mask_file` (default `watermask.tif`) — 0 = ignore
- `ps_options.amp_dispersion_threshold` — PS selection (wrapped)
- `phase_linking.mask_input_ps`
- `unwrap_options.zero_where_masked` — zero wrapped phase/corr on mask before unwrap
- `unwrap_options.run_interpolation` plus `preprocess_options.interpolation_cor_threshold`, `interpolation_similarity_threshold`, `max_radius`, `zero_correlation_where_interpolating` — mask+fill low-quality wrapped pixels before unwrap
- `timeseries_options.apply_mask_to_timeseries` — apply `mask_file` to the time series
- `timeseries_options.correlation_threshold` — mask low-corr pixels in the inversion (default 0.2)

Interpolation is unwrap preprocess, not a timeseries mask.

## Coarse step aliases

`run_isce3_workflow.bash` (and the app `--start` / `--end` / `--dostep`) accept:

- `download` / `download_create_cslc` — through `create_cslc` (SAFE), `download_cslc` (CSLC), or `reformat_disp` (DISP-S1 only; opera `reformat_disp` is not part of download)
- `dolphin` — `dolphin_wrapped` through `dolphin_timeseries` (or monolithic `dolphin`)
- `he5` — `dolphin_2_he5`
- `ingest` — `ingest_insarmaps`
- `dolphin2he5` — `dolphin_2_he5`
- `upload` — last step; run file only (no SLURM job). Default `--end` when `--start` is set without `--end` is always `upload`. Use `--end download` (alias) for download-only
