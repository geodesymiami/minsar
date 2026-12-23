# NISAR processing

NISAR products come ready-made from the ASF. What is implemented: GUNW interferograms with MintPy in `minsarApp.bash`, and GSLCs with dolphin in `minsarIsce3App.bash`. The other data types are planned as listed below.

## Products and where each is processed

| Product | What it is | Time-series software | App | Status |
|---|---|---|---|---|
| GUNW (L2) | geocoded unwrapped interferograms with coherence, connected components, ionosphere and troposphere layers | MintPy | `minsarApp.bash` | implemented |
| GSLC (L2) | SLCs geocoded on a fixed grid, so co-registered by construction | dolphin | `minsarIsce3App.bash --platform nisar` | implemented |
| GSLC (L2) | same | MiaplPy | `minsarApp.bash --miaplpy` | planned, needs a MiaplPy reader |
| RSLC (L1) | radar-geometry SLCs, not co-registered | ISCE3, then as GSLC | `minsarIsce3App.bash --data-type rslc` | planned |
| RIFG / RUNW (L1) | radar-geometry interferograms | - | - | not used, GUNW covers it |
| ROFF / GOFF, GCOV | pixel offsets, backscatter | - | - | out of scope |

Rule: `minsarApp.bash` for anything that ends in MintPy or MiaplPy, `minsarIsce3App.bash` for anything that needs ISCE3 or dolphin (they run in the sweets pixi environment, not in the `minsar` conda environment).

## GUNW + MintPy

```bash
create_template.py 19.3:19.5,-155.4:-155.1 Kilauea --platform NISAR --flight-dir desc
minsarApp.bash $TE/KilaueaNisarD72.template
```

Steps: `download` (GUNW into `interferograms/`), `dem` (`DEM/dem.tif` from the NISAR DEM), `mintpy` (`mintpy_gunw_<YYYYMM-YYYYMM>/`), then upload. The `preprocess`, `jobfiles` and `ifgram` steps are switched off. `--miaplpy` stops with an error.

Template (`minsar/defaults/processing_Nisar.template`):

| Key | Meaning |
|---|---|
| `asf.platform = NISAR` | selects the NISAR path |
| `asf.processingLevel = GUNW` | product `minsarApp.bash` downloads |
| `asf.relativeOrbit` | track |
| `asf.frame` | frame or comma list; omit for every frame that touches the AOI |
| `mintpy.load.processor = nisar` | MintPy reads the GUNW files with `prep_nisar.py` |
| `mintpy.load.unwFile = ../interferograms/NISAR*.h5` | downloaded products |
| `mintpy.load.demFile = ../DEM/dem.tif` | DEM, warped onto the GUNW grid by MintPy |
| `mintpy.subset.lalo` | area loaded; also the search area of the download |
| `mintpy.ionosphericDelay.method = split_spectrum` | subtracts the ionosphere phase screens of the GUNWs (`inputs/ionStack.h5`) |
| `mintpy.ionosphericDelay.excludeDate12` | GUNW pairs whose phase screen is not used, as `20261021_20261102`; needed for the pair from a P05023 to a P05036 image (late October 2026), whose error shifts all later dates |
| `mintpy.ionosphericDelay.repairDate12` | alternative to `excludeDate12` for that pair: the screen is used with its error along slant range removed (`nisar_iono_repair.py` on `inputs/ionStack.h5`, before MintPy corrects the ionosphere) |

Where the code is:

- `minsar/lib/minsarApp_specifics.sh`: `platform_is_nisar`, `set_nisar_gunw_steps`, `get_nisar_mintpy_dir_name`
- `minsar/scripts/generate_download_command.py`: `download_gunw.sh`
- `minsar/scripts/generate_makedem_command.py`: `sardem --data-source NISAR`
- `minsar/src/minsar/cli/asf_search_args.py`: one version per date pair (GUNW) or date (GSLC)

Open items:

- No HDF-EOS5 file and no insarmaps ingest (`mintpy.save.hdfEos5 = no`, `minsar.insarmaps_flag = False`). MintPy keeps the GUNW stack on its UTM grid and writes no track, beam mode or corner coordinates; `save_hdfeos5.py` needs all of them and `PLATFORM = NISAR` is unknown to `mintpy/objects/sensor.py`.
- One download run, no check for truncated files. Delete a broken `interferograms/NISAR*.h5` and rerun `--dostep download`.
- Several frames along a track are not tested.

What to know about the GUNW archive:

- The ASF holds several versions of a date pair: beta, provisional, validated and urgent response (`UR`). The download keeps one per track, frame and pair: standard production before urgent response, then the latest processing date.
- The pairs are nearest neighbours (12 days, longer over gaps), so the network is a chain without redundancy. `mintpy.network.coherenceBased = no` keeps it in one piece; unwrapping-error correction by phase closure is not possible.
- A GUNW file is about 1.6 GB.

## GSLC + dolphin

```bash
minsarIsce3App.bash 19.28:19.4,-155.355:-155.200 HawaiiKilauea --flight-dir asc --platform nisar --start-date 20260601 --end-date 20260930
minsarIsce3App.bash $TE/HawaiiKilaueaNisarA151.template --iono-method no --start dolphin_2_he5
minsarIsce3App.bash Appalachia --platform NISAR --asf.relativeOrbit 119 --asf.frame 20
minsarIsce3App.bash 35.47:35.72,-82.44:-82.19 BlackMountain --stack AppalachiaF20NisarA119
```

With `--stack PARENT` the platform, flight direction, track and frame are those of the parent's name (`F20NisarA119`), unless given. A `--stack` run has no download step: `dolphin_wrapped` first links the parent's GSLCs and cuts the AOI, so the run starts there.

The third form needs no AOI: it processes the whole frame (as `--whole-frame`, coarse resolution). `minsar.aoi` is filled with the bounds of the frame's GSLC footprints at the ASF, the flight direction comes from the products, and the template is `AppalachiaF20NisarA119` (`F70F71` for `--asf.frame 70,71`). Areas inside it are then processed with `AOI NAME ... --stack AppalachiaF20NisarA119`. With an AOI, `--whole-frame` and `--asf.frame` add the same suffix to NAME; a NAME that already ends in it stays as it is.

`gslc` is the default data type of NISAR and adds no token to the name: the template and project are `HawaiiKilaueaNisarA151`. The same template serves `minsarApp.bash` (GUNW + MintPy).

Steps: `download_gslc`, `dolphin_wrapped`, `dolphin_unwrap`, `dolphin_timeseries`, `dolphin_2_he5`, `ingest_insarmaps`, `upload`.

The `dolphin_timeseries` job also runs `create_backscatter_viewer.py` into `<dolphin_dir>/pic/backscatter/`, linked from `pic/index.html` and uploaded with it. `--minsar.backscatter_flag False` switches it off.

| Key | Default | Meaning |
|---|---|---|
| `minsar.aoi` | from the AOI | area downloaded and processed |
| `minsar.download` | `aoi` | `aoi`: only the rows and columns of the AOI are read from the file at the ASF (57 MB per date for Kilauea); `whole-frame` (`--whole-frame`): the whole GSLC (12 GB), with GeoTIFF copies of the AOI window for dolphin |
| `minsar.downloadParallel` | `32` | GSLC and GUNW downloads at once (`--parallel N`) |
| `asf.frame` | not set | one frame; not set: every frame of the track that touches the AOI, merged per date |
| `dolphin.strides` | `auto` | `coarse` (20,20: 100 m pixels) when the AOI holds a whole frame (90% of its footprint), else `fine` (6,6: 30 m); the run stops when the strides do not give square pixels |
| `dolphin.halfWindow` | `auto` | phase-linking half-window of the resolution chosen for `dolphin.strides` (12,12: 125 m window for both) |
| `dolphin.troposphericDelay.method` | `opera` | as Sentinel-1 |
| `dolphin.troposphericDelay.missingDates` | `skip` | dates without an OPERA file stay uncorrected (as Sentinel-1) |
| `dolphin.ionosphericDelay.method` | `auto` | `auto`, `gunw`, `split` or `no` (`--iono-method`) |
| `dolphin.ionosphericDelay.excludeDate12` | `auto` (no) | GUNW pairs (`20261021_20261102`, comma list) whose phase screen is not used; no ionosphere change across a pair that alone links its dates. Method `gunw` only; with `--stack` the child then makes its own correction instead of taking the parent's |
| `dolphin.ionosphericDelay.repairDate12` | `auto` (no) | GUNW pairs from a P05023 to a P05036 image (late October 2026), used with the screen error along slant range removed (`minsar/defaults/nisar_iono_repair_P05023_P05036.txt`, estimated on 8 Appalachia frames). Other pairs stop the run. Method and `--stack` as `excludeDate12` |

- Frequency A, HH. The wavelength is read from the GSLC.
- `download_gslc` searches with `asf_search` and keeps one GSLC per date (validated before provisional before beta). It also downloads the GUNW pairs between the GSLC dates into `interferograms/`, whole (1.4 GB each).
- Several frames: when the AOI touches more than one frame of the track, each frame's GSLCs go to `data/frames/` and its GUNWs to `interferograms/frames/`. The frames of a date are merged into one GSLC in `data/` (frame field `011-012` in the name), the frames of a pair into one GUNW with the ionosphere layer in `interferograms/`. The merge is a copy onto the AOI grid of the frames' common pixel lattice; where frames overlap, the frame covering most of the AOI wins. In the overlap, the two frames of a date agree (coherence 1.000, 0.001 rad, track 151 frames 11 and 12). A date missing a frame is merged from the frames it has and listed.
- Frames in different UTM zones (e.g. track 72 frames 78 and 79 over Hawaii, zones 5 and 4) stop the download: merging them would resample the complex SLC. Set `asf.frame` to one frame or change the AOI.
- An AOI subset has the layout of the product, but of `metadata/radarGrid` only the incidence-angle and line-of-sight cubes over the AOI.
- Ionosphere: `auto` is decided each time the run files are made: `gunw` when the GUNW pairs at the ASF link every GSLC date, else `split`. The run plan says which and why, so a rerun picks up GUNW pairs the ASF has added since.
  - When a GUNW between two dates is missing, the gaps and the connected periods are printed and written to `missing_GUNW_pairs.txt` in the project directory. A run that needs the GUNWs (a `mintpy` step, or `--iono-method gunw`) uses the connected period with the most dates and writes it to `asf.startDate` / `asf.endDate` of the template; give `--start-date` again to go back to all dates once the ASF has the GUNW. Other runs keep all dates with `split`.
  - `gunw`: `dolphin_iono.py` inverts the `ionospherePhaseScreen` layers of the GUNW pairs to one screen per date (`tools/disp-nisar`) and writes `dolphin/iono_gunw/iono_correction_<date>.tif`. A GSLC date that no GUNW pair connects stops the download.
  - `split`: the download keeps frequency B (5 MHz, 40 m x 5 m posting) next to frequency A. `dolphin_iono.py` runs dolphin on frequency B in `dolphin/freqB` (square pixels of a multiple of 40 m, at least the frequency A pixel) and estimates the ionosphere from the frequency A and B time series (`disp_nisar.ionosphere.gslc`, smoothed with sigma 5 pixels), written to `dolphin/iono_split/`. Every date needs frequency B (mode `4005` and the like).
  - With `--stack PARENT`, `auto` takes the parent's corrections written last (`dolphin*/iono_*/`): `dolphin_iono.py --method parent --parent-dir DIR` warps them onto the child's grid into `dolphin/iono_parent/`, and the child links only the GSLCs (no GUNWs, no frequency B). The HE5 name and `mintpy.ionosphericDelay.method` carry the parent's method. `--iono-method gunw`, `split` or `no` give the child its own. A parent without corrections leaves `auto` as without `--stack`.
  - `dolphin2he5.py --iono-dir` subtracts the corrections and records the method in `mintpy.ionosphericDelay.method`. HE5 names: `..._dolphin_...he5` (gunw), `..._dolphinSplitIono_...he5` (split), `..._dolphinNoIono_...he5` (no).
- Geometry: `prepare_nisar_geometry.py` writes `dolphin/geometry/` from the radarGrid cubes and `dem.tif`. The incidence angle is not corrected for the terrain slope.

Where the code is:

- `minsar/utils/nisar_download.py`, `nisar_gslc.py`, `nisar_gslc_files.py`: download, AOI subset, VRTs for dolphin
- `minsar/utils/prepare_nisar_geometry.py`, `dolphin_iono.py`: geometry and ionosphere at the `dolphin_2_he5` step
- `minsar/src/minsar/cli/create_isce3_runfiles.py`: `_gslc_stage_bodies`

## Planned data types

**GSLC + MiaplPy.** MiaplPy reads ISCE2 radar-geometry stacks only (`prep_slc_isce.py`). It needs a `prep_slc_nisar.py` and geometry loading for geocoded HDF5 SLCs in `additions/miaplpy/`. Then `minsarApp.bash --miaplpy` with `asf.processingLevel = GSLC`.

**RSLC.** For posting, pairs or filtering that the standard products do not offer. `minsarIsce3App.bash --data-type rslc`: download RSLC, run the ISCE3 NISAR GSLC workflow on our own grid, then continue as for GSLC. The other branch is the ISCE3 InSAR workflow for our own GUNW, then MintPy as above.
