# Walltime of Sentinel-1 runs

SLURM accounting analysis on Stampede3; the survey of the Jetstream logs is `walltime_Sentinel1.md`.

How long the jobs of each processing step run, as a function of the size of the stack, and the `c_walltime s_walltime` rows of `minsar/defaults/job_defaults.cfg` that would follow. Analysis of 2026-12-03; **nothing is applied yet**. The memory counterpart is `memory_Sentinel1.md`, the units are explained in `README_memory.md`.

## Basis

- **SLURM accounting** (`sacct`) on Stampede3, 2025-08-05 to 2026-12-03: 30195 step jobs (`run_NN_<step>_<k>`) of 319 Sentinel-1 projects; 29363 completed, 523 timed out. 85% ran on `skx-dev`, 11% `icx`, 3% `skx`, 1% `pvc`. It gives what `#SBATCH -t` has to cover: the elapsed time of the whole job, its time limit and its final state.
- **Size of the stack** from `memory_units.txt` of each project (bursts, looks): 1 to 26 bursts, median 2, 20 projects above 12 bursts.
- **MiaplPy and MintPy steps**: also the longest task per run from the `walltimes_memory.log` files (the data of `memory_Sentinel1.md`), for the 35 runs of 23 projects that still have the subset size.
- **EtnanewSenD124** (6 bursts, 16 x 4 looks, whirlwind, run 2026-12-02/03 with the memory-based job files) is included and marked in the plot.

Limits of the data:

- A project has one `memory_units.txt`. Jobs of an earlier run of the same project with other bursts or looks are counted with the current values.
- The unwrapper is not in the accounting. `unwrap` jobs before 2026-11-15 are taken as snaphu; later ones follow the project's log.
- Jobs that found their output present finish in seconds and are among the completed jobs. They pull the medians down, not the upper edge that the rows are fitted to.
- A timeout only says that the job needed more than its limit.

## Method

Per step, against the units of its grid (`full` = bursts, `looks` = bursts / looks):

- **r**: correlation of the job elapsed time with the bursts and with the grid units.
- **Suggested row**: slope from a least-squares line through the 95th percentile of each unit value (0 when that line does not rise or correlates below 0.5); constant so that 99% of the completed jobs are below the line; both x 1.5; constant rounded up to 5 minutes, at least 10 minutes.
- **Jobs over suggested**: completed jobs longer than the suggested row gives (they would have timed out and been rerun).

## topsStack

![topsStack walltime](images/walltime_Sentinel1_topsStack.png)

| Step | Grid | Jobs | Projects | Timeouts | Median | 99% | Max | r bursts | r grid | Used / requested (median) | Current `c_walltime s_walltime` | Suggested | Jobs over suggested |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `unpack_topo_reference` | `full` | 738 | 318 | 2 | 00:02:32 | 00:14:53 | 00:22:33 | 0.71 | 0.71 | 10% | 00:30:00 00:02:15 | 00:15:00 00:01:05 | 0 |
| `unpack_secondary_slc` | `full` | 1438 | 314 | 0 | 00:00:14 | 00:03:53 | 00:08:13 | 0.23 | 0.23 | 4% | 00:20:00 00:00:15 | 00:10:00 0 | 0 |
| `average_baseline` | `full` | 1297 | 313 | 28 | 00:00:13 | 00:03:44 | 00:03:59 | 0.23 | 0.23 | 10% | 00:20:00 00:00:15 | 00:10:00 0 | 0 |
| `extract_burst_overlaps` | `full` | 398 | 217 | 0 | 00:00:12 | 00:03:25 | 00:03:47 | 0.13 | 0.13 | 1% | 00:20:00 00:00:10 | 00:10:00 0 | 0 |
| `fullBurst_geo2rdr` | `full` | 1937 | 297 | 0 | 00:03:05 | 00:15:18 | 00:23:26 | 0.75 | 0.75 | 18% | 00:20:00 00:02:20 | 00:15:00 00:00:55 | 0 |
| `fullBurst_resample` | `full` | 1843 | 292 | 11 | 00:02:06 | 00:10:21 | 00:20:06 | 0.67 | 0.67 | 29% | 00:20:00 00:00:45 | 00:15:00 00:00:35 | 1 |
| `overlap_geo2rdr` | `full` | 925 | 217 | 0 | 00:00:34 | 00:05:26 | 00:07:13 | 0.65 | 0.65 | 24% | 00:20:00 00:00:30 | 00:10:00 0 | 0 |
| `overlap_resample` | `full` | 574 | 212 | 1 | 00:00:54 | 00:11:55 | 00:16:32 | 0.71 | 0.71 | 18% | 00:20:00 00:00:50 | 00:10:00 00:00:50 | 0 |
| `merge_reference_secondary_slc` | `full` | 1185 | 289 | 0 | 00:00:13 | 00:03:45 | 00:07:12 | 0.24 | 0.24 | 2% | 00:20:00 00:02:20 | 00:10:00 0 | 0 |
| `pairs_misreg` | `full` | 1126 | 211 | 0 | 00:00:59 | 00:10:38 | 00:27:28 | 0.74 | 0.74 | 19% | 00:20:00 00:01:05 | 00:10:00 00:01:10 | 0 |
| `timeseries_misreg` | `full` | 306 | 184 | 0 | 00:00:13 | 00:03:42 | 00:04:01 | 0.22 | 0.22 | 2% | 00:10:00 00:00:00 | 00:10:00 0 | 0 |
| `extract_stack_valid_region` | `full` | 560 | 292 | 0 | 00:01:12 | 00:15:36 | 00:24:40 | 0.42 | 0.42 | 6% | 00:12:00 00:01:00 | 00:25:00 0 | 0 |
| `generate_burst_igram` | `full` | 2259 | 182 | 10 | 00:00:54 | 00:09:00 | 00:16:09 | 0.54 | 0.54 | 7% | 00:06:30 00:01:10 | 00:10:00 00:00:45 | 0 |
| `merge_burst_igram` | `full` | 1690 | 181 | 0 | 00:00:29 | 00:06:03 | 00:11:18 | 0.55 | 0.55 | 5% | 00:20:00 00:01:05 | 00:10:00 0 | 2 |
| `filter_coherence` | `looks` | 1667 | 180 | 2 | 00:00:15 | 00:03:38 | 00:04:46 | 0.43 | 0.49 | 6% | 00:10:00 0 | 00:10:00 00:17:00 | 0 |
| `unwrap_snaphu` | `looks` | 1713 | 177 | 14 | 00:01:22 | 00:14:59 | 00:59:53 | 0.40 | 0.73 | 12% | 00:15:00 01:40:00 | 00:15:00 01:38:20 | 6 |
| `unwrap_whirlwind` | `looks` | 12 | 4 | 0 | 00:02:48 | 00:15:11 | 00:16:25 |  | 0.42 | 9% | 00:10:00 00:30:00 | 00:25:00 0 | 0 |

Findings:

- **The walltime is requested far too high.** The median job uses 7% of its limit. Over all topsStack jobs 7570 job hours were requested and 520 used; the suggested rows would have requested 4570.
- **Elapsed time follows the bursts for the steps that work burst by burst**: `fullBurst_geo2rdr` (r 0.75, about 37 s per burst at the 95% level), `pairs_misreg` (0.74), `unpack_topo_reference` (0.71), `overlap_resample` (0.71), `fullBurst_resample` (0.67), `overlap_geo2rdr` (0.65), `generate_burst_igram` (0.54).
- **`unwrap_snaphu` follows the looked grid, not the bursts** (r 0.73 against 0.40): about 100 minutes per `looks` unit. The row set on 2026-12-02 (`00:15:00 01:40:00`) is confirmed.
- **Flat steps**: `unpack_secondary_slc`, `average_baseline`, `extract_burst_overlaps`, `timeseries_misreg`, `merge_reference_secondary_slc`, `merge_burst_igram` and `filter_coherence` finish within 4 to 11 minutes at any size; 10 minutes covers 99%.
- **Slopes that are too steep today**: `merge_reference_secondary_slc` (2:20 per burst, measured flat), `fullBurst_geo2rdr` (2:20, measured 0:55 with the factor), `unpack_topo_reference` (2:15, measured 1:05), `merge_burst_igram` (1:05, measured flat).
- **One row is too short**: `extract_stack_valid_region` (`00:12:00 00:01:00`) is exceeded by single-task jobs of up to 25 minutes that do not follow the bursts (r 0.42).
- **Timeouts are not a topsStack problem**: 68 of 523. 64 of them had limits of 2 to 25 minutes, below what the rows give (`average_baseline` 28 timeouts at 2 to 3 minutes, `unwrap_snaphu` 14 at 11 to 24 minutes). Where these short limits came from is not established (rerun logic or an older formula); see the plan.
- **The number of nodes hardly matters** (r 0.04 to 0.49 with the elapsed time): the tasks of a job run in one wave, so a job takes as long as its slowest task. The memory-based tasks per node keep this.
- **Queues** differ little (median `fullBurst_geo2rdr`: `skx-dev` 3:02, `skx` 3:10, `icx` 3:57).
- **EtnanewSenD124**: all 16 jobs completed, each below the suggested row (`fullBurst_geo2rdr` 8:13 against 20:30, `generate_burst_igram` 4:38 against 14:30, `unwrap_whirlwind` 0:50). `unwrap_whirlwind` has 12 jobs of 4 projects; its suggested row is not reliable yet.

## MiaplPy and MintPy

![MiaplPy walltime](images/walltime_Sentinel1_miaplpy.png)

Longest task of a run (`walltimes_memory.log`), 35 runs:

| Step | Runs | Median | 95% | Max | r bursts | r subset | r interferograms | r subset x interferograms | Best predictor | Suggested: constant + per unit of the predictor |
|---|---|---|---|---|---|---|---|---|---|---|
| `miaplpy_load_data` | 35 | 00:02:00 | 00:16:42 | 00:17:35 | -0.21 | 0.28 | 0.84 | 0.59 | interferograms | 00:15:00 + 1.13 s |
| `miaplpy_phase_linking` | 35 | 00:03:02 | 01:00:53 | 01:12:54 | -0.35 | 0.03 | 0.96 | 0.43 | interferograms | 00:30:00 + 5.29 s |
| `miaplpy_concatenate_patches` | 34 | 00:00:23 | 00:02:40 | 00:03:24 | -0.10 | 0.90 | 0.40 | 0.98 | subset size x interferograms | 00:10:00 + 1.17 s |
| `miaplpy_generate_ifgram` | 35 | 00:00:13 | 00:00:36 | 00:00:40 | -0.29 | 0.72 | 0.41 | 0.78 | subset size (burst units) | 00:10:00 + 99.1 s |
| `miaplpy_unwrap_ifgram` | 35 | 00:01:37 | 00:23:45 | 00:47:03 | -0.10 | 0.75 | 0.24 | 0.82 | subset size (burst units) | 00:35:00 + 7.14e+03 s |
| `miaplpy_load_ifgram` | 32 | 00:01:05 | 00:13:21 | 00:17:28 | -0.26 | 0.51 | 0.73 | 0.79 | subset size x interferograms | 00:15:00 + 5.84 s |
| `mintpy_ifgram_correction` | 34 | 00:01:05 | 00:25:49 | 00:49:44 | -0.19 | 0.40 | 0.49 | 0.58 | subset size x interferograms | 00:55:00 + 9.36 s |
| `miaplpy_invert_network` | 34 | 00:02:07 | 00:56:51 | 01:53:44 | -0.20 | 0.62 | 0.58 | 0.85 | subset size x interferograms | 00:55:00 + 32.3 s |
| `mintpy_timeseries_correction` | 34 | 00:08:07 | 01:49:02 | 01:55:28 | -0.33 | 0.20 | 0.78 | 0.49 | interferograms | 01:10:00 + 7.24 s |

Job elapsed time from the accounting, against the bursts (all runs):

| Step | Grid | Jobs | Projects | Timeouts | Median | 99% | Max | r bursts | r grid | Used / requested (median) | Current `c_walltime s_walltime` | Suggested | Jobs over suggested |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `miaplpy_load_data` | `full` | 411 | 179 | 2 | 00:04:15 | 00:56:33 | 01:31:47 | 0.28 | 0.28 | 4% | 02:00:00 00:00:00 | 01:25:00 0 | 1 |
| `miaplpy_phase_linking` | `full` | 765 | 176 | 142 | 00:04:52 | 02:25:20 | 02:30:22 | -0.01 | -0.01 | 4% | 02:00:00 00:00:00 | 03:40:00 0 | 0 |
| `miaplpy_concatenate_patches` | `full` | 372 | 174 | 0 | 00:00:34 | 00:08:23 | 00:14:44 | 0.34 | 0.34 | 1% | 01:30:00 00:00:00 | 00:15:00 0 | 0 |
| `miaplpy_generate_ifgram` | `full` | 2017 | 174 | 0 | 00:00:14 | 00:03:56 | 00:06:59 | 0.02 | 0.02 | 1% | 00:30:00 00:00:00 | 00:10:00 0 | 0 |
| `miaplpy_unwrap_ifgram` | `full` | 1747 | 173 | 55 | 00:03:44 | 01:36:47 | 07:06:19 | 0.38 | 0.38 | 3% | 02:00:00 00:00:00 | 02:30:00 0 | 3 |
| `miaplpy_load_ifgram` | `full` | 370 | 173 | 28 | 00:02:39 | 00:41:14 | 01:50:56 | 0.23 | 0.23 | 3% | 02:00:00 00:00:00 | 01:05:00 0 | 2 |
| `mintpy_ifgram_correction` | `full` | 367 | 170 | 25 | 00:05:11 | 01:17:09 | 01:56:44 | 0.12 | 0.12 | 4% | 02:00:00 00:00:00 | 02:00:00 0 | 0 |
| `miaplpy_invert_network` | `full` | 383 | 168 | 25 | 00:04:45 | 02:07:51 | 03:24:42 | 0.17 | 0.17 | 4% | 02:00:00 0 | 03:15:00 0 | 1 |
| `mintpy_timeseries_correction` | `full` | 394 | 168 | 118 | 00:21:20 | 02:44:56 | 03:59:11 | 0.05 | 0.05 | 17% | 02:00:00 0 | 04:10:00 0 | 0 |

Findings:

- **The bursts do not predict these steps** (r -0.35 to 0.38). They work on the subset, and their time follows the number of interferograms and the subset size.
- **`miaplpy_phase_linking`** follows the number of interferograms (r 0.96): about 3.5 s per interferogram, 73 minutes at 860. `mintpy_timeseries_correction` (r 0.78) and `miaplpy_load_data` (0.84) likewise.
- **`miaplpy_invert_network`, `miaplpy_concatenate_patches`, `miaplpy_load_ifgram`** follow subset size x interferograms (r 0.79 to 0.98); **`miaplpy_unwrap_ifgram`** the subset size (0.75, snaphu).
- **455 of the 523 timeouts are here**, 339 of them at a limit of 2 hours or more: `miaplpy_phase_linking` 142, `mintpy_timeseries_correction` 118, `save_hdfeos5_radar` 58, `miaplpy_unwrap_ifgram` 55. The rows ask for a flat 02:00:00, which is also the maximum of `skx-dev`; large runs need 2.5 to 4 hours (99% level) and can only finish in another queue.
- The suggested constants of the first table are loose (35 runs, x 1.5 on the 99% level). They show the form of the dependence, not final numbers.

## Next

The implementation plan is not in the repository. In short: record the job elapsed time and limit in `walltimes_memory.log`, let `aggregate_resource_usage.py` produce these tables, apply the topsStack rows, and give the MiaplPy and MintPy rows the number of interferograms and the subset size as units, with the queue chosen from the predicted walltime.
