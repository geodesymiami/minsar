# Dolphin phase linking on one NISAR frame: threads, processes and tiles

Measurements of 2026-12-19/20 on a pvc node (96 cores, 1 TB, Stampede3). Question: how to use the node best for `dolphin_wrapped`, and what changes on skx-dev (48 cores, 192 GB). Memory per block and the sizing of blocks at once are in `README_memory.md`.

## Summary

- **One dolphin process does about 2 cores' worth of work, whatever the settings.** Blocks run as threads of one process (`ThreadPoolExecutor` in `dolphin/workflows/single.py`, one read lock). Raising the blocks at once or `threads_per_worker` does not speed it up; it only adds system CPU time and memory.
- **One process per tile of the frame is 10-30x faster** and does the same arithmetic. 16 processes with 1-2 cores each capture almost all of it; 48-96 processes finish each tile sooner but the whole run gets slower (fixed cost of 3-5 GB and a start-up per process).
- **The input format does not matter for phase linking.** ZSTD GeoTIFF was 10% slower than gzip HDF5 there; only the PS step gained (3x warm).
- **Memory is the limit on skx-dev, not cores.** The number of processes must follow node memory.
- MiaplPy already works this way: patches of 200 x 200, a `multiprocessing.Pool`, compiled code, patches joined afterwards.

## Test setup

`$SCRATCHDIR/qqGeotiffBenchNisarD127` (scratch; scripts `setup_bench.py`, `make_config.py`, `run_bench.bash`, `run_sweep.bash`, `run_vvfine.bash`, `run_scale.bash`). Data: AppalachiaF70NisarD127 (track 127, frame 70), the first 15 dates (one ministack), `dolphin_wrapped` only, one pass each.

- **Window:** 8452 x 8440 pixels (about 41 x 41 km, 5 m) for fine (strides 6, half-window 12); its top-left 2048 x 2048 (and 4096 x 4096) for vvfine (strides 1, half-window 6).
- **Same pixels:** `data_h5/*.vrt` read the window from the gzip HDF5, `data_tif/*.vrt` from the ZSTD GeoTIFF of the same grid (checked identical).
- **Tiles:** the window cut into NY x NX VRTs without overlap (speed only; the edges of the output differ).
- **Per-process rows:** `taskset` gives each process its own cores; the node peak is the maximum of `free` sampled every 2 s minus the value before the start.
- **Total** includes the start-up and PS step of each process; **phase linking** is the slowest process (first block read to last block written).

## Input format (fine, 24 blocks x 4 threads, 2048 blocks)

| Input | Total | PS step | Phase linking | User CPU | System CPU |
|---|---|---|---|---|---|
| gzip HDF5, cold | 630 s | 114 s | 385 s | 1184 s | 2233 s |
| GeoTIFF, cold | 563 s | 89 s | 406 s | 1103 s | 3683 s |
| gzip HDF5, warm (files in node cache) | 481 s | 62 s | 370 s | 1141 s | 1847 s |
| GeoTIFF, warm | 482 s | 19 s | 413 s | 1117 s | 3254 s |

The node was 90-94% idle in all four. The GeoTIFF copies of a whole frame cost 351 GB (Appalachia) and saved about 40 s here.

## One process: blocks at once and threads

Fine, 2048 blocks unless noted, GeoTIFF input:

| Blocks at once x threads | Total | Phase linking | System CPU | Peak memory |
|---|---|---|---|---|
| 24 x 4 (autosizing before this report) | 482 s | 413 s | 3254 s | 186 GB |
| 24 x 1 | 501 s | 414 s | 3266 s | 266 GB |
| 24 x 4, process limited to 24 cores | 395 s | 327 s | 2243 s | 242 GB |
| 8 x 12 | 405 s | 337 s | 784 s | 87 GB |
| 4 x 24 | 343 s | 280 s | 372 s | 76 GB |
| 1 x 96 | 374 s | 314 s | 81 s | 26 GB |
| 1024 blocks, 48 x 2 | 485 s | 400 s | 5900 s | 93 GB |
| 512 blocks, 96 x 1 | 571 s | 444 s | 7971 s | 74 GB |

vvfine, 2048 x 2048 window, 512 blocks:

| Blocks at once x threads | Total | Phase linking | System CPU | Peak memory |
|---|---|---|---|---|
| 16 x 6 | 919 s | 842 s | 5585 s | 150 GB |
| 4 x 24 | 724 s | 656 s | 1066 s | 58 GB |
| 1 x 96 | 464 s | 397 s | 51 s | 16 GB |

At fine, 4 blocks at once was 11% faster than 1; at vvfine 1 at a time was the fastest. `threads_per_worker` made no difference (24 x 1 = 24 x 4).

## One process per tile

Fine, 8452 x 8440 window (single process best: 280 s phase linking):

| Processes x cores | Total | Phase linking | Peak memory |
|---|---|---|---|
| 4 x 24 (9 blocks each) | 108 s | 73 s | 4 x 77 GB |
| 16 x 1 | 82 s | 35 s | 401 GB |
| 16 x 2 | 70 s | 32 s | 402 GB |
| 16 x 6 | 72 s | 26 s | 26 GB per process |
| 48 x 2 | 148 s | 19 s | 250 GB |
| 96 x 1 | 305 s | 19 s | 194 GB |

vvfine (single process best: 397 s on the 2048 window):

| Window | Processes x cores | Total | Phase linking | Peak memory |
|---|---|---|---|---|
| 2048 | 16 x 6 | 79 s | 30 s | 230 GB (sum of the processes) |
| 2048 | 16 x 1 | 90 s | 38 s | 218 GB |
| 2048 | 96 x 1 | 317 s | 18 s | 130 GB |
| 4096 | 96 x 1 | 330 s | 45 s | 541 GB |

The 96-process runs overload the node (load average 340, system CPU 4400-4600 s): the total is dominated by per-process cost, not by phase linking.

## skx-dev (48 cores, 192 GB, about 163 GB usable)

Run on the pvc node with `taskset` to 48 cores and 512 or 256 blocks to cap memory. skx cores are slower, so times are lower bounds.

| Case | Processes x cores | Total | Phase linking | Peak memory |
|---|---|---|---|---|
| fine, 8452 x 8440 | 24 x 2 | 88 s | 33 s | **29 GB** |
| fine, 8452 x 8440 | 48 x 1 | 135 s | 26 s | 81 GB |
| vvfine, 2048 | 48 x 1 | 118 s | 17 s | **164 GB** (at the limit) |
| vvfine, 4096, 256 blocks | 48 x 1 | 173 s | 68 s | **190 GB** (does not fit) |

Each process costs about 3-5 GB before it holds any data, so more processes use more memory even for smaller tiles. For vvfine on skx, fewer processes (24 or less) are needed; that was not measured.

## Cause

Not proven. Each block runs `estimate_neighbors` and `run_phase_linking` (JAX) inside the thread pool; `set_num_threads` limits numpy and numba but for JAX only sets `XLA_FLAGS=--xla_force_host_platform_device_count`. The runs show about 600-700 thousand context switches per second, 90% idle cores and system time above user time, and the effect vanishes with separate processes. `py-spy` could not attach (`kernel.yama.ptrace_scope = 2` on the nodes). A global HDF5 lock is not the cause: runs reading GeoTIFF were just as idle.

## Consequences

1. **Blocks at once:** in one process the best setting measured is 1 block at a time at vvfine and 4 at fine (coarse not measured). The sizing in `dolphin_presets.py` used to run as many as fit in 85% of node memory (9 at vvfine and 24 at fine on pvc), the slowest and most memory-hungry setting; it now runs at most 4, and 1 when strides y x < 36 (vfine is inferred, not measured).
2. **Tile processes:** a frame cut into overlapping tiles, one `run_dolphin_wrapped.py` per tile with 1-2 cores each, joined afterwards. Dolphin's burst path (`dolphin_stage_run.py`: `ProcessPoolExecutor` over bursts, then stitching) is the model. Not implemented. Open points: halo and the join without seams, the PS step once per frame, and the process count from node memory (about 3-5 GB per process plus its tile).
3. **GeoTIFF copies** are not needed for phase linking speed.

## Not tested

- Output equality of tiled and untiled runs (the tiles were cut without overlap).
- Several ministacks and compressed SLCs per tile; unwrap and later steps.
- Coarse strides, and tiles larger than 4096 x 4096 at vvfine.
- skx timings on a real skx node.
- One pass per setting; the cold-cache runs differ from the warm ones by 80-150 s.
