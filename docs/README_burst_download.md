# Burst download (burst2safe and related)

This document complements [architecture_docs/BURST_DOWNLOAD.md](../architecture_docs/BURST_DOWNLOAD.md).

## Curated acquisition exclusions

[`minsar/exclusions/exclude_acquisitions.csv`](../minsar/exclusions/exclude_acquisitions.csv) lists known-bad Sentinel-1 dates (one row per date): `platform`, `relativeOrbit`, `date` (YYYYMMDD), `lat_sn` (`S:N`, same lat half as download `subset.lalo`), and an optional `note`. A line whose first non-whitespace character is `#`, or a row whose `date` starts with `#`, is ignored.

Before writing `SLC/run_burst2stack`, [`burst_download.bash`](../minsar/scripts/burst_download.bash) drops dates that match the project **relative orbit** and whose download extent **latitude overlaps** `lat_sn` (via [`exclude_acquisitions.py`](../minsar/utils/exclude_acquisitions.py)). Matching dates are never fetched. This is separate from template `minsar.excludeDates` (post-download delete) and from MPC `remove_problem_data.py` / burst2safe `date_to_remove`.

At the same place it drops dates whose bursts start between 2025-04-29 19:40:10 and 2025-05-01 19:33:34 UTC (degraded burst synchronisation, MPC disclaimer #273), so they are not downloaded. The window is defined once, in [`remove_problem_data.py`](../minsar/scripts/remove_problem_data.py), which still removes such data found in the download directory.

## burst_download.bash: dates at once

`burst_download.bash` runs one `burst2stack` per date, several dates at once (`xargs -P`). A date takes about 30–50 s at ASF's burst extractor, nearly independent of its burst count; only the SAFE creation (one core per date) grows with the bursts. The dates at once are `--parallel / median bursts per date`, capped at `--dates-at-once` (default 20). `--parallel` caps the burst requests in flight: 200 on a compute node, 30 on a login node. The value used is in `num_parallel.txt`.

Before (December 2026) it was `30 / largest bursts per date` everywhere: 15 dates at once with 2 bursts per date, but one date at a time with 17 (Galapagos, ~210 min per 100 dates on a 48-core node), and a single large date slowed a whole run (EtnanewSenD124, mostly 6 bursts, one date with 18). Measured after the change: Galapagos D128 (17 bursts, 11 dates at once) about 20 min per 100 dates, 10× faster; GrahamSenD13 (3 bursts, 20 at once) 5 min instead of 12, 2.4× faster. Memory is no limit (~0.2 GB per burst being processed); the SAFE step slows when many dates write at once (57 s to 82 s per 17-burst date from 5 to 10 dates at once).

Burst download on a compute node vs. `--download-method slc` on a login node (6 scenes at once, ~30 min per 100 scenes):

| Bursts per date | Burst, compute node (min per 100 dates) |
|---|---|
| 1–3 | 3–5 |
| 6 | ~10 (estimate) |
| 17 | ~20 |
| ~27 (full frame) | ~35–40 (estimate), about as slow as SLC |

Bursts are faster for every AOI up to about two thirds of a frame and use about 6× less disk; add the queue wait of the job (0–25 min). Use `slc` only for full-frame AOIs, where a burst download fails for the AOI (e.g. AOIs in two frames, issues #75, #76, #88), or to update a stack that was made from SLCs (the stack options include the download directory).

## burst_download.bash: dates excluded from the stack

Every date `burst_download.bash` drops before stacking is listed in **`SLC/dates_excluded_from_stack.txt`**, one line per date: `YYYYMMDD  REASON  DETAIL`. Its SLC products are deleted when the line is written, and the script prints one line per reason, e.g. `Excluded 6 date(s) from stack (aoi_coverage): BURST/dates_excluded_from_stack.txt`.

```
20150706  aoi_coverage      aoi_covered=0.009 expected=1.000 bursts=1
20260418  no_burst_at_asf   missing=IW2
20260320  missing_subswath  missing=IW2
20260601  aoi_not_covered
```

| Reason | Meaning |
|--------|---------|
| `no_burst_at_asf` | A required subswath has no burst at ASF, even in the widest box |
| `missing_subswath` | A required subswath is still missing after the lon-only extension |
| `aoi_coverage` | The bursts cover less than 95% of the AOI fraction that the median date covers, also after re-stacking |
| `aoi_not_covered` | The SLC slice the bursts were cut from does not cover the AOI |

The checks write their results under **`SLC/coverage_check/`**. These files describe the SAFEs as checked; they are not decisions, and a date listed there may stay in the stack (e.g. `extra_azimuth_bursts.txt`).

| Check | File in `SLC/coverage_check/` |
|-------|-------------|
| Missing IW subswath vs modal/reference set | `missing_subswath.txt` (`YYYYMMDD missing=IW1`) |
| Missing subswath without any burst at ASF | `no_burst_at_asf.txt` |
| AOI coverage below 95% of the median date | `aoi_coverage.txt` (`YYYYMMDD aoi_covered=0.009 expected=1.000 bursts=1`) |
| Bursts outside the AOI (along-track extras); kept | `extra_azimuth_bursts.txt` (`YYYYMMDD extra=1`) |
| Parent SLC slice does not cover the AOI | `aoi_not_covered.txt` (`YYYYMMDD`) |

Before stack steps, **`minsarApp.bash`** deletes what is left of the excluded dates: `SLC/` products, **`secondarys/`**, **`coreg_secondarys/`**, `interferograms/`, `merged/`, matching **`configs/`** / **`baselines/`**, and their lines in **`run_files/`** (from run step 2 onward). It prints `Removed YYYYMMDD from ...` only when something was left to delete.

When a date still fails at `run_04` with missing subswath files, `check_job_outputs.py` drops it and logs it in **`SLC/dates_excluded_at_run_04.txt`** (same format).

## burst_download.bash: AOI vs burst footprints

After all per-date `burst2stack` commands finish, `minsar/scripts/burst_download.bash` converts the **original** AOI extent (`extent_orig` from your polygon, not the overlap-extension padding) to S:N,W:E bounds and runs:

`check_if_bursts_includeAOI.py <bbox> 'SLC/*.tif*'`

It writes **`SLC/coverage_check/aoi_not_covered.txt`**: one **`YYYYMMDD`** per line for dates whose footprint union does **not** fully cover the bbox AOI. These dates are excluded (`aoi_not_covered`). The footprint of a burst GeoTIFF is read from its companion XML and is that of the SLC slice the burst was cut from, so this check is much weaker than `aoi_coverage`.

To skip this step (no `check_if_bursts_includeAOI.py`, no pruning), run `burst_download.bash` with **`--no-check-bursts-includeAOI`**.

## burst_download.bash: subswath coverage repair

After the main `burst2stack` pass (and the uniform AOI-extension loop for overlap errors), `burst_download.bash` runs **`check_burst_stack_coverage.py`** unless **`--no-check-subswath-coverage`** is set. It inspects each `SLC/*.SAFE` against the **original** AOI bbox (`extent_orig`).

The burst footprints come from the geolocation grid of the SAFE annotation XMLs (the measurement TIFFs and the per-burst GeoTIFFs carry no usable footprint). `aoi_covered` is the fraction of the AOI inside the footprints of a date. A date is flagged when it covers less than 95% (`MIN_RELATIVE_AOI_COVERAGE`) of what the median date covers; the burst count alone does not matter. Example: in ChilesSenD142 (AOI 0.60:0.89,-78.19:-77.75), half of the dates have bursts 303930–303933 (AOI covered 1.000) and the other half 303931–303933, because their data take starts one burst later (0.996, a sliver at the northern edge is missing). Both kinds are kept, as in a stack from SLCs; six dates with one burst (0.009) are excluded.

**Repair:**

0. **ASF data gaps** — one listing with the widest box (`SLC/asf_burst_listing_widest.txt`). A date whose missing subswath has no burst there is a data gap that widening cannot fix: it is excluded (`no_burst_at_asf`) without widening or download rounds (e.g. HawaiiSenD87 20260418: one IW1 burst at ASF, no IW2).
1. **Lon-only extension** — for the remaining dates, widen W and E only (lat unchanged) in steps of `0.02` deg up to `0.15` deg; re-fetch ASF listing; remove and re-run `burst2stack` for affected dates. Log: `SLC/burst2stack_lon_extension.log`. Dates still missing a subswath are excluded (`missing_subswath`). Final stacking extent: `SLC/burst2stack_extent.txt`; when the widening fixed no date, it stays the extent from before the widening.
2. **Azimuth trim / homogenize** — re-run `burst2stack` with `extent_final` for dates in `coverage_check/aoi_coverage.txt`, and, only when the extent was extended in this run, for dates in `coverage_check/extra_azimuth_bursts.txt`. Without an extension, dates with extra azimuth bursts are left as downloaded. A widening that fixed no date does not count as an extension, so one dropped date does not re-stack every other date.
3. **Drop low-coverage dates** — a date still in `coverage_check/aoi_coverage.txt` after step 2 (ASF has no other bursts in the AOI) is excluded (`aoi_coverage`).
4. **`check_file_size.py SLC`** — report any remaining burst-count outliers (warning only).

Example of step 3: [burst_issues_GalapagosSenD128.md](burst_issues_GalapagosSenD128.md) lists five dates where the second SLC slice of the pass does not exist at ASF or Copernicus, so its bursts cannot be downloaded.

Skip with **`--no-check-subswath-coverage`**. Lon repair requires re-fetching the ASF listing (do not use `--skip-listing`).

With an explicit **`topsStack.subswath`** list (e.g. `1 2 3`), `generate_download_command.py` widens the download box in longitude (AOI latitudes, ~330 km beyond the AOI on each side; `asf.relativeOrbit` keeps one track) and passes **`--aoi S:N,W:E`**, so the coverage check and AOI pruning use the AOI, not the widened box. `topsStack.subswath = auto` downloads the AOI bursts only.

### Other “removed date” logs (different meaning)

| File | Source | Meaning |
|------|--------|--------|
| `SLC/dates_removed.txt` | `check_SAFE_completeness.py` | Incomplete `.SAFE` directories (missing or empty manifest, any file listed in `manifest.safe` (e.g. after a scratch purge), annotation XML, measurement TIFF, or `preview/map-overlay.kml`). Those dates are downloaded again. Not geometric AOI coverage. |
| `SLC/burst_files_removed.txt` | `check_burst_files.py` | Unreadable burst `*.tiff`/`*.xml` (e.g. truncated by a SLURM timeout) for dates without a `.SAFE`, as `YYYYMMDD  filename  reason`. Deleted before `burst2stack` runs, so only those files are downloaded again. |
| `removed_dates_*.txt` | `check_burst2safe_job_outputs.py` | Dates inferred from burst2safe stderr problem strings; deletes matching paths under the job directory. |

## SWEETS / isce3 SAFE download (`sweets_download.py`)

MinSAR’s isce3 path downloads burst SLCs via `minsar/utils/sweets_product_download.py`. When ASF has no burst product for a track/swath/polarization on a given pass, or relative burst IDs cannot be filled, that acquisition is **skipped** and the workflow continues.

Skipped acquisitions are appended to **`data/missing_bursts.txt`** (next to the `.SAFE` directories), one line per date:

```text
20170415 orbit=003227 IW2 VV  No bursts found for orbit 3227, swath IW2, polarization VV. ...
```

`check_sweets_download.py` expects only acquisitions that survived the search; it does not fail on dates listed in `missing_bursts.txt`.

## check_burst2safe_job_outputs.py

Used to validate burst2safe job outputs and optionally clean problem dates; see script help and [architecture_docs/BURST_DOWNLOAD.md](../architecture_docs/BURST_DOWNLOAD.md).
