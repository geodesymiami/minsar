# Memory of Sentinel-1 runs

Peak memory per processing step against the number of Sentinel-1 bursts, from the `walltimes_memory.log` files in `*/mintpy*/pic/` and `*/miaplpy*/network*/pic/` under `$SCRATCHDIR` on Jetstream (2 December 2026). Kept to derive `c_memory` and `s_memory` in `minsar/defaults/job_defaults.cfg`. Out-of-memory cases are in `memory_issues.md`.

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
- **`merge_burst_igram` is short of memory per node for 17 bursts and more.** It runs 48 tasks per node (`num_threads = 1`). At 17 to 20 bursts each task peaks at 4.5 to 4.9 GB, 217 to 237 GB per node against 192 GB. `s_memory` does not help: `launcher_multiTask_multiNode` ignores memory and sets tasks per node from `num_threads` only (see `memory_issues.md`). No failure is recorded, but failed tasks would not be in these logs.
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

## Suggested `job_defaults.cfg` rows

Not applied. Taken from the envelope except where noted.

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
- With `launcher_multiTask_multiNode` the values document the need; only `num_threads` takes effect.

## To do

- Set tasks per node from memory in `split_multi_node_jobs`, so that `merge_burst_igram` gets fewer tasks per node for large stacks.
- Pass the MiaplPy subset size and the number of interferograms to `job_submission.py` and scale the MiaplPy rows with them.
- More stacks above 12 bursts, outside Galapagos.
- Separate the interferogram steps by looks.
- Record tasks that ran out of memory.
