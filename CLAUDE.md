# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# MinSAR

InSAR processing pipeline. `$MINSAR_HOME` is the repository root (contains `minsar/`, `setup/`, `additions/`).

## Read first

- `architecture_docs/README.md` - quick reference and lookup tables
- `architecture_docs/OVERVIEW.md` - high-level architecture
- `architecture_docs/FILE_STRUCTURE.md` - repository layout
- `architecture_docs/KEY_CONCEPTS.md` - terminology
- `architecture_docs/DEVELOPMENT_GUIDE.md` - coding conventions and testing
- `minsar/bin/ARCHITECTURE.md` - `run_workflow.bash` internals and job submission
- `docs/README_minsarIsce3App.md`, `architecture_docs/ISCE3_WORKFLOW_GENERATOR.md` - ISCE3/dolphin pipeline
- `docs/README_nisar.md` - NISAR (GUNW with MintPy, GSLC with dolphin)

| Entry point | Purpose |
|---|---|
| `minsar/bin/minsarApp.bash` | Main entry point (ISCE2, MintPy, MiaplPy) |
| `minsar/bin/minsarIsce3App.bash` | Entry point for ISCE3 and dolphin (SAFE, CSLC, DISP-S1, NISAR GSLC) |
| `minsar/bin/run_workflow.bash` | Job orchestration for `minsarApp.bash` |
| `minsar/src/minsar/cli/run_isce3_workflow.bash` | Job orchestration for `minsarIsce3App.bash` |
| `minsar/bin/submit_jobs.bash` | Batch submission |
| `minsar/bin/sbatch_conditional.bash` | Resource-checked sbatch |

Configuration: `minsar/defaults/job_defaults.cfg` (walltime, memory per job), `minsar/defaults/queues.cfg` (queue limits), `samples/*.template` (example templates).

## Architecture

Both apps start from a template, or from an AOI plus a name (`create_template.py` then writes the template to `$TE`), work in `$SCRATCHDIR/<template stem>`, and follow the same pattern: a generator writes run files (one command per line) and `.job` files, then an orchestrator submits and monitors them step by step through `submit_jobs.bash`.

| App | Generator | Run files | Steps |
|---|---|---|---|
| `minsarApp.bash` | `create_runfiles.py` | `run_files/` | download, dem, jobfiles, ifgram, mintpy, miaplpy, insarmaps, upload |
| `minsarIsce3App.bash` | `create_isce3_runfiles.py` | `run_files_isce3/` | depend on data type and `--dolphin-mode`, see `--help` |

- **Which app:** `minsarApp.bash` for anything that ends in MintPy or MiaplPy, `minsarIsce3App.bash` for anything that needs ISCE3 or dolphin. Exception: the NISAR `mintpy` step on GUNWs, which `minsarIsce3App.bash` also has. ISCE3 and dolphin run in the sweets pixi environment, not in the `minsar` conda environment.
- **`tools/` is not in git.** It holds separate clones (MintPy, MiaplPy, dolphin, sweets, PlotData, ...) and the conda installation.
- **Patches to MintPy, MiaplPy and ISCE2 live in `additions/`.** `setup/install_additions.bash` symlinks them into `tools/`, so edit the file in `additions/`; a new file there needs its own `ln -sf` line in that script.
- **Files and directories starting with `q` are git-ignored** (throwaway copies).

File-type rules (Bash, Python CLIs and AOI arguments, tests, sweets config) are in `.claude/rules/` and load when matching files are touched.

## Working rules

- **Implement without asking.** Outside plan mode, do the requested work; do not ask whether to implement or wait for plan approval. In plan mode, present a short plan (summary, files affected, steps, risks) and wait.
- **"Just answer" means do not modify anything.** When a prompt says "just answer", reply in chat only: no edits to code or other files, no commits.
- **In plan mode, answer questions in chat.** When the user asks a question (also as a plan rejection reason), answer it in the chat message, not only in the plan file.
- **`scripts/…` and `utils/…` mean `minsar/scripts/…` and `minsar/utils/…`.** Do not create a top-level `scripts/` or `utils/` unless explicitly asked.
- **Do not create or update `PLAN.md`** or other git-tracked plan files. They cause merge conflicts across servers. Plan in chat only.
- **Do not create or extend tests** unless explicitly asked in this request: no new `test_*.py` / `test_*.bash`, no new cases or fixtures in existing files, no registering suites in `run_all_tests.bash` or `tests/run_bash_tests.bash`. A shell smoke check (`--help`, `--dry-run`) is fine, and so is running an existing suite that already covers the change.
- **Do not routinely edit `architecture_docs/`** (especially `FILE_STRUCTURE.md`); it causes merge conflicts across servers. Update only when asked, or for a substantial architecture change where docs were approved as part of the plan.
- **Exception:** when changing `minsar/scripts/check_burst2safe_job_outputs.py` (error strings, output files, behavior), read and update `docs/README_burst_download.md`.
- **Ask before deleting any file.**
- **Ask before adding backward compatibility.** No dual-format parsing, legacy fallbacks, or "also accepts X" without approval.
- **Backward compatibility is not a goal at this stage.** The aim is really good code. When a change means old template files no longer work, `minsarApp.bash` must stop and say so (which key, what to use), as it does today.
- **New features always reprocess from scratch.** Don't add rerun/resume handling or compatibility for output made before the feature existed; existing runs/products are redone, not migrated.
- **Keep changes to `minsar/bin/minsarApp.bash` minor.** Prefer small, localized edits; put new logic in `minsar/lib/*.sh` or a script instead of growing this file.
- **Never modify legacy copies** unless the exact file path is named: everything under `minsar/unused/`, scripts whose basename starts with `old` (e.g. `oldminsarApp.bash`), and legacy copies named `q` + a real script's basename (e.g. `qrun_workflow`). Do not sync or "fix" them for consistency.
- **Refactoring** is OK when localized: extracting functions, not rewriting architecture or changing widely used interfaces.
- **New `.py`, `.bash`, `.sh` scripts must be executable:** `chmod +x` right after creating, copying or moving one.

## Git

Commit after each code change, in the same turn, without being asked. Skip for question-only or read-only turns, when told not to commit, or when there is nothing to commit.

- One short message (about one line), in the tone of recent `git log`. Say why, not a file list.
- `git add` explicit paths. No `git add -A` unless every change belongs in the commit.
- Pass the message with a heredoc. Do not skip hooks. Do not push unless asked.
- Never change git config. No force-push. No amend unless asked.
- **`~/accounts`** (separate repo): when asked to modify something there, always commit and push, without being asked.
- **Version tags** (rules in `docs/README_versioning.md`): once a commit that meets a tag trigger is committed and pushed, create and push the tag without asking. Triggers: a new capability is complete; a CLI option, template key, script on `PATH` or output name was renamed or removed; a fix for wrong results; `conda-lock.yml` changed; MintPy/MiaplPy/ISCE2 updated or `additions/` rebased on a new upstream; just before a large refactor. No tag for internal renames, refactors, removed unused scripts, default or template tweaks. Also tag when `minsar_version.bash --short` shows more than about 50 commits since the last tag. If the commit is not pushed or the tests required there have not passed, suggest the tag in one line with the command instead.
- **Every tag gets a summary** in `docs/changes.md`: 1-3 sentences on what changed, then `Main files:` with only the important scripts. Turn its `Unreleased` section into the new version, commit and push it, then use the same text as the tag message: the title on the first line, a blank line, then the summary and main files (`tag_version.bash minor "$message"`). Push with the command it prints. Never move or replace a pushed tag.

## Chat output

- End every summary of changes with `Files modified: path/to/a.bash, path/to/b.py`.
- For edits to `minsar/bin/minsarApp.bash`, show a short before/after in chat (old lines, then new lines) for each substantive edit.
- Put shell commands and copy-paste snippets on **one line** each. No `\` continuations, no flags on following lines.
- When giving the user commands to run, leave out the `cd` into the project directory; that is obvious.
- Plans read as a first draft: state only the current design. No "previously", "changed from", "instead of X", change logs or "updated:" markers. When a plan is revised, rewrite the affected sections in place.
- "This notebook" / "the notebook" without a path means the currently open notebook in the editor. Do not guess from chat history or recently modified files; if none is open, ask.

## Running and debugging

- **Projects live in `$SCRATCHDIR`.** A project name (e.g. `CameroonAlos2D89`) means `$SCRATCHDIR/<project>`.
- **Bash scripts the user asks for go in `$SCRATCHDIR`** unless another place is named.
- **`cd` to the right directory before rerunning a script.** Several launchers use `WORKDIR=$(pwd)` to decide where logs and jobfiles go.
- **When a change to a bash function or sourced helper (`minsar/lib/*.sh`, `environment.bash`) seems not to work, first ask whether the user re-sourced** (e.g. `source $MINSAR_HOME/setup/environment.bash`). Behavior matching the old code usually means a stale shell. Only then look for logic bugs.
- **Environments:** Stampede3 uses SLURM (`sbatch`/`srun`; check `#SBATCH --mem`, `sacct`, `scontrol show job` for OOM or limits). Jetstream is a plain Linux server with no SLURM; jobs run directly on the node (`free -h`; `dmesg` may be restricted). For "Killed" or resource problems, consider which one the job ran on.
- **"Is it finished?" gets the insarmaps URL.** When the user asks whether a job, dataset or process finished and it did, always show its insarmaps URL from `insarmaps.log` in the project directory (new URLs are appended: take those of this run). If there is none, say so.
- **No advice on restarting a node or switching queues.** Do say whether the current or next step can finish (memory, walltime).
- **Record memory and walltime failures.** When investigating failed jobs and a failure is due to memory (OOM, `MemoryError`, `cannot allocate`) or walltime (`TIMEOUT`, `DUE TO TIME LIMIT`), add the case to `docs/memory_issues.md` (dataset, step, tasks/nodes, peak memory or elapsed time, result) for later memory/walltime optimization.
- **Workflow nuances:**
  - MiaplPy needs the template file: `run_workflow.bash $TE/file.template --miaplpy`
  - `--jobfile` is a special path that bypasses the step logic
  - NESD has 16 steps, geometry 11, depending on `topsStack.coregistration`
  - The MiaplPy run directory varies: `miaplpy/network_<type>/run_files/`
- **Tests:** run the relevant existing suite when it covers the area you changed. They need the MinSAR environment (`source setup/environment.bash`, conda env `minsar`). `--fast` skips `additions/mintpy/tests` and `test_minsarApp_options.bash`.

```bash
./run_all_tests.bash
./run_all_tests.bash --fast
./run_all_tests.bash --python-only
./run_all_tests.bash --bash-only
bash tests/run_bash_tests.bash test_run_workflow.bash
python -m unittest tests.test_create_template_looks
python -m unittest discover -s minsar/utils/tests -p test_alos2_looks.py
```

## Processing reports

When famelung (user `tg851601`) asks for a processing report:

- Create it in the `processing_reports` repo (`tools/processing_reports`), under `famelung/<Project>_<topic>/`, and add a row to the repo's `README.md` index.
- Make the images with insarmaps (`minsar/utils/insarmaps_screenshot.py`). Make each image a clickable link to its insarmaps URL (`[![](image.jpg)](url)`); no separate link under the image.
- Start with a `Summary` section (1-3 sentences), followed by a short `Conclusion` section.
- End with a `Detailed conclusions` section: what each run showed, how the runs compare, open questions.
- When a report compares runs of the same dataset, use the same color scale in all its insarmaps images.
- In tables of insarmaps images, a 2-column table uses square images; a 3-column table uses images with 20% more pixels vertically than horizontally (e.g. 1200x1440).
- Always push the `processing_reports` repo after committing a report change.
- Show the commands that were run, with no comments between them; the differences in the arguments speak for themselves. Put a one-sentence summary of how the commands differ right before them.

## Code style

- Keep comments and output messages short. Comments explain why, not what; drop obvious ones. No progress chatter (`"Cleaning up..."`, `"Removed"`) and no advice in messages:
  - Bad: `echo "Skipping conversion - use a different output name or delete existing file"`
  - Good: `echo "Output file already exists: $OUTPUT_FILE_ABS"`
- Prefer self-documenting names over comments.
- Temporary directories go in the working directory, not `/tmp`, with an absolute path: `TEMP_DIR="$(cd "$WORK_DIR" && pwd)/tmp_<purpose>_$$_${RANDOM}"`.
- Every Python and Bash script supports `--help`, very concise, in this order: usage synopsis, description and options, examples. Under a single `Examples:` heading put command lines only: no labels, notes, comments, prose or blank lines between them.

```text
usage: script.py [-h] [--opt VALUE] FILE

Does one thing. Concise.

options:
  -h, --help     show this help
  --opt VALUE    ...

Examples:
  script.py --opt 1 file.txt
  script.py file.txt
```
