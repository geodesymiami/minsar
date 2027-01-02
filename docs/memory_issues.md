# Memory issues

Out-of-memory and walltime cases. The memory model and the `job_defaults.cfg` rows derived from them are in `memory_Sentinel1.md` and `memory_Alos2.md`, the method in `README_memory.md`.

## alos2Stack

Stampede3 skx-dev: 48 cores and 191 GB per node. All steps except `resample_common_grid` have `c_memory = 4000` MB and `num_threads = 1` (48 tasks per node) in `job_defaults.cfg`. All runs use 1 range and 14 azimuth looks for the full-resolution geometry and interferograms.

Peak per task (`Maximum resident set size` in `run_files/*.time_log`, median of tasks that succeeded; survey of 2026-12-02 over all `*Alos2*` projects with time logs). Largest swath: largest `*.slc` of one date in `dates_resampled/`. Geometry: `*_1rlks_14alks.lat` of the reference date.

| Dataset | Dates | Swaths | Largest swath SLC | Geometry (length x width) | Step 4 `resample_common_grid`: tasks per node, peak, result | Step 6 `geo2rdr`: tasks per node, peak, result | Step 12 `diff_look_filt` peak |
|---|---|---|---|---|---|---|---|
| BouldersCreekAlos2D169 (2026-12-01) | 160 | 4 | 8.9 GB | 12315 x 21289 (262 M) | 12, 14.8 GB, 48 of 160 tasks GDAL `cannot allocate` (exit 0) | 48 (3 full nodes, 15 on the 4th), 6.2 GB, 139 of 159 tasks `Segmentation fault` (exit 139) | not run |
| par2CameroonAlos2D89 | 6 | 5 | 7.0 GB | 9891 x 25506 (252 M) | 6, 14.7 GB, OK | 5, 6.0 GB, OK | 6.0 GB |
| MerapiAlos2D30 | 141 | 2 | 7.9 GB | 12312 x 9804 (121 M) | 12, 12.1 GB, OK | 47, 2.9 GB, OK | 2.9 GB |
| CameroonAlos2D89 (2026-11-25) | 85 | 2 | 6.0 GB | 8434 x 11746 (99 M) | 12, 14.7 GB, 29 of 85 tasks GDAL `cannot allocate` (exit 0) | 42, 2.4 GB, OK | 2.4 GB |
| GrahamAlos2D170 | 114 | 2 | 5.8 GB | 8939 x 11145 (100 M) | 12, 11.3 GB, OK | 38, 2.4 GB, OK | 2.4 GB |
| q24TamboraAlos2D25 | 10 | 2 | 6.1 GB | 8434 x 11863 (100 M) | 10, 14.9 GB, OK | 9, 2.4 GB, OK | 2.4 GB |
| q23TamboraAlos2D25 | 13 | 2 | 6.1 GB | 8434 x 11862 (100 M) | 13, 13.6 GB median, 14.9 max, 10 of 13 tasks GDAL `cannot allocate` | not run | not run |
| q25TamboraAlos2D26 | 3 | 2 | 5.2 GB | 9888 x 8851 (88 M) | 3, 12.1 GB, OK | 2, 2.1 GB, OK | 1.8 GB median, 2.1 max |
| EurekaAlos2D170 | 114 | 1 | 5.7 GB | 8938 x 5696 (51 M) | 12, 11.3 GB, OK | 38, 1.3 GB, OK | 1.3 GB |
| TamboraAlos2D25 | 138 | 1 | 5.5 GB | 8433 x 5842 (49 M) | 12, 10.9 GB, OK | 46, 1.2 GB, OK | 1.2 GB |
| par5CameroonAlos2D89 | 9 | 1 | 5.4 GB | 8433 x 5746 (48 M) | 9, 10.7 GB, OK | 8, 1.2 GB, OK | 1.2 GB |
| q21TamboraAlos2D25 | 18 | 1 | 5.5 GB | | 18, 10.4 GB median, 10.9 max, 14 of 18 tasks GDAL `cannot allocate` | 17, 1.2 GB, OK | 1.2 GB |
| q19TamboraAlos2D26 | 18 | 1 | 5.2 GB | | 18, 9.3 GB median, 10.3 max, 11 of 18 tasks GDAL `cannot allocate` | 17, 1.2 GB, OK | 1.2 GB |
| q20TamboraAlos2D26 | 18 | 1 | 5.2 GB | 9887 x 4688 (46 M) | 18, 9.9 GB median, 10.3 max, 16 of 18 tasks GDAL `cannot allocate` | 17, 1.2 GB, OK | 1.2 GB |

Earlier step 4 runs of CameroonAlos2D89 (88 dates, before the current stack): 44 tasks per node, 5.5 GB median, 26 of 88 tasks exit 1 (`MemoryError`, numpy import, GDAL); `num_threads = 2` (22 tasks per node), 10.5 GB median, 13.8 max, 24 of 88 tasks GDAL `cannot allocate` then `resamp_slc.f90` `Error allocating 7457257728 bytes`.

Peak memory of the other steps: step 2 `estimate_slc_offset` 2.1 to 3.5 GB (5.0 GB for 5 swaths); step 3 `estimate_swath_frame_offset` (one task) 0.07 GB for 1 swath, 5.7 to 6.9 GB for 2 or more swaths; step 5 `mosaic_rdr2geo` (one task) 0.4 to 1.7 GB; steps 8, 9 `form_interferogram`, `mosaic_interferogram` 0.08 GB; step 11 `rect_range_offset` 0.3 to 1.1 GB; step 15 `unwrap` 0.2 to 1.0 GB at 48 tasks per node (1.7 to 1.8 GB for q17, q18 Tambora D26 and par5 Cameroon, 9.5 GB for par3 Cameroon with 5 swaths); step 16 `geocode` 0.2 to 0.3 GB. Ionosphere steps (ionoEurekaAlos2D170, 1 swath): `ion_subband` 1.3 GB, all others 0.5 GB or less.

Findings:

- Step 6 `geo2rdr` and step 12 `diff_look_filt` need 24 bytes per geometry pixel (23.7 to 25.3 in all 9 datasets): lat, lon and height as float64. Peak = `24 * length * width` at 1 x 14 looks. For 4 or 5 swaths (250 M pixels) that is 6.0 to 6.2 GB, and 48 tasks per node need 300 GB.
- BouldersCreekAlos2D169 step 6 failed for this reason. The 3 full nodes (48 tasks each) ran out of memory: 139 tasks segfaulted after about 8 minutes at 3.5 GB. The 15 tasks on the 4th node and 5 survivors on the full nodes finished at 6.2 GB in 13.7 minutes. geo2rdr reports an out-of-memory as `Segmentation fault`, not as an allocation error. Step 12 will fail the same way.
- Step 4 peaks at 10 to 15 GB, 1.5 to 2.4 times the largest swath SLC, and the ratio does not follow swath count or dates. With `num_threads = 4` (12 tasks per node) the 14.7 to 14.8 GB stacks (BouldersCreek, Cameroon) need 176 to 178 GB per node and 30 to 40 percent of tasks hit GDAL `cannot allocate`. All failures needed 176 to 196 GB per node; all runs needing 150 GB or less passed. The usable limit is about 175 GB per node, not 191.
- Step 4 GDAL `cannot allocate` tasks exit 0 and `check_job_outputs.py` passes the step. The resampled SLCs of BouldersCreekAlos2D169 and CameroonAlos2D89 are suspect.
- Raw data size in `SLC/` is useless as a predictor (it holds all swaths and polarizations).
- Since 2026-12-02 the tasks per node follow from the memory rows `alos2_*` of `job_defaults.cfg` (BouldersCreekAlos2D169: step 4 7 per node, steps 6 and 12 24 per node). The model and the rows are in `memory_Alos2.md`.

## topsStack

Stampede3 skx-dev: 48 cores and 191 GB per node. Step 14 `merge_burst_igram` has run out of memory for large stacks, and once the `unwrap` step for low looks (below the table). At the time the row of step 14 in `job_defaults.cfg` was `c_memory = 2000`, `s_memory = 334`, `num_threads = 1` and memory was ignored (48 tasks per node); since 2026-12-02 the row `500 330` limits the tasks per node (28 at 17 bursts, 17 at 28).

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

`unwrap` (snaphu) out of memory, found 2026-12-02 in the time logs:

| Dataset | Bursts | Looks (rg, az) | Unwrapped grid | Step, tasks, tasks per node | Peak per task | Memory needed per node | Result |
|---|---|---|---|---|---|---|---|
| MiamiMiaSenA48 (2026-10-01) | 3 | 6, 1 | 2848 x 7957 (22.7 M pixels) | `run_11_unwrap`, 1134, 24 | 8.2 GB (387 bytes per pixel) | 197 GB | 176 of 1134 tasks exit 1, snaphu `Out of memory` |

With the row `unwrap_snaphu` (0.5 `looks` units) a task gets 9.6 GB and 18 tasks per node.

Step 1 `unpack_topo_reference`, `topo.py` (`--num_process4topo 8`): qtestBurstChilesSenA120 (2026-12-18, burst download, 6 bursts in IW1 and IW2, looks 30, 10), one task, skx-dev node c454-033, job 3845507. Peak 0.12 GB, failed after 8 s with `OSError: [Errno 12] Cannot allocate memory` in `os.fork()` when starting the pool of 8 processes. The same reference date and settings passed on pvc (ChilesSenA120, 0.18 GB peak). With so small a parent process, the cause is probably the node, not the job.

## MiaplPy step 5 `unwrap_ifgram`

Stampede3 skx-dev: 48 cores and 191 GB per node. snaphu (`miaplpy.unwrap.method = auto`), one tile (`--num_tiles 1`, `snaphu.tileNumPixels = 10000000000`). `LAUNCHER_PPN` is set by `resize_miaplpy_unwrap_jobfiles.py` (run after step 1), not by `job_defaults.cfg`: per task `LENGTH * WIDTH * 420` bytes (`minsar/utils/unwrap_memory.py`), `PPN = floor(192000 MB / per task) - 2`. Each task is `unwrap_ifgram.py` (Python) with a `snaphu` child; both stay resident.

| Dataset | Unwrapper | Grid (length x width) | Pixels | Tasks, nodes, tasks per node | Peak unwrapper (median, max) | Python wrapper | Peak per task | Memory needed per node | Result |
|---|---|---|---|---|---|---|---|---|---|
| GrahamSenD13 (miaplpy_7-24_201506-202611, delaunay_4, 2026-12-01) | snaphu, 1 tile, MCF | 1708 x 5657 | 9.66 M | 581, 13, 47 | 3.50, 3.50 GiB | 0.37 GiB | 3.88 GiB | 182 GiB (196 GB) | 24 of 581 tasks: snaphu `Out of memory` after 4 s; caught by `check_job_outputs.py` |
| GrahamSenD13 (same, rerun 2026-12-01) | whirlwind | 1708 x 5657 | 9.66 M | 581, 14, 42 | 0.07, 0.93 GiB | | | | OK |
| GrahamSenA35 (miaplpy_7-24_201503-202611) | snaphu, 1 tile | 1708 x 5042 | 8.61 M | 790, 9, 48 | 3.12, 3.12 GiB | 0.37 GiB | 3.49 GiB | 168 GiB (180 GB) | OK |
| TamboraSenA83 (miaplpy_201410_202605) | snaphu, 1 tile | 1251 x 4646 | 5.81 M | 423, 9, 48 | 2.11, 2.11 GiB | 0.37 GiB | 2.48 GiB | 119 GiB | OK |
| UlawunSenA67 (miaplpy_7-24_201504-202608) | snaphu, 1 tile | 1313 x 4383 | 5.75 M | 619, 13, 48 | 2.09, 2.09 GiB | 0.37 GiB | 2.46 GiB | 118 GiB | OK |
| AlcedoSenA106 (miaplpy_7-24_201611-202610) | snaphu, 1 tile | 796 x 3289 | 2.62 M | 823, 9, 48 | 0.98, 0.98 GiB | 0.37 GiB | 1.35 GiB | 65 GiB | OK |
| LengaiSenD152 (miaplpy_201808_202112) | snaphu, 1 tile | 838 x 2661 | 2.23 M | 230, 5, 48 | 0.83, 0.83 GiB | 0.37 GiB | 1.20 GiB | 58 GiB | OK |
| TamboraSenA83 (miaplpy_7-24_202401-202605) | whirlwind | | | 174, 4, 48 | 0.60, 0.62 GiB | | | | OK |

Findings:

- snaphu peaks at 389 bytes per pixel (one tile) for 5.7 to 9.7 M pixels and 401 for 2.2 to 2.6 M pixels, with no spread between tasks. With the Python wrapper a task needs 431 bytes per pixel.
- The 420 B/pixel model left out the wrapper: it gave 3870 MiB per task and 47 tasks per node. 47 x 3.88 GiB is more than the node has. Failed tasks die at startup (Python RSS only, 0.37 GiB), so they are the ones that started when the node was already full.
- `/usr/bin/time` reports the larger of Python and snaphu, not their sum: `Maximum resident set size` in the `*.time_log` is the snaphu peak.
- `resize_miaplpy_unwrap_jobfiles.py` now adds 400 MiB per task: 4270 MiB, 42 tasks per node, 163 GiB (175 GB) for GrahamSenD13.
- The task exits 0 and SLURM says `COMPLETED`; only `Out of memory` in the task `.o` file shows the failure.
- whirlwind needs less than 1 GiB per task (GrahamSenD13: 0.07 GiB median, 0.93 max), so memory does not limit tasks per node.

## ALOS-2 MiaplPy preparation (`prep_alos2_slc_for_miaplpy.py`)

Runs in the `minsarApp.bash` process, not as a job.

| Dataset | Area (SLC lines x samples) | Dates | What it held | Result |
|---|---|---|---|---|
| AgamSenyarAlos2D37, swath 2 (2026-12-05) | 30226 x 3546 (0.86 GB per SLC) | 129 | the looks 1 geometry maps, the area's geometry arrays, then a map of the whole swath SLC (138417 x 4402, 4.9 GB) | `OSError: [Errno 12] Cannot allocate memory` at the first SLC, after the geometry was written |

- TamboraAlos2D25 (small subset, same 5 GB swath SLCs) passed, so the size of the area decides.
- Since 2026-12-05 the SLCs are read and flattened in blocks of 100 looks 1 rows (1400 lines); the SLC step needs tens of MB. The geometry (about 0.9 GB per array for this area) is still made in one piece.

## SARvey (`sarvey -f config.json 0 4`)

Run by hand in an interactive session (`idv`), 40 cores, not as a minsarApp job.

| Dataset | Area (radar pixels) | Dates | Run | Result |
|---|---|---|---|---|
| TamboraSenA83, `large_ps_sb3_c80_g0_p2c70pl_noaps` (2026-12-08) | 640 x 2874 | 233 | steps 0–4, 39,696 first-order and 209,018 final points, chained after a 64 min run in a 4 h session | killed by the session `TIMEOUT` at 17% of the step 4 inversion; alone the run takes 56 min (steps 0–2: 32 min, steps 3–4: 25 min) |

`run_sarvey.bash` (steps 0–2, `sarvey_step2_config.json`): step 1 holds a distance matrix of all first-order points, `points^2 * 8` bytes: 180 GB for 150,000 points.

| Dataset | Area (radar pixels) | Dates | First-order points | Matrix | Result |
|---|---|---|---|---|---|
| CerroAzulSenD128 (2026-12-23) | 480 x 1355 | 10 | 277,241 (`coherence_p1` 0.5, `grid_size` 0) | 615 GB | stopped by hand after 46 min in step 1 at 585 GB, pvc node (1 TB) |
| CerroAzulSenD128 (2026-12-23) | 480 x 1355 | 10 | 13,174 (`coherence_p1` 0.97) | 1.4 GB | OK, 1:49 min on 48 cores |

Step 0, `computeIfgsAndTemporalCoherence` (`coherence.py`): BoulderCreekSlideAlos2D169 with `--sarvey-subset` (2026-12-24, 519 x 1915 pixels, 160 dates, 473 interferograms), one task, skx-dev node c455-011 (192 GB), job 3869915. Failed after 1:44 min with `OSError: [Errno 12] Cannot allocate memory` in `os.fork()` when starting the pool of 48 processes (`num_cores` 48, `num_patches` 1). The parent holds the interferograms and an equally large result array, 3.8 GB each. Probable cause, not tested: the node counts the parent's memory for each forked process, 48 x 7.5 GB = 360 GB. No peak memory recorded.

## NISAR dolphin phase linking (`dolphin_wrapped`)

pvc node (96 cores, 1 TB), local runner in an `idv` session. Blocks of `worker_settings.block_shape`, `n_parallel_bursts` at once; memory per block in `README_memory.md`, "Dolphin phase linking on one frame".

| Dataset | Grid (input), strides, half window | Dates | Blocks, at once | Peak | Result |
|---|---|---|---|---|---|
| OsborneRoadSlideSouthNisarD143 vvfine (2026-12-19) | 5553 x 4323, 1,1, 6,6 | 30 | 9 of 2048 x 2048, 9 | 695 GB | OK, 1:47 |
| MendocinoNFSouthNisarD143 fine (2026-12-19) | 9496 x 12640, 6,6, 12,12 | 30 | 35 of 2048 x 2048, 24 | 311 GB | OK, 0:19 |
| MendocinoNFSouthNisarD143 vvfine (2026-12-19) | 9496 x 12640, 1,1, 6,6 | 30 | 35 of 2048 x 2048, 24 | 1047 GB (anon-rss at the kill) | OOM killer (`Killed`, `dmesg`: `global_oom`) after 11 min, first ministack, 0 of 35 blocks |

## How memory is set

See `README_memory.md`. In short: `task_memory = c_memory + num_memory_units * s_memory`, with `num_memory_units` the size of the grid the step works on (`memory_units.txt`), and for `launcher_multiTask_multiNode` `LAUNCHER_PPN = min(cores // num_threads, floor(0.9 * MEM_PER_NODE / task_memory))`. Until 2026-12-02 the memory was ignored and only `num_threads` set the tasks per node; the cases above are from that time unless noted.

## horzvert_timeseries.py

A forked worker reserves the private memory of the parent. The nodes run with `vm.overcommit_memory = 2` (`CommitLimit` 182 GB on skx-dev), so the reservation counts, not the memory in use: 181 GB were available when the fork failed. Since 2026-12-25 one process without workers.

| Dataset | Grid | Dates | Workers, node | Peak | Result |
|---|---|---|---|---|---|
| HawaiiSAFESenA124, HawaiiSAFESenD87 (2026-12-25) | 2333 x 4465 | 45, 44 | 38, skx-dev | 174 GB reserved with 16 workers, 10 GB each | `OSError: [Errno 12] Cannot allocate memory`, then hangs |
| same | 2333 x 4465 | 45, 44 | 8, skx-dev | 101 GB reserved | OK |
| same, one process | 2333 x 4465 | 45, 44 | none, skx-dev | 7.0 GB resident | OK, 77 s |

Walltime of the whole job `horzvert_timeseries.job` (one node, steps in sequence):

| Dataset | Points | Dates | Elapsed | Result |
|---|---|---|---|---|
| MendocinoNFSouthVvfine A135, D143 (2026-12-25, 26) | 116-118 million per product | 28 (vert, horz) | 71-82 min to the start of the insarmaps ingest (horz/vert 12 min, 4 GeoPackages about 15-20 min each); vert ingest 47 min (table load 18, recolor store 6, its check 14); about 4.3 h expected for all 4 ingests | 7 x `TIMEOUT` at 2 h on skx-dev, in the vert ingest or at the start of the horz ingest. Each resubmission starts from scratch, with the walltime capped at 2 h because `switch_queue` is `no` |
| same, without GeoPackages (2026-12-26) | 116-118 million per product | 28 (vert, horz) | 10-11 min to the start of the insarmaps ingest; vert ingest 52-54 min, horz ingest 51-55 min; about 3.7 h expected for all 4 ingests | 3 x `TIMEOUT` at 2 h on skx-dev (3879296, 3879636, 3880099), vert and horz ingested, stopped in the ingest of A135. D143 never started |
| same, restarts skip completed ingests (2026-12-26) | 116-118 million per product | 28 (vert, horz) | 2 h + 1:03 h | `TIMEOUT` at 2 h on skx-dev (3880753) in the horz ingest, the resubmission (3881317) completed |

Walltime of single-node `minsarApp.job` (`--start miaplpy`, 1 node of skx-dev, 2 h):

| Dataset | Step reached | Result |
|---|---|---|
| MendoBlackButteAlos2D169 (2026-12-27) | MiaplPy phase linking (step 2), 293 patches done | `TIMEOUT` at 2 h (3885256) |
| MendoPlaskettAlos2D169 (2026-12-27) | MiaplPy phase linking (step 2), 288 patches done | `TIMEOUT` at 2 h (3885258) |
| MendoBlueSlidesAlos2D169 (2026-12-28) | MiaplPy step 9 | `TIMEOUT` at 2 h (3885260) |
| MendoN1Alos2D169 (2026-12-28) | MiaplPy step 9 | `TIMEOUT` at 2 h (3885263) |

Walltime of single-node `minsarApp.job`, full run from the download (1 node of pvc, 8 h):

| Dataset | Step reached | Result |
|---|---|---|
| LaPazSouthSenA76, 443 dates, 1637 x 4938 (2026-12-31) | MiaplPy step 9, 363 phase-linking patches done | `TIMEOUT` at 8 h (3900136), batch MaxRSS 62 GB. The resubmission from step 9 (3901991) needed 6:13 h for step 9 alone, peak 16 GB |
| LaPazSouthSenD54, 1635 x 4382 (2026-12-31) | MiaplPy step 9, 330 phase-linking patches done | `TIMEOUT` at 8 h (3900259), batch MaxRSS 53 GB. The resubmission from step 9 (3902482) completed in 3:15 h |

## Out-of-memory signatures

- Python `MemoryError`, or numpy `failed to map segment from shared object`: task exits 1.
- GDAL `ERROR 2: ...gdalrasterblock.cpp, 1102: cannot allocate N bytes` and `GetBlockRef failed`: **task exits 0**, SLURM says `COMPLETED`, output blocks are missing. Printing stops after 1000 messages.
- alosStack `geo2rdr.py`: `Segmentation fault` in the task `.e` file, exit status 139; caught by `check_job_outputs.py`.
- topsStack `mergeBursts.py`: `Command terminated by signal 11` in the `*.time_log`, **exit status 0**, SLURM says `COMPLETED`. Nothing in the `.e` file.
- `check_job_outputs.py` does not detect the GDAL signature (plain `ERROR` is not in `error_strings`) and does not read the `*.time_log` files.

## To do

- Per step, peak memory (`Maximum resident set size` in `run_files/run_NN_*__*.time_log`) against data size (`width * length * 8` bytes from the `*.slc.xml` files, summed over swaths and frames), including multi-swath, multi-frame and stripmap stacks.
- MiaplPy unwrap: more datasets to fit bytes per pixel (snaphu plus wrapper), whirlwind, and tiled snaphu (`--num_tiles` > 1). `max_width_for_ppn48` in the resize printout still ignores the wrapper.
