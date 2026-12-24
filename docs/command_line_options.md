# Command line: which command for what

| Command | Datasets | `--stack` | horzvert |
|---|---|---|---|
| `minsarApp.bash` | one: `$TE/X.template`, or `AOI NAME` | yes | no |
| `run_minsar.bash` | one or several: names, or `AOI NAME` | `minsar.stack` in the custom options file | yes, for each asc/desc pair |
| `minsarIsce3App.bash` | one: `$TE/X.template`, or `AOI NAME` | yes | no |
| `run_minsarIsce3.py` | one or several names | `minsar.stack` in the custom options file | no |

The rest of this page is about `run_minsar.bash`. All options of `minsarApp.bash` except `--stack` are accepted and go to every dataset.

## Examples

```bash
run_minsar.bash $TE/FernandinaSenD128.template $TE/FernandinaSenA106.template
run_minsar.bash $TE/FernandinaSenD128 $TE/FernandinaSenA106
run_minsar.bash FernandinaSenD128 FernandinaSenA106
```

The three are the same: SenD128, then SenA106, then horzvert of the two.

```bash
run_minsar.bash FernandinaSenD128 FernandinaSenA106 CerroAzulSenD128 CerroAzulSenA106 --start-date 20260101 --end-date 20260331
```

Four datasets with the same dates, then horzvert for Fernandina and for CerroAzul.

```bash
run_minsar.bash $TE/FernandinaSenD128.template $TE/FernandinaSenA106.template --single-node
```

Three SLURM jobs: SenD128 and SenA106 at the same time, horzvert when both have finished.

```bash
run_minsar.bash -0.425:-0.319,-91.641:-91.449 FernandinaTry1 --platform S1
run_minsar.bash -0.425:-0.319,-91.641:-91.449 FernandinaTry1 --start-date 20260701 --end-date 20261031
```

Writes `FernandinaTry1SenA106.template` and `FernandinaTry1SenD128.template`, runs both, then horzvert. `--flight-dir asc` or `desc` gives one dataset. `minsarApp.bash AOI NAME` writes both templates too but runs only the first.

`--dry-run` prints the commands of any of these (with `AOI NAME` it also writes the templates).

## Which template is used

1. `$TE/X.template` exists: it runs as it is. The custom section is not applied to it. After changing the section, delete the template to have it written again.
2. No template: it is written from the section of X in `$CUSTOM_TEMPLATE_OPTIONS`, which needs `minsar.aoi`.
3. Neither: the command stops before anything runs.

A template file given with a directory other than `$TE` is used from there. `AOI NAME` always writes the templates again and applies the matching section.

`--start-date`, `--end-date` and `--<key> VALUE` are written into the template, so they stay for later runs. See [start-date_end-date_usage.md](start-date_end-date_usage.md).

`run_minsarIsce3.py` follows the same rules with the ISCE3 name: for `AlcedoSenD128` the template is `AlcedoSAFESenD128.template` (`CSLC`, `DISPS1` with `--data-type`).

## Stack of another project

```ini
[AlcedoSenA106]
minsar.aoi = -0.464:-0.381,-91.165:-91.081
minsar.stack = GalapagosSenA106
```

`run_minsar.bash AlcedoSenA106` then runs `minsarApp.bash ... --stack GalapagosSenA106`: MiaplPy on the processed stack of GalapagosSenA106, without an own download or ISCE run.

- The key is also used when `$TE/AlcedoSenA106.template` exists. It is not written into the template, and `minsarApp.bash` itself does not read it.
- If GalapagosSenA106 is in the same command it runs first, whatever the order given. Otherwise it must already be processed.
- Without the key every dataset has its own download and stack.

## horzvert

- Runs for each project that has one ascending and one descending dataset in the command.
- Uses the MiaplPy results if both runs make them, else the MintPy results (`horzvert_timeseries.bash --miaplpy` or `--mintpy`).
- The reference point is `horzvert.refLalo` of `[FernandinaSen]` or `[Fernandina]` in the custom options file. Without it horzvert is left out, and a note says so at the start.
- Left out with `--no-horzvert`, or when the run stops before the time series (e.g. `--stop ifgram`).
- `--queue`, `--no-insarmaps` and `--no-upload` also apply to horzvert.

## Where it runs

| | Datasets | horzvert |
|---|---|---|
| login node | one after the other, with step jobs | after all datasets, one job |
| login node, `--single-node` | one job each, at the same time; after a timeout resubmitted from the step it reached | one job, when both datasets have finished |
| compute node | one after the other on that node; the next download runs while a dataset is processed | on that node |

- The command waits until everything is done: on a login node run it in `tmux` or with `nohup`.
- A failed dataset does not stop the others. Its horzvert and the datasets that use its stack are skipped, and the exit code is 1.
- The output of each run is in `$SCRATCHDIR/<project>/run_minsar.log`. The commands and results are in `$TE/log` and in `log` of the current directory.
