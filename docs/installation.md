# Installation guide

* Set `$MINSAR_HOME` in your [.bashrc](./bashrc_contents.md). You also need a [.bash_profile](./bash_profile.md) to ensure your .bashrc is read.

* Create an ~/accounts directory with your data download credentials (for contents see [here](./accounts_info.md)). If you have access to the RSMAES accounts repo, clone it into your $HOME directory


## How to install Miami InSAR code
Create an ~/accounts directory with your data download credentials (for contents see [here](./accounts_info.md)).  If you have access to the U of Miami accounts repo clone it into your /home or `$WORK2` directory  using **SSH** protocol (you need to copy the public key from your machine to github).

```
git clone git@github.com:geodesymiami/accounts.git ~/accounts ;
```

* Go to the area where you want to install the code:

```
cd $WORK2/code
```
* Clone the repo, goto the minsar dirrectory and run the install scripts (including miniforge3 python). Work as user circleci. It will install into a `minsar` environment.  On stampede3 work on the development queue (`idevdev`) as the head nodes do not allow expensive installs:
```
git clone git@github.com:geodesymiami/minsar.git ;
cd minsar
env -i HOME=$HOME PATH=/usr/bin:/bin:/sbin SHELL=/bin/bash SCRATCH=$SCRATCH WORK2=$WORK2 USER=circleci bash --noprofile --norc
set -eo pipefail
./setup/install_python.bash
./setup/install_tools.bash
./setup/install_minsar_env.bash
./setup/install_additions.bash
./setup/install_sweets_env.bash
./setup/install_disp-s1_env.bash             # (optional, required for dolphin mode)
./setup/install_credential_files.bash
./setup/setup_orbit_dirs.bash

# optional:  isceplus course env and Spatz (not tried yet)
./setup/install_isceplus.bash
./setup/install_spatz.bash
```
To recreate the conda env, re-run `./setup/install_minsar_env.bash` (it removes `tools/miniforge3/envs/minsar` first). On Mac, as some packages are not available from conda-forge (isce2, pymaxflow) a `minsar_env_MacOS.yml` is created and used.

`./setup/install_credential_files.bash` creates `~/.minsar` and copies `~/accounts/user_env.bash` to `~/.minsar/user_env.bash` when that home file is not already there. An existing `~/.minsar/user_env.bash` is kept. `setup/environment.bash` sources it after the defaults, so an `export` in that file replaces the default. `$MINSAR_HOME` stays in `.bashrc`. A line that starts with `#` is not set.

Customize these in `~/.minsar/user_env.bash`:

| Variable | Default when unset |
|---|---|
| `USER_PREFERRED` | `$USER` (directory name under `$WORKDIR/infiles`, so templates live in `$TE`) |
| `NOTIFICATIONEMAIL` | `${USER_PREFERRED}@rsmas.miami.edu` |
| `JOBSCHEDULER_PROJECTNAME` | `insarlab` |
| `QUEUENAME` | queue selected for this host (`normal` when the host file did not set one) |
| `INSARMAPSHOST_RECENTDATA` | `insarmaps.miami.edu` |
| `INSARMAPSHOST_OLDDATA` | `insarmaps.miami.edu` |
| `INSARMAPS_LOCAL_HOSTS` | empty. Only on the insarmaps host itself: the hosts above that are this machine but that it can't recognise as its own (on insarmaps2, its floating IP `149.165.153.50`). Step 2 of an ingest to them uploads the JSON folder where it is, without rsync or ssh (localhost and the machine's own name count without it). |
| `CUSTOM_TEMPLATE_OPTIONS` | `$MINSAR_HOME/minsar/defaults/custom_template_options_sample.txt` |

### Troubleshooting
If you get errors try installation using the full install script which is more verbose:
```
git clone git@github.com:geodesymiami/minsar.git ;
cd minsar
./setup/install_all.bash
```

---
### Test your installation
1. ISCE2 example
```
cd $SCRATCHDIR
wget http://149.165.154.65/data/circleci/ci_small_unittestGalapagosSenDT128.tar
tar xvf ci_small_unittestGalapagosSenDT128.tar
minsarApp.bash $SAMPLESDIR/circleci/ci_unittestGalapagosSenDT128.template --start dem
```
If you have the test data:
```
minsarApp.bash $SAMPLESDIR/unittestGalapagosSenD128.template --start dem
```
2. ISCE3
See these [examples](test_commands.txt). 

### How not to loose your working installation
You can't be sure the new installation works until you have tested it. It is recommended to keep a copy of the working installation, for example, instead of removing `minsar`  do `mv minsar good_minsar`. I have  old versions in `code_old`, `code_veryold` directories  which  can be used in the case of unexpected problems.

### #Orbits and aux files
This has created directories for the orbits for Sentinel-1 (`$SENTINEL_ORBITS`), which The can be downloaded using `dloadOrbits.py`. The IPF calibration files (`SENTINEL_AUX`) are downloaded from: https://qc.sentinel1.eo.esa.int/aux_cal/ .

### #Keep copies in case your `$SCRATCHDIR` gets purged
Jobs can only read `$SCRATCHDIR`, so the installation (`$MINSAR_HOME`, including `tools/miniforge3`), `$TEMPLATES` and the aux data (`S1orbits`, `S1aux`, `WEATHER`) live there and are mirrored to the same relative paths under `$WORKDIR`. `minsarApp.bash` restores purged files at its start (code and templates at most every 3 days) and archives at its end (at most every 7 days). The mirror is a backup only: conda environments work only at their install path. To sync by hand: `sync_aux_data.bash code/minsar TEMPLATES` and `sync_aux_data.bash --restore code/minsar TEMPLATES`.

### Next steps and possible problems
* To check your installation, run the testdata as explained [here](https://github.com/geodesymiami/minsar/wiki/Testing-the-code). You need to have the testdata in your `$TESTDATA_ISCE` directory.

```
ls  $TESTDATA_ISCE
unittestGalapagosSenDT128  unittestKrakatoaSenAT171

ll $TESTDATA_ISCE/unittestGalapagosSenDT128/SLC/
total 17528848
-rw-rw--w-+ 1 famelung insarlab        782 Jan 17 17:10 files.csv
-rw-rw--w-+ 1 famelung insarlab        644 Jan 17 17:13 log
-rw-rw--w-+ 1 famelung insarlab        777 Jan 17 17:10 new_files.csv
-rw-rw-rw-+ 1 famelung insarlab 2382498740 Jan 17 17:08 S1A_IW_SLC__1SSV_20160605T114943_20160605T115018_011575_011AEF_98EA.zip
-rw-rw-rw-+ 1 famelung insarlab 2596328889 Jan 17 17:10 S1A_IW_SLC__1SSV_20160629T114944_20160629T115019_011925_0125EE_41E2.zip
-rw-rw-rw-+ 1 famelung insarlab 2538509057 Jan 17 17:08 S1A_IW_SLC__1SSV_20160711T114945_20160711T115020_012100_012BB7_AD1C.zip
-rw-rw-rw-+ 1 famelung insarlab 2658073568 Jan 17 17:08 S1A_IW_SLC__1SSV_20160723T114945_20160723T115021_012275_01315B_4BF1.zip
-rw-rw-rw-+ 1 famelung insarlab 2619635729 Jan 17 17:09 S1A_IW_SLC__1SSV_20160804T114946_20160804T115022_012450_01372F_C4E2.zip
-rw-rw-rw-+ 1 famelung insarlab 2576452600 Jan 17 17:09 S1A_IW_SLC__1SSV_20160816T114947_20160816T115022_012625_013CEA_AD2C.zip
-rw-rw-rw-+ 1 famelung insarlab 2578011015 Jan 17 17:09 S1A_IW_SLC__1SSV_20160828T114947_20160828T115023_012800_0142DE_D868.zip
drwxrws-w-+ 2 famelung insarlab       4096 Jan 17 16:58 test
//login4/nethome/dwg11/insarlab/TESTDATA_ISCE[59]
```
* For possible problems, check [here](https://github.com/geodesymiami/minsar/blob/master/setup/installation_issues.md).

### *. [Set-up in Miami](./set_up_miami.md) ###
