# Burst Download and burst2stack (burst_download.bash)

This document describes the architecture of `burst_download.bash`: per-date ASF burst discovery, burst2stack command generation, and SLURM-restart-safe execution. See also [docs/README_burst_download.md](../docs/README_burst_download.md) for the burst2safe path and grouping rules.

## Purpose

- Run ASF burst listing to discover available dates.
- Write one burst2stack command per date and run them in parallel via xargs.
- When run as a SLURM job with auto-restart on timeout: skip dates that already have complete `.SAFE` directories; remove incomplete SAFEs so interrupted dates are re-run.

## Script and location

| Script | Location | Role |
|--------|----------|------|
| burst_download.bash | minsar/scripts/burst_download.bash | Main entry: listing → run file → filter → xargs |
| check_SAFE_completeness.py | minsar/scripts/check_SAFE_completeness.py | Remove incomplete .SAFE dirs (required files missing) |
| generate_download_command.py | minsar/scripts/generate_download_command.py | Produces download_burst2safe.sh, burst2stack_cmd.sh, **download_burst2stack.sh** |
| download_burst2stack.sh | (generated in work dir) | Executable script running burst_download.bash with --relativeOrbit, --intersectsWith, --start-date, --end-date, --parallel, --dir |

## Prerequisites

- Run `generate_download_command.py` first so `download_burst2safe.sh` and `burst2stack_cmd.sh` exist in the work directory.
- `asf_download.sh` and `burst2stack` on PATH (or equivalent).

## Data flow

```mermaid
flowchart TD
    A[Run asf_download --print] --> B[asf_burst_listing.txt]
    B --> C[Parse dates, write run_burst2stack]
    C --> D[check_SAFE_completeness: remove incomplete SAFEs]
    D --> E[Filter run_burst2stack by existing complete SAFEs]
    E --> F{run_burst2stack empty?}
    F -->|yes| G[Exit 0]
    F -->|no| H[xargs: run burst2stack per line]
    H --> I[Done]
```

1. **Listing:** Execute the first (--print) line from `download_burst2safe.sh` → `SLC/asf_burst_listing.txt`.
2. **Parse:** Data lines start with `YYYY-MM-DD`; use `grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}'` and `sed -E` (portable; no grep -oP).
3. **run_burst2stack:** One line per date: `burst2stack ... 2> burst2stack_YYYYMMDD.e`. Rel-orbit and extent parsed from `burst2stack_cmd.sh`. Per-date stderr only goes to `SLC/burst2stack_YYYYMMDD.e` (e.g. burst2stack_20141022.e).
4. **4a – Incomplete SAFEs:** Run `check_SAFE_completeness.py "$slc_dir"`. Removes `.SAFE` dirs missing required paths (e.g. `preview/map-overlay.kml`), logs to `SLC/dates_removed.txt`. Handles timeout mid-write on SLURM restart.
5. **4b – Filter:** For each remaining `*.SAFE` in `$slc_dir`, extract date from name (`S1A_IW_SLC__1SDV_YYYYMMDDTHHMMSS_...` → `YYYY-MM-DD`) and remove lines with `--start-date YYYY-MM-DD ` from run_burst2stack. If file empty, exit 0.
6. **Run:** `xargs -P "$num_parallel" -I {} bash -c 'cd SLC && {}' < run_burst2stack`. Parallelism = max(1, parallel / max_bursts_per_date).
7. **Post-run verification and retry (Option A):** Run `check_SAFE_completeness.py` again (remove incomplete SAFEs from main pass). Compare expected dates (from run_burst2stack) vs actual complete SAFEs. Write `burst2stack_failures.txt` (one line per failed date: `YYYY-MM-DD  reason`), write `run_burst2stack_rerun` with burst2stack commands for failed dates. If non-empty: one retry pass via xargs, then run `check_SAFE_completeness.py` again (remove incomplete SAFEs from retry so re-verify correctly flags failures), then re-verify and rebuild failures/rerun files. If any still fail: print message and manual rerun command.
8. **Coverage checks and excluded dates:** `check_burst_stack_coverage.py` (subswaths, bursts in the AOI) with lon-only repair and re-stacking, then `check_if_bursts_includeAOI.py`. Dates that stay bad are written to `SLC/dates_excluded_from_stack.txt` and their SLC products deleted. See [Coverage checks and excluded dates](#coverage-checks-and-excluded-dates).

## asf_burst_listing.txt format

- Header and preamble lines (timestamp, "Found N results", etc.).
- Data lines: start with `YYYY-MM-DDTHH:MM:SSZ`; comma-separated; burst column may contain commas, so use line-start regex for dates, not CSV.

## CLI

```
burst_download.bash [--relativeOrbit N] [--intersectsWith POL] [--start-date DATE] [--end-date DATE] \
  [--work-dir DIR] [--slc-dir DIR | --dir DIR] [--parallel N] [--skip-listing] \
  [--no-check-bursts-includeAOI] [--no-check-subswath-coverage] [--exclude-season MMDD-MMDD] [--help]
```

### Options and defaults

| Option | Default | Notes |
|--------|---------|-------|
| --relativeOrbit | (from script) | Required for standalone mode |
| --intersectsWith | (from script) | AOI polygon; required for standalone mode |
| --start-date | 2000-01-01 | YYYY-MM-DD |
| --end-date | 2099-12-31 | YYYY-MM-DD |
| --work-dir | . | Work directory |
| --slc-dir / --dir | SLC | SLC output directory |
| --parallel | 20 | Max parallel burst2stack jobs |
| --skip-listing | off | Use existing asf_burst_listing.txt |
| --no-check-bursts-includeAOI | off | Skip check_if_bursts_includeAOI.py and AOI pruning |
| --exclude-season | (none) | Exclude recurring inclusive MMDD-MMDD window (supports New Year wrap), e.g. 1005-0320 |

**Template mode:** Use `download_burst2safe.sh` and `burst2stack_cmd.sh` (from generate_download_command.py). **Standalone mode:** Pass both `--relativeOrbit` and `--intersectsWith`; no generated scripts needed.

## Example: how to run

**1. Create the work directory and generate download scripts** (once per project):

```bash
cd $SCRATCHDIR/MyProject
generate_download_command.py $TE/MyTemplate.template --delta-lat 0.0 --delta-lon 0.0
```

This creates `download_burst2safe.sh`, `burst2stack_cmd.sh`, and **download_burst2stack.sh** in the current directory.

**2. Run burst_download.bash:**

Template mode (uses download_burst2safe.sh and burst2stack_cmd.sh):

```bash
$MINSAR_HOME/minsar/scripts/burst_download.bash --work-dir $SCRATCHDIR/MyProject --parallel 4
```

Standalone mode (use generated **download_burst2stack.sh** or pass options):

```bash
# After generate_download_command, run:  ./download_burst2stack.sh
# Or invoke manually:
$MINSAR_HOME/minsar/scripts/burst_download.bash --relativeOrbit 36 --intersectsWith='Polygon((25.32 36.33, 25.49 36.33, 25.49 36.49, 25.32 36.49, 25.32 36.33))' --start-date 2014-10-01 --end-date 2015-12-31 --parallel 20 --dir SLC
$MINSAR_HOME/minsar/scripts/burst_download.bash --relativeOrbit 35 --intersectsWith='Polygon((-121.84 36.2, -121.8 36.2, -121.8 36.28, -121.84 36.28, -121.84 36.2))' --start-date 2016-01-01 --end-date 2026-04-10 --exclude-season 1005-0320 --parallel 20 --dir SLC
```

Restart (skip re-fetching listing):

```bash
$MINSAR_HOME/minsar/scripts/burst_download.bash --work-dir $SCRATCHDIR/MyProject --skip-listing --parallel 4
```

**3. Optional: run as a SLURM job** (e.g. skx-dev, auto-restart on timeout):

```bash
cd $SCRATCHDIR/MyProject
sbatch --partition=skx-dev --time=02:00:00 --wrap="bash $MINSAR_HOME/minsar/scripts/burst_download.bash --work-dir $PWD --parallel 4"
```

- `--work-dir`: directory containing download_burst2safe.sh and burst2stack_cmd.sh (default: `.`).
- `--slc-dir`: SLC directory (default: `SLC`).
- `--parallel`: max parallel burst2stack jobs (default: 20).
- `--skip-listing`: use existing asf_burst_listing.txt; do not run asf_download --print.

## SLURM restart (e.g. skx-dev, auto-restart on timeout)

- **Goal:** On restart, do not re-run burst2stack for dates that already have complete `.SAFE` directories.
- **Edge case:** On timeout, burst2stack may be mid-write, leaving an incomplete `.SAFE`. Step 4a removes incomplete SAFEs so that date is re-run on restart.
- **Order:** Write run_burst2stack → check_SAFE_completeness.py → filter by existing complete SAFEs → xargs.
- **Optional:** SLURM job wrapper with #SBATCH for skx-dev, walltime; call burst_download.bash with --work-dir, --parallel.

## Failure and rerun output files (under $slc_dir)

| File | Purpose |
|------|---------|
| burst2stack_failures.txt | One line per failed date: `YYYY-MM-DD  reason` (e.g. "no SAFE produced", "no SAFE produced (retry)") |
| run_burst2stack_rerun | Burst2stack commands for failed dates; same format as run_burst2stack (with per-date stderr to .e); use for manual rerun |
| burst2stack_YYYYMMDD.e | Per-date stderr from burst2stack (under SLC/), e.g. burst2stack_20141022.e |

The script runs one retry pass automatically. To rerun manually:
```bash
xargs -P N -I {} bash -c 'cd SLC && {}' < SLC/run_burst2stack_rerun
```

## burst2stack options

- `--extent`: bounds as W S E N (lon_min, lat_min, lon_max, lat_max). From polygon `Polygon((25.32 36.33, 25.49 36.33, 25.49 36.49, 25.32 36.49, 25.32 36.33))` → extent `25.32 36.33 25.49 36.49`.
- Per date: `--start-date YYYY-MM-DD --end-date YYYY-MM-DD` (end = start + 1 day).
- Other: `--rel-orbit`, `--pols`, `--swaths`, `--mode`, `--min-bursts`, `--all-anns`, `--keep-files`.

## Coverage checks and excluded dates

After all per-date `burst2stack` commands complete (and after retries / AOI-extension loop), `burst_download.bash` checks the SAFEs against the **original** AOI (`extent_orig` from `--intersectsWith`, or `--aoi`), not the overlap-extension `extent` used for retried `burst2stack` calls.

Check results (what the SAFEs look like; a listed date may stay in the stack) go to `SLC/coverage_check/`. Decisions (dates dropped from the stack) go to one file, `SLC/dates_excluded_from_stack.txt`.

```mermaid
flowchart TD
    A[check_burst_stack_coverage.py] --> B{missing subswath?}
    B -->|no burst at ASF in widest box| X1[exclude: no_burst_at_asf]
    B -->|yes| C[lon-only extension, re-run burst2stack]
    C -->|still missing| X2[exclude: missing_subswath]
    B -->|no| D{AOI coverage below 95% of the median date?}
    C -->|fixed| D
    D -->|yes| E[re-stack with extent_final]
    E -->|still low| X3[exclude: aoi_coverage]
    D -->|no| F[check_if_bursts_includeAOI.py]
    E -->|fixed| F
    F -->|parent SLC slice does not cover AOI| X4[exclude: aoi_not_covered]
```

1. **`check_burst_stack_coverage.py AOI SLC`** (skip with `--no-check-subswath-coverage`) writes `SLC/coverage_check/missing_subswath.txt`, `aoi_coverage.txt` and `extra_azimuth_bursts.txt`. Burst footprints come from the geolocation grid of the SAFE annotation XMLs (`_burst_footprints_from_annotation`; measurement TIFFs and per-burst GeoTIFFs carry no usable footprint). A date is listed in `aoi_coverage.txt` when the AOI fraction inside its footprints is below `MIN_RELATIVE_AOI_COVERAGE` (0.95) of the median date; the burst count alone does not matter. Example: ChilesSenD142 dates whose data take starts one burst later (3 bursts, AOI covered 0.996) are kept next to dates with 4 bursts (1.000); dates with one burst (0.009) are excluded.
2. **Repair and exclusion** in `burst_download.bash`: data gaps at ASF (`coverage_check/no_burst_at_asf.txt`), lon-only extension (`burst2stack_lon_extension.log`, final extent in `burst2stack_extent.txt`), re-stacking of low-coverage dates. Dates that stay bad are excluded by `_exclude_dates_in_check_file CHECK_FILE REASON`, which appends `YYYYMMDD  REASON  DETAIL` to `dates_excluded_from_stack.txt`, deletes `SLC/*${ymd}T*` and prints one summary line per reason.
3. **`check_if_bursts_includeAOI.py AOI "SLC/*.tif*"`** (skip with `--no-check-bursts-includeAOI`) groups TIFFs by acquisition date and writes `SLC/coverage_check/aoi_not_covered.txt` (one `YYYYMMDD` per date whose footprint union does not cover the AOI). These dates are excluded with reason `aoi_not_covered`. The footprint of a burst GeoTIFF comes from its companion XML and is that of the parent SLC slice, so this check is much weaker than `aoi_coverage`.
4. **`minsarApp.bash`** calls `remove_excluded_dates_from_stack` (`minsar/lib/minsarApp_specifics.sh`) after download, before creating run files and before the ifgram step. It deletes what is left of each excluded date in `SLC/`, `secondarys/`, `coreg_secondarys/`, `coarse_interferograms/`, `interferograms/`, `merged/`, `configs/`, `baselines/` and `run_files/` (from run step 2 onward), and prints `Removed YYYYMMDD from ...` only when something was left.
5. **`check_job_outputs.py`** (run_04 `fullBurst_geo2rdr`) drops dates that still reach run_04 although listed in `dates_excluded_from_stack.txt`, or fail with missing subswath files, and logs them with `putils.log_excluded_date` to `SLC/dates_excluded_at_run_04.txt`.

| File | Purpose |
|------|---------|
| `SLC/dates_excluded_from_stack.txt` | Every date dropped before stacking: `YYYYMMDD  REASON  DETAIL`, reasons `no_burst_at_asf`, `missing_subswath`, `aoi_coverage`, `aoi_not_covered`. Rewritten on each `burst_download.bash` run. |
| `SLC/dates_excluded_at_run_04.txt` | Dates dropped at run_04 by `check_job_outputs.py`, same format (`excluded_before`, `missing_subswath`). |
| `SLC/coverage_check/*.txt` | Check results: `missing_subswath.txt`, `no_burst_at_asf.txt`, `aoi_coverage.txt` (`aoi_covered=F expected=F bursts=N`), `extra_azimuth_bursts.txt` (kept dates with bursts outside the AOI), `aoi_not_covered.txt`. |
| `SLC/burst2stack_extent.txt` | Extent (W S E N) of the final `burst2stack` runs. |

Distinct from `dates_removed.txt` (incomplete `.SAFE`, downloaded again, from `check_SAFE_completeness.py`) and `removed_dates_*.txt` (from `check_burst2safe_job_outputs.py`).

## Related docs

- [docs/README_burst_download.md](../docs/README_burst_download.md) – burst2safe grouping, check_burst2safe_job_outputs.py, burst_download.bash usage.
- [FILE_STRUCTURE.md](FILE_STRUCTURE.md) – Script locations.
