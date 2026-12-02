# Memory of Sentinel-1 runs

Findings on the peak memory of the topsStack and MiaplPy steps, and the rows of `minsar/defaults/job_defaults.cfg` derived from them. The current numbers are in `memory_Sentinel1_tables.md` (generated), the method in `README_memory.md`, the out-of-memory cases in `memory_issues.md`.

## Basis

- `memory_Sentinel1_tables.md`: 551 `walltimes_memory.log` files of 320 datasets under `$SCRATCHDIR` on Stampede3, runs of 2025-08-21 to 2026-12-02, regenerated from the `*.time_log` files on 2026-12-02. Unwrap runs: 371 snaphu, 5 whirlwind. The rows in `job_defaults.cfg` come from this file.
- The sections "Data", "topsStack" and "MiaplPy" below are an earlier survey (434 logs on Jetstream, against bursts only, looks not separated). They agree with the tables file for the steps that do not depend on looks and are kept for the MiaplPy analysis.

## Memory units

The grid a step works on, in Sentinel-1 burst sizes (23811 x 1505 samples):

| Grid | Units | Steps |
|---|---|---|
| `full` | bursts | all steps up to `merge_burst_igram` |
| `looks` | bursts / (range looks x azimuth looks) | `filter_coherence`, `unwrap_snaphu`, `unwrap_whirlwind`, `unwrap_icu` |

The later steps depend on the looks, the earlier ones do not: `merge_burst_igram` needs the same memory at 36, 64 and 100 looks (r 1.00 with bursts, 0.74 with the `looks` units); `unwrap` has r 0.85 with bursts and 0.99 with the `looks` units, `filter_coherence` 0.58 and 0.88.

Examples (in `memory_units.txt` of each project):

| Dataset | Bursts = `full` units | Range x azimuth looks | `looks` units | Unwrapped grid | Unwrap peak per task |
|---|---|---|---|---|---|
| BlueLagoonSenD155 | 1 | 16 x 4 | 0.016 | 378 x 1528 | 0.28 GB (snaphu) |
| AtacamaSenA149 | 5 | 20 x 5 | 0.050 | 930 x 2367 | 0.85 GB (snaphu) |
| KilaueaSenA124 | 5 | 16 x 4 | 0.078 | 1045 x 2981 | 1.18 GB (snaphu) |
| EtnaSenA44 | 10 | 20 x 5 | 0.100 | | |
| GalapagosSenD128 | 17 | 20 x 5 | 0.170 | 2444 x 2217 | 0.57 GB (whirlwind) |
| GalapagosSenA106 | 17 | 15 x 5 | 0.227 | 2445 x 3171 | 0.86 GB (whirlwind), 2.86 GB (snaphu) |
| MaunaLoaSenA124 | 26 | 15 x 4 | 0.433 | 3276 x 4504 | 5.36 GB (snaphu) |

## Data

- 465 log files; 2 are dangling symlinks, 21 are ALOS-2 or CSK, 8 Sentinel-1 files have no burst count. 434 Sentinel-1 files from 262 datasets are used.
- The topsStack rows are repeated in every `pic/` directory of a dataset. After removing identical rows there are 348 topsStack runs (199 to 349 per step) and about 290 MiaplPy runs.
- Bursts per stack: 1 to 28. Stacks per burst count: 1: 53, 2: 145, 3: 45, 4: 25, 5: 6, 6: 21, 7: 10, 8: 9, 9: 4, 10: 4, 11: 5, 12: 4, 14: 5, 17: 9, 19: 1, 20: 1, 28: 1. Only 12 stacks have more than 12 bursts, most of them Galapagos. MiaplPy runs reach 12 bursts.
- Nearly all runs are from Stampede3 `skx-dev` (48 cores, 192 GB per node); 3% `pvc`, 2% `icx`. Scheme `launcher_multiTask_multiNode`.
- Looks: 4 x 16 in 58% of the files, 5 x 20 in 12%, others below 7% each. Looks are not separated here.

Quantities:

- **Memory** is `MaxMem`, the largest peak resident memory of a single task of the step.
- **r** is the correlation with the number of bursts.
- **Suggested** values are an upper envelope: the lowest line `c_memory + s_memory * bursts` on or above every run, times 1.3, rounded up to 500 MB and 10 MB per burst, at least 1000 MB. Where r is below 0.5 the slope is 0 and `c_memory` covers the largest run.
- Only tasks that wrote a `time_log` are in the logs. Tasks killed by the out-of-memory killer are missing, so the maxima are lower bounds.

## topsStack

![topsStack memory](images/memory_Sentinel1_topsStack_memory_vs_bursts.png)

Peak memory per task in GB, parameters in MB:

| Step | Runs | Median | 95% | Max | r | Current `c_memory` `s_memory` | Max / current | Suggested `c_memory` `s_memory` |
|---|---|---|---|---|---|---|---|---|
| `unpack_topo_reference` | 344 | 0.16 | 0.19 | 0.23 | 0.54 | 4000 0 | 0.06 | 1000 10 |
| `unpack_secondary_slc` | 347 | 0.11 | 0.12 | 0.13 | 0.70 | 4000 0 | 0.03 | 1000 10 |
| `average_baseline` | 347 | 0.06 | 0.06 | 0.07 | 0.61 | 1000 0 | 0.07 | 1000 10 |
| `extract_burst_overlaps` | 211 | 0.06 | 0.07 | 0.08 | 0.60 | 4000 0 | 0.02 | 1000 10 |
| `overlap_geo2rdr` | 214 | 0.12 | 0.14 | 0.16 | 0.52 | 4000 0 | 0.04 | 1000 10 |
| `overlap_resample` | 214 | 0.50 | 0.54 | 0.57 | 0.43 | 4000 0 | 0.14 | 1000 0 |
| `pairs_misreg` | 214 | 0.59 | 0.69 | 0.74 | 0.51 | 4000 0 | 0.19 | 1000 10 |
| `timeseries_misreg` | 214 | 0.04 | 0.07 | 0.08 | -0.15 | 4000 0 | 0.02 | 1000 0 |
| `fullBurst_geo2rdr` | 348 | 0.90 | 1.03 | 1.09 | 0.21 | 5000 0 | 0.22 | 1500 0 |
| `fullBurst_resample` | 347 | 1.05 | 1.33 | 1.45 | 0.22 | 5000 0 | 0.29 | 2000 0 |
| `extract_stack_valid_region` | 211 | 0.06 | 0.07 | 0.09 | 0.60 | 4000 0 | 0.02 | 1000 10 |
| `merge_reference_secondary_slc` | 349 | 0.22 | 0.93 | 2.03 | 0.97 | 2000 744 | 0.11 | 1000 90 |
| `generate_burst_igram` | 202 | 1.40 | 1.57 | 1.66 | 0.19 | 2000 790 | 0.60 | 2500 0 |
| `merge_burst_igram` | 202 | 0.87 | 4.21 | 7.07 | 1.00 | 2000 334 | 0.62 | 1000 370 |
| `filter_coherence` | 199 | 0.16 | 0.47 | 4.07 | 0.39 | 2000 300 | 0.87 | 5500 0 |
| `unwrap` | 200 | 0.65 | 2.59 | 6.05 | 0.77 | 2000 300 | 0.81 | 2500 200 |

Findings:

- Memory follows bursts closely for `merge_burst_igram` (r 1.00, about 250 MB per burst), `merge_reference_secondary_slc` (r 0.97, about 60 MB per burst) and `unwrap` (r 0.77, about 120 MB per burst). The current `s_memory` of 744 for `merge_reference_secondary_slc` is 8 times too high.
- Memory is flat for the per-burst steps: `fullBurst_geo2rdr` 0.9 GB, `fullBurst_resample` 1.0 to 1.4 GB, `generate_burst_igram` 1.4 to 1.7 GB. `generate_burst_igram` has `s_memory = 790` although its memory does not depend on bursts.
- The steps before `fullBurst_geo2rdr` need 0.05 to 0.75 GB against `c_memory = 4000`.
- `filter_coherence`: one run (GalapagosSenDT128, 9 bursts, 5 x 20 looks) peaked at 4.1 GB; the next highest is 0.9 GB. The suggested 5500 MB comes from that run alone.
- **`merge_burst_igram` is short of memory per node for 17 bursts and more.** It runs 48 tasks per node (`num_threads = 1`). At 17 to 20 bursts each task peaks at 4.5 to 4.9 GB, 217 to 237 GB per node against 192 GB. Until 2026-12-02 `launcher_multiTask_multiNode` ignored memory and set tasks per node from `num_threads` only. No failure is recorded, but failed tasks would not be in these logs.
- All other topsStack steps stay below 160 GB per node at the tasks per node they ran with.

## MiaplPy

![MiaplPy memory](images/memory_Sentinel1_miaplpy_memory_vs_bursts.png)

Peak memory per task in GB, parameters in MB:

| Step | Runs | Median | 95% | Max | r | Current `c_memory` `s_memory` | Max / current | Suggested `c_memory` `s_memory` |
|---|---|---|---|---|---|---|---|---|
| `miaplpy_load_data` | 287 | 1.79 | 10.10 | 11.87 | 0.99 | 4000 0 | 2.97 | 1000 1570 |
| `miaplpy_phase_linking` | 287 | 0.24 | 0.38 | 0.51 | -0.07 | 4000 10 | 0.13 | 1000 0 |
| `miaplpy_concatenate_patches` | 286 | 0.37 | 0.82 | 1.59 | 0.57 | 4000 10 | 0.39 | 1500 100 |
| `miaplpy_generate_ifgram` | 288 | 0.30 | 1.10 | 2.09 | 0.58 | 4000 500 | 0.33 | 2500 60 |
| `miaplpy_unwrap_ifgram` | 291 | 0.73 | 6.58 | 13.39 | 0.59 | 4000 5100 | 0.54 | 8500 930 |
| `miaplpy_load_ifgram` | 298 | 0.23 | 0.45 | 0.75 | 0.57 | 4000 0 | 0.19 | 1000 50 |
| `mintpy_ifgram_correction` | 298 | 4.28 | 7.77 | 23.51 | 0.07 | 4000 0 | 5.88 | 31000 0 |
| `miaplpy_invert_network` | 298 | 1.15 | 2.08 | 27.23 | 0.42 | 4000 0 | 6.81 | 35500 0 |
| `mintpy_timeseries_correction` | 299 | 4.64 | 17.68 | 107.56 | 0.43 | 4000 0 | 26.89 | 140000 0 |

Findings:

- `miaplpy_load_data`: r 0.99, about 0.93 GB per burst, because it reads the full merged SLC before subsetting. The current flat 4000 MB is exceeded from 4 bursts on (11.9 GB at 10 bursts).
- `mintpy_ifgram_correction`, `miaplpy_invert_network` and `mintpy_timeseries_correction` reach 24, 27 and 108 GB against `c_memory = 4000`, and do not follow bursts. They are single tasks with a node to themselves, so nothing failed.
- `miaplpy_unwrap_ifgram`: `s_memory = 5100` gives 65 GB at 12 bursts; the largest peak is 13.4 GB.
- `miaplpy_phase_linking` stays below 0.51 GB per task.
- `miaplpyApp.py` sets `job_obj.num_bursts` from the patch size and pixel count, but `job_submission.py` reads `num_memory_units`, which for Sentinel-1 is the number of bursts of the full stack. The MiaplPy size never reaches the memory formula.

Apart from `miaplpy_load_data`, the better predictor is the subset size (`miaplpy burst units` in the logs: subset samples divided by the samples of one burst; 0.001 to 1.0, median 0.06), for `mintpy_timeseries_correction` multiplied by the number of interferograms (6 to 1239, median 410):

![MiaplPy memory vs subset size](images/memory_Sentinel1_miaplpy_memory_vs_subset_size.png)

| Step | Predictor | r | Upper envelope |
|---|---|---|---|
| `miaplpy_unwrap_ifgram` | subset size | 0.98 | 0.05 GB + 13.3 GB per burst unit |
| `miaplpy_load_ifgram` | subset size | 0.97 | 0.26 GB + 0.51 GB per burst unit |
| `miaplpy_generate_ifgram` | subset size | 0.94 | 0.40 GB + 2.7 GB per burst unit |
| `miaplpy_concatenate_patches` | subset size | 0.93 | 0.51 GB + 1.1 GB per burst unit |
| `mintpy_timeseries_correction` | subset size x interferograms | 0.74 | 2.8 GB + 0.36 GB per unit |
| `miaplpy_invert_network` | subset size x interferograms | 0.66 | 3.7 GB + 0.08 GB per unit |

## Unwrapping: snaphu and whirlwind

The `unwrap` and `miaplpy_unwrap_ifgram` rows above mix both unwrappers, mostly snaphu. `walltimes_memory.log` has an `Unwrapper=` field on unwrap steps since 2 December 2026; older logs do not say which was used. The runs below are the Sentinel-1 datasets processed between 25 November and 2 December 2026 on Stampede3. The unwrapper comes from the run file, memory from the `*.time_log` files, and the grid is the unwrapped interferogram (`filt_fine.int` for topsStack, `slcStack.h5` for MiaplPy).

| Dataset | Workflow | Unwrapper | Bursts | Tasks | Tasks per node | Grid (length x width) | Pixels | Peak per task (median, max) | Bytes per pixel (max) |
|---|---|---|---|---|---|---|---|---|---|
| qsnaphuGalapagosSenA106 | topsStack 5 x 15 | snaphu | 17 | 78 | 48 | 2445 x 3171 | 7.75 M | 2.79, 2.79 GiB | 387 |
| qwhirlwindGalapagosSenA106 (same data) | topsStack 5 x 15 | whirlwind | 17 | 78 | 48 | 2445 x 3171 | 7.75 M | 0.81, 0.84 GiB | 116 |
| GalapagosSenA106 | topsStack 5 x 15 | whirlwind | 17 | 342 | 48 | 2445 x 3171 | 7.75 M | 0.81, 0.84 GiB | 116 |
| GalapagosSenD128 | topsStack 5 x 20 | whirlwind | 17 | 18 | 48 | 2444 x 2217 | 5.42 M | 0.55, 0.55 GiB | 109 |
| unittestGalapagosSenD128 | topsStack | whirlwind | | 15 | 24 | 403 x 974 | 0.39 M | 0.11, 0.11 GiB | 299 |
| qqBiggerdownloadMarunSenD108 | topsStack | snaphu | 4 | 99 | 24 | 1162 x 2833 | 3.29 M | 1.21, 1.21 GiB | 394 |
| qgChilesSenA120 | topsStack | snaphu | 1 | 10 | 24 | 749 x 4191 | 3.14 M | 1.15, 1.15 GiB | 395 |
| ChilesSenD142 | topsStack | snaphu | 4 | 1619 | 46 | 1382 x 1485 | 2.05 M | 0.77, 0.78 GiB | 406 |
| FortPeckSenA78 | topsStack | snaphu | 2 | 698 | 24 | 713 x 1620 | 1.16 M | 0.47, 0.47 GiB | 434 |
| qg1ChilesSenD142 | topsStack | snaphu | 4 | 860 | 48 | 921 x 990 | 0.91 M | 0.38, 0.38 GiB | 449 |
| GyaliSenA29 | topsStack | snaphu | 1 | 2134 | 48 | 428 x 1559 | 0.67 M | 0.29, 0.29 GiB | 470 |
| GrahamSenD13 (miaplpy_7-24_201506-202611) | MiaplPy | whirlwind | 3 | 581 | 42 | 1708 x 5657 | 9.66 M | max 0.93 GiB | 104 |
| GrahamSenA35 (miaplpy_7-24_201503-202611) | MiaplPy | snaphu | 2 | 790 | 48 | 1708 x 5042 | 8.61 M | 3.12, 3.12 GiB | 389 |
| TamboraSenA83 (miaplpy_201410_202605, 3 runs) | MiaplPy | snaphu | 4 | 39 to 423 | 48, 96 (`pvc`) | 1251 x 4646 | 5.81 M | 2.11, 2.11 GiB | 389 |
| TamboraSenA83 (miaplpy_7-24_202401-202605) | MiaplPy | whirlwind | 4 | 174 | 48 | | | 0.61, 0.63 GiB | |
| UlawunSenA67 (miaplpy_7-24_201504-202608) | MiaplPy | snaphu | 2 | 619 | 48 | 1313 x 4383 | 5.75 M | 2.09, 2.09 GiB | 389 |
| AlcedoSenA106 (miaplpy_7-24_201611-202610) | MiaplPy | snaphu | 2 | 823 | 48 | 796 x 3289 | 2.62 M | 0.98, 0.98 GiB | 401 |
| unittestGalapagosSenD128 (single_reference) | MiaplPy | whirlwind | | 6 | 48 | 500 x 1880 | 0.94 M | 0.16, 0.16 GiB | 186 |

Findings:

- **snaphu:** 0.03 GiB + 390 bytes per pixel (one tile), in topsStack and MiaplPy alike. Small grids reach 430 to 470 bytes per pixel because of the constant. MiaplPy also keeps its Python wrapper resident (0.37 GiB, not in the time log; see `memory_issues.md`).
- **whirlwind:** 0.07 GiB + 100 bytes per pixel, a quarter of snaphu for large grids. On the same Galapagos stack: 0.84 GiB against 2.79 GiB.
- Memory follows the grid in pixels, not the bursts. Bursts only predict it for fixed looks: about 165 MB per burst (snaphu) and 50 MB per burst (whirlwind) at 5 x 15 looks.
- The GrahamSenD13 whirlwind rerun skipped interferograms already unwrapped by snaphu (mean wall time 4 s), so only its maximum counts.
- At 48 tasks per node, whirlwind stays below 50 GiB per node for every grid here. snaphu reaches 150 GiB at 8.6 M pixels (GrahamSenA35, plus the wrapper).
- With whirlwind as the default (`topsStack.unwMethod`, `alos2Stack.unwMethod`, `miaplpy.unwrap.method`), the snaphu-based rows above overestimate. Suggested whirlwind rows (envelope x 1.3, at 4 x 16 to 5 x 20 looks): `unwrap` 500 MB + 50 MB per burst; `miaplpy_unwrap_ifgram` 1500 MB flat (largest grid 9.7 M pixels). snaphu needs the rows above.

## Memory ratio whirlwind / snaphu

**Inferred relationship: whirlwind needs 0.29 of the memory of snaphu** for grids of 5 Mpixel and more (median 112 against 387 bytes per pixel; 4 whirlwind and 21 snaphu runs; ALOS-2: 0.28). Per `looks` unit (35.8 M pixels): snaphu about 14 GB, whirlwind about 3.6 to 4 GB. For small grids the constants dominate and the ratio rises (0.4 to 0.6 below 1 Mpixel).

The whirlwind side rests on 5 Sentinel-1 runs (3 of them the same Galapagos stack) and 12 ALOS-2 runs. **Recheck around 2026-12-23**, when more whirlwind runs exist:

```
aggregate_resource_usage.py --sensor Sentinel1 --since 2026-12-02 --outdir tmp_memory --diff
```

Read the lines `- whirlwind: ...` and `whirlwind / snaphu memory ratio` under "Unwrapping by unwrapper" and the row `unwrap_whirlwind` under "Rows to change" in `tmp_memory/memory_Sentinel1_tables.md`. If the bytes per pixel hold (100 to 120), the rows `unwrap_whirlwind`, `alos2_unwrap_whirlwind` and `BYTES_PER_PIXEL_BY_UNWRAPPER` in `minsar/utils/unwrap_memory.py` stay.

## Rows in `job_defaults.cfg`

Applied 2026-12-02 from `memory_Sentinel1_tables.md` (line covering all runs x 1.3):

| Row | Grid | Runs | `c_memory s_memory` | Memory per task and tasks per node for 17 bursts, 15 x 5 looks (192 GB node) |
|---|---|---|---|---|
| `unpack_topo_reference`, `average_baseline`, `extract_burst_overlaps`, `overlap_geo2rdr`, `timeseries_misreg`, `extract_stack_valid_region` | `full` | 163 to 317 | 500 0 | 0.5 GB, cores |
| `unpack_secondary_slc` | `full` | 315 | 500 2 | 0.5 GB, 48 |
| `overlap_resample` | `full` | 175 | 800 0 | 0.8 GB, cores |
| `pairs_misreg` | `full` | 161 | 1000 0 | 1.0 GB, cores |
| `fullBurst_geo2rdr` | `full` | 280 | 1500 0 | 1.5 GB, cores |
| `fullBurst_resample` | `full` | 284 | 2000 0 | 2.0 GB, cores |
| `merge_reference_secondary_slc` | `full` | 279 | 1200 75 | 2.5 GB, 48 |
| `generate_burst_igram` | `full` | 164 | 2200 0 | 2.2 GB, 48 |
| `merge_burst_igram` | `full` | 161 | 500 330 | 6.1 GB, 28 |
| `filter_coherence` | `looks` | 160 | 1300 2600 | 1.9 GB, 48 |
| `unwrap_snaphu` | `looks` | 151 | 1100 17000 | 5.0 GB, 34 |
| `unwrap_whirlwind` | `looks` | 3 | 500 4700 | 1.6 GB, 48 |

- `merge_burst_igram` was the step that ran out of memory at 17 bursts and more (48 tasks x 4.5 GB); it now gets 28 tasks per node at 17 bursts and 19 at 26.
- `unwrap_whirlwind`: the 3 runs have nearly the same size, so the row is not from the fit: 100 bytes per pixel are 3.6 GB per `looks` unit, x 1.3 = 4700.
- `unwrap_icu`: no runs; memory row unchanged.
- **Walltime of the `looks` rows.** `s_walltime` is multiplied by the same units, so these were set again: `filter_coherence` `00:10:00 0` (largest task 1:17), `unwrap_snaphu` and `unwrap_icu` `00:15:00 01:40:00` (covers all runs x 2; 38 minutes at 0.227 units), `unwrap_whirlwind` `00:10:00 00:30:00` (largest task 1:58). All other walltimes are unchanged.
- MiaplPy rows are not applied to tasks per node (see `README_memory.md`) and are unchanged. The tables file suggests `miaplpy_load_data` `2700 1300` (r 0.98 with bursts) and, against the subset size, `miaplpy_unwrap_ifgram` (snaphu) `500 18000`, `miaplpy_generate_ifgram` `600 3900`, `miaplpy_concatenate_patches` `600 1700`, `miaplpy_load_ifgram` `500 810`.

Confidence: constants and flat steps rest on 300 stacks of 1 to 12 bursts; the slopes on the few stacks above 12 bursts, most of them Galapagos, one at 26 bursts.

## Update

1. `aggregate_resource_usage.py --sensor Sentinel1 --outdir $MINSAR_HOME/docs --diff`
2. Read "Rows to change" in `memory_Sentinel1_tables.md`, paste the accepted lines into `job_defaults.cfg`.
3. Update the table above and add a line below.

Update log:

- 2026-12-02: first calibration of the topsStack rows, 551 logs.

## Earlier suggestion against bursts (superseded)

From the earlier survey, against bursts only. The topsStack rows are superseded by the table above; the MiaplPy rows are still the reference for a later MiaplPy calibration.

| jobname | c_memory | s_memory | Note |
|---|---|---|---|
| `unpack_topo_reference` | 1000 | 10 | |
| `unpack_secondary_slc` | 1000 | 10 | |
| `average_baseline` | 1000 | 10 | |
| `extract_burst_overlaps` | 1000 | 10 | |
| `overlap_geo2rdr` | 1000 | 10 | |
| `overlap_resample` | 1000 | 0 | |
| `pairs_misreg` | 1000 | 10 | |
| `timeseries_misreg` | 1000 | 0 | |
| `fullBurst_geo2rdr` | 1500 | 0 | |
| `fullBurst_resample` | 2000 | 0 | |
| `extract_stack_valid_region` | 1000 | 10 | |
| `merge_reference_secondary_slc` | 1000 | 90 | |
| `generate_burst_igram` | 2500 | 0 | |
| `merge_burst_igram` | 1000 | 370 | `num_threads = 2` for 16 bursts and more; not expressible in the file today |
| `filter_coherence` | 2000 | 300 | unchanged: covers the single 4.1 GB run |
| `unwrap` | 2500 | 200 | snaphu; whirlwind 500 50 |
| `miaplpy_load_data` | 1000 | 1570 | |
| `miaplpy_phase_linking` | 1000 | 0 | |
| `miaplpy_concatenate_patches` | 1500 | 100 | |
| `miaplpy_generate_ifgram` | 2500 | 60 | |
| `miaplpy_unwrap_ifgram` | 8500 | 930 | snaphu; whirlwind 1500 0 |
| `miaplpy_load_ifgram` | 1000 | 50 | |
| `mintpy_ifgram_correction` | all | 0 | envelope 31000 |
| `miaplpy_invert_network` | all | 0 | envelope 35500 |
| `mintpy_timeseries_correction` | all | 0 | envelope 140000 |

Confidence:

- Constants and the flat steps: well supported for 1 to 12 bursts (336 stacks).
- Slopes: set by the 12 stacks above 12 bursts, and at 28 bursts by one stack.

## To do

- Pass the MiaplPy subset size and the number of interferograms to `job_submission.py` and scale the MiaplPy rows with them.
- More stacks above 12 bursts, outside Galapagos, and more whirlwind runs.
