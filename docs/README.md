## RSMAS InSAR code
[![CircleCI](https://dl.circleci.com/status-badge/img/circleci/7w2RUppWsbs2rhMzycmYD4/51opWY8YqFRnTCqTVPPwYy/tree/master.svg?style=shield)](https://dl.circleci.com/status-badge/redirect/circleci/7w2RUppWsbs2rhMzycmYD4/51opWY8YqFRnTCqTVPPwYy/tree/master)

The Miami INterferometric SAR software  (MinSAR) is an open-source python package for Interferometric Synthetic Aperture Radar processing and time series analysis written at the Geodesy Lab of the University of Miami at the Rosenstiel School of Marine and Atmospheric Science (RSMAS). MinSAR uses the following packages:

[ISCE](https://github.com/isce-framework/isce2), [MintPy](https://github.com/insarlab/MintPy), [PyAPS](https://github.com/yunjunz/pyaps3), [MiNoPy](https://github.com/geodesymiami/miaplpy)

The main Developers are Sara Mirzaee and Falk Amelung with contributions of many University of Miami graduate and undergraduate students.

## 1. [Installation](./installation.md) ###

New to MinSAR? Read [Getting started](./getting_started.md): first run, template files versus AOI runs, and how to set and keep processing options.

## 2. Running MinSAR ###

MinSAR downloads a stack of SLC images, downloads a DEM, processes the interferograms and creates displacement timeseries products using MintPy and/or MiaplPy. Optional steps are the ingestion into our [dataportal] (https//:insarmaps.miami.edu) and the upload of the data products to our jetstream server.

The processing is controlled by a *.template file which offers many different options for each processing step ([see example])(../samples/unittestGalapagosSenDT128.template). The processing is executed by `minsarApp.bash`. The processing steps are specified on the command line. Steps:
```
download:   downloading data     (by executing the command in
dem:        downloading DEM
jobfiles:   create runfiles and jobfiles
ifgram:     processing interferograms starting with unpacking of the images
mintpy:     time series analysis based on smallbaseline method or single master interferograms (MintPy) (see Yunjun et al., 2019(
insarmaps:  uploading displacement products to insarmaps website
miaplpy:    time series analysis of persistent and distributed scatterers  (see Mirzaee et al., 2023)
upload:     upload data products to jetstream server
```

The entire workflow including `insarmaps` is run by specifying the *template file (see note below for the unittestGalapagosSenDT128.template example):
```
  minsarApp.bash  $SAMPLESDIR/unittestGalapagosSenDT128.template             # run with default and custom templates
  minsarApp.bash  -h / --help                      # help
  minsarApp.bash  $SAMPLESDIR/unittestGalapagosSenDT128.template --mintpy --miaplpy
```
The default is to run the `mintpy` step. The `--mintpy --miaplpy` option runs both, MintPy and MiaplPy.

Processing can be started at a given step using the `--start` option and stopped using `--stop` option. The `--dostep` option execute only one processing step. Examples:
```
  minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  download
  minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  dem
  minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  jobfiles
  minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  ifgram
  minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  mintpy
 (minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  insarmaps   # currently switched off because of disk space limitations)
 (minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  upload      # currently switched off)
  minsarApp.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --dostep  miaplpy
```
In order to use either `--start` or `--dostep`, it is necessary that the previous step was completed.

Update 9/2024:  For burst download and ISCE processing with slc workflow use:
```
minsarApp.bash $SAMPLESDIR/bdunittestGalapagosSenDT128.template --burst-download --miaplpy --no-mintpy --insarmaps
```

## 3. Summary of processing steps ###
- **download:** `minsrApp.bash` runs  `generate_download_command.py` and creates a `ssara_federated_query.py` download command in `ssara_command.txt` (which is excuted in the `SLC` directory using `bash ../ssara_command.txt`.

- **dem:** `dem_rsmas.py $SAMPLESDIR/unittestGalapagosSenDT128.template`:  This script runs `dem.py` from ISCE2 and uses the `ssara*kml` file in the `SLC` directory to determine the extent of the DEM.

- **jobfiles:**  `create_runfiles.py $SAMPLESDIR/unittestGalapagosSenDT128.template` creates the run_files (using `stackSentinel.py` of ISCE2). Then it creates SLURM jobfiles using `job_submission.py`.

- **ifgram:**   `run_workflow.bash $SAMPLESDIR/unittestGalapagosSenDT128.template --start 1`  submits the `run_01* to run_09* jobfiles to SLURM.

- **mintpy:**    submits `smallbaseline_wrapper.job` to SLURM.

- **miaplpy:**    submits  `miaplpyApp.py $SAMPLESDIR/unittestGalapagosSenDT128.template  --dir miaplpy --jobfiles` to SLURM via the `srun` command. Creates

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

```
### 4.2. Download DEM: --dostep dem
Downaloading DEM from the USGS
* [Trouble shooting](./download_dem_troubleshooting.md)

### 4.3. Process interferograms: --dostep ifgrams

```
create_runfiles.py ...
```

