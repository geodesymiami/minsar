# Walltime of ALOS-2 runs

Job walltime of the alosStack steps and the `c_walltime s_walltime` rows of `minsar/defaults/job_defaults.cfg` derived from them, **applied 2026-12-05**. MiaplPy runs of ALOS-2 are not included yet. The memory counterpart is `memory_Alos2.md`; the Sentinel-1 analyses are `walltime_Sentinel1.md` (logs) and `local_walltime_Sentinel1.md` (SLURM accounting).

## Basis

- **SLURM accounting** on Stampede3, 2026-11-13 to 2026-12-03: completed and timed-out step jobs of 33 ALOS-2 projects, all on `skx-dev`.
- **`walltimes_memory.log`** of every ALOS-2 project (project directory and `mintpy*/pic/`; identical lines counted once): `MaxWall`, the longest task. All tasks of a job start together, so it is the job walltime without the start-up (about 15 s).
- Stacks of 18 to 120 burst equivalents, most at 20 or 40. The largest processed stack is BoulderCreekAlos2D169 (88 burst equivalents, 2026-12-03); it gives the maximum of 9 steps.

The plot shows the accounting data up to 2026-12-03:

![ALOS-2 walltime](images/walltime_Alos2.png)

## Rows

Size explains little (r 0.0 to 0.58 against `full`, `looks1` or `looks` units), so every row is a flat constant: `c_walltime` = 1.5 x the larger of the 99% level and max / 1.2, rounded up to 5 minutes, at least 10 minutes; `s_walltime` = 0.

| Row | Jobs + logs | Projects | Median | Max (project) | Before | Applied |
|---|---|---|---|---|---|---|
| `alos2_read_baseline_burst` | 48 + 37 | 33 | 00:02:07 | 00:53:41 (BouldersCreekAlos2D169) | 02:00:00 | 01:20:00 |
| `alos2_estimate_slc_offset` | 45 + 35 | 32 | 00:02:23 | 00:13:56 | 02:00:00 | 00:25:00 |
| `alos2_estimate_swath_frame_offset` | 33 + 31 | 26 | 00:00:25 | 00:06:13 | 02:00:00 | 00:10:00 |
| `alos2_resample_common_grid` | 33 + 31 | 26 | 00:12:43 | 01:03:41 (par3CameroonAlos2D89) | 04:00:00 | 02:00:00 |
| `alos2_mosaic_rdr2geo` | 31 + 32 | 26 | 00:06:08 | 00:39:27 (BouldersCreekAlos2D169) | 02:00:00 | 01:00:00 |
| `alos2_geo2rdr` | 30 + 31 | 25 | 00:02:45 | 00:17:59 (BoulderCreekAlos2D169) | 02:00:00 | 00:30:00 |
| `alos2_pair_up` | 29 + 31 | 24 | 00:00:19 | 00:04:09 | 02:00:00 | 00:10:00 |
| `alos2_form_interferogram` | 29 + 31 | 24 | 00:03:03 | 00:32:35 (BoulderCreekAlos2D169) | 02:00:00 | 00:45:00 |
| `alos2_mosaic_interferogram` | 29 + 31 | 24 | 00:00:20 | 00:07:41 | 02:00:00 | 00:10:00 |
| `alos2_radar_dem_offset` | 29 + 31 | 24 | 00:00:33 | 00:03:11 | 02:00:00 | 00:10:00 |
| `alos2_rect_range_offset` | 29 + 31 | 24 | 00:00:24 | 00:04:22 | 02:00:00 | 00:10:00 |
| `alos2_diff_look_filt` | 32 + 31 | 23 | 00:02:52 | 00:13:43 (BoulderCreekAlos2D169) | 02:00:00 | 00:20:00 |
| `alos2_look_geom` | 32 + 33 | 24 | 00:00:32 | 00:04:18 | 02:00:00 | 00:10:00 |
| `alos2_geocode_los` | 34 + 33 | 24 | 00:00:14 | 00:09:20 (BoulderCreekAlos2D169) | 02:00:00 | 00:15:00 |
| `alos2_unwrap_whirlwind` | 20 + 23 | 15 | 00:02:54 | 00:26:54 (BoulderCreekAlos2D169) | 02:00:00 | 00:35:00 |
| `alos2_geocode` | 28 + 31 | 23 | 00:00:28 | 00:33:53 (BoulderCreekAlos2D169) | 02:00:00 | 00:45:00 |

- `alos2_resample_common_grid` gets 02:00:00, not the computed 01:35:00; the 04:00:00 before was cut to the 2 h of `skx-dev` anyway.
- `alos2_unwrap_snaphu` stays at 02:00:00: 12 of 21 jobs timed out (par2CameroonAlos2D89, par3CameroonAlos2D89; limits 22 to 95 minutes); the completed ones reach 1 h 01 min.
- `alos2_diff_look` and the `alos2_ion_*` rows stay at 02:00:00: one run (ionoEurekaAlos2D170), longest step 12 minutes.

## Caveats

- 20 to 40 jobs per step; one stack above 50 burst equivalents.
- `read_baseline_burst` is one task over all dates; its time grows with the number of dates, not the area.
- Walltimes are for Stampede3 `skx-dev`; other queues scale with `WALLTIME_FACTOR` of `queues.cfg`.

## Update log

- 2026-12-03: survey from SLURM accounting; nothing applied.
- 2026-12-05: accounting and logs combined, BoulderCreekAlos2D169 added; rows above applied.
