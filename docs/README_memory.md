# Memory-based job sizing

How the memory and walltime of a job are derived from measurements, and how to keep the numbers current. Measurements and findings per sensor are in `memory_Sentinel1.md` and `memory_Alos2.md`, out-of-memory cases in `memory_issues.md`.

```
run_files/*.time_log
   |  summarize_resource_usage.py (end of every minsarApp.bash run)
   v
walltimes_memory.log (one per run, self-contained)  -->  check_memory_usage.py (was the node memory well used?)
   |  aggregate_resource_usage.py --sensor Sentinel1|Alos2
   v
docs/memory_<sensor>_tables.md (generated)  -->  findings in docs/memory_<sensor>.md (hand-written)
   |  accepted rows, pasted by hand
   v
minsar/defaults/job_defaults.cfg  -->  job_submission.py: walltime and tasks per node of every job file
```

## Memory unit

One unit for all steps and both sensors: **the grid the step works on, in Sentinel-1 burst sizes** (23811 x 1505 samples, `NOMINAL_BURST_SIZE_SAMPLES` in `minsar/utils/memory_units.py`). Each row of `job_defaults.cfg` names its grid in the column `memory_grid`:

| `memory_grid` | Units | Steps |
|---|---|---|
| `full` | bursts; ALOS-2: burst equivalents | steps on the SLCs: topsStack up to `merge_burst_igram`, alosStack steps 1 to 5 |
| `looks1` | `full` / (range looks 1 x azimuth looks 1) | ALOS-2 only: geometry and first interferogram (`geo2rdr`, `diff_look_filt`, `look_geom`, ...) |
| `looks` | `full` / (final range looks x final azimuth looks) | steps on the final grid: `filter_coherence`, `unwrap_*`, ALOS-2 `unwrap_*`, `geocode`, ionosphere |
| `subset` | MiaplPy subset | MiaplPy rows; see "Not covered" |

- **ALOS-2 burst equivalents:** size of the `IMG-<pol>-ALOS2*-F<swath>` files of the reference date for the frames, swaths and polarization of `alosStack.xml`, / 8 bytes / samples of one burst. One ScanSAR swath is about 20.
- **ALOS-2 has two levels of looks.** Looks 1 (1 x 14 for ScanSAR) give the grid of the geometry and of the first interferogram; looks 2 are applied on top in `diff_look_filt`. Final looks = looks 1 x looks 2 (`alos2Stack.rangeLooks`, `alos2Stack.azimuthLooks`).
- Steps of the later part of the chain depend on the looks, the earlier ones do not: `merge_burst_igram` needs the same memory at 36, 64 and 100 looks, `unwrap` scales with the looked grid.

## `memory_units.txt`

Written into the project directory by `create_runfiles.py` (function `write_memory_units_file`) after the run files and before the job files. It is the only place where the looks are read:

- **Sentinel-1:** bursts from `putils.get_number_of_bursts`; looks from `topsStack.rangeLooks`, `topsStack.azimuthLooks` of the template merged with the defaults (the values passed to `stackSentinel.py`).
- **ALOS-2:** looks from the flags `-nrlks1 -nalks1 -nrlks2 -nalks2` of `alos2_cmds/cmd_*.sh`. These are the values the tasks run with, also when the template leaves the looks on `auto`.

```
sensor: ALOS-2
reference date: 150225
frames: 2800
swaths: 2 3 4 5
polarization: HH
burst equivalents: 87.8
range looks 1, azimuth looks 1: 1 14
range looks, azimuth looks: 5 28
units full: 87.800
units looks1: 6.271
units looks: 0.627
```

```
sensor: SENTINEL-1
bursts: 17
range looks, azimuth looks: 15 5
units full: 17.000
units looks: 0.227
```

## How a job file gets its values

`job_submission.py` (`JOB_SUBMIT.get_memory_walltime`, called for every run file by `create_runfiles.py` or by hand):

1. **Row.** Run file `run_NN_<step>` uses row `<step>`. The unwrap step has one row per unwrapper, read from the run file: `unwrap_snaphu`, `unwrap_whirlwind`, `unwrap_icu`. In an ALOS-2 project (`sensor` of `memory_units.txt`) the row is `alos2_<step>`.
2. **Units.** `num_memory_units` = `units <memory_grid of the row>` of `memory_units.txt`. `--numMemoryUnits` overrides it.
3. **Memory per task** = `c_memory + num_memory_units * s_memory` (MB). **Walltime** = `c_walltime + num_memory_units * s_walltime`.
4. **Tasks per node** (`launcher_multiTask_multiNode`): `LAUNCHER_PPN = min(cores // num_threads, floor(0.9 * MEM_PER_NODE / memory per task))`, nodes = `ceil(tasks / LAUNCHER_PPN)`. Rows with `c_memory = all` get one task per node. The factor 0.9 (`USABLE_MEMORY_FRACTION`): tasks failed above about 175 GB on 192 GB nodes.

Example, BouldersCreekAlos2D169 `run_06_geo2rdr` (159 tasks, `skx-dev` 48 cores, 192000 MB): row `alos2_geo2rdr`, grid `looks1`, 6.271 units; with `c_memory s_memory` = `800 980` a task gets 6946 MB, `LAUNCHER_PPN = min(48, floor(172800 / 6946)) = 24`, 7 nodes.

Not covered:

- Projects without `memory_units.txt` (other sensors): bursts for topsStack, 8 for stripmap stacks, tasks per node from `num_threads` only.
- MiaplPy job files (run files in `miaplpy*/network*/run_files`, rows with `memory_grid = subset` and `miaplpy_load_data`): units are the bursts of the stack and tasks per node come from the cores. The unwrap job is resized by `resize_miaplpy_unwrap_jobfiles.py` (420 bytes per pixel for snaphu, 120 for whirlwind, read from the run file).

## Runs on one node

Job scheme `singleJob_singleNode`: the whole run is one job on one node. `--single-node` selects it for `minsarApp.bash`, `minsarIsce3App.bash`, `run_minsar.bash` and `run_minsarIsce3.py` (it sets `JOB_SUBMISSION_SCHEME`); `--queue` keeps its meaning, the SLURM queue.

| Where the command is given | What happens |
|---|---|
| login node, `--single-node` | the command line is submitted as one job (`submit_single_node_job.py`); the job is named `minsarApp` or `minsarIsce3`; `<name>.job` and its `.o`/`.e` are in the project directory |
| login node, `--single-node`, `run_minsar.bash` | one such job for each dataset, submitted together, then one horzvert job for each pair ([command_line_options.md](command_line_options.md)) |
| login node, other scheme | step jobs, as before |
| compute node (ssh, idev, inside the one job) | runs on that node, never submits; the scheme is set whatever was asked for |

```bash
minsarApp.bash $TE/GalapagosSenD128.template --queue pvc --single-node
minsarIsce3App.bash -1.03:0.15,-91.65:-90.9 Galapagos --flight-dir desc --queue pvc --single-node --walltime 24:00:00
run_minsar.bash GalapagosSenD128 AlcedoSenD128 GalapagosSenA106 --queue pvc --single-node
run_minsarIsce3.py GalapagosSenD128 GalapagosSenA106 --queue pvc --single-node
```

**Walltime of the job.** `c_walltime` of the rows `minsarApp_singleNode` and `minsarIsce3App_singleNode` in `job_defaults.cfg`; for `run_minsarIsce3.py` times the number of datasets with an own stack (datasets on a parent's stack do not count). `--walltime HH:MM[:SS]` replaces it. Both are cut to `MAX_WALLTIME` of the queue.

**Sizing.** A run inside the submitted job and a run after ssh to a node use the same code, so they are equally fast. On a compute node the cores, the memory and the queue are read from the node (`node_resources.py`: `scontrol show node`, the queue from the job on the node), not from `queues.cfg` or `--queue`. Each step still gets a job file, which is not submitted: it holds `LAUNCHER_PPN` and `OMP_NUM_THREADS` of the step. The local runner (`run_workflow.bash`, `run_isce3_workflow.bash`) runs that many tasks at once and starts the next task as soon as one ends. `--max-parallel` (`RUN_WORKFLOW_MAX_PARALLEL`) is an upper limit for ISCE2 and replaces the value for ISCE3.

**Several runs on one node.** `NODE_SHARE=0.65` (above 0, at most 1) makes a run size its steps for that share of the cores and memory; give the runs shares that add up to 1, e.g. `NODE_SHARE=0.65 minsarApp.bash $TE/a.template` and `NODE_SHARE=0.35 minsarApp.bash $TE/b.template`. Without it each run sizes for the whole node.

| | Unit of the memory | Depends on |
|---|---|---|
| ISCE2 steps on SLCs (`memory_grid = full`) | bursts | number of bursts |
| ISCE2 steps on the final grid (`looks`: `filter_coherence`, `unwrap_*`) | bursts / (range looks x azimuth looks) | bursts and looks |
| MiaplPy (`subset`) | MiaplPy subset in burst sizes | subset size |
| COMPASS (`create_cslc`) | one burst per task: 7 GB, 3 threads | constant per task; tasks = bursts x dates |
| dolphin phase linking | one burst per worker | bursts at once = min(bursts, cores / 4); strides and window change the time |
| dolphin unwrap | stitched interferogram pixels x 420 bytes | AOI size and strides; whirlwind at most cores / 2 jobs (96 at once on 96 cores failed) |

Tasks at once = `min(cores // num_threads, floor(0.9 * node memory / memory per task))`, with the memory per task of the section above.

**Record.** Every run writes `walltimes_memory.log` into the `pic` directory that is uploaded (`mintpy_*/pic`, `miaplpy_*/network_*/pic`, `<dolphin dir>/pic`), also after a failed step (ISCE2: in the project directory). Header: `Chain` (ISCE2 or ISCE3), `Command`, `Host`, `Queue`, `Scheme`, `Backend` (local or slurm), `Cores`, `Node memory`, `Job`, `Total`, `Version`; ISCE3 also dates used and left out, strides, half window, unwrap method and dolphin workers. Steps run by the local runner get `Parallel` (tasks at once), `StepWall`, `Exit`, `PeakNodeMem` (MB) and `MeanLoad` of the node, sampled every 30 s into `run_NN_<step>.node_log`. A `MeanLoad` far below `Cores` shows a step that does not use the node. The launchers add one line per dataset with the path of its record to `$TE/log`.

**History.** A run whose steps all completed also keeps a copy, `pic/walltimes_memory/walltimes_memory_<YYYYmmddTHHMM>.log` (time of its newest time log). It is uploaded with `pic`; the upload does not delete, so the data server collects every completed run. Failed or stopped runs get no copy.

**NISAR (ISCE3).** The header has `Sensor: NISAR` and `Grid (length x width): input L W output L W` (dolphin `slc_stack.vrt` and strides). Steps are matched to the rows `nisar_<step>` with memory_grid `output`: the dolphin output grid in burst sizes. These rows only feed the size estimate of `minsarIsce3App.bash --dry-run` (`Size:` and `Estimate:` lines); the job files use the `dolphin_*` rows.

**Dolphin phase linking on one frame (NISAR).** A frame is one burst. Dolphin cuts it into blocks of `worker_settings.block_shape` input pixels and phase-links `n_parallel_bursts` blocks at once as threads of one process; the other blocks wait their turn. The covariance step (`phase_link/covariance.py`, JAX `vmap` over `dynamic_slice`) holds the window of every output pixel of a block at once:

```
memory per block ≈ (block / stride_y) x (block / stride_x) x SLCs in the ministack x (2 hy + 1)(2 hx + 1) x 8 bytes + 6 GB
peak ≈ min(blocks, n_parallel_bursts) x memory per block
```

SLCs in the ministack = ministack size + compressed SLCs of the earlier ministacks (at most `max_num_compressed`); 16 for 30 dates in ministacks of 15. Measured per block (`docs/memory_issues.md`): vvfine 2048 79 GB, vvfine 1024 28 GB, fine 2048 13 GB.

| Resolution | strides, half window | memory per block, 2048 x 2048, 16 SLCs |
|---|---|---|
| vvfine | 1,1 6,6 | 97 GB |
| fine | 6,6 12,12 | 15 GB |
| coarse | 20,20 12,12 | 7 GB |

**Sizing.** `frame_phase_linking_workers` (`minsar/utils/dolphin_presets.py`) keeps 2048 blocks (fewer halo re-reads of the gzip GSLCs) and runs at most 4 at once, 1 when strides y x < 36 (vvfine, vfine), fewer when they do not fit in 85% of the node memory; the cores are shared among them. Only when one 2048 block does not fit does it halve the block. More blocks at once are slower, not faster (`dolphin_phase_linking_parallelism.md`). Node cores and memory are those of the job's queue, or of the node itself on a compute node (`NODE_SHARE` applies). The dolphin config gets the result as `--n-parallel-bursts`, `--worker-settings.threads-per-worker` and `--worker-settings.block-shape`; when the GSLCs are not downloaded yet, the `dolphin_wrapped` run file computes them before `dolphin config` (`NISAR_WORKER_FLAGS`). For 30 dates:

| Node | vvfine | fine |
|---|---|---|
| pvc (96 cores, 1 TB) | 1 x 2048, 96 threads | 4 x 2048, 24 threads |
| skx (48 cores, 192 GB) | 1 x 2048, 48 threads | 4 x 2048, 12 threads |

`--worker-settings.block-shape Y X` and `--worker-settings.n-parallel-bursts N` on the `minsarIsce3App.bash` command line override the sizing. Speed is another matter: measured on one pvc node, more blocks at once in one process do not speed phase linking up (1 at a time was fastest at vvfine, 4 at fine), and one process per tile was 10-30x faster; see `dolphin_phase_linking_parallelism.md`.

Limits:
- `--dry-run` prints the estimate but does not compare it with the queue's walltime limit (skx-dev: 2 h).
- The `nisar_*` rows were fitted at strides 6-20; strides 1 needs about 5x their memory.
- 24 blocks of 1024 at once on 96 cores (MendocinoNFSouthNisarD143 vvfine) spent 18% of the node in the kernel and 2% in user code, and finished no block in 50 min, probably from too many threads in one process. Whether fewer blocks with more threads each run faster is not measured yet.

## After a run: was the memory well used?

```
check_memory_usage.py $SCRATCHDIR/BouldersCreekAlos2D169
```

Reads the newest `walltimes_memory.log` of the project (also printed at the end of `summarize_resource_usage.py`, so it is in the `minsarApp.bash` output). One line per step:

| Verdict | Condition | Action |
|---|---|---|
| `FAILED` | tasks failed | the peak is a lower bound; see `memory_issues.md` |
| `OVER` | tasks per node x MaxMem above the usable node memory, or MaxMem above the row's prediction | raise the row |
| `UNDERUSED` | tasks per node limited by memory and node filled below 60% | lower the row; prints how many tasks would fit |
| `OK` | otherwise | |

`walltimes_memory.log` is also written when `run_workflow.bash` fails, so the failed step is recorded (`Failed=`).

## Updating `job_defaults.cfg` after new runs

1. `aggregate_resource_usage.py --sensor Sentinel1 --outdir $MINSAR_HOME/docs --diff` and the same with `--sensor Alos2` and `--sensor NISAR`. Reads all `walltimes_memory.log` and the history copies under `$SCRATCHDIR` (project directory, `pic/`, `mintpy*/pic/`, `miaplpy*/network*/pic/`, `dolphin*/pic/`; a run found twice counts once), writes `docs/memory_<sensor>_tables.md` and `docs/memory_<sensor>.png`. `--since YYYY-MM-DD` restricts it to recent runs, `--exclude` leaves projects out. On Jetstream, `--root /data/HDF5EOS` uses the runs of all servers.
2. Read the section "Rows to change": rows whose suggested memory differs by more than 20% from the current one, as complete `job_defaults.cfg` lines (current, suggested) with the number of runs. Suggested = line covering all runs x 1.3. Walltimes (x 2) are in the "Steps" table for reference and are changed by hand.
3. Paste the accepted lines into `minsar/defaults/job_defaults.cfg`. Nothing is written there automatically. Check rows with few runs or a narrow range of units against the "Steps" table first.
4. Note the date and what changed under "Update log" of `memory_<sensor>.md`, and commit it with the regenerated tables.

Logs written before 2026-12-02 (no `Sensor:` line) are skipped. To bring an old project in, run `summarize_resource_usage.py` again in its directory (needs `memory_units.txt` and the `*.time_log` files).

## Files

| File | Role |
|---|---|
| `minsar/utils/memory_units.py` | units, `memory_units.txt`, row names, log reader |
| `minsar/scripts/summarize_resource_usage.py` | `*.time_log` -> `walltimes_memory.log` |
| `minsar/scripts/check_memory_usage.py` | verdict per step of one run |
| `minsar/scripts/aggregate_resource_usage.py` | all logs -> `docs/memory_<sensor>_tables.md` |
| `minsar/defaults/job_defaults.cfg` | `c_memory`, `s_memory`, `c_walltime`, `s_walltime`, `memory_grid` per row |
| `minsar/job_submission.py` | applies the rows to the job files |
