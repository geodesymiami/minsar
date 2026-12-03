# Walltime of ALOS-2 runs

Elapsed time of the alosStack jobs against the size of the stack. Analysis of 2026-12-03; **nothing is applied**. Method and units as in `walltime_Sentinel1_sacct.md`; the memory counterpart is `memory_Alos2.md`.

## Basis

SLURM accounting on Stampede3, 2026-11-13 to 2026-12-03: 524 step jobs of 27 ALOS-2 projects (18 to 120 burst equivalents), all on `skx-dev`. Size from `memory_units.txt` of each project. The three test projects whose `alosStack.xml` does not match the processed data (`memory_Alos2.md`) are included here with their nominal size.

![ALOS-2 walltime](images/walltime_Alos2.png)

| Step | Grid | Jobs | Projects | Timeouts | Median | 99% | Max | r bursts | r grid | Used / requested (median) | Current `c_walltime s_walltime` | Suggested | Jobs over suggested |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `alos2_read_baseline_burst` | `full` | 42 | 27 | 0 | 00:02:27 | 00:42:50 | 00:52:46 | 0.04 | 0.04 | 2% | 02:00:00 0 | 01:05:00 0 | 0 |
| `alos2_estimate_slc_offset` | `full` | 40 | 26 | 0 | 00:02:54 | 00:13:38 | 00:13:56 | 0.22 | 0.22 | 2% | 02:00:00 0 | 00:25:00 0 | 0 |
| `alos2_estimate_swath_frame_offset` | `full` | 30 | 22 | 0 | 00:01:38 | 00:06:04 | 00:06:13 | 0.58 | 0.58 | 1% | 02:00:00 0 | 00:10:00 00:00:05 | 0 |
| `alos2_resample_common_grid` | `full` | 29 | 21 | 0 | 00:14:39 | 01:03:05 | 01:03:41 | 0.58 | 0.58 | 12% | 04:00:00 0 | 01:35:00 0 | 0 |
| `alos2_mosaic_rdr2geo` | `full` | 27 | 21 | 0 | 00:06:16 | 00:31:15 | 00:35:39 | 0.53 | 0.53 | 5% | 02:00:00 0 | 00:35:00 00:00:15 | 0 |
| `alos2_geo2rdr` | `looks1` | 26 | 20 | 0 | 00:02:41 | 00:17:28 | 00:17:59 | 0.51 | 0.51 | 2% | 02:00:00 0 | 00:20:00 00:01:50 | 0 |
| `alos2_pair_up` | `full` | 26 | 20 | 0 | 00:00:23 | 00:04:02 | 00:04:09 | 0.10 | 0.10 | 0% | 02:00:00 0 | 00:10:00 0 | 0 |
| `alos2_form_interferogram` | `full` | 26 | 20 | 0 | 00:04:27 | 00:27:46 | 00:32:35 | 0.37 | 0.37 | 4% | 02:00:00 0 | 00:45:00 0 | 0 |
| `alos2_mosaic_interferogram` | `full` | 26 | 20 | 0 | 00:00:35 | 00:07:09 | 00:07:41 | 0.33 | 0.33 | 0% | 02:00:00 0 | 00:15:00 0 | 0 |
| `alos2_radar_dem_offset` | `looks1` | 26 | 20 | 0 | 00:00:41 | 00:03:02 | 00:03:11 | 0.25 | 0.25 | 1% | 02:00:00 0 | 00:10:00 0 | 0 |
| `alos2_rect_range_offset` | `looks1` | 26 | 20 | 0 | 00:00:34 | 00:04:12 | 00:04:22 | 0.10 | 0.10 | 0% | 02:00:00 0 | 00:10:00 0 | 0 |
| `alos2_diff_look_filt` | `looks1` | 29 | 19 | 0 | 00:03:28 | 00:12:58 | 00:13:43 | 0.33 | 0.33 | 3% | 02:00:00 0 | 00:20:00 0 | 0 |
| `alos2_look_geom` | `looks1` | 29 | 20 | 0 | 00:00:44 | 00:04:13 | 00:04:18 | 0.00 | 0.00 | 1% | 02:00:00 0 | 00:10:00 0 | 0 |
| `alos2_geocode_los` | `looks` | 31 | 20 | 0 | 00:00:19 | 00:07:39 | 00:09:20 | 0.16 | 0.21 | 0% | 02:00:00 0 | 00:15:00 0 | 0 |
| `alos2_unwrap_snaphu` | `looks` | 9 | 7 | 12 | 00:12:53 | 00:26:25 | 00:26:54 | -0.26 | -0.26 | 47% | 02:00:00 0 | 00:40:00 0 | 0 |
| `alos2_unwrap_whirlwind` | `looks` | 19 | 12 | 0 | 00:03:49 | 00:11:03 | 00:11:05 | -0.41 | 0.07 | 15% | 02:00:00 0 | 00:20:00 0 | 0 |
| `alos2_geocode` | `looks` | 25 | 19 | 0 | 00:01:09 | 00:26:46 | 00:33:53 | 0.35 | 0.35 | 1% | 02:00:00 0 | 00:45:00 0 | 0 |

## Findings

- **All rows ask for 02:00:00** (`resample_common_grid` 04:00:00, cut to the 2 hours of `skx-dev`); the median job uses 0 to 15% of it (`unwrap_snaphu` 47%).
- **The longest steps**: `resample_common_grid` up to 64 minutes, `read_baseline_burst` up to 53 (one task, reads all dates), `mosaic_rdr2geo` 36, `geocode` 34, `form_interferogram` 33.
- **The size explains little** (r 0.0 to 0.58): 20 to 40 jobs per step, most stacks at 20 or 40 burst equivalents, and the elapsed time of the parallel steps depends on how many tasks share a node. Only `estimate_swath_frame_offset`, `mosaic_rdr2geo` and `geo2rdr` get a slope.
- **`unwrap_snaphu`**: 12 of 22 jobs timed out at limits of 22 to 95 minutes (two projects, 2026-11-17 to 19); the 9 completed jobs are the short ones, so the suggested 00:40:00 is too low. No row can be derived for it.
- **`unwrap_whirlwind`**: 19 jobs, all completed within 11 minutes.

The data do not support rows that scale with the size yet. A flat constant per step from the table (99% level x 1.5) would cut the request by half or more for every step except `resample_common_grid`, `read_baseline_burst` and `unwrap_snaphu`; these stay at 02:00:00 until large stacks have run.
