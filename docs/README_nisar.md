# NISAR processing

NISAR products come ready-made from the ASF. What is implemented: GUNW interferograms with MintPy in `minsarApp.bash`. The other data types are planned as listed below.

## Products and where each is processed

| Product | What it is | Time-series software | App | Status |
|---|---|---|---|---|
| GUNW (L2) | geocoded unwrapped interferograms with coherence, connected components, ionosphere and troposphere layers | MintPy | `minsarApp.bash` | implemented |
| GSLC (L2) | SLCs geocoded on a fixed grid, so co-registered by construction | dolphin | `minsarIsce3App.bash --data-type gslc` | planned |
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
| `asf.processingLevel = GUNW` | product to download; the key that will select GSLC or RSLC |
| `asf.relativeOrbit` | track |
| `asf.frame` | frame or comma list; omit for every frame that touches the AOI |
| `mintpy.load.processor = nisar` | MintPy reads the GUNW files with `prep_nisar.py` |
| `mintpy.load.unwFile = ../interferograms/NISAR*.h5` | downloaded products |
| `mintpy.load.demFile = ../DEM/dem.tif` | DEM, warped onto the GUNW grid by MintPy |
| `mintpy.subset.lalo` | area loaded; also the search area of the download |

Where the code is:

- `minsar/lib/minsarApp_specifics.sh`: `platform_is_nisar`, `set_nisar_gunw_steps`, `get_nisar_mintpy_dir_name`
- `minsar/scripts/generate_download_command.py`: `download_gunw.sh`
- `minsar/scripts/generate_makedem_command.py`: `sardem --data-source NISAR`
- `minsar/src/minsar/cli/asf_search_args.py`: one GUNW version per date pair

Open items:

- No HDF-EOS5 file and no insarmaps ingest (`mintpy.save.hdfEos5 = no`, `minsar.insarmaps_flag = False`). MintPy keeps the GUNW stack on its UTM grid and writes no track, beam mode or corner coordinates; `save_hdfeos5.py` needs all of them and `PLATFORM = NISAR` is unknown to `mintpy/objects/sensor.py`.
- One download run, no check for truncated files. Delete a broken `interferograms/NISAR*.h5` and rerun `--dostep download`.
- Several frames along a track are not tested.

What to know about the GUNW archive:

- The ASF holds several versions of a date pair: beta, provisional, validated and urgent response (`UR`). The download keeps one per track, frame and pair: standard production before urgent response, then the latest processing date.
- The pairs are nearest neighbours (12 days, longer over gaps), so the network is a chain without redundancy. `mintpy.network.coherenceBased = no` keeps it in one piece; unwrapping-error correction by phase closure is not possible.
- A GUNW file is about 1.6 GB.

## Planned data types

**GSLC + dolphin.** `minsarIsce3App.bash --data-type gslc` with the steps `download_gslc` (sweets `--source nisar-gslc`), `dolphin_wrapped`, `dolphin_unwrap`, `dolphin_timeseries`, `dolphin_2_he5`, insarmaps, upload. Add the step list to `minsar/utils/isce3_steps.py` and replace the NISAR error in `minsar/src/minsar/cli/create_isce3_runfiles.py`. dolphin reads NISAR HDF5. Needs the sweets pixi environment (`setup/install_sweets_env.bash`). `tools/disp-nisar` is the alternative for `--dolphin-mode opera`.

**GSLC + MiaplPy.** MiaplPy reads ISCE2 radar-geometry stacks only (`prep_slc_isce.py`). It needs a `prep_slc_nisar.py` and geometry loading for geocoded HDF5 SLCs in `additions/miaplpy/`. Then `minsarApp.bash --miaplpy` with `asf.processingLevel = GSLC`.

**RSLC.** For posting, pairs or filtering that the standard products do not offer. `minsarIsce3App.bash --data-type rslc`: download RSLC, run the ISCE3 NISAR GSLC workflow on our own grid, then continue as for GSLC. The other branch is the ISCE3 InSAR workflow for our own GUNW, then MintPy as above.
