# Memory issues

Out-of-memory cases, kept to eventually compute per-task memory from data size and from it the number of tasks per node (candidate unit: 0.1 GB or one Sentinel-1 burst).

## alos2Stack

Stampede3 skx-dev: 48 cores and 191 GB per node. All steps except `resample_common_grid` have `c_memory = 4000` MB in `job_defaults.cfg`.

| Dataset | Dates | Swaths | SLC in per date | Step 4 `resample_common_grid`: tasks, nodes, tasks per node | Peak per task (step 4) | Memory needed per node | Result |
|---|---|---|---|---|---|---|---|
| CameroonAlos2D89 | 88 | 1 | 5.4 GB | 88, 2, 44 | 5.5 GB median, 5.7 max | 242 GB | 26 of 88 tasks exit 1 (`MemoryError`, numpy import, GDAL) |
| CameroonAlos2D89 (rerun, `num_threads = 2`) | 88 | 1 | | 88, 4, 22 | 10.5 GB median, 13.8 max (6.3 min) | 230 GB or more | 24 of 88 tasks: GDAL `cannot allocate`, then `resamp_slc.f90` `Error allocating 7457257728 bytes`; caught by `check_job_outputs.py` (` Error`) |
| q20TamboraAlos2D26 | 18 | 1 | 5.2 GB | 18, 1, 18 | 9.8 GB median, 10.3 max | 176 GB or more | all exit 0, but 16 tasks logged GDAL `cannot allocate`; output suspect |

Peak memory of other steps (Cameroon / Tambora D26): step 2 `estimate_slc_offset` 3.1 / 2.6 GB, step 3 `estimate_swath_frame_offset` 0.07 / 0.1 GB, step 5 `mosaic_rdr2geo` not run / 0.4 GB, step 6 `geo2rdr` not run / 1.2 GB. Steps 7 to 16 not measured. Peaks from tasks that were short of memory are lower bounds.

Findings:

- Only step 4 runs out of memory.
- The Cameroon peaks from the first run (5.5 GB median) were lower bounds: with 22 tasks per node the same dataset peaks at 10.5 GB median, 13.8 GB max.
- Peak memory is not simply proportional to the input SLC: 1.0 x the input for Cameroon but 1.6 to 2.0 x for Tambora D26, with similar input size and the same looks (1 range, 14 azimuth). The cause is not yet known. More cases are needed.
- Raw data size in `SLC/` is useless as a predictor (it holds all swaths and polarizations).
- Tambora D26 ran with `num_threads = 2` (24 tasks per node), which does not help because 18 tasks are fewer than 24: all 18 run at once on one node. It needs at most 12 tasks per node (`num_threads = 4`).

## topsStack

Stampede3 skx-dev: 48 cores and 191 GB per node. Only step 14 `merge_burst_igram` has run out of memory. Its row in `job_defaults.cfg` is `c_memory = 2000`, `s_memory = 334`, `num_threads = 1`.

| Dataset | Bursts | Swaths | Merged full-res size | Looks (rg, az) | Step 14: tasks, nodes, tasks per node | Peak per task (median, max) | Memory needed per node | Result |
|---|---|---|---|---|---|---|---|---|
| GalapagosSenD128 (SLC download, 2026-11-27) | 28 | 3 | 67395 x 15844 | 20, 5 | 66, 2, 48 | 7.0 GB on the node that survived | 337 GB | 48 of 66 tasks `signal 11` (all 48 on the first node; the 18 on the second node finished) |
| qbad_GalapagosSenD128 (2026-03-30) | 18 | 2 | 44353 x 13565 | 20, 5 | 1550, 9, 93 | 4.4 GB max | 407 GB | 1527 of 1550 tasks `signal 11` |
| qxGalapagosSenA106 | 17 | 2 | 47565 x 12229 | 15, 5 | 94, 2, 48 | 4.5, 4.5 GB | 217 GB | 47 of 94 tasks `signal 11` |
| qxxGalapagosSenA106 (same setup) | 17 | 2 | 47565 x 12229 | 15, 5 | 94, 2, 48 | 4.5, 4.5 GB | 217 GB | OK |
| qSLCGalapagosSenD128 | 20 | 2 | 44354 x 15374 | 20, 5 | 154, 2, 48 | 4.9, 4.9 GB | 237 GB | OK |
| good_GalapagosSenD128 (burst download) | 17 | 2 | 44409 x 12221 | 20, 5 | 1322, 14, 48 | 4.2, 4.2 GB | 200 GB | OK (at the limit) |
| GalapagosSenA106 | 17 | 2 | 47565 x 12229 | 15, 5 | 34, 1, 34 | 4.6, 4.6 GB | 155 GB | OK |
| iMissingBurstsSLCsGalapagosSenD128 | 28 | 3 | 67396 x 15849 | 16, 4 | 18, 1, 18 | 7.1, 7.1 GB | 127 GB | OK |
| MaunaLoaSenA124 | 26 | 3 | 67565 x 13106 | 15, 4 | 46, 1, 16 | 6.6, 6.6 GB | 106 GB | OK |
| NorthChilesSenA120 (q) | 14 | 2 | 44392 x 10419 | 16, 4 | 669, 9, 48 | 3.5, 3.5 GB | 167 GB | OK |
| KraflaSenD111 | 12 | 2 | 47337 x 8695 | 16, 4 | 466, 5, 48 | 3.2, 3.2 GB | 155 GB | OK |
| HawaiiSenA124 | 7 | 2 | 47721 x 5523 | 24, 6 | 1370, 15, 48 | 1.9, 1.9 GB | 91 GB | OK |
| ChilesBigSenD142 | 4 | 1 | 23771 x 5532 | 240, 60 | 3107, 1, 48 | 1.1, 1.1 GB | 52 GB | OK |
| BigBulusanSenA69 | 2 | 1 | 23668 x 2848 | 16, 4 | 246, 3, 48 | 0.57, 0.57 GB | 27 GB | OK |

Peak memory of the other steps in GalapagosSenD128 (28 bursts): step 9 `fullBurst_geo2rdr` 0.9 GB, step 10 `fullBurst_resample` 1.1 GB, step 12 `merge_reference_secondary_slc` 1.6 GB, step 13 `generate_burst_igram` 1.5 GB, step 15 `filter_coherence` 0.7 GB. Step 16 `unwrap` not measured.

Findings:

- Step 14 peak memory is about 250 MB per burst (245 to 270 for 6 or more bursts, up to 330 for 1 or 2 bursts; about 100 datasets), independent of looks and with almost no spread between tasks.
- Tasks per 191 GB node = `191000 / (250 * bursts)`: 27 for 28 bursts, 44 for 17 bursts. With 48 tasks per node the limit is about 15 bursts. Above it the outcome is a matter of luck, because not all tasks peak at once: of two identical 17-burst runs one failed (qxGalapagosSenA106) and one passed, and a 20-burst run passed.
- The `job_defaults.cfg` estimate (2000 + 334 per burst = 11.4 GB for 28 bursts) is on the safe side for step 14, but it is ignored (see below).
- The estimates for the other steps are far too high: 22.8 GB for step 12 and 24.1 GB for step 13 at 28 bursts, against 1.6 and 1.5 GB measured. Enforcing them unchanged would cut these steps to 8 tasks per node.
- Burst download keeps the stack small (17 bursts, IW1 and IW2). SLC download with the bounding box derived from `mintpy.subset.lalo` (longitude widened by 3 degrees) processed all three swaths (28 bursts).
- A failed task wrote `fine.int` but not `fine.int.xml`, the task and the SLURM job ended with exit 0, and the error only showed in step 15 (`FileNotFoundError: ...fine.int.xml`).

## MiaplPy step 5 `unwrap_ifgram`

Stampede3 skx-dev: 48 cores and 191 GB per node. snaphu (`miaplpy.unwrap.method = auto`), one tile (`--num_tiles 1`, `snaphu.tileNumPixels = 10000000000`). `LAUNCHER_PPN` is set by `resize_miaplpy_unwrap_jobfiles.py` (run after step 1), not by `job_defaults.cfg`: per task `LENGTH * WIDTH * 420` bytes (`minsar/utils/unwrap_memory.py`), `PPN = floor(192000 MB / per task) - 2`. Each task is `unwrap_ifgram.py` (Python) with a `snaphu` child; both stay resident.

| Dataset | Unwrapper | Grid (length x width) | Pixels | Tasks, nodes, tasks per node | Peak unwrapper (median, max) | Python wrapper | Peak per task | Memory needed per node | Result |
|---|---|---|---|---|---|---|---|---|---|
| GrahamSenD13 (miaplpy_7-24_201506-202611, delaunay_4, 2026-12-01) | snaphu, 1 tile, MCF | 1708 x 5657 | 9.66 M | 581, 13, 47 | 3.50, 3.50 GiB | 0.37 GiB | 3.88 GiB | 182 GiB (196 GB) | 24 of 581 tasks: snaphu `Out of memory` after 4 s; caught by `check_job_outputs.py` |

Findings:

- snaphu peaks at 389 bytes per pixel (one tile), with no spread between tasks. With the Python wrapper a task needs 431 bytes per pixel.
- The 420 B/pixel model left out the wrapper: it gave 3870 MiB per task and 47 tasks per node. 47 x 3.88 GiB is more than the node has. Failed tasks die at startup (Python RSS only, 0.37 GiB), so they are the ones that started when the node was already full.
- `/usr/bin/time` reports the larger of Python and snaphu, not their sum: `Maximum resident set size` in the `*.time_log` is the snaphu peak.
- `resize_miaplpy_unwrap_jobfiles.py` now adds 400 MiB per task: 4270 MiB, 42 tasks per node, 163 GiB (175 GB) for GrahamSenD13.
- The task exits 0 and SLURM says `COMPLETED`; only `Out of memory` in the task `.o` file shows the failure.

## How memory is set today

- `job_submission.py`: `task_memory = c_memory + num_memory_units * s_memory`. For alosStack `num_memory_units` is a fixed 8 and `s_memory = 0`.
- **With** `launcher_multiTask_multiNode` **(default) this memory is ignored.** `split_multi_node_jobs` uses only `num_threads`: `LAUNCHER_PPN = cores_per_node // num_threads`, `nodes = ceil(tasks * num_threads / cores_per_node)`. The only lever in `job_defaults.cfg` is `num_threads`, which also sets `OMP_NUM_THREADS`.
- The `multiTask_singleNode` schemes do use `max_memory_per_node / task_memory`.
- Current `resample_common_grid` row: `c_memory = 14000`, `num_threads = 4`: 12 tasks per node, 166 GB at the 13.8 GB Cameroon peak. `num_threads = 2` (24 tasks per node) failed for Cameroon. `c_memory` documents the per-task need; only `num_threads` takes effect.

## Out-of-memory signatures

- Python `MemoryError`, or numpy `failed to map segment from shared object`: task exits 1.
- GDAL `ERROR 2: ...gdalrasterblock.cpp, 1102: cannot allocate N bytes` and `GetBlockRef failed`: **task exits 0**, SLURM says `COMPLETED`, output blocks are missing. Printing stops after 1000 messages.
- topsStack `mergeBursts.py`: `Command terminated by signal 11` in the `*.time_log`, **exit status 0**, SLURM says `COMPLETED`. Nothing in the `.e` file.
- `check_job_outputs.py` does not detect the GDAL signature (plain `ERROR` is not in `error_strings`) and does not read the `*.time_log` files.

## To do

- Per step, peak memory (`Maximum resident set size` in `run_files/run_NN_*__*.time_log`) against data size (`width * length * 8` bytes from the `*.slc.xml` files, summed over swaths and frames), including multi-swath, multi-frame and stripmap stacks.
- Steps 7 to 16, and dependence on looks.
- Make `split_multi_node_jobs` set tasks per node from memory, and give alosStack a real data size instead of `--numMemoryUnits 8`.
- topsStack: recalibrate `s_memory` of steps 12, 13 and 15 before enforcing memory; measure step 16 `unwrap`.
- MiaplPy unwrap: more datasets to fit bytes per pixel (snaphu plus wrapper), whirlwind, and tiled snaphu (`--num_tiles` > 1). `max_width_for_ppn48` in the resize printout still ignores the wrapper.
- `summarize_resource_usage.py`: write `walltimes_memory.log` also for failed runs, with the number of failed tasks per step, so that peaks from memory-starved tasks are not used as measurements.
