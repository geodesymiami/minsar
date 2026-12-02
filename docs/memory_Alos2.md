# Memory of ALOS-2 runs

Findings on the peak memory of the alosStack steps, and the `alos2_*` rows of `minsar/defaults/job_defaults.cfg` derived from them. The numbers are in `memory_Alos2_tables.md` (generated), the method in `README_memory.md`, the out-of-memory cases in `memory_issues.md`.

## Basis

- 24 `walltimes_memory.log` files of the ALOS-2 projects under `$SCRATCHDIR` on Stampede3 (runs of 2026-11-17 to 2026-12-02), all ScanSAR, HH, `skx-dev` (48 cores, 192 GB per node). Regenerated from the `run_files/*.time_log` files on 2026-12-02.
- 1 to 5 swaths, 18 to 120 burst equivalents. Looks 1 are 1 x 14 in every stack; final looks 5 x 28 (22 stacks) or 10 x 56 (2).
- Left out: par3CameroonAlos2D89, q1EurekaAlos2D170, q20TamboraAlos2D26. Their `alosStack.xml` names other swaths than the processed data has.
- Steps with failed tasks are not used for the rows (their peak is a lower bound); they are listed in the tables file.

## Memory units

Sentinel-1 burst sizes (23811 x 1505 samples), as for Sentinel-1. A stack is measured in **burst equivalents**: size of the `IMG-HH-*-F<swath>` files of the reference date for the selected frames and swaths / 8 bytes / samples of one burst. One ScanSAR swath is about 20.

ALOS-2 has two levels of looks, so three grids:

| Grid | Units | Steps |
|---|---|---|
| `full` | burst equivalents | `read_baseline_burst`, `estimate_slc_offset`, `estimate_swath_frame_offset`, `resample_common_grid`, `mosaic_rdr2geo`, `pair_up`, `form_interferogram`, `mosaic_interferogram` |
| `looks1` | `full` / (1 x 14) | `geo2rdr`, `radar_dem_offset`, `rect_range_offset`, `diff_look_filt`, `diff_look`, `look_geom`: they read the geometry and the first interferogram (`*_1rlks_14alks.*`) |
| `looks` | `full` / final looks | `geocode_los`, `unwrap_*`, `geocode`, ionosphere steps |

Examples (reference date; in `memory_units.txt` of each project):

| Dataset | Swaths | Looks 1, looks 2 | `full` units (burst equivalents) | `looks1` units | `looks` units |
|---|---|---|---|---|---|
| BouldersCreekAlos2D169 | 4 (2 to 5) | 1 x 14, 5 x 2 | 87.8 | 6.27 | 0.627 |
| CameroonAlos2D89 | 2 (4, 5) | 1 x 14, 10 x 4 | 45.4 | 3.24 | 0.081 |
| MerapiAlos2D30 | 2 (2, 3) | 1 x 14, 10 x 4 | 41.9 | 2.99 | 0.075 |
| GrahamAlos2D170 | 2 (3, 4) | 1 x 14, 5 x 2 | 39.5 | 2.82 | 0.282 |
| EurekaAlos2D170 | 1 (3) | 1 x 14, 5 x 2 | 20.1 | 1.44 | 0.144 |
| TamboraAlos2D25 | 1 (4) | 1 x 14, 5 x 2 | 19.5 | 1.39 | 0.139 |

## Findings

- **`geo2rdr`, `diff_look_filt`: 24 bytes per pixel of the 1 x 14 geometry** (lat, lon, height as float64), r 0.99 with the `looks1` units, about 750 MB per unit. BouldersCreekAlos2D169 (6.27 units) needs 6.1 GB per task; at 48 tasks per node that is 290 GB, and 139 of 159 `geo2rdr` tasks died with `Segmentation fault`. The row `800 980` gives 6.9 GB and 24 tasks per node.
- `look_geom` needs 8 and `radar_dem_offset`, `rect_range_offset` 4 bytes per pixel of the same grid (r 0.97 to 0.99).
- **`resample_common_grid`: 10 to 15 GB per task**, r 0.82 with the burst equivalents but mostly a large constant (it follows the largest swath). Tasks failed with GDAL `cannot allocate` (exit 0) whenever a node needed 176 GB or more and never at 150 GB or less: the usable memory of a 192 GB node is about 175 GB (`USABLE_MEMORY_FRACTION = 0.9`).
- `estimate_slc_offset` 2.1 to 4.9 GB; `estimate_swath_frame_offset` (one task) 0.07 GB for one swath, 5.7 to 6.8 GB for more.
- `pair_up`, `form_interferogram`, `mosaic_interferogram`: below 0.08 GB in every stack.
- **Unwrapping:** whirlwind 104 to 132 bytes per pixel of the unwrapped grid for grids of 4.6 Mpixel and more (higher for small grids), snaphu 385. Ratio whirlwind / snaphu for grids of 5 Mpixel and more: **0.28**, the same as for Sentinel-1 (`memory_Sentinel1.md`).
- The burst equivalents come from the raw file sizes. The mosaicked geometry of multi-swath stacks differs from them by up to 17% (BouldersCreekAlos2D169: 102 burst sizes in the 1 x 14 geometry x 14 against 87.8), which is the scatter around the `looks1` fits. The envelope covers it.

## Rows in `job_defaults.cfg`

Applied 2026-12-02: `c_memory s_memory` of the rows below are the suggested values of `memory_Alos2_tables.md` (line covering all runs x 1.3).

| Row | Grid | Runs | `c_memory s_memory` | Memory per task, tasks per node for BouldersCreekAlos2D169 |
|---|---|---|---|---|
| `alos2_read_baseline_burst` | `full` | 23 | 500 5 | 0.9 GB, 48 |
| `alos2_estimate_slc_offset` | `full` | 19 | 3800 25 | 6.0 GB, 28 |
| `alos2_estimate_swath_frame_offset` | `full` | 19 | 4400 120 | 14.9 GB (one task) |
| `alos2_resample_common_grid` | `full` | 19 | 15800 69 | 21.9 GB, 7 |
| `alos2_mosaic_rdr2geo` | `full` | 18 | 2300 0 | 2.3 GB (one task) |
| `alos2_geo2rdr`, `alos2_diff_look_filt`, `alos2_diff_look` | `looks1` | 16 | 800 980 | 6.9 GB, 24 |
| `alos2_radar_dem_offset`, `alos2_rect_range_offset` | `looks1` | 16 | 500 170 | 1.6 GB, 48 |
| `alos2_look_geom` | `looks1` | 16 | 500 330 | 2.6 GB, 48 |
| `alos2_pair_up`, `alos2_form_interferogram`, `alos2_mosaic_interferogram` | `full` | 16 | 500 0 | 0.5 GB, 48 |
| `alos2_geocode_los` | `looks` | 10 | 500 620 | 0.9 GB, 48 |
| `alos2_unwrap_whirlwind` | `looks` | 12 | 500 3600 | 2.8 GB, 48 |
| `alos2_unwrap_snaphu` | `looks` | 3 | 500 18200 | 11.9 GB, 14 |
| `alos2_geocode` | `looks` | 9 | 500 0 | 0.5 GB, 48 |

Not from the tables:

- `alos2_diff_look` (one run) takes the `alos2_diff_look_filt` row: same input grid.
- `alos2_unwrap_snaphu`: the 3 runs have nearly the same size, so there is no slope to fit. 390 bytes per pixel are 14 GB per `looks` unit; x 1.3 = 18200.
- Ionosphere rows (`alos2_ion_*`): one run (ionoEurekaAlos2D170, 1 swath, 0.07 to 1.2 GB). Left at `4000 0`.
- Walltimes are left at 02:00:00: too few large stacks to fit them. The measured and suggested walltimes are in the tables file.

Confidence: 5 stacks above 50 burst equivalents (BouldersCreek and the Cameroon tests), none with tasks per node limited by memory yet. Check the next large run with `check_memory_usage.py`.

## Update

1. `aggregate_resource_usage.py --sensor Alos2 --outdir $MINSAR_HOME/docs --diff --exclude par3CameroonAlos2D89 q1EurekaAlos2D170 q20TamboraAlos2D26`
2. Read "Rows to change" in `memory_Alos2_tables.md`, paste the accepted lines into `job_defaults.cfg`.
3. Update the table above and add a line below.

Update log:

- 2026-12-02: first calibration, 24 logs.
