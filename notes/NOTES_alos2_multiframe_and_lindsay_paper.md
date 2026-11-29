# ALOS-2 notes: multi-frame test and Lindsay et al. 2026 landslides (written 2026-11-28)

Not in git on purpose. Start a new Claude session with: "Read /scratch/05861/tg851601/NOTES_alos2_multiframe_and_lindsay_paper.md and continue".

## 1. What uncompress_archives.bash does
- `minsar/utils/uncompress_archives.bash` only runs the lines of `SLC_ORIG/run_01_uncompress_commands` at most N (default 5) at a time. No unzipping itself.
- Each line calls `minsar/utils/uncompress_and_rename_data.py`: unzip into `SLC_ORIG/<granule>/`, read date from `summary.txt`, move into `SLC/YYMMDD/`, move the zip to `SLC_ORIG/ARCHIVED_FILES/`.
- For ALOS-2 with `--download-method slc-unpack` (or `slc-unpack-login`) download and unpack are ONE job (`asf_search_args.py --post-download-cmd 'uncompress_and_rename_data.py {} --output-dir SLC --alos-stack'`). So unzip is already merged into the download step.
- `unpack_SLCs.py` -> uncompress_archives is only a fallback: `minsarApp.bash` ~line 904 runs it if `$download_dir/*.zip` still exists after the download.
- Timing (`SLC_ORIG/download_timing.txt`, Eureka): download ~650 s per 28 GB granule (50-60 MB/s, 6 parallel), unpack ~300 s mean (139-1194 s).

## 2. Eureka incident (done)
- Cause: the Nov 27 download fetched frames 2750, 2800, 2850; later reruns used `--first-covering-frame` (frame 2800 only), so 98 leftover 2750/2850 zips triggered the fallback, which mixed frames into `SLC/YYMMDD`. alosStack `read_data.py` then failed: "not equal number of frames".
- Done: cancelled job 3770532, removed all frame 2750/2850 files from `EurekaAlos2D170/SLC`, `SLC_ORIG` and `ARCHIVED_FILES`. Left: 114 dates, one frame (2800) each.
- Restart command: `minsarApp.bash $ATE/EurekaAlos2D170.template --start dem` (use the template, not the AOI form).
- Pending idea (not implemented): after slc-unpack, do not unpack stale zips of unselected frames (report them instead); add `--remove` to the slc-unpack post-download command (6.9 TB of zips are kept in ARCHIVED_FILES).

## 3. Multi-frame (concatenation) test: q1EurekaAlos2D170
- Command: `minsarApp.bash 38.3:39.6,-123.0:-122.8 q1Eureka --platform Alos2 --asf.relativeOrbit 170 --start-date 20231110 --end-date 20240210`
- ASF check: 6 dates (20231113, 1127, 1211, 20240108, 0122, 0205), frames 2800 + 2850 on every date, neither covers the AOI alone (60% / 95%), so `--first-covering-frame` keeps both. (`--frame 170` in the request is the relative orbit: `--asf.relativeOrbit 170`.)
- It failed in `run_03_estimate_swath_frame_offset`: `TypeError ... NoneType` in `isceobj/Alos2Proc/runFrameOffset.py` line ~104 (`frame.sensingStart` is None).
- Why: ISCE2 commit b231d6e8 (PR #600, 2024-07-01, first in v2.6.4) added a `frame.sensingStart` term to `frameOffset()`. alosStack sets the frame value only later in `mosaic_parameter.py` (step 5). Installed alosStack scripts are identical to upstream main, so a newer ISCE2 does not fix it. Lindsay et al. used isce2 2.6.1 (term absent) with frames 2800+2850 on track 170.
- Fix committed (28034734, not pushed): `additions/isce2/contrib/stack/alosStack/estimate_frame_offset.py` sets `frame.sensingStart = frame.swaths[0].sensingStart` when None; linked in `setup/install_additions.bash` and in the current env. Manual run on 231113 worked: range offset 53.364 vs 53.334 (matching), azimuth -108450.922 vs -108450.972.
- Continue: `minsarApp.bash $ATE/q1EurekaAlos2D170.template --start ifgram --isce-start 3`. Untested with two frames: step 4 `resample_common_grid`, step 9 `mosaic_interferogram`.
- Possible upstream report: isce-framework/isce2, regression from PR #600, alosStack multi-frame.
- Suggested tag: `tag_version.bash patch "ALOS-2 multi-frame frame offset fix"`; MINOR tag once the two-frame run completes.
- Still missing for multi-frame: `generate_download_command.py` line ~177 always forces `--first-covering-frame` (multi-frame only when no single frame covers the AOI); dates lacking one of the frames must be dropped; check `get_alos2_swaths.py` with several frames.

## 4. Rerun with a later --end-date (answer: works, but is not incremental)
- Download skips finished granules and fetches only new dates.
- `run_clean_dir.bash --runfiles --ifgram --mintpy --miaplpy` runs for non-Sentinel-1, and `stack_run.py` writes alosStack.xml with "reprocess already processed dates/pairs = True". The whole stack is reprocessed.
- Not implemented (decision after the q1Eureka test): ALOS-2 stack update that keeps processed dates and pairs.

## 5. Lindsay, Burgmann, Fielding (JGR Solid Earth 2026, DOI 10.1029/2025JB032718)
- PDF: `/scratch/05861/tg851601/LindsayBurgmannFielding_NorthernCalifAlos2_JGR_2026.pdf` (text via `tools/miniforge3/envs/minsar/bin/pdftotext -layout`).
- Code: https://github.com/Dani-Lindsay/NC_ALOS-2/tree/v1.0.0 (post-processing only; Zenodo 10.5281/zenodo.19121007). Script names there use old figure numbers (its "Fig 9" is Medicine Lake, not the paper's Fig 9).
- Data: Zenodo record 19120798 (https://doi.org/10.5281/zenodo.19120798, also 16884768). Archives: `NC_ALOS2_5_28_T170_results.zip` (443 MB, Fig 9 data: EelRiver, Graham, CentralValley), 10/56-look regional zips per track, figure_inputs.zip. Zenodo supports HTTP range requests (can read the zip index without downloading everything).
- Fig 9 = two slow-moving landslides, track 170, 5x28 looks (~80 m): Graham complex (~40.70N, -123.85E, map 40.6-40.8N, -123.97 to -123.72E) and Boulder Creek earthflow on the Eel River (~40.066N, -123.48E). Points: Graham (-123.839620, 40.701837), (-123.861337, 40.694509); Boulder Creek (-123.485614, 40.063447), (-123.466443, 40.070359).
- Methods (paper sec 2.1): ISCE2 2.6.1 alosStack, Level 1.1 SLC, SRTM 1 arcsec, 4 nearest-neighbour pairs only for the landslide product, split-spectrum ionosphere correction applied, Goldstein 0.6, SNAPHU. MintPy: PySolid, height-correlation troposphere (Doin) for landslides, DEM error, manual removal of bad interferograms/dates (not listed anywhere).
- Interferogram list: NOT published (not in GitHub, Zenodo, or the paper text; supplement not seen). The Zenodo time-series files embed settings: 197 (Boulder Creek) / 181 (Graham) interferograms, 50 dates each.
  - Boulder Creek: ref 40.08125,-123.4565, ref date 20220808, startDate 20210701, no unwrap-error correction, no deramp.
  - Graham: ref 40.6320,-123.8692, phase_closure, quadratic deramp, minTempCoh 0.8, ERA5 weather model attribute set but method height_correlation.
  - Both: swaths 1234, beam WBS.
- Paper dates, Boulder Creek (50): 20210726 20210823 20210906 20210920 20211004 20211018 20211129 20220110 20220124 20220207 20220221 20220307 20220321 20220404 20220418 20220516 20220530 20220627 20220711 20220725 20220808 20220822 20220905 20220919 20221017 20221031 20221114 20221128 20221212 20221226 20230109 20230123 20230220 20230320 20230403 20230515 20230529 20230710 20230807 20230821 20230918 20231002 20231030 20231113 20231127 20231211 20240108 20240122 20240205 20240318
- Paper dates, Graham (50): same list without 20210726, with 20240219 added.
- ASF frame 2800 dates 2021-07 to 2024-03 (what you can get): 210726 210823 211227 220110 ... (49 dates; in `EurekaAlos2D170/SLC`). Missing at ASF vs paper: 20210906 20210920 20211004 20211018 20211129. At ASF but not in the paper: 20211227 20230306 20240304 (and 20240219 for Boulder Creek).
- Both landslides lie inside frame 2800 alone: no concatenation needed.
- Your EurekaAlos2D170 AOI (39.99:40.13,-123.59:-123.41) is the Boulder Creek landslide. Current template there: swath 3 only, ionosphere off, whirlwind, all 114 dates, pyaps troposphere.
- Boulder Creek to match the paper (after ISCE steps finish): `minsarApp.bash $ATE/EurekaAlos2D170.template --start mintpy --start-date 20210701 --end-date 20240331 --mintpy.troposphericDelay.method height_correlation` (not tested; the `--start-date` window may not clip the alosStack dates).
- Graham needs a new AOI: `minsarApp.bash 40.60:40.80,-123.97:-123.72 Graham --platform Alos2 --asf.relativeOrbit 170 --start-date 20210701 --end-date 20240331` (re-downloads ~1.4 TB; check `alos2Stack.slcDir` to reuse existing SLCs; stack uses every date directory it finds).
- Caveats: ionosphere is off in MinSAR runs (paper applied it; `_reject_ionosphere` in `alos2_run_files.py` may not support it); interferogram selection was manual; ionosphere correction setting for Graham/Boulder Creek unknown beyond the paper text.

## 6. minsarApp commands for the paper's figures (test 1: no ionosphere, test 2: with ionosphere)
Nothing here has been run. `--start download` is the default, so it is omitted. Project directory = `<name>Alos2D170`.

Reusing zips you already have (hard links, no extra space): put them directly in `<project>/SLC_ORIG/`, NOT in `ARCHIVED_FILES/` (zips there are skipped, never unpacked). Only link the dates the search will select; leftover zips trigger the `unpack_SLCs.py` fallback and get unpacked too.
- Boulder Creek project: `mkdir -p $SCRATCHDIR/BoulderCreekAlos2D170/SLC_ORIG`
- Link frame-2800 dates 2021-07 to 2024-03 from Eureka: `for f in $SCRATCHDIR/EurekaAlos2D170/SLC_ORIG/ARCHIVED_FILES/ALOS2*.zip; do d=$(echo "$f" | sed -E 's/.*-([0-9]{6})-.*/\1/'); [[ $d -ge 210701 && $d -le 240331 ]] && cp -l "$f" $SCRATCHDIR/BoulderCreekAlos2D170/SLC_ORIG/; done`
- Same for Graham: replace `BoulderCreek` by `Graham` in both lines.
- Unverified: that minsarApp keeps a pre-existing `SLC_ORIG/` when it creates the project directory (check `ls <project>/SLC_ORIG | head` after it starts).

Paper MintPy settings per site (from the Zenodo time-series metadata):
- Boulder Creek: height_correlation troposphere, reference 40.08125,-123.4565, reference date 20220808, no unwrap-error correction, no deramp.
- Graham: height_correlation, reference 40.6320,-123.8692, unwrapError phase_closure (ramp linear), deramp quadratic, minTempCoh 0.8.
- MinSAR accepts any `mintpy.*` key as `--mintpy.<key> VALUE`; the comma-separated lalo form on the command line is untested.

### Fig 9a-d Graham landslide complex, test 1 (no ionosphere)
`minsarApp.bash 40.60:40.80,-123.97:-123.72 Graham --platform Alos2 --asf.relativeOrbit 170 --start-date 20210701 --end-date 20240331 --mintpy.troposphericDelay.method height_correlation --mintpy.reference.lalo 40.6320,-123.8692 --mintpy.unwrapError.method phase_closure --mintpy.deramp quadratic --mintpy.networkInversion.minTempCoh 0.8`

### Fig 9e-h Boulder Creek landslide, test 1 (no ionosphere)
`minsarApp.bash 39.99:40.13,-123.59:-123.41 BoulderCreek --platform Alos2 --asf.relativeOrbit 170 --start-date 20210701 --end-date 20240331 --mintpy.troposphericDelay.method height_correlation --mintpy.reference.lalo 40.08125,-123.4565 --mintpy.reference.date 20220808`

Faster alternative for Boulder Creek (reuses the finished EurekaAlos2D170 ISCE run, all 114 dates processed, MintPy window only): `minsarApp.bash $ATE/EurekaAlos2D170.template --start mintpy --start-date 20210701 --end-date 20240331 --mintpy.troposphericDelay.method height_correlation --mintpy.reference.lalo 40.08125,-123.4565 --mintpy.reference.date 20220808` (per the minsarApp help, `--start mintpy` applies the dates to `mintpy.network.*`; swath 3 only, ionosphere off).

### Fig 8 Sacramento Valley subsidence (Greenwood, Arbuckle), test 1, optional
Paper: track 170, July 2021 to March 2024, 5x28 looks, reference P208 (39.109, -122.304), vertical. Map region 38.8-39.8N, -122.4 to -121.8E. Frame coverage at ASF not checked (the first-covering-frame rule picks it).
`minsarApp.bash 38.8:39.8,-122.4:-121.8 SacramentoValley --platform Alos2 --asf.relativeOrbit 170 --start-date 20210701 --end-date 20240331 --mintpy.reference.lalo 39.109,-122.304`

### Test 2: with ionospheric correction
Add `--alos2Stack.doIonosphere True --alos2Stack.applyIonosphere True` and use a different project name so the two runs stay apart (for example `GrahamIon` gives GrahamIonAlos2D170):
`minsarApp.bash 40.60:40.80,-123.97:-123.72 GrahamIon --platform Alos2 --asf.relativeOrbit 170 --start-date 20210701 --end-date 20240331 --alos2Stack.doIonosphere True --alos2Stack.applyIonosphere True --mintpy.troposphericDelay.method height_correlation --mintpy.reference.lalo 40.6320,-123.8692 --mintpy.unwrapError.method phase_closure --mintpy.deramp quadratic --mintpy.networkInversion.minTempCoh 0.8`
- NOT expected to work yet (from code reading, untested): `minsar/utils/alos2_run_files.py` (`_reject_ionosphere`, line ~108) raises "this layout is the no-ionosphere run" when alosStack's `cmd_3.sh` has ionosphere commands. MinSAR needs ionosphere run files (cmd_3.sh: split-spectrum sub-band interferograms, ion unwrap, ion filter, ion_ls, ion correction) before test 2 can run. `stack_run.py` already writes the two ionosphere properties into alosStack.xml.
- Paper ionosphere settings (sec 2.1.3): range split-spectrum, sub-band interferograms looks 80 x 448, Gaussian filter, per-date least-squares inversion over all pairs, bad estimates excluded using the redundancy.
- To save SLC processing time, link the zips as above; the ISCE steps up to the interferograms are shared in principle but the project directories are separate.

## 7. Open decisions for tomorrow
1. Finish q1Eureka two-frame run, check steps 4 and 9.
2. Implement or skip: stale-zip fallback fix, `--remove`, frame-complete-date filter, multi-frame option instead of `--first-covering-frame`.
3. ALOS-2 incremental update (section 4)?
4. How to reproduce Fig 9: Boulder Creek from the existing Eureka run, then Graham (avoid re-download), and whether to try ionosphere.
