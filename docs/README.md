## RSMAS InSAR code
[![CircleCI](https://dl.circleci.com/status-badge/img/circleci/7w2RUppWsbs2rhMzycmYD4/51opWY8YqFRnTCqTVPPwYy/tree/master.svg?style=shield)](https://dl.circleci.com/status-badge/redirect/circleci/7w2RUppWsbs2rhMzycmYD4/51opWY8YqFRnTCqTVPPwYy/tree/master)

The Miami INterferometric SAR software  (MinSAR) is an open-source python package for Interferometric Synthetic Aperture Radar processing and time series analysis written at the Geodesy Lab of the University of Miami at the Rosenstiel School of Marine and Atmospheric Science (RSMAS). MinSAR uses the following packages:

[ISCE](https://github.com/isce-framework/isce2), [MintPy](https://github.com/insarlab/MintPy), [PyAPS](https://github.com/yunjunz/pyaps3), [MiNoPy](https://github.com/geodesymiami/miaplpy)

The main Developers are Sara Mirzaee and Falk Amelung with contributions of many University of Miami graduate and undergraduate students.

## 1. [Installation](./installation.md) ###

New to MinSAR? Read [Getting started](./getting_started.md): first run, template files versus AOI runs, and how to set and keep processing options.

## 2. Running MinSAR ###

MinSAR downloads the SAR data and a DEM, processes the stack and produces displacement time series. Two apps:

| App | Processing | Sensors |
|---|---|---|
| `minsarApp.bash` | ISCE2 interferograms, then MintPy and/or MiaplPy | Sentinel-1, ALOS-2, NISAR (GUNW), TerraSAR-X, COSMO-SkyMed |
| `minsarIsce3App.bash` | ISCE3 CSLCs (or OPERA CSLC / DISP-S1 products), then Dolphin | Sentinel-1, NISAR (GSLC) |

`minsarApp.bash` steps: `download`, `dem`, `jobfiles`, `ifgram`, `mintpy`, `miaplpy`, then `insarmaps` and `upload`. `--start`, `--end` and `--dostep` select steps; `--mintpy --miaplpy` runs both time-series methods, `--no-mintpy --miaplpy` only MiaplPy. `minsarIsce3App.bash` steps are in [README_minsarIsce3App.md](./README_minsarIsce3App.md). `--help` of each app lists all options.

### 2.1 AOI mode and template mode

Every run is defined by a template file `<Name><Sensor><Direction><Track>.template` (e.g. `GalapagosSenD128.template`) and processed in `$SCRATCHDIR/<template name>`.

- **AOI mode** (`APP S:N,W:E Name ...`): `create_template.py` searches the ASF for the tracks covering the AOI and writes the template into `$TE` (`--template-dir DIR` elsewhere) from `minsar/defaults/processing_<Sensor>.template`, the matching `[Name...]` section of `$CUSTOM_TEMPLATE_OPTIONS` and the options on the command line, then continues in template mode. The template is **rewritten on every AOI run**; hand edits are lost. `minsarApp.bash` defaults to `--flight-dir asc,desc`: it writes both templates and processes only the first direction; run the other template with its own command. `minsarIsce3App.bash` needs one `--flight-dir` and adds the data type to the name (`HawaiiPunaCSLCSenD87`). AOI mode is for Sentinel-1, ALOS-2 and NISAR.
- **Template mode** (`APP $TE/Name.template ...`): the file is used as it is; `$CUSTOM_TEMPLATE_OPTIONS` is not applied. It is modified only by the run itself: `--key value` options and shortcuts such as `--start-date` or `--range-looks` are written into it before processing, and a missing `minsar.aoi` or `miaplpy.subset.lalo` is added (section 4.1). TerraSAR-X and COSMO-SkyMed run in template mode only.

To keep options for an AOI dataset, save them with `save_custom_options.py $TE/Name.template` rather than editing the template. Details: [getting_started.md](./getting_started.md). Running several datasets, AOIs and horzvert with one command: [command_line_options.md](./command_line_options.md).

### 2.2 Examples

`minsarApp.bash`:
```
minsarApp.bash -0.86:-0.81,-91.19:-91.13 Galapagos
minsarApp.bash -0.86:-0.81,-91.19:-91.13 Galapagos --flight-dir desc --no-mintpy --miaplpy
minsarApp.bash $SAMPLESDIR/unittestGalapagosSenD128.template --start ifgram
minsarApp.bash $TE/GalapagosSenD128.template --start mintpy --mintpy.reference.lalo -0.7,-90.95
minsarApp.bash 4.19:4.25,9.158:9.221 par7Cameroon --platform ALOS2
minsarApp.bash 39.123:41.736,-124.514:-120.956 Eureka --platform ALOS2 --asf.relativeOrbit 170
minsarApp.bash $SAMPLESDIR/KilaueaAlos2AT89F380SM3.template
minsarApp.bash 19.28:19.4,-155.355:-155.2 HawaiiKilauea --platform NISAR --flight-dir asc
minsarApp.bash $SAMPLESDIR/MiamitestTsxSMD36.template
minsarApp.bash $SAMPLESDIR/KilaueaCskAT10.template
```

`minsarIsce3App.bash`:
```
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212
minsarIsce3App.bash 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type disp-s1 --start-date 20220101 --end-date 20241212
minsarIsce3App.bash $TE/HawaiiPunaCSLCSenD87.template --start dolphin_2_he5 --tropo-method no
minsarIsce3App.bash 19.28:19.4,-155.355:-155.2 HawaiiKilauea --flight-dir asc --platform NISAR --start-date 20260601 --end-date 20260930
minsarIsce3App.bash Appalachia --platform NISAR --asf.relativeOrbit 119 --asf.frame 20
```

### 2.3 Download

| App | Data | Method | At once (default) | Set by |
|---|---|---|---|---|
| `minsarApp.bash` | Sentinel-1 | `burst` (default): bursts, merged per date by burst2stack | 200 bursts (30 on a login node), up to 20 dates | `burst_download.bash --parallel`, `--dates-at-once` |
| | Sentinel-1 | `slc`: full SLCs | 6 | `asf.parallel` |
| | ALOS-2 | `slc`: L1.1 granules, each unpacked after its download | 32 downloads, 8 unpacks | `asf.parallel` |
| | NISAR | GUNW interferograms | 4 (about 1.6 GB each) | `asf.parallel` |
| | TerraSAR-X, COSMO-SkyMed | SSARA | 6 | `ssaraopt.parallel` |
| `minsarIsce3App.bash` | Sentinel-1 | SAFE, CSLC or DISP-S1 (sweets) | 3 | sweets `max_jobs` |
| | NISAR | GSLC (AOI window, or `--whole-frame`) | 32 | `--parallel`, `minsar.downloadParallel` |

`--download-method` (or `minsar.downloadMethod`) chooses the Sentinel-1 method. `--download-node login` downloads in the current shell, `job` as a job; the default is `login` for `slc` and `job` for the burst methods. Burst download details: [README_burst_download.md](./README_burst_download.md); ALOS-2: [download_alos2.md](./download_alos2.md).

## 3. Summary of processing steps ###
- **download:** `minsarApp.bash` runs `generate_download_command.py`, which writes the download scripts (`download_burst2stack.sh`, `download_slc.sh`, `download_gunw.sh`, ...), and runs the one of the download method (section 2.3).

- **dem:** `generate_makedem_command.py` writes `makedem_sardem.sh`, which is submitted as a job and writes `DEM/` (section 4.2).

- **jobfiles:**  `create_runfiles.py $SAMPLESDIR/unittestGalapagosSenDT128.template` creates the run_files (using `stackSentinel.py` of ISCE2). Then it creates SLURM jobfiles using `job_submission.py`.

- **ifgram:** `run_workflow.bash` submits the jobs of `run_files/` in order (section 4.4).

- **mintpy:** `create_mintpy_jobfile.py` writes the `smallbaselineApp.py` job, which `run_workflow.bash` submits.

- **miaplpy:** a job writes the MiaplPy run files into `miaplpy/network_<type>/run_files/`, which `run_workflow.bash` submits.

- **insarmaps:**  runs `create_ingest_insarmaps_jobfile.py` and submits the job it writes, which runs `ingest_insarmaps.bash`: step 1 converts the `.he5` into the dataset's points (numpy arrays in `JSON/`), step 2 uploads them to the insarmaps host, which loads the dataset and builds the recolor store the map draws it from.

- **upload:**    runs `upload_data_products.py $SAMPLESDIR/unittestGalapagosSenDT128.template` (options `--mintpy, --miaplpy, --dir`) to upload the mintpy and/or miaplpy/network* directories to jetstream

The  processing steps are recorded in the `./log` file in your project directory.

## 4. Detailed processing steps

### 4.1 Download data: --step download
The `generate_download_command.py` script generates the download command data based on the `asf.*` parameters (`ssaraopt.*` for TerraSAR-X and COSMO-SkyMed) in the template file. It will create an `--intersectsWith={Polygon ..)` string based on `minsar.aoi`.

```################################# ssara option Parameters #################################
asf.platform                          = None         # platform name [SENTINEL-1A, ...]
asf.relativeOrbit                     = None         # relative orbit number
asf.startDate                         = None         # starting acquisition date [YYYYMMDD]
asf.endDate                           = None         # ending acquisition date [YYYYMMDD]

minsar.aoi                            = None         # [S:N,W:E] area downloaded and processed
```

Area options for Sentinel-1 and ALOS-2 (all `S:N,W:E`):

| Option | Used for |
|---|---|
| `minsar.aoi` | Download and ISCE. Selects the Sentinel-1 bursts or the ALOS-2 frame and swaths that intersect it; nothing is cropped. |
| `mintpy.subset.lalo` | MintPy crop. Without it MintPy covers everything ISCE processed. |
| `miaplpy.subset.lalo` | MiaplPy area. |

`minsar.aoi` is always in the template. An AOI run (`minsarApp.bash S:N,W:E Name`) writes it from the AOI. A template without it gets the line at the start of `minsarApp.bash`, from `mintpy.subset.lalo`, else `miaplpy.subset.lalo`. A `miaplpy.subset.lalo` that is not given is written from `mintpy.subset.lalo`, else `minsar.aoi`. Both subsets must lie inside `minsar.aoi`. `topsStack.boundingBox` and `alos2Stack.boundingBox` are no longer template options.

For ALOS-2, `asf.frame` limits the download and processing to that frame. `alos2Stack.subswath = auto` processes the swaths that cover `minsar.aoi`; a list such as `1 2 3 4 5` processes exactly these swaths. `alos2Stack.cropAzimuth = auto` crops along the orbit to the AOI latitude range plus ~15 km (not with `alos2Stack.ionosphere = yes`).

### 4.2 DEM: --dostep dem

`generate_makedem_command.py` writes `makedem_sardem.sh`, which is submitted as a job and writes the DEM (and for ALOS-2 a water mask) into `DEM/`. Its extent comes from `minsar.aoi`. A directory in `topsStack.demDir`, `alos2Stack.demDir` or `stripmapStack.demDir` is copied instead.

### 4.3 Run files and job files: --dostep jobfiles

`create_runfiles.py TEMPLATE --jobfiles` writes the ISCE2 run files into `run_files/` (`stackSentinel.py` for Sentinel-1, ISCE2 alos2Stack for ALOS-2, `stackStripMap.py` for TerraSAR-X and COSMO-SkyMed) and a SLURM job file for each. Walltime and memory per job come from `minsar/defaults/job_defaults.cfg`.

### 4.4 Interferograms: --dostep ifgram

`run_workflow.bash` submits the run files in order and waits for each. Sentinel-1 has 16 steps with `topsStack.coregistration = NESD` and 11 with `geometry`. `--isce-start N`, `--isce-stop N` and `--isce-step N` limit the ISCE steps; `--isce-start looks` reruns from the first step that depends on the looks.

### 4.5 MintPy: --dostep mintpy

`create_mintpy_jobfile.py` writes a job that runs `smallbaselineApp.py` in `mintpy/` with the `mintpy.*` options of the template; `run_workflow.bash` submits it. Plots and an index are in `mintpy/pic/`.

### 4.6 MiaplPy: --dostep miaplpy

A first job writes the MiaplPy run files into `miaplpy/network_<type>/run_files/`; `run_workflow.bash` then submits them. `--miaplpy-start N`, `--miaplpy-stop N` and `--miaplpy-step N` limit the MiaplPy steps. The options are the `miaplpy.*` keys of the template, the area `miaplpy.subset.lalo`.

### 4.7 insarmaps and upload

After MintPy and after MiaplPy, `create_ingest_insarmaps_jobfile.py` writes the ingest job (`--no-insarmaps` skips it) and `upload_data_products.py` copies the products to jetstream (`--no-upload` skips it). For MiaplPy `minsar.insarmaps_dataset` chooses the dataset (`DS`, `PS`, `geo`, ...).
