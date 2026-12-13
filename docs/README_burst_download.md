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

## burst_download.bash: AOI vs burst footprints

After all per-date `burst2stack` commands finish, `minsar/scripts/burst_download.bash` converts the **original** AOI extent (`extent_orig` from your polygon, not the overlap-extension padding) to S:N,W:E bounds and runs:

`check_if_bursts_includeAOI.py <bbox> 'SLC/*.tif*'`

This writes:

- **`SLC/dates_not_including_AOI.txt`** — one **`YYYYMMDD`** per line (sorted) for dates whose burst GeoTIFF footprint union does **not** fully cover the bbox AOI.

Then `burst_download.bash` removes matching paths under `SLC/` for each `YYYYMMDD` (pattern `*${ymd}T*`).

To skip this step (no `check_if_bursts_includeAOI.py`, no pruning), run `burst_download.bash` with **`--no-check-bursts-includeAOI`**.

## burst_download.bash: subswath coverage repair

After the main `burst2stack` pass (and the uniform AOI-extension loop for overlap errors), `burst_download.bash` runs **`check_burst_stack_coverage.py`** unless **`--no-check-subswath-coverage`** is set.

It inspects each `SLC/*.SAFE` against the **original** AOI bbox (`extent_orig`):

| Check | Output file |
|-------|-------------|
| Missing IW subswath vs modal/reference set | `SLC/dates_missing_subswath.txt` (`YYYYMMDD missing=IW1`) |
| Burst count differs from modal | `SLC/dates_inconsistent_burst_count.txt` |
| Measurement TIFF footprints outside AOI (along-track extras) | `SLC/dates_extra_azimuth_bursts.txt` |

**Repair:**

0. **ASF data gaps** — one listing with the widest box (`SLC/asf_burst_listing_widest.txt`). A date whose missing subswath has no burst there is a data gap that widening cannot fix: it is written to `SLC/dates_no_burst_at_asf.txt`, removed from `SLC/` and added to `SLC/dates_unfixable_partial_swath.txt`, without widening or download rounds (e.g. HawaiiSenD87 20260418: one IW1 burst at ASF, no IW2).
1. **Lon-only extension** — for the remaining dates, widen W and E only (lat unchanged) in steps of `0.02` deg up to `0.15` deg; re-fetch ASF listing; remove and re-run `burst2stack` for affected dates. Log: `SLC/burst2stack_lon_extension.log`. Final stacking extent: `SLC/extent_stack.txt`; when the widening fixed no date, it stays the extent from before the widening.
2. **Azimuth trim / homogenize** — re-run `burst2stack` with `extent_final` for dates with inconsistent burst counts, and, only when the extent was extended in this run, for dates with extra azimuth bursts. Without an extension, dates listed in `SLC/dates_extra_azimuth_bursts.txt` are left as downloaded. A widening that fixed no date does not count as an extension, so one dropped date does not re-stack every other date.
3. **Drop unfixable burst-count dates** — if a date is still listed in **`SLC/dates_inconsistent_burst_count.txt`** after homogenization (ASF has no additional bursts in the AOI), it is appended to **`SLC/dates_unfixable_partial_swath.txt`**, removed from **`SLC/`**, and logged in **`SLC/removed_bursts_missing.txt`** (e.g. `20260601 missing=inconsistent_burst_count`).
4. **`check_file_size.py SLC`** — report any remaining burst-count outliers (warning only).

Example of step 3: [burst_issues_GalapagosSenD128.md](burst_issues_GalapagosSenD128.md) lists five dates where the second SLC slice of the pass does not exist at ASF or Copernicus, so its bursts cannot be downloaded.

Dates still missing a subswath after max lon extension are listed in **`SLC/dates_unfixable_partial_swath.txt`**, then **removed from `SLC/`** automatically (same as AOI-pruned dates). Each removed date is also appended to **`SLC/removed_bursts_missing.txt`** with the missing IW subswath(s), e.g. `20260320 missing=IW2`. Before stack steps, **`minsarApp.bash`** also removes those dates from **`secondarys/`**, **`coreg_secondarys/`**, matching **`configs/`** / **`baselines/`**, and prunes **`run_files/`** (from run step 2 onward) when present. It also honors a leftover **`SLC/dates_inconsistent_burst_count.txt`** from an earlier download.

Skip with **`--no-check-subswath-coverage`**. Lon repair requires re-fetching the ASF listing (do not use `--skip-listing`).

With an explicit **`topsStack.subswath`** list (e.g. `1 2 3`), `generate_download_command.py` widens the download box in longitude (AOI latitudes, ~330 km beyond the AOI on each side; `asf.relativeOrbit` keeps one track) and passes **`--aoi S:N,W:E`**, so the coverage check and AOI pruning use the AOI, not the widened box. `topsStack.subswath = auto` downloads the AOI bursts only.

### Other “removed date” logs (different meaning)

| File | Source | Meaning |
|------|--------|--------|
| `SLC/removed_bursts_missing.txt` | `burst_download.bash`, `minsarApp.bash`, `check_job_outputs.py` | Dates removed from the stack because required IW subswath(s) were missing (`YYYYMMDD missing=IWn`). |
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
