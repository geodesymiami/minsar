# Walltime of Sentinel-1 runs

Findings on the walltime of the topsStack and MiaplPy steps, and the `c_walltime`, `s_walltime` values for `minsar/defaults/job_defaults.cfg` derived from them. Memory is in `memory_Sentinel1.md`, the method in `README_memory.md`, walltime failures in `memory_issues.md`.

## Basis

- **Survey on Jetstream:** 434 `walltimes_memory.log` files of 262 Sentinel-1 datasets under `$SCRATCHDIR` (2 December 2026), runs on Stampede3, nearly all `skx-dev` (48 cores, 2 h limit). 348 topsStack runs of 1 to 28 bursts, about 290 MiaplPy runs of 1 to 12 bursts. Only 12 stacks have more than 12 bursts.
- **`memory_Sentinel1_tables.md`** (generated on Stampede3 from 551 logs): the column "Suggested c_walltime s_walltime" is a line covering the largest task of every run, x 2. The topsStack values below are taken from it and checked against the survey.
- The unwrap runs of the survey are nearly all snaphu and are shown as `unwrap_snaphu`.

## How the walltime of a job is set

`walltime = c_walltime + num_memory_units * s_walltime`, times `WALLTIME_FACTOR` of the queue (`queues.cfg`). `num_memory_units` is the grid of the row (`memory_grid`) in Sentinel-1 burst sizes:

| Grid | Units | Rows |
|---|---|---|
| `full` | bursts | all topsStack rows up to `merge_burst_igram` |
| `looks` | bursts / (range looks x azimuth looks) | `filter_coherence`, `unwrap_snaphu`, `unwrap_whirlwind`, `unwrap_icu` |

- `s_walltime` is therefore **time per burst** for `full` rows and **time per `looks` unit** for `looks` rows (17 bursts at 15 x 5 looks are 0.227 units).
- MiaplPy job files get the bursts of the stack as units, whatever the `memory_grid` of the row (see "Not covered" in `README_memory.md`).
- `seconds_factor` and `num_data` multiply only the `s_walltime` term. `num_data` is 1 in every caller, and `seconds_factor = 2.2` of `miaplpy_phase_linking` has no effect because its `s_walltime` is 0.

## Quantities

- **Job walltime** is estimated from the per-task times of the log: the longest task (`MaxWall`) when all tasks fit into the launcher slots (`LAUNCHER_PPN x LAUNCHER_NHOSTS`), otherwise `max(MaxWall, MeanWall x rounds)` with `rounds = ceil(tasks / slots)`. It excludes job start-up and is not a measured job duration.
- **Runs in 2 rounds:** share of the runs with more tasks than slots. No run needed more than 2 rounds (MiaplPy phase linking: 3).
- **r** is the correlation of the job walltime with the units of the row. **Typical relation** is the least-squares line, given where r is 0.7 or more.
- Only tasks that wrote a `time_log` are in the logs. Tasks killed at the walltime limit are missing, so the maxima are lower bounds.
- Job walltime also depends on the tasks per node. Since 2026-12-02 tasks per node are limited by memory, which adds nodes, not rounds, as long as the queue allows the nodes.

## topsStack

![topsStack walltime](images/walltime_Sentinel1_topsStack_vs_units.png)

Job walltime, current values of `job_defaults.cfg`:

| Row | Grid | Runs | Median | 95% | Max | Largest task | Runs in 2 rounds | r | Typical relation | Current `c_walltime s_walltime` | Max / current |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `unpack_topo_reference` | `full` | 344 | 00:02:06 | 00:08:53 | 00:24:52 | 00:24:52 | 0% | 0.75 | 47 s + 35 s per burst | 00:30:00 00:02:15 | 0.40 |
| `unpack_secondary_slc` | `full` | 347 | 00:00:03 | 00:02:48 | 00:03:39 | 00:03:39 | 35% | 0.24 | none | 00:20:00 00:00:15 | 0.17 |
| `average_baseline` | `full` | 347 | 00:00:02 | 00:00:04 | 00:00:37 | 00:00:37 | 35% | 0.17 | none | 00:20:00 00:00:15 | 0.03 |
| `extract_burst_overlaps` | `full` | 211 | 00:00:02 | 00:00:04 | 00:00:09 | 00:00:09 | 0% | 0.78 | 2 s + 0 s per burst | 00:20:00 00:00:10 | 0.01 |
| `overlap_geo2rdr` | `full` | 214 | 00:00:12 | 00:01:53 | 00:07:09 | 00:07:09 | 40% | 0.78 | 0 s + 8 s per burst | 00:20:00 00:00:30 | 0.29 |
| `overlap_resample` | `full` | 214 | 00:00:26 | 00:03:25 | 00:15:24 | 00:11:31 | 51% | 0.81 | 0 s + 19 s per burst | 00:20:00 00:00:50 | 0.42 |
| `pairs_misreg` | `full` | 214 | 00:00:46 | 00:05:46 | 00:16:30 | 00:16:30 | 31% | 0.84 | 0 s + 26 s per burst | 00:20:00 00:01:05 | 0.46 |
| `timeseries_misreg` | `full` | 214 | 00:00:03 | 00:00:08 | 00:00:13 | 00:00:13 | 0% | -0.15 | none | 00:10:00 00:00:00 | 0.02 |
| `fullBurst_geo2rdr` | `full` | 348 | 00:02:18 | 00:10:19 | 00:18:24 | 00:13:12 | 28% | 0.90 | 47 s + 40 s per burst | 00:20:00 00:02:20 | 0.28 |
| `fullBurst_resample` | `full` | 347 | 00:01:10 | 00:06:09 | 00:15:06 | 00:12:05 | 28% | 0.81 | 26 s + 24 s per burst | 00:20:00 00:00:45 | 0.43 |
| `extract_stack_valid_region` | `full` | 211 | 00:00:55 | 00:07:24 | 00:17:15 | 00:17:15 | 0% | 0.30 | none | 00:12:00 00:01:00 | 0.78 |
| `merge_reference_secondary_slc` | `full` | 349 | 00:00:05 | 00:00:24 | 00:00:52 | 00:00:52 | 35% | 0.90 | 0 s + 2 s per burst | 00:20:00 00:02:20 | 0.02 |
| `generate_burst_igram` | `full` | 202 | 00:00:59 | 00:07:07 | 00:10:27 | 00:10:27 | 19% | 0.71 | 9 s + 19 s per burst | 00:06:30 00:01:10 | 0.70 |
| `merge_burst_igram` | `full` | 202 | 00:00:27 | 00:03:21 | 00:07:09 | 00:07:09 | 19% | 0.60 | none | 00:20:00 00:01:05 | 0.26 |
| `filter_coherence` | `looks` | 192 | 00:00:06 | 00:00:24 | 00:03:28 | 00:03:28 | 20% | 0.33 | none | 00:10:00 0 | 0.35 |
| `unwrap_snaphu` | `looks` | 193 | 00:01:26 | 00:09:30 | 00:27:39 | 00:27:39 | 19% | 0.84 | 0 s + 2971 s per `looks` unit | 00:15:00 01:40:00 | 0.47 |

Findings:

- No topsStack step exceeded its current walltime. The median run uses 0 to 9% of it, the worst run 78% (`extract_stack_valid_region`) and 70% (`generate_burst_igram`).
- **Walltime grows with bursts** (r 0.75 to 0.90) for `unpack_topo_reference`, the geo2rdr, resample and misreg steps, and `merge_reference_secondary_slc`. The largest rates: `fullBurst_geo2rdr` 40 s, `unpack_topo_reference` 35 s, `pairs_misreg` 27 s, `fullBurst_resample` 24 s per burst.
- **Walltime does not depend on bursts** for `unpack_secondary_slc`, `average_baseline`, `timeseries_misreg` and `extract_stack_valid_region`.
- `unwrap_snaphu` follows the looked grid (r 0.84 with `looks` units, about 50 minutes per unit) better than the bursts (r 0.71).
- The current constants are too high: 20 minutes where 10 to 15 are enough. The current slopes of `fullBurst_geo2rdr` (2 min 20 s) and `merge_reference_secondary_slc` (2 min 20 s; the longest run took 52 s) are 2 to 30 times too high.
- A second round adds little: the longest estimated job is 1.0 to 1.4 times the longest task.

## MiaplPy

![MiaplPy walltime](images/walltime_Sentinel1_miaplpy_vs_bursts.png)

| Row | Runs | Median | 95% | Max | Runs over 2 h | Runs in 2 or 3 rounds | r with bursts | Current `c_walltime s_walltime` |
|---|---|---|---|---|---|---|---|---|
| `miaplpy_load_data` | 289 | 00:04:46 | 00:23:45 | 01:32:05 | 0 | 0% | 0.41 | 02:00:00 0 |
| `miaplpy_phase_linking` | 289 | 00:18:42 | 01:34:00 | 02:28:35 | 4 | 46% | -0.08 | 02:00:00 0 |
| `miaplpy_concatenate_patches` | 288 | 00:00:24 | 00:02:35 | 00:11:18 | 0 | 0% | 0.34 | 01:30:00 0 |
| `miaplpy_generate_ifgram` | 289 | 00:00:09 | 00:00:34 | 00:04:20 | 0 | 40% | 0.16 | 00:30:00 0 |
| `miaplpy_unwrap_ifgram` | 292 | 00:03:06 | 00:57:36 | 01:53:08 | 0 | 40% | 0.44 | 02:00:00 0 |
| `miaplpy_load_ifgram` | 298 | 00:02:47 | 00:23:15 | 01:09:56 | 0 | 0% | 0.25 | 02:00:00 0 |
| `mintpy_ifgram_correction` | 298 | 00:05:20 | 00:47:46 | 01:29:35 | 0 | 0% | 0.13 | 02:00:00 0 |
| `miaplpy_invert_network` | 298 | 00:05:50 | 01:19:23 | 04:28:10 | 4 | 0% | 0.22 | 02:00:00 0 |
| `mintpy_timeseries_correction` | 299 | 00:24:47 | 01:51:59 | 03:58:11 | 7 | 0% | 0.07 | 02:00:00 0 |

Findings:

- **The bursts of the stack do not predict MiaplPy walltime** (r below 0.5 for every step). Since bursts are the units MiaplPy job files get, no `s_walltime` can be set for them today.
- Three steps exceeded the current 2 h: `miaplpy_phase_linking` in 4 runs (up to 2 h 29 min), `miaplpy_invert_network` in 4 (up to 4 h 28 min), `mintpy_timeseries_correction` in 7 (up to 3 h 58 min). These runs finished after a rerun on another queue.
- `miaplpy_concatenate_patches` and `miaplpy_generate_ifgram` use at most 13% and 14% of their walltime.

What does predict them is the subset size (`miaplpy burst units` in the logs: subset samples / samples of one burst; 0.001 to 1.0, median 0.06) and the number of interferograms (6 to 1239, median 410):

![MiaplPy walltime vs subset size](images/walltime_Sentinel1_miaplpy_vs_subset_size.png)

![MiaplPy walltime vs interferograms](images/walltime_Sentinel1_miaplpy_vs_interferograms.png)

| Row | Predictor | r | Line covering all runs |
|---|---|---|---|
| `miaplpy_unwrap_ifgram` (snaphu) | subset size | 0.87 | 6 min + 4 h per subset unit |
| `miaplpy_phase_linking` | interferograms | 0.82 | 63 min + 4.9 s per interferogram |
| `miaplpy_load_ifgram` | subset size x interferograms | 0.82 | 2 min + 26 s per unit |
| `mintpy_ifgram_correction` | subset size x interferograms | 0.76 | 33 min + 33 s per unit |
| `miaplpy_invert_network` | subset size x interferograms | 0.71 | 13 min + 64 s per unit |
| `miaplpy_load_data` | subset size x interferograms | 0.69 | 17 min + 33 s per unit |
| `mintpy_timeseries_correction` | subset size x interferograms | 0.49 | none: flat 4 h covers all |

- `miaplpy_phase_linking` runs one patch per node. Its time per patch follows the number of interferograms (dates); the number of patches follows the subset size and adds rounds when there are more patches than nodes.
- The tables file gives, against the subset size, `miaplpy_unwrap_ifgram` (snaphu) `00:50:00 03:04:05`, `miaplpy_concatenate_patches` `00:10:00 00:14:55`, `miaplpy_generate_ifgram` `00:10:00 00:02:30`. Its `miaplpy_load_ifgram` `00:35:00 0` is below the largest task it lists (1 h 51 min) and needs a check before use.

## Suggested `c_walltime`, `s_walltime`

Applied 2026-12-05 (the `looks` rows on 2026-12-02); the MiaplPy rows not listed stay at 02:00:00.

topsStack, from the tables file (line covering the largest task of all runs x 2). Every job walltime of the survey stays below 66% of these:

| Row | Grid | `c_walltime` | `s_walltime` | Walltime at 2, 10, 26 bursts (16 x 4 looks) | Largest run / suggested | Note |
|---|---|---|---|---|---|---|
| `unpack_topo_reference` | `full` | 00:30:00 | 00:01:15 | 00:32, 00:42, 01:02 | 0.52 |  |
| `unpack_secondary_slc` | `full` | 00:10:00 | 0 | 00:10, 00:10, 00:10 | 0.36 |  |
| `average_baseline` | `full` | 00:10:00 | 0 | 00:10, 00:10, 00:10 | 0.06 |  |
| `extract_burst_overlaps` | `full` | 00:10:00 | 00:00:05 | 00:10, 00:10, 00:12 | 0.01 |  |
| `overlap_geo2rdr` | `full` | 00:15:00 | 00:00:15 | 00:15, 00:17, 00:21 | 0.41 |  |
| `overlap_resample` | `full` | 00:10:00 | 00:00:40 | 00:11, 00:16, 00:27 | 0.66 | tables file gives `00:00:25`, which the 20-burst run fills to 84% |
| `pairs_misreg` | `full` | 00:20:00 | 00:00:40 | 00:21, 00:26, 00:37 | 0.51 |  |
| `timeseries_misreg` | `full` | 00:10:00 | 0 | 00:10, 00:10, 00:10 | 0.02 |  |
| `fullBurst_geo2rdr` | `full` | 00:10:00 | 00:01:15 | 00:12, 00:22, 00:42 | 0.53 |  |
| `fullBurst_resample` | `full` | 00:15:00 | 00:00:40 | 00:16, 00:21, 00:32 | 0.53 |  |
| `extract_stack_valid_region` | `full` | 00:35:00 | 0 | 00:35, 00:35, 00:35 | 0.49 | no dependence on bursts |
| `merge_reference_secondary_slc` | `full` | 00:10:00 | 00:00:05 | 00:10, 00:10, 00:12 | 0.07 |  |
| `generate_burst_igram` | `full` | 00:25:00 | 0 | 00:25, 00:25, 00:25 | 0.42 | no dependence on bursts in the tables file (r 0.71 here) |
| `merge_burst_igram` | `full` | 00:15:00 | 0 | 00:15, 00:15, 00:15 | 0.48 |  |
| `filter_coherence` | `looks` | 00:10:00 | 0 | 00:10, 00:10, 00:10 | 0.35 | as applied 2026-12-02 |
| `unwrap_snaphu` | `looks` | 00:15:00 | 01:40:00 | 00:18, 00:30, 00:55 | 0.47 | as applied 2026-12-02; also `unwrap_icu` |

- `unwrap_whirlwind` stays at `00:10:00 00:30:00` (3 runs, largest task 1 min 58 s).
- 26 bursts are the largest stack of the tables file; the survey has one of 28.

MiaplPy, constants only:

| Row | `c_walltime` | `s_walltime` | Note |
|---|---|---|---|
| `miaplpy_load_data` | 02:00:00 | 0 | unchanged; largest run 1 h 32 min |
| `miaplpy_phase_linking` | 02:00:00 | 0 | unchanged; `switch_queue = yes` for the 4 runs above 2 h |
| `miaplpy_concatenate_patches` | 00:20:00 | 0 | largest run 11 min |
| `miaplpy_generate_ifgram` | 00:10:00 | 0 | largest run 4 min |
| `miaplpy_unwrap_ifgram` | 02:00:00 | 0 | unchanged; largest run 1 h 53 min (snaphu) |
| `miaplpy_load_ifgram` | 02:00:00 | 0 | unchanged; largest run 1 h 10 min |
| `mintpy_ifgram_correction` | 02:00:00 | 0 | unchanged; largest run 1 h 30 min |
| `miaplpy_invert_network` | 02:00:00 | 0 | unchanged; rerun on the long queue covers the 4 long runs |
| `mintpy_timeseries_correction` | 02:00:00 | 0 | unchanged; rerun on the long queue covers the 7 long runs |

The long MiaplPy steps stay at 2 h because that is the `skx-dev` limit. Covering every run from the start needs 2 h 30 min, 4 h 30 min and 4 h, which rules out `skx-dev`.

Confidence:

- Constants: well supported for 1 to 12 bursts (336 stacks).
- Slopes: set by the 12 stacks above 12 bursts, most of them Galapagos, one at 28 bursts.
- Walltimes are for Stampede3 `skx-dev`.

## Update

1. `aggregate_resource_usage.py --sensor Sentinel1 --outdir $MINSAR_HOME/docs --diff`
2. Read the column "Suggested c_walltime s_walltime" of the "Steps" table in `memory_Sentinel1_tables.md`; walltimes are changed by hand in `job_defaults.cfg`.
3. Update the tables above and add a line below.

Update log:

- 2026-12-03: first survey; nothing applied.
- 2026-12-05: topsStack rows and `miaplpy_concatenate_patches`, `miaplpy_generate_ifgram` applied as in the table above.

## To do

- Give MiaplPy job files the subset size and the number of interferograms (`num_memory_units`, `num_data`), then set `s_walltime` for the MiaplPy rows from the lines above.
- Record tasks that hit the walltime limit.
- More stacks above 12 bursts, outside Galapagos, and more whirlwind runs.
