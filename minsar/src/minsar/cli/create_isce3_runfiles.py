#!/usr/bin/env python3
"""Create transparent run files, SLURM job files, and output checks for ISCE3 workflows."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import runpy
import shlex
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from minsar.utils.bbox_cli_argv import fix_argv_for_negative_bbox_sn_we
from minsar.utils.isce3_project_data import link_project_dir, link_stack
from minsar.utils.dolphin_presets import (
    DEFAULT_DOLPHIN_CONFIG,
    DEFAULT_HALF_WINDOW,
    DEFAULT_PRESET,
    DEFAULT_STRIDES,
    DEFAULT_UNWRAP_METHOD,
    DOLPHIN_CONFIG_CHOICES,
    DOLPHIN_CONFIG_HELP,
    DOLPHIN_MAX_NUM_COMPRESSED,
    DOLPHIN_MINISTACK_SIZE,
    DOLPHIN_PRESET_CHOICES,
    DOLPHIN_PRESET_HELP,
    DOLPHIN_PRESETS,
    NISAR_GSLC_POSTING_M,
    NISAR_RESOLUTION_PRESETS,
    NO_PRESET_NAMING_HELP,
    MODE_OPERA_DISP_METHOD_STRING,
    OPERA_DISP_METHOD_STRING,
    count_opera_cslc_bursts,
    dolphin_method_string,
    dolphin_config_name_token,
    dolphin_window_cli_flags,
    dolphin_worker_cli_flags,
    normalize_dolphin_config,
    normalize_dolphin_preset,
    normalize_tropo_method,
    normalize_unwrap_method,
    parse_strides,
    pixel_and_window_m,
    resolve_half_window_strides,
    single_run_science_passthrough,
)
from minsar.utils import isce3_steps
from minsar.utils.isce3_dolphin_experiment import (
    DEFAULT_DOLPHIN_DIR,
    DEFAULT_DOLPHIN_MODE,
    DEFAULT_FROM_DIR,
    canonical_dolphin_mode,
    config_yaml_name,
    has_cslc_or_gslc,
    parse_passthrough_pairs,
    passthrough_cli_flags,
    read_run_slice_sidecar,
    resolve_dolphin_dir,
    stage_dolphin_inputs,
    write_dolphin_dir_sidecar,
    write_run_slice_sidecar,
)


WORKFLOW_CHOICES = ("safe", "cslc", "disp", "gslc")
# Workflows that end in a dolphin stack
DOLPHIN_WORKFLOWS = frozenset({"safe", "cslc", "gslc"})
PLATFORM_DATA_TYPES = {"S1": ("safe", "cslc", "disp"), "NISAR": ("gslc", "rslc")}
IONO_METHODS = ("auto", "gunw", "split", "no")
MISSING_GUNW_FILE = "missing_GUNW_pairs.txt"
# part of a frame's footprint inside the AOI from which the NISAR resolution defaults to coarse
WHOLE_FRAME_PART = 0.9
DEFAULT_DOWNLOAD_PARALLEL = 32
TROPO_MISSING_CHOICES = ("era5", "skip", "stop")
DERAMP_CHOICES = ("no", "linear", "quadratic")
SWEETS_CONFIG = "sweets_config.yaml"
DATA_TYPE_ALIASES = {
    "safe": "safe",
    "cslc": "cslc",
    "disps1": "disp",
    "disp-s1": "disp",
    "disp-ni": "disp-ni",
    "dispni": "disp-ni",
    "gslc": "gslc",
    "rslc": "rslc",
}
RUN_FILES_DIRNAME = "run_files_isce3"
CREATE_CSLC_QUEUE_META = ".isce3_create_cslc_queue"
DEFERRED_TASK_LIST_STAGES = frozenset({"create_cslc"})
RUN_ONLY_STAGES = frozenset({"upload", "upload_mintpy"})
# job_defaults.cfg row of a stage whose name is not a row
STAGE_PROFILE_NAMES = {"mintpy": "smallbaseline_wrapper"}
DOWNLOAD_STAGE_NAMES = {
    "safe": ("download_safe", "create_cslc"),
    "cslc": ("download_cslc",),
    "gslc": ("download_gslc",),
    "disp": ("download_disp", "reformat_disp"),
}
PHASE_CHOICES = ("download", "dolphin", "post", "all")
PIXI_STAGES = frozenset({
    "download_disp",
    "reformat_disp",
    "download_cslc",
    "download_gslc",
    "download_safe",
    "dolphin",
    "dolphin_wrapped",
    "dolphin_unwrap",
    "dolphin_timeseries",
})
DOLPHIN_SPLIT_STAGES = ("dolphin_wrapped", "dolphin_unwrap", "dolphin_timeseries")
S1_DOLPHIN_INPUT_FLAGS = "--subdataset /data/VV"
# dolphin reads the VRTs as rasters; the wavelength is not in their names
# Block shape and blocks at once come from frame_phase_linking_cli_flags at run time (node memory, strides, dates)
NISAR_DOLPHIN_INPUT_FLAGS = "--input-options.wavelength $(nisar_gslc_files.py data --wavelength)"
DOLPHIN_MODE_CHOICES = ("single-run", "opera")
REFERENCE_METHOD_CHOICES = ("NONE", "POINT", "MEDIAN", "BORDER", "HIGH_COHERENCE")
DEFAULT_REFERENCE_METHOD = "HIGH_COHERENCE"
_REFERENCE_METHOD_BY_VALUE = {
    "none": "NONE",
    "point": "POINT",
    "median": "MEDIAN",
    "border": "BORDER",
    "high_coherence": "HIGH_COHERENCE",
}
OPERA_DOLPHIN_STAGES = ("disp_s1_process", "reformat_disp")
# Legacy sidecar run files (pre --dolphin-mode opera); removed on regenerate.
LEGACY_UNNUMBERED_RUN_BASENAMES = (
    "run_disp_s1_process",
    "run_reformat_disp",
)
DISP_S1_PRODUCE_DIR = "disp_s1_produce"
DISP_S1_PROCESS_CMD = "disp_s1_process.py"
DEFAULT_DISP_S1_MINISTACK_SIZE = 15
# half_window is (y, x); strides is (y, x). See minsar.utils.dolphin_presets.

def _split_dolphin_config_flags(argv: list[str]) -> tuple[list[str], list[str]]:
    """Remove --section.option flags and their values from argv.

    Left in argv, argparse gives the first value to the optional NAME positional.
    """
    kept: list[str] = []
    dolphin_flags: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            kept.extend(argv[index:])
            break
        index += 1
        if not (token.startswith("--") and "." in token.split("=", 1)[0]):
            kept.append(token)
            continue
        dolphin_flags.append(token)
        if "=" in token:
            continue
        while index < len(argv) and not argv[index].startswith("--"):
            dolphin_flags.append(argv[index])
            index += 1
    return kept, dolphin_flags


ARGV_FIX_KW = {
    "consume_one": (
        "--data-type",
        "--platform",
        "--flight-dir",
        "--start-date",
        "--end-date",
        "--start",
        "--end",
        "--stop",
        "--dostep",
        "--track",
        "--relativeOrbit",
        "--frame-id",
        "--queue",
        "--long-queue",
        "--config",
        "--sleep",
        "--half-window-preset",
        "--burst-count-method",
        "--phase",
        "--dolphin-dir",
        "--from-dolphin-dir",
        "--unwrap-method",
        "--tropo-method",
        "--tropo-missing",
        "--iono-method",
        "--parallel",
        "--ministack-size",
        "--dolphin-mode",
        "--dolphin-config",
        "--reference-method",
    ),
    "consume_two": (
        "--half-window",
        "--stride",
    ),
    "flags": (
        "--safe",
        "--cslc",
        "--disp-S1",
        "--dry-run",
        "--run",
        "--no-dolphin-split",
        "--preset-naming",
        "--no-preset-naming",
        "--whole-frame",
    ),
}


def _dolphin_config_in_argv(argv: list[str]) -> bool:
    return any(token == "--dolphin-config" or token.startswith("--dolphin-config=") for token in argv)


def _half_window_preset_in_argv(argv: list[str]) -> bool:
    return any(
        token == "--half-window-preset" or token.startswith("--half-window-preset=")
        for token in argv
    )


def _preset_naming_in_argv(argv: list[str]) -> bool:
    return any(token in {"--preset-naming", "--no-preset-naming"} for token in argv)


def _resolve_he5_naming(
    work_dir: Path,
    args: argparse.Namespace,
    argv: list[str],
) -> tuple[str, str, bool]:
    """Return (dolphin_config, half_window_preset, preset_naming) for HE5 tags / sidecar.

    Explicit CLI wins; otherwise ``.isce3_run_slice``; otherwise argparse defaults.
    """
    sidecar = read_run_slice_sidecar(work_dir)
    if _dolphin_config_in_argv(argv):
        dolphin_config = normalize_dolphin_config(args.dolphin_config_preset)
    elif sidecar.get("dolphin_config"):
        dolphin_config = normalize_dolphin_config(sidecar["dolphin_config"])
    else:
        dolphin_config = normalize_dolphin_config(args.dolphin_config_preset)

    if _half_window_preset_in_argv(argv):
        half_window_preset = normalize_dolphin_preset(args.preset)
    elif sidecar.get("half_window_preset"):
        try:
            half_window_preset = normalize_dolphin_preset(sidecar["half_window_preset"])
        except ValueError:
            half_window_preset = normalize_dolphin_preset(args.preset)
    else:
        half_window_preset = normalize_dolphin_preset(args.preset)

    if _preset_naming_in_argv(argv):
        preset_naming = bool(args.preset_naming)
    elif sidecar.get("preset_naming") in {"true", "false"}:
        preset_naming = sidecar["preset_naming"] == "true"
    else:
        preset_naming = bool(args.preset_naming)

    return dolphin_config, half_window_preset, preset_naming


def _normalize_dolphin_mode(value: str) -> str:
    """Normalize --dolphin-mode to single-run or opera."""
    token = value.strip().lower().replace("_", "-")
    if token not in DOLPHIN_MODE_CHOICES:
        raise argparse.ArgumentTypeError(
            f"invalid --dolphin-mode {value!r}; use {', '.join(DOLPHIN_MODE_CHOICES)}"
        )
    return token


def _normalize_reference_method(value: str) -> str:
    """Normalize opera-utils disp-s1-reformat --reference-method."""
    token = value.strip().upper().replace("-", "_")
    if token in REFERENCE_METHOD_CHOICES:
        return token
    by_value = _REFERENCE_METHOD_BY_VALUE.get(value.strip().lower().replace("-", "_"))
    if by_value:
        return by_value
    raise argparse.ArgumentTypeError(
        f"invalid --reference-method {value!r}; use {', '.join(REFERENCE_METHOD_CHOICES)}"
    )


_DATA_TYPE_NAME_TOKEN = {"safe": "SAFE", "cslc": "CSLC", "disp": "DISPS1"}
# Longer tokens first so DISPS1 is not partially stripped as DISP.
# Uppercase only: PopoTestDisps1 is a basename, not a DISPS1 data-type suffix.
_DATA_TYPE_NAME_SUFFIX_RE = re.compile(r"(DISPS1|CSLC|SAFE|DISP)$")
_LEGACY_DOLPHIN_MODE_SUFFIX_RE = re.compile(r"(Opera|Standard)$", re.IGNORECASE)
# Same tokens as DOLPHIN_CONFIG_METHOD_TOKENS (non-default --dolphin-config).
_DOLPHIN_CONFIG_NAME_SUFFIX_RE = re.compile(r"(DispS1Downloaded|DispS1Process|Pydantic)$")
_DOLPHIN_CONFIG_FROM_NAME = {
    "DispS1Downloaded": "disp-s1-downloaded",
    "DispS1Process": "disp-s1-process",
    "Pydantic": "pydantic",
}
_ORBIT_LABEL_SUFFIX_RE = re.compile(
    r"(?P<sat>Sen|S1|TSX|ALOS2|CSK|RS2|ENV|Nisar|Alos2)(?P<pass>[AD])(?P<orbit>\d+)$",
    re.IGNORECASE,
)


def _strip_orbit_label_suffix(name: str) -> str:
    """Remove trailing SenD87 / NisarA159-style orbit label from a project basename."""
    return _ORBIT_LABEL_SUFFIX_RE.sub("", str(name).strip())


def _strip_dolphin_config_name_suffix(name: str) -> tuple[str, str | None]:
    """Strip DispS1Downloaded/DispS1Process/Pydantic from a stem; return (stem, dolphin_config or None)."""
    match = _DOLPHIN_CONFIG_NAME_SUFFIX_RE.search(str(name).strip())
    if not match:
        return str(name).strip(), None
    return name[: match.start()], _DOLPHIN_CONFIG_FROM_NAME[match.group(1)]


def _aoi_name_with_data_type(
    name: str,
    workflow: str,
    dolphin_mode: str = DEFAULT_DOLPHIN_MODE,
    dolphin_config: str | None = None,
) -> str:
    """Append SAFE/CSLC/DISPS1, optional config token, and Opera to an AOI basename."""
    base = _LEGACY_DOLPHIN_MODE_SUFFIX_RE.sub("", str(name).strip())
    base = _strip_orbit_label_suffix(base)
    base, _ = _strip_dolphin_config_name_suffix(base)
    if not base:
        base = str(name).strip()
    stripped = _DATA_TYPE_NAME_SUFFIX_RE.sub("", base)
    if not stripped:
        stripped = base
    token = _DATA_TYPE_NAME_TOKEN.get(workflow, "")
    out = f"{stripped}{token}" if token else stripped
    mode = canonical_dolphin_mode(dolphin_mode)
    if mode == "single-run" and workflow in {"cslc", "safe"}:
        cfg_token = dolphin_config_name_token(dolphin_config)
        if cfg_token:
            out = f"{out}{cfg_token}"
    if mode == "opera" and workflow in DOLPHIN_WORKFLOWS:
        out = f"{out}Opera"
    return out


def _s1_orbit_label(flight_dir: str, track: int) -> str:
    """Return SenA87 / SenD87 from --flight-dir and relative orbit."""
    letter = "A" if str(flight_dir).strip().lower().startswith("a") else "D"
    return f"Sen{letter}{int(track)}"


def _resolve_aoi_orbit_label(aoi: str, flight_dir: str, track: int | None = None, platform: str = "S1") -> str:
    """Orbit label (SenD87, NisarA151) from --track or get_sar_coverage for the AOI pass."""
    if track is not None:
        label = _s1_orbit_label(flight_dir, track)
        return label.replace("Sen", "Nisar", 1) if platform == "NISAR" else label
    from minsar.scripts.create_template import (
        _effective_flight_dir_for_coverage,
        _run_get_sar_coverage,
        _validate_coverage_for_flight_dir,
    )

    coverage = _run_get_sar_coverage(aoi, platform, flight_dir=flight_dir)
    flight_dir_eff = _effective_flight_dir_for_coverage(flight_dir, coverage)
    msg = _validate_coverage_for_flight_dir(coverage, flight_dir_eff)
    if msg:
        raise ValueError(msg)
    if flight_dir_eff in ("desc", "desc,asc"):
        return str(coverage["desc_label"])
    return str(coverage["asc_label"])


def _aoi_project_name(
    name: str,
    workflow: str,
    aoi: str,
    flight_dir: str,
    track: int | None = None,
    dolphin_mode: str = DEFAULT_DOLPHIN_MODE,
    dolphin_config: str | None = None,
    platform: str = "S1",
) -> str:
    """Full AOI project name: HawaiiPunaCSLCSenD87, HawaiiPunaCSLCDispS1ProcessSenD87, HawaiiKilaueaNisarA151, …"""
    base = _aoi_name_with_data_type(
        name, workflow, dolphin_mode=dolphin_mode, dolphin_config=dolphin_config
    )
    if _ORBIT_LABEL_SUFFIX_RE.search(base):
        return base
    return f"{base}{_resolve_aoi_orbit_label(aoi, flight_dir, track, platform)}"


def _normalize_phase(value: str) -> str:
    """Normalize --phase to download, dolphin, post, or all."""
    token = value.strip().lower().replace("-", "_")
    if token in {"download_create_cslc", "download"}:
        return "download"
    if token in {"he5", "hdfeos5", "ingest", "ingest_insarmaps", "dolphin_2_he5"}:
        return "post"
    if token in PHASE_CHOICES:
        return token
    raise argparse.ArgumentTypeError(
        f"invalid --phase {value!r}; use download, dolphin, post, or all"
    )


def _post_stage_names(workflow: str, dolphin_mode: str = DEFAULT_DOLPHIN_MODE) -> tuple[str, ...]:
    """Stages that do not need on-disk CSLCs/GSLCs to regenerate run files."""
    return isce3_steps._post_stage_names(workflow, dolphin_mode)


def _stage_selected(
    name: str,
    selected: frozenset[str],
) -> bool:
    """True when this stage is in the requested generation range."""
    return name in selected


def _resolve_selected_stages(
    args: argparse.Namespace,
    workflow: str,
    split_dolphin: bool,
) -> frozenset[str]:
    """Resolve --dostep / --start / --end, or legacy --phase, to stage names."""
    dostep = isce3_steps.normalize_step(args.dostep) if getattr(args, "dostep", None) else None
    step_start = isce3_steps.normalize_step(args.step_start) if getattr(args, "step_start", None) else None
    step_end = isce3_steps.normalize_step(args.step_end) if getattr(args, "step_end", None) else None
    if dostep and (step_start or step_end):
        raise ValueError("--dostep cannot be combined with --start or --end")
    return isce3_steps.selected_stage_names(
        workflow,
        args.dolphin_mode,
        split_dolphin=split_dolphin,
        dostep=dostep or None,
        start=step_start or None,
        end=step_end or None,
        phase=getattr(args, "phase", None),
    )


def infer_dataset_from_name(name: str) -> tuple[str | None, str | None, str | None]:
    """Return (workflow, dolphin_mode, dolphin_config) encoded in a project or template stem.

    ``unittestHawaiiPunaCSLCOperaSenD87`` is cslc + opera. ``HawaiiPunaCSLCDispS1DownloadedSenD87``
    is cslc + disp-s1-downloaded. ``HawaiiPunaCSLCDispS1ProcessSenD87`` is cslc + disp-s1-process.
    ``HawaiiPunaDISPS1SenD87`` is disp-s1. Missing tokens return None.
    """
    stem = Path(str(name).strip()).name
    if stem.lower().endswith(".template"):
        stem = stem[: -len(".template")]
    stem = _strip_orbit_label_suffix(stem)
    mode: str | None = None
    mode_match = _LEGACY_DOLPHIN_MODE_SUFFIX_RE.search(stem)
    if mode_match:
        mode = "opera" if mode_match.group(1).lower() == "opera" else "single-run"
        stem = stem[: mode_match.start()]
    stem, dolphin_config = _strip_dolphin_config_name_suffix(stem)
    type_match = _DATA_TYPE_NAME_SUFFIX_RE.search(stem)
    if not type_match:
        return None, None, None
    token = type_match.group(1).upper()
    workflow = {"SAFE": "safe", "CSLC": "cslc", "DISPS1": "disp", "DISP": "disp"}[token]
    if workflow == "disp":
        return "disp", None, None
    return workflow, mode, dolphin_config


def infer_dataset(
    project: str,
    work_dir: Path | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Infer workflow, dolphin-mode, and dolphin-config from the project name, then sidecars."""
    workflow, mode, dolphin_config = infer_dataset_from_name(project)
    root = Path(work_dir) if work_dir is not None else None
    if root is None or not root.is_dir():
        return workflow, mode, dolphin_config
    sidecar = read_run_slice_sidecar(root)
    if mode is None and workflow != "disp":
        sidecar_mode = sidecar.get("dolphin_mode")
        if sidecar_mode in {"opera", "single-run"}:
            mode = sidecar_mode
    if dolphin_config is None and workflow in DOLPHIN_WORKFLOWS:
        sc_cfg = sidecar.get("dolphin_config")
        if sc_cfg:
            try:
                dolphin_config = normalize_dolphin_config(sc_cfg)
            except ValueError:
                pass
    run_dir = root / RUN_FILES_DIRNAME
    if workflow is None and run_dir.is_dir():
        if (run_dir / "run_01_download_cslc").is_file() or any(run_dir.glob("run_*_download_cslc")):
            workflow = "cslc"
        elif (run_dir / "run_01_download_safe").is_file() or any(run_dir.glob("run_*_download_safe")):
            workflow = "safe"
        elif (run_dir / "run_01_download_disp").is_file() or any(run_dir.glob("run_*_download_disp")):
            workflow = "disp"
        elif any(run_dir.glob("run_*_download_gslc")):
            workflow = "gslc"
    if workflow in DOLPHIN_WORKFLOWS and mode is None and run_dir.is_dir():
        if any(run_dir.glob("run_*_disp_s1_process")):
            mode = "opera"
    if workflow == "disp":
        mode = None
        dolphin_config = None
    return workflow, mode, dolphin_config


def _apply_dataset_inference(
    args: argparse.Namespace,
    workflow: str,
    argv: list[str],
    project: str,
    work_dir: Path,
) -> str:
    """Fill missing --data-type / --dolphin-mode / --dolphin-config from the project name."""
    explicit_type = bool(args.data_type or args.safe or args.cslc or args.disp)
    explicit_mode = any(
        token == "--dolphin-mode" or token.startswith("--dolphin-mode=") for token in argv
    )
    explicit_config = _dolphin_config_in_argv(argv)
    inferred_type, inferred_mode, inferred_config = infer_dataset(project, work_dir)
    public = "disp-s1" if workflow == "disp" else workflow
    inferred_public = "disp-s1" if inferred_type == "disp" else inferred_type
    if explicit_type and inferred_type and inferred_type != workflow:
        print(
            f"Warning: project name {project} looks like data-type {inferred_public}, using {public}",
            file=sys.stderr,
        )
    notes: list[str] = []
    if not explicit_type and inferred_type and inferred_type != workflow:
        workflow = inferred_type
        notes.append(f"--data-type {'disp-s1' if inferred_type == 'disp' else inferred_type}")
    if (
        not explicit_mode
        and inferred_mode
        and workflow in DOLPHIN_WORKFLOWS
        and inferred_mode != args.dolphin_mode
    ):
        args.dolphin_mode = inferred_mode
        notes.append(f"--dolphin-mode {inferred_mode}")
    if (
        not explicit_config
        and inferred_config
        and workflow in DOLPHIN_WORKFLOWS
        and args.dolphin_mode == "single-run"
        and inferred_config != args.dolphin_config_preset
    ):
        args.dolphin_config_preset = inferred_config
        notes.append(f"--dolphin-config {inferred_config}")
    if notes:
        print(f"Inferred {' '.join(notes)} from {project}")
    if args.dolphin_mode == "opera" and workflow == "disp":
        raise ValueError("--dolphin-mode opera cannot be used with --data-type disp-s1")
    if args.dolphin_mode == "opera" and args.no_dolphin_split:
        raise ValueError("--no-dolphin-split does not apply to --dolphin-mode opera")
    return workflow


def _missing_slc_message(workflow: str) -> str:
    """Error when --phase dolphin cannot write Dolphin YAML from on-disk SLCs."""
    if workflow == "safe":
        where = "gslcs/**/t*.h5"
    elif workflow == "cslc":
        where = "data/*CSLC*.h5"
    elif workflow == "gslc":
        where = "data/NISAR_L2_*_GSLC_*.h5"
    else:
        where = "SLC inputs"
    return (
        f"CSLCs/GSLCs not found ({where}); run `--start download` first. "
        "Dolphin science steps write YAML from those files and are not used for "
        "dolphin_2_he5 or ingest_insarmaps"
    )


def _isce3_run_dir(work_dir: Path) -> Path:
    """Return the ISCE3 run/job files directory under the project."""
    return work_dir / RUN_FILES_DIRNAME


def _run_basename_for_stage(name: str, number: int) -> str:
    """Run-file basename: run_NN_<stage>."""
    return f"run_{number:02d}_{name}"


def _run_file_stage_name(path: Path) -> str | None:
    """Stage name from run_NN_<stage> or run_NN_<stage>_N.job, or None."""
    stem = path.stem if path.suffix == ".job" else path.name
    for basename in LEGACY_UNNUMBERED_RUN_BASENAMES:
        if stem == basename or re.fullmatch(rf"{re.escape(basename)}_\d+", stem):
            return basename.removeprefix("run_")
    match = re.match(r"^run_\d{2}_(.+)$", stem)
    if not match:
        return None
    rest = match.group(1)
    if re.fullmatch(r".+_\d+$", rest):
        rest = re.sub(r"_\d+$", "", rest)
    if rest == "dolphin_2_hdfeos5":
        return "dolphin_2_he5"
    return rest


def _format_template_path(template: str) -> str:
    """Return template path, shortening with $TE when under the TE directory."""
    path = str(Path(template).expanduser().resolve())
    te = os.environ.get("TE")
    if te:
        te_path = str(Path(te).expanduser().resolve())
        if path.startswith(te_path):
            suffix = path[len(te_path) :]
            if not suffix.startswith("/"):
                suffix = "/" + suffix
            return "$TE" + suffix
    return path


def _log_command_line(log_dirs: Path | list[Path], script_name: str, argv: list[str]) -> None:
    """Append the invocation to each log_dir/log (deduped by resolved path)."""
    if isinstance(log_dirs, Path):
        destinations = [log_dirs]
    else:
        destinations = list(log_dirs)
    simplified = []
    for arg in argv:
        if os.environ.get("SCRATCHDIR") and arg.startswith(os.environ["SCRATCHDIR"]):
            simplified.append("$SCRATCHDIR" + arg[len(os.environ["SCRATCHDIR"]):])
        elif os.environ.get("SAMPLESDIR") and arg.startswith(os.environ["SAMPLESDIR"]):
            simplified.append("$SAMPLESDIR" + arg[len(os.environ["SAMPLESDIR"]):])
        elif os.environ.get("TE") and arg.startswith(os.environ["TE"]):
            simplified.append("$TE" + arg[len(os.environ["TE"]):])
        else:
            simplified.append(arg)
    stamp = datetime.datetime.now().strftime("%Y%m%d:%H-%M")
    line = f"{stamp} + {script_name}"
    if simplified:
        line += " " + " ".join(simplified)
    seen: set[Path] = set()
    for log_dir in destinations:
        log_dir.mkdir(parents=True, exist_ok=True)
        real = log_dir.resolve()
        if real in seen:
            continue
        seen.add(real)
        with (real / "log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


@dataclass(frozen=True)
class ResourceProfile:
    """Resource and execution policy for one workflow stage."""

    execution_mode: str
    walltime: str
    memory_mb: int
    num_threads: int
    queue_class: str


@dataclass
class Stage:
    """One ordered workflow stage used to generate run and job files."""

    number: int
    name: str
    title: str
    execution_mode: str
    run_file: str
    job_file: str
    command: str
    queue: str
    walltime: str
    memory_mb: int
    num_threads: int


def _require_job_env() -> None:
    """Fail early when MinSAR job-submission environment is incomplete."""
    missing = [
        name
        for name in ("JOBSCHEDULER_PROJECTNAME", "JOBSCHEDULER", "PLATFORM_NAME", "MINSAR_HOME")
        if not os.getenv(name)
    ]
    if missing:
        raise RuntimeError(
            "MinSAR job environment incomplete (missing "
            + ", ".join(missing)
            + "); source setup/environment.bash (or equivalent) before creating job files"
        )
    if not os.getenv("ISCE_STACK"):
        # JOB_SUBMIT always builds a topsStack/stripmapStack path; a placeholder is enough for headers.
        os.environ["ISCE_STACK"] = str(Path(os.environ["MINSAR_HOME"]) / "tools" / "isce2" / "contrib" / "stack")


def _cap_walltime_for_queue(walltime: str, queue: str, wall_time_factor: float) -> str:
    """Apply queues.cfg WALLTIME_FACTOR then cap at MAX_WALLTIME for the queue."""
    import minsar.utils.process_utilities as putils

    scaled = putils.multiply_walltime(walltime, factor=wall_time_factor)
    platform = os.getenv("PLATFORM_NAME", "stampede3")
    queue_params = putils.get_queue_rerun_params(platform, queue)
    max_wt = queue_params["MAX_WALLTIME"]
    if max_wt.lower() in ("n/a", "na", ""):
        return scaled
    max_sec = putils.walltime_to_seconds(max_wt)
    cur_sec = putils.walltime_to_seconds(scaled)
    if cur_sec <= max_sec:
        return scaled
    hours = max_sec // 3600
    minutes = (max_sec % 3600) // 60
    seconds = max_sec % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _make_job_submit(project_dir: Path, run_dir: Path, queue: str, profile: ResourceProfile):
    """Construct JOB_SUBMIT so set_job_queue_values loads queues.cfg for this queue."""
    _require_job_env()
    from minsar.job_submission import JOB_SUBMIT

    inps = argparse.Namespace(
        queue=queue,
        work_dir=str(project_dir),
        out_dir=str(run_dir),
        num_data=1,
        wall_time=profile.walltime,
        memory=str(profile.memory_mb),
        num_memory_units=None,
        copy_to_tmp=False,
        remora=False,
        custom_template_file=None,
        reserve_node=1,
    )
    job = JOB_SUBMIT(inps)
    job.default_wall_time = _cap_walltime_for_queue(profile.walltime, queue, float(job.wall_time_factor))
    job.default_memory = profile.memory_mb
    job.default_num_threads = profile.num_threads
    job.number_of_parallel_tasks_per_node = min(
        max(1, int(job.number_of_cores_per_node) // max(1, profile.num_threads)),
        max(1, int(job.max_memory_per_node) // max(1, profile.memory_mb)),
    )
    job.email_notif = bool(os.getenv("NOTIFICATIONEMAIL"))
    job.queue = job.queue_name    # the given queue; on a compute node in a one-node run, the node's queue
    return job


def _track_from_template_options(options: dict) -> str:
    """Return relative orbit as string from asf.relativeOrbit, or '' if missing."""
    raw = options.get("asf.relativeOrbit")
    if raw is None or str(raw).strip() == "":
        return ""
    return str(int(str(raw).strip()))


def _track_source_for_context(args: argparse.Namespace, options: dict | None = None) -> str:
    """Return 'cli', 'template', or '' for how relative orbit was resolved."""
    if args.track is not None:
        return "cli"
    if options and _track_from_template_options(options):
        return "template"
    return ""


def _resolve_track_for_context(args: argparse.Namespace, options: dict) -> str:
    """CLI --track / --relativeOrbit overrides template asf.relativeOrbit."""
    if args.track is not None:
        return str(args.track)
    return _track_from_template_options(options)


def _flight_direction_for_burst_count(context: dict[str, object]) -> str:
    """Return asc/desc from context CLI or template flight-direction fields."""
    flight = str(context.get("flight_direction") or "").strip()
    if flight:
        return flight
    template = str(context.get("template") or "")
    if template:
        from minsar.utils.generate_sweets_config import flight_direction_from_template

        resolved = flight_direction_from_template(template)
        if resolved:
            return resolved
    return ""


def _resolve_n_bursts_for_dolphin(
    work_dir: Path,
    context: dict[str, object],
    *,
    burst_count_method: str = "sar_coverage",
) -> int:
    """Burst count from AOI footprints when track is known, else data/ or ASF coverage."""
    aoi = str(context.get("aoi") or "").strip()
    track_raw = str(context.get("track") or "")
    track = int(track_raw) if track_raw else None
    flight = _flight_direction_for_burst_count(context) or None

    if aoi and track is not None:
        from minsar.utils.generate_sweets_config import count_bursts_covering_aoi

        n_bursts = count_bursts_covering_aoi(aoi, track=track, flight_direction=flight)
        print(
            f"  dolphin n_bursts={n_bursts} from opera-utils footprints (track={track})",
            file=sys.stderr,
        )
        return n_bursts

    data_dir = work_dir / "data"
    if any(data_dir.glob("OPERA_L2_CSLC-S1_*.h5")):
        n_bursts = count_opera_cslc_bursts(data_dir)
        print(f"  dolphin n_bursts={n_bursts} from {data_dir}", file=sys.stderr)
        return n_bursts
    if not aoi:
        return 1

    if burst_count_method == "opera-utils":
        if track is None:
            raise ValueError(
                "--burst-count-method opera-utils requires --track (or template asf.relativeOrbit)"
            )
        from minsar.utils.generate_sweets_config import count_bursts_covering_aoi

        n_bursts = count_bursts_covering_aoi(aoi, track=track, flight_direction=flight)
        print(f"  dolphin n_bursts={n_bursts} from opera-utils (track={track})", file=sys.stderr)
        return n_bursts

    from minsar.scripts.create_template import _run_get_sar_coverage
    from minsar.scripts.get_sar_coverage import count_bursts_on_orbit

    if track is not None:
        track_source = str(context.get("track_source") or "")
        if track_source == "cli":
            print(f"  dolphin track={track} from CLI", file=sys.stderr)
        elif track_source == "template":
            print(f"  dolphin track={track} from template", file=sys.stderr)
        else:
            print(f"  dolphin track={track}", file=sys.stderr)
    else:
        if not flight:
            raise ValueError(
                "--burst-count-method sar_coverage requires --flight-dir "
                "(or template flight direction) when --track is not set"
            )
        coverage = _run_get_sar_coverage(aoi, "S1", flight_dir=flight)
        orbit_key = "desc_relorbit" if flight.lower().startswith("d") else "asc_relorbit"
        if orbit_key not in coverage:
            raise RuntimeError(f"get_sar_coverage.py did not return {orbit_key} for AOI {aoi!r}")
        track = int(coverage[orbit_key])
        print(f"  dolphin track={track} from get_sar_coverage.py ({flight})", file=sys.stderr)
    if not flight:
        raise ValueError(
            "--burst-count-method sar_coverage requires --flight-dir when estimating bursts from ASF"
        )
    n_bursts = count_bursts_on_orbit(aoi, track, flight)
    print(f"  dolphin n_bursts={n_bursts} from get_sar_coverage.py (track={track})", file=sys.stderr)
    return n_bursts


def _strip_bash_script_header(text: str) -> str:
    """Return command body without shebang or leading set -e lines."""
    body: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not body:
            if not stripped or stripped.startswith("#!"):
                continue
            if stripped.startswith("set -"):
                continue
        body.append(line)
    return "\n".join(body).strip()


def _pixi_run_script(commands: str) -> str:
    """Executable run file that runs stage commands inside the SWEETS pixi environment."""
    from minsar.utils.sweets_pixi import SWEETS_PATH_EXPORT

    body = _strip_bash_script_header(commands)
    if not body:
        body = "true"
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"{SWEETS_PATH_EXPORT}\n"
        "\n"
        f"{body}\n"
    )


def _disp_s1_run_script(commands: str) -> str:
    """Run disp_s1_process in the disp-s1 conda env (not SWEETS pixi)."""
    body = _strip_bash_script_header(commands)
    if not body:
        body = "true"
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'export PATH="${MINSAR_HOME}/minsar/scripts:${PATH}"\n'
        'source "${MINSAR_HOME}/minsar/scripts/activate_disp_s1_env.bash"\n'
        "\n"
        f"{body}\n"
    )


def _pixi_run_script_with_tail(pixi_commands: str, tail_commands: list[str]) -> str:
    """Sweets-env body for dolphin, then minsar-env commands (create_html needs MintPy)."""
    from minsar.utils.sweets_pixi import SWEETS_PATH_EXPORT

    pixi_body = _strip_bash_script_header(pixi_commands)
    if not pixi_body:
        pixi_body = "true"
    # Indent body for the subshell (PATH only applies to sweets commands).
    indented = "\n".join(f"  {line}" if line else "" for line in pixi_body.splitlines())
    tail = "\n".join(tail_commands) + "\n" if tail_commands else ""
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "(\n"
        f"  {SWEETS_PATH_EXPORT}\n"
        f"{indented}\n"
        ")\n"
        f"{tail}"
    )


# Dolphin stages that run plot_dolphin_summary_pngs / create_html outside pixi (MintPy not in SWEETS).
_DOLPHIN_PIXI_PLOT_TAIL_STAGES = frozenset({"dolphin", "dolphin_timeseries"})


def _is_deferred_batch_job(path: Path, deferred_names: set[str]) -> bool:
    """True when path is run_NN_<stage>_N.job for a deferred task-list stage."""
    if path.suffix != ".job":
        return False
    match = re.match(r"run_\d{2}_(.+)_\d+$", path.stem)
    return bool(match and match.group(1) in deferred_names)


def _dolphin_stop_after_stitch_flags() -> str:
    """Dolphin config flags for wrapped + stitch only (no unwrap or timeseries)."""
    return (
        "--unwrap-options.no-run-unwrap "
        "--timeseries-options.no-run-inversion "
        "--timeseries-options.no-run-velocity"
    )


def _normalize_dolphin_preset(value: str) -> str:
    try:
        return normalize_dolphin_preset(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parse_yx_pair(values: list[str], option: str) -> tuple[int, int]:
    """Parse Y X integers for --half-window / --stride."""
    if len(values) != 2:
        raise argparse.ArgumentTypeError(f"{option} requires Y X")
    try:
        y_val = int(values[0])
        x_val = int(values[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{option} requires integer Y X") from exc
    if y_val < 1 or x_val < 1:
        raise argparse.ArgumentTypeError(f"{option} values must be >= 1")
    return y_val, x_val


def _dolphin_window_cli_flags(
    half_window: tuple[int, int] | None,
    strides: tuple[int, int] | None,
) -> str:
    """CLI flags for run_interpolation plus strides and half-window."""
    return dolphin_window_cli_flags(half_window, strides)


def _geometry_stitch_command(
    strides: tuple[int, int] | None,
    config_name: str = SWEETS_CONFIG,
) -> str:
    """stitch_sweets_geometry command with effective strides."""
    if strides is None:
        sy, sx = DEFAULT_STRIDES
    else:
        sy, sx = strides
    return f"stitch_sweets_geometry.py --config {config_name} --sy {sy} --sx {sx} --overwrite"


def _he5_method_string(
    preset: str,
    preset_naming: bool = True,
    dolphin_config: str = DEFAULT_DOLPHIN_CONFIG,
    unwrap_method: str | None = None,
    iono_method: str | None = None,
) -> str:
    """HE5 post_processing_method label for dolphin2he5."""
    label = dolphin_method_string(preset, dolphin_config, preset_naming=preset_naming, unwrap_method=unwrap_method)
    return label + {"no": "NoIono", "split": "SplitIono"}.get(iono_method or "", "")


def _he5_command(
    preset: str,
    preset_naming: bool = True,
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    dolphin_config: str = DEFAULT_DOLPHIN_CONFIG,
    unwrap_method: str | None = None,
    tropo_method: str | None = None,
    tropo_missing: str | None = None,
    iono_method: str | None = None,
    iono_parent_dir: str | None = None,
    iono_exclude: list[str] | None = None,
    iono_repair: list[str] | None = None,
    date_flags: str = "",
    deramp: str = "no",
) -> str:
    """dolphin2he5 run-file lines with explicit HE5 method label; first the corrections of dolphin_tropo.py and dolphin_iono.py when a method is set.

    iono_method is None for Sentinel-1. For NISAR, "no" and "split" add NoIono and SplitIono to the label so the files of each method can exist side by side.
    With iono_parent_dir (--stack) the corrections of that directory are warped to this grid; iono_method is then the parent's method.
    """
    from minsar.utils.sweets_pixi import SWEETS_PATH_EXPORT

    method = _he5_method_string(preset, preset_naming, dolphin_config=dolphin_config, unwrap_method=unwrap_method, iono_method=iono_method)
    watermask = f"{dolphin_dir}/unwrapped/warped_watermask.tif"
    he5 = f"dolphin2he5.py {dolphin_dir} --method-string {method} --watermask {watermask}{date_flags}"
    if deramp != "no":
        he5 += f" --deramp {deramp}"
    corrections = []
    if tropo_method and tropo_method != "no":
        missing = f" --missing {tropo_missing}" if tropo_missing in TROPO_MISSING_CHOICES else ""
        corrections.append(f"dolphin_tropo.py {dolphin_dir} --method {tropo_method}{missing}")
        he5 += f" --tropo-dir {dolphin_dir}/tropo_{tropo_method}"
    if iono_method and iono_method != "no" and iono_parent_dir:
        corrections.append(f"dolphin_iono.py {dolphin_dir} --method parent --parent-dir {iono_parent_dir}")
        he5 += f" --iono-dir {dolphin_dir}/iono_parent"
    elif iono_method and iono_method != "no":
        exclude = f" --exclude-date12 {' '.join(iono_exclude)}" if iono_exclude else ""
        repair = f" --repair-date12 {' '.join(iono_repair)}" if iono_repair else ""
        corrections.append(f"dolphin_iono.py {dolphin_dir} --method {iono_method}{exclude}{repair}")
        he5 += f" --iono-dir {dolphin_dir}/iono_{iono_method}"
    if not corrections:
        return he5
    # opera_utils needs the sweets environment; dolphin2he5.py the minsar one
    lines = "\n".join(f"  {line}" for line in corrections)
    return f"(\n  {SWEETS_PATH_EXPORT}\n{lines}\n)\n{he5}"


def _opera_he5_command(context: dict[str, object]) -> str:
    """dolphin2he5 from a locally produced DISP-S1 stack NetCDF."""
    project = str(context["project"])
    stack = f"{project}-stack.nc"
    return (
        f"dolphin2he5.py {stack} --method-string {MODE_OPERA_DISP_METHOD_STRING} "
        f"--watermask {stack}"
    )


def _opera_ingest_command() -> str:
    """Ingest HE5 written from an OPERA-style stack in the project directory."""
    return "ingest_insarmaps.bash ."


def _upload_command(
    workflow: str,
    dolphin_mode: str = DEFAULT_DOLPHIN_MODE,
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    he5_glob: str = "S1*.he5",
) -> str:
    """Run-file body: upload .he5 and insarmaps.log via upload_data_products.py."""
    if workflow == "disp" or dolphin_mode == "opera":
        return "upload_data_products.py pic ./*.he5 insarmaps.log"
    he5 = f"{dolphin_dir}/timeseries/{he5_glob}"
    if workflow == "gslc":
        he5 = newest_file(he5)
    return f"upload_data_products.py {dolphin_dir} {he5} insarmaps.log"


def _cslc_slc_files_arg(context: dict[str, object]) -> str:
    """Per-burst OPERA CSLC globs for bursts intersecting the AOI."""
    from minsar.utils.generate_sweets_config import burst_id_jpl_to_cslc_glob, burst_ids_covering_aoi

    aoi = str(context.get("aoi") or "").strip()
    if not aoi:
        raise ValueError("CSLC dolphin config requires AOI in template context")
    track_raw = str(context.get("track") or "")
    track = int(track_raw) if track_raw else None
    flight = str(context.get("flight_direction") or "") or None
    burst_ids = burst_ids_covering_aoi(aoi, track=track, flight_direction=flight)
    globs = [burst_id_jpl_to_cslc_glob(bid) for bid in burst_ids]
    return " ".join(globs)


def _safe_slc_files_arg(work_dir: Path, context: dict[str, object]) -> str:
    """COMPASS GSLC HDF5s of the dates that have every burst, listed when the step runs.

    With --stack only the GSLCs of the AOI bursts (context["stack_bursts"]) within the run dates.
    """
    stack_bursts = context.get("stack_bursts")
    if not stack_bursts:
        return "$(complete_gslc_files.py gslcs)"
    start = str(context.get("start_date") or "00000000")
    end = str(context.get("end_date") or "99999999")
    hits = [
        path for path in work_dir.glob("gslcs/t*/*/t*.h5")
        if path.parent.parent.name in stack_bursts and start <= path.parent.name <= end
    ]
    if not hits:
        raise ValueError(f"--stack: no GSLCs of bursts {' '.join(stack_bursts)} from {start} to {end}")
    return f"$(complete_gslc_files.py gslcs --bursts {' '.join(stack_bursts)} --start-date {start} --end-date {end})"


def _check_stack_parent(parent_dir: Path, context: dict[str, object]) -> list[str]:
    """Bursts of the AOI. Stops when PARENT's GSLCs miss the AOI, a burst, the track or the dates."""
    import yaml

    from minsar.utils.generate_sweets_config import bbox_wsene, burst_ids_covering_aoi

    config_file = parent_dir / SWEETS_CONFIG
    if not config_file.is_file():
        raise ValueError(f"--stack: {config_file} not found")
    config = yaml.safe_load(config_file.read_text()) or {}
    search = config.get("search") or {}
    parent = parent_dir.name
    west, south, east, north = (float(value) for value in bbox_wsene(str(context["aoi"])))
    p_west, p_south, p_east, p_north = (float(value) for value in (config.get("bbox") or search.get("bbox")))
    if west < p_west or south < p_south or east > p_east or north > p_north:
        raise ValueError(
            f"--stack: AOI {context['aoi']} is not inside the bbox of {parent}: "
            f"{p_south}:{p_north},{p_west}:{p_east}"
        )
    track_raw = str(context.get("track") or "")
    track = int(track_raw) if track_raw else None
    if track is not None and search.get("track") is not None and int(search["track"]) != track:
        raise ValueError(f"--stack: {parent} is track {search['track']}, this AOI is track {track}")
    flight = str(context.get("flight_direction") or "") or None
    bursts = burst_ids_covering_aoi(str(context["aoi"]), track=track, flight_direction=flight)
    missing = [burst for burst in bursts if not (parent_dir / "gslcs" / burst).is_dir()]
    if missing:
        raise ValueError(f"--stack: {parent} has no GSLCs of bursts {' '.join(missing)}")
    parent_start = str(search.get("start", ""))[:10].replace("-", "")
    parent_end = str(search.get("end", ""))[:10].replace("-", "")
    start = str(context.get("start_date") or "")
    end = str(context.get("end_date") or "")
    if not start or not end or start < parent_start or end > parent_end:
        raise ValueError(
            f"--stack: dates {start or '?'}-{end or '?'} are not inside {parent_start}-{parent_end} of {parent}; "
            "set --start-date and --end-date"
        )
    print(f"--stack {parent}: bursts {' '.join(bursts)}", file=sys.stderr)
    return bursts


def _check_nisar_stack_parent(parent_dir: Path, context: dict[str, object]) -> Path:
    """PARENT of a NISAR --stack. Stops when it has no GSLCs, or its bbox or track does not hold this AOI; nisar_download.py checks the products."""
    import yaml

    from minsar.utils.generate_sweets_config import bbox_wsene

    config_file = parent_dir / SWEETS_CONFIG
    if not config_file.is_file():
        raise ValueError(f"--stack: {config_file} not found")
    if not any(parent_dir.glob("data/**/NISAR_L2_*_GSLC_*.h5")):
        raise ValueError(f"--stack: no NISAR GSLCs in {parent_dir}/data")
    config = yaml.safe_load(config_file.read_text()) or {}
    search = config.get("search") or {}
    west, south, east, north = (float(value) for value in bbox_wsene(str(context["aoi"])))
    p_west, p_south, p_east, p_north = (float(value) for value in (config.get("bbox") or search.get("bbox")))
    if west < p_west or south < p_south or east > p_east or north > p_north:
        raise ValueError(f"--stack: AOI {context['aoi']} is not inside the bbox of {parent_dir.name}: {p_south}:{p_north},{p_west}:{p_east}")
    track_raw = str(context.get("track") or "")
    if track_raw and search.get("track") is not None and int(search["track"]) != int(track_raw):
        raise ValueError(f"--stack: {parent_dir.name} is track {search['track']}, this AOI is track {track_raw}")
    print(f"--stack {parent_dir.name}: GSLCs and GUNWs linked, not downloaded", file=sys.stderr)
    return parent_dir


def _dolphin_config_line(
    dolphin_bounds: tuple[str, str, str, str],
    cpus_per_node: int,
    n_bursts_aoi: int,
    slc_files: str,
    extra_flags: str = "",
    outfile: str = "dolphin_config.yaml",
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    runtime_workers: bool = False,
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    input_flags: str = S1_DOLPHIN_INPUT_FLAGS,
    worker_flags: str | None = None,
) -> str:
    """One-line dolphin config command with worker, window, and DIR flags."""
    west, south, east, north = dolphin_bounds
    if worker_flags is None:
        worker_flags = "$DOLPHIN_WORKER_FLAGS" if runtime_workers else dolphin_worker_cli_flags(cpus_per_node, n_bursts_aoi)
    window_flags = _dolphin_window_cli_flags(half_window, strides)
    parts = [
        f"dolphin config --slc-files {slc_files} {input_flags} "
        f"--work-directory {dolphin_dir} --mask-file watermask.tif "
        f"--output-options.bounds {west} {south} {east} {north} "
        f"{worker_flags}"
    ]
    if window_flags:
        parts.append(f" {window_flags}")
    if extra_flags:
        parts.append(f" {extra_flags}")
    parts.append(f" --outfile {outfile}")
    return "".join(parts)


def _cslc_dolphin_config_line(
    dolphin_bounds: tuple[str, str, str, str],
    cpus_per_node: int,
    n_bursts_aoi: int,
    context: dict[str, object],
    extra_flags: str = "",
    outfile: str = "dolphin_config.yaml",
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    runtime_workers: bool = False,
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
) -> str:
    """One-line dolphin config command with worker and window flags."""
    return _dolphin_config_line(
        dolphin_bounds,
        cpus_per_node,
        n_bursts_aoi,
        _cslc_slc_files_arg(context),
        extra_flags=extra_flags,
        outfile=outfile,
        half_window=half_window,
        strides=strides,
        runtime_workers=runtime_workers,
        dolphin_dir=dolphin_dir,
    )


def _dolphin_body_commands(
    *,
    dolphin_bounds: tuple[str, str, str, str],
    cpus_per_node: int,
    n_bursts: int,
    slc_files: str,
    half_window: tuple[int, int] | None,
    strides: tuple[int, int] | None,
    extra_flags: str,
    dolphin_dir: str,
    yaml_name: str,
    embed_config: bool,
    prefix: list[str] | None = None,
    wrapped_only: bool = False,
    input_flags: str = S1_DOLPHIN_INPUT_FLAGS,
    worker_flags: str | None = None,
) -> list[str]:
    """cleanup, optional dolphin config, then dolphin run (or wrapped-only)."""
    commands = list(prefix or [])
    commands.append(f"cleanup_dolphin_ministacks.py {dolphin_dir}")
    if embed_config:
        commands.append(
            _dolphin_config_line(
                dolphin_bounds,
                cpus_per_node,
                n_bursts,
                slc_files,
                extra_flags=extra_flags,
                outfile=yaml_name,
                half_window=half_window,
                strides=strides,
                runtime_workers=False,
                dolphin_dir=dolphin_dir,
                input_flags=input_flags,
                worker_flags=worker_flags,
            )
        )
    if wrapped_only:
        commands.append(f"run_dolphin_wrapped.py --config {yaml_name}")
    else:
        commands.append(f"dolphin run {yaml_name}")
    return commands


def _cslc_dolphin_commands(
    dolphin_bounds: tuple[str, str, str, str],
    cpus_per_node: int,
    n_bursts: int,
    context: dict[str, object],
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    extra_flags: str = "",
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    yaml_name: str = "dolphin_config.yaml",
    embed_config: bool = True,
    wrapped_only: bool = False,
) -> list[str]:
    """Shell commands for CSLC dolphin config + run (worker flags set at generate time)."""
    return _dolphin_body_commands(
        dolphin_bounds=dolphin_bounds,
        cpus_per_node=cpus_per_node,
        n_bursts=n_bursts,
        slc_files=_cslc_slc_files_arg(context),
        half_window=half_window,
        strides=strides,
        extra_flags=extra_flags,
        dolphin_dir=dolphin_dir,
        yaml_name=yaml_name,
        embed_config=embed_config,
        wrapped_only=wrapped_only,
    )


def _cslc_dolphin_wrapped_commands(
    dolphin_bounds: tuple[str, str, str, str],
    cpus_per_node: int,
    n_bursts: int,
    context: dict[str, object],
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    extra_flags: str = "",
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    yaml_name: str = "dolphin_config.yaml",
    embed_config: bool = True,
) -> list[str]:
    """CSLC dolphin_wrapped: per-burst phase linking only; writes DIR YAML."""
    stop = _dolphin_stop_after_stitch_flags()
    flags = f"{extra_flags} {stop}".strip() if extra_flags else stop
    return _cslc_dolphin_commands(
        dolphin_bounds,
        cpus_per_node,
        n_bursts,
        context,
        half_window=half_window,
        strides=strides,
        extra_flags=flags,
        dolphin_dir=dolphin_dir,
        yaml_name=yaml_name,
        embed_config=embed_config,
        wrapped_only=True,
    )


def _cslc_dolphin_unwrap_commands(
    yaml_name: str = "dolphin_config.yaml", dolphin_dir: str = DEFAULT_DOLPHIN_DIR, stitch: bool = True
) -> list[str]:
    """CSLC dolphin_unwrap: stitch burst ifgs (unless linked from another dolphin dir), size n_parallel_jobs, then unwrap."""
    return [
        *([f"run_dolphin_stitch.py --config {yaml_name}"] if stitch else []),
        f'N_UNWRAP=$(resize_dolphin_unwrap_jobfile.py . --dolphin-config {yaml_name} --dolphin-dir {dolphin_dir})',
        f'run_dolphin_unwrap.py --config {yaml_name} --n-parallel-jobs "$N_UNWRAP"',
    ]


def _dolphin_plot_commands(dolphin_dir: str = DEFAULT_DOLPHIN_DIR, backscatter_command: str = "") -> list[str]:
    """Minsar-env tail of a dolphin job; the backscatter viewer comes before create_html.py, which links it."""
    return [
        f"plot_dolphin_summary_pngs.py --dir {dolphin_dir}",
        *([backscatter_command] if backscatter_command else []),
        f"create_html.py {dolphin_dir}/pic",
    ]


def _backscatter_command(workflow: str, stage: str, context: dict[str, object], work_dir: Path, dolphin_dir: str) -> str:
    """create_backscatter_viewer.py line for the NISAR GSLC timeseries job; '' when off (minsar.backscatter_flag) or not NISAR."""
    if workflow != "gslc" or stage != "dolphin_timeseries" or not context.get("backscatter") or not context.get("template"):
        return ""
    return f"create_backscatter_viewer.py {_q(context['template'])} --project-dir {_q(work_dir)} --outdir {dolphin_dir}/pic/backscatter"


def _cslc_dolphin_timeseries_commands(yaml_name: str = "dolphin_config.yaml") -> list[str]:
    """CSLC dolphin_timeseries: inversion/velocity only (plot/HTML run outside pixi)."""
    return [f"run_dolphin_timeseries.py --config {yaml_name}"]


class Isce3JobAdapter:
    """Render ISCE3 job files via JOB_SUBMIT (queues.cfg-backed resources)."""

    def __init__(
        self,
        project_dir: Path,
        run_dir: Path,
        queue: str,
        profile: ResourceProfile,
        sleep_secs: int | None = None,
    ) -> None:
        self.queue = queue
        self.sleep_secs = sleep_secs
        self.job_submit = _make_job_submit(project_dir, run_dir, queue, profile)
        self.launcher_ppn = int(self.job_submit.number_of_parallel_tasks_per_node)
        self.cpus_per_node = int(self.job_submit.number_of_cores_per_node)

    def _sleep_lines(self) -> list[str]:
        if not self.sleep_secs:
            return []
        return [
            f"echo Sleeping {self.sleep_secs} seconds before starting...\n",
            f"sleep {self.sleep_secs}\n",
        ]

    def render(self, stage: Stage, run_file: Path, job_file: Path, workflow: str) -> None:
        """Render a script or LAUNCHER job using JOB_SUBMIT's existing methods."""
        stage.walltime = self.job_submit.default_wall_time
        job_stem = job_file.stem
        lines = self.job_submit.get_job_file_lines(
            job_stem,
            job_stem,
            number_of_nodes=1,
            work_dir=str(job_file.parent),
        )
        work_dir = run_file.parent.parent.resolve()
        sleep_lines = self._sleep_lines()
        if stage.execution_mode == "launcher-task-list":
            lines.extend(
                [
                    "\nset -euo pipefail\n",
                    *sleep_lines,
                    f"export OMP_NUM_THREADS={stage.num_threads}\n",
                    f"export LAUNCHER_PPN={self.launcher_ppn}\n",
                    "export LAUNCHER_NHOSTS=1\n",
                    f"export LAUNCHER_JOB_FILE={shlex.quote(str(run_file.resolve()))}\n",
                    "export LAUNCHER_WORKDIR=/dev/shm\n",
                    'cd "$LAUNCHER_WORKDIR"\n',
                    'if [[ -z "${LAUNCHER_DIR:-}" ]]; then echo "LAUNCHER_DIR is not set" >&2; exit 2; fi\n',
                    '"$LAUNCHER_DIR/paramrun"\n',
                    f"cd {shlex.quote(str(work_dir))}\n",
                ]
            )
        else:
            lines.extend(["\nset -euo pipefail\n", *sleep_lines, f"cd {shlex.quote(str(work_dir))}\n"])
            lines.append(f"bash {shlex.quote(str(run_file.relative_to(work_dir)))}\n")
        job_file.write_text("".join(lines))
        _make_executable(job_file)


def _parse_data_type(value: str) -> str:
    """Normalize --data-type to an internal workflow name."""
    token = value.strip().lower().replace("_", "-")
    if token == "disp":
        raise argparse.ArgumentTypeError("use disp-s1, not disp (project name still uses DISPS1)")
    if token not in DATA_TYPE_ALIASES:
        raise argparse.ArgumentTypeError(f"invalid data type {value!r}; use safe, cslc, disp-s1 (Sentinel-1) or gslc (NISAR)")
    return DATA_TYPE_ALIASES[token]


def create_parser() -> argparse.ArgumentParser:
    """Create the command-line parser."""
    epilog = """Examples:
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type safe --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode single-run --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode opera --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset standard --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset dry --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset wet --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset arctic --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window-preset dry --stride 2 4 --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window 6 12 --stride 3 6 --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window 7 14 --stride 1 1 --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --half-window 8 16 --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode opera --half-window-preset standard --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --dolphin-mode opera --reference-method BORDER --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type disp-s1 --start-date 20220101 --end-date 20241212
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type safe --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --dolphin-mode single-run --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --dolphin-mode opera --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --half-window-preset dry --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type cslc --dolphin-mode opera --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 18.985:19.054,-98.686:-98.58 Popo --flight-dir desc --data-type disp-s1 --start-date 20170101 --end-date 20211231
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212 --phase download
 create_isce3_runfiles.py 19.45:19.51,-154.915:-154.835 HawaiiPuna --flight-dir desc --data-type cslc --start-date 20220101 --end-date 20241212 --no-dolphin-split"""
    parser = argparse.ArgumentParser(
        description=(
            "Create run files and SLURM job files for SAFE, CSLC, or DISP-S1 processing. "
            "Default data type: safe. "
            "AOI NAME HawaiiPuna becomes HawaiiPunaSAFESenD87, HawaiiPunaSAFEOperaSenD87, HawaiiPunaCSLCSenD87, "
            "HawaiiPunaCSLCOperaSenD87, or HawaiiPunaDISPS1SenD87 "
            "from --data-type, --dolphin-mode, and --flight-dir (platform + pass + relative orbit). "
            "Workflow: --data-type {safe,cslc,disp-s1,disp-NI} or --safe / --cslc / --disp-S1. "
            "Use --start, --end, or --dostep for workflow steps (same names as minsarIsce3App). "
            "Dates use --start-date and --end-date only. Legacy --phase download|dolphin|post|all still works. "
            "Dolphin science steps need CSLCs/GSLCs; he5/ingest steps do not. "
            "Leftover --section.option flags go to dolphin config. Use --dolphin-dir, not --work-directory."
        ),
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("input", help="MinSAR template, or AOI when followed by NAME")
    parser.add_argument("name", nargs="?", help="AOI project basename; full name adds SAFE|CSLC|DISPS1, Opera if --dolphin-mode opera, and SenA/D##")
    parser.add_argument("--safe", action="store_true", help="SAFE workflow (same as --data-type safe)")
    parser.add_argument("--cslc", action="store_true", help="CSLC workflow (same as --data-type cslc)")
    parser.add_argument(
        "--disp-S1",
        dest="disp",
        action="store_true",
        help="DISP-S1 workflow (same as --data-type disp-s1); use --frame-id for OPERA frame",
    )
    parser.add_argument(
        "--data-type",
        type=_parse_data_type,
        metavar="TYPE",
        help="data type: safe, cslc, disp-s1 for Sentinel-1 (default safe); gslc for NISAR",
    )
    parser.add_argument("--platform", default=None, help="platform: S1 or NISAR (Default: asf.platform of the template, S1 for an AOI)")
    parser.add_argument("--flight-dir", choices=("asc", "desc"), help="flight direction for AOI input")
    parser.add_argument("--start-date", dest="start_date", help="first date YYYYMMDD (default: asf.startDate from template)")
    parser.add_argument("--end-date", dest="end_date", help="last date YYYYMMDD (default: asf.endDate from template; auto is today, for NISAR the last date with a GUNW)")
    parser.add_argument("--track", "--relativeOrbit", type=int, dest="track", help="relative orbit (overrides template asf.relativeOrbit)")
    parser.add_argument("--frame-id", type=int, help="OPERA DISP-S1 frame ID (required for --disp-S1 / --data-type disp-s1)")
    parser.add_argument(
        "--queue",
        default=os.getenv("QUEUENAME"),
        help="SLURM partition for restart-safe jobs (default: $QUEUENAME)",
    )
    parser.add_argument("--long-queue", default="skx", help="SLURM partition for unsafe or unknown restart behavior")
    parser.add_argument("--config", type=Path, help="job defaults file (default: minsar/defaults/job_defaults.cfg)")
    parser.add_argument(
        "--stride",
        nargs=2,
        metavar=("Y", "X"),
        default=None,
        help=f"output strides (Default: dolphin.strides, auto for {DEFAULT_STRIDES[0]} {DEFAULT_STRIDES[1]})",
    )
    parser.add_argument(
        "--half-window",
        nargs=2,
        metavar=("Y", "X"),
        default=None,
        help=f"phase-linking half-window or from --half-window-preset (Default: {DEFAULT_HALF_WINDOW[0]} {DEFAULT_HALF_WINDOW[1]})",
    )
    parser.add_argument(
        "--half-window-preset",
        type=_normalize_dolphin_preset,
        choices=DOLPHIN_PRESET_CHOICES,
        default=DEFAULT_PRESET,
        dest="preset",
        help=DOLPHIN_PRESET_HELP,
    )
    parser.add_argument(
        "--preset-naming",
        action="store_true",
        default=True,
        dest="preset_naming",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--no-preset-naming",
        action="store_false",
        dest="preset_naming",
        help=NO_PRESET_NAMING_HELP,
    )
    parser.add_argument("--dry-run", action="store_true", help="print the workflow without writing files or querying services")
    parser.add_argument(
        "--no-dolphin-split",
        action="store_true",
        help="SAFE/CSLC single-run mode: one dolphin stage instead of dolphin_wrapped, dolphin_unwrap, dolphin_timeseries",
    )
    parser.add_argument(
        "--dolphin-mode",
        type=_normalize_dolphin_mode,
        default=DEFAULT_DOLPHIN_MODE,
        metavar="MODE",
        help="SAFE/CSLC: single-run (one Dolphin stack) or opera (local DISP-S1 produce); not for disp-s1; default: single-run",
    )
    parser.add_argument(
        "--dolphin-config",
        type=normalize_dolphin_config,
        default=DEFAULT_DOLPHIN_CONFIG,
        dest="dolphin_config_preset",
        metavar="PRESET",
        choices=DOLPHIN_CONFIG_CHOICES,
        help=f"{DOLPHIN_CONFIG_HELP} (Default: {DEFAULT_DOLPHIN_CONFIG}; single-run only)",
    )
    parser.add_argument(
        "--sleep",
        type=int,
        metavar="SECS",
        default=None,
        help="sleep seconds in each SLURM job file before the stage runs",
    )
    parser.add_argument(
        "--burst-count-method",
        choices=("sar_coverage", "opera-utils"),
        default="sar_coverage",
        help="estimate n_bursts when data/ is empty: sar_coverage (get_sar_coverage.py) or opera-utils (track from CLI or template)",
    )
    parser.add_argument(
        "--start",
        dest="step_start",
        metavar="STEP",
        help="first workflow step whose run files to write",
    )
    parser.add_argument(
        "--end",
        "--stop",
        dest="step_end",
        metavar="STEP",
        help="last workflow step whose run files to write, inclusive",
    )
    parser.add_argument(
        "--dostep",
        dest="dostep",
        metavar="STEP",
        help="write run files for one workflow step only",
    )
    parser.add_argument(
        "--phase",
        type=_normalize_phase,
        default="all",
        metavar="NAME",
        help="legacy bucket: download, dolphin, post, or all; prefer --start/--end/--dostep",
    )
    parser.add_argument(
        "--dolphin-dir",
        default=None,
        metavar="DIR",
        help="Dolphin work directory name (default: dolphin_<preset> from the strides and half-window, else dolphin_s<Y>-<X>_hw<Y>-<X>; with _ms<ministack size>)",
    )
    parser.add_argument(
        "--from-dolphin-dir",
        default=DEFAULT_FROM_DIR,
        metavar="DIR",
        help="source DIR for YAML comparison and interferogram/unwrapped inputs (default: dolphin)",
    )
    parser.add_argument("--tropo-method", metavar="NAME", help="tropospheric correction: opera, era5 or no (Default: dolphin.troposphericDelay.method, auto for opera)")
    parser.add_argument("--tropo-missing", metavar="NAME", help="dates without tropo model data: era5 (fill OPERA gaps), skip or stop (Default: dolphin.troposphericDelay.missingDates, auto for skip)")
    parser.add_argument("--iono-method", metavar="NAME", help="NISAR ionospheric correction: auto (with --stack the corrections of PARENT; else gunw, or split where GUNW pairs leave dates unlinked), gunw, split or no (Default: dolphin.ionosphericDelay.method)")
    parser.add_argument("--whole-frame", action="store_true", help="NISAR: download the whole GSLC frames; dolphin reads GeoTIFF copies of the AOI window (Default: minsar.download, auto for aoi)")
    parser.add_argument("--parallel", dest="download_parallel", metavar="N", help=f"NISAR downloads at once (Default: minsar.downloadParallel, auto for {DEFAULT_DOWNLOAD_PARALLEL})")
    parser.add_argument("--unwrap-method", metavar="NAME", help=f"unwrap method (Default: dolphin.unwrap.method, auto for {DEFAULT_UNWRAP_METHOD})")
    parser.add_argument("--ministack-size", metavar="N", help="shortcut for --phase-linking.ministack-size")
    parser.add_argument(
        "--reference-method",
        type=_normalize_reference_method,
        default=DEFAULT_REFERENCE_METHOD,
        metavar="METHOD",
        help="opera-utils disp-s1-reformat reference: NONE, POINT, MEDIAN, BORDER, HIGH_COHERENCE (default: HIGH_COHERENCE)",
    )
    parser.add_argument(
        "--link-project-dir",
        metavar="DIR",
        default=None,
        help="testing: symlink data/, geometry/, watermask.tif, and dolphin/geometry/ from an existing project (e.g. ../PopoCSLCSenD143)",
    )
    parser.add_argument(
        "--stack",
        metavar="PARENT",
        default=None,
        help="dolphin on the data of $SCRATCHDIR/PARENT: SAFE its GSLC bursts (no own download or COMPASS); NISAR its whole-frame GSLCs and GUNWs, linked by dolphin_wrapped (no download step), and with --iono-method auto its ionosphere corrections",
    )
    parser.add_argument("--run", action="store_true", help="after creating files, run run_isce3_workflow.bash run_files_isce3 --start 1 --end N")
    parser.add_argument("--print-project", action="store_true", help=argparse.SUPPRESS)
    return parser


def _make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _q(value: str | Path) -> str:
    return shlex.quote(str(value))


def _workflow_name(args: argparse.Namespace, platform: str = "S1") -> str:
    """Internal workflow name from the data-type options; the default is the first data type of the platform."""
    flag_labels = {"safe": "--safe", "cslc": "--cslc", "disp": "--disp-S1"}
    flags = [name for name in flag_labels if getattr(args, name, False)]
    if len(flags) > 1:
        raise ValueError(f"conflicting data-type flags: {', '.join(flag_labels[name] for name in flags)}")
    if args.data_type and flags and args.data_type != flags[0]:
        raise ValueError(f"--data-type {args.data_type} conflicts with {flag_labels[flags[0]]}")
    valid = PLATFORM_DATA_TYPES[platform]
    name = args.data_type or (flags[0] if flags else valid[0])
    if name == "disp-ni":
        raise ValueError("disp-NI is accepted but processing is not implemented")
    if name not in valid:
        public = [_public_data_type(item) for item in valid]
        raise ValueError(f"--data-type {_public_data_type(name)} is not a {platform} data type; use {', '.join(public)}")
    if name == "rslc":
        raise ValueError("--data-type rslc is not implemented; use gslc")
    return name


def _normalize_choice(value: object, choices: tuple[str, ...], what: str) -> str:
    """Lower-case value; auto or empty is the first choice."""
    token = str(value if value is not None else "").strip().strip("'\"").lower()
    if token in {"", "auto", "none"}:
        return choices[0]
    if token not in choices:
        raise ValueError(f"unknown {what} {value!r} (choices: {', '.join(choices)})")
    return token


def _tropo_missing(value: object, tropo_method: str) -> str | None:
    """Handling of dates without tropo model data; auto is skip."""
    if tropo_method == "no":
        return None
    token = str(value if value is not None else "").strip().strip("'\"").lower()
    if token in {"", "auto", "none"}:
        return "skip"
    if token not in TROPO_MISSING_CHOICES:
        raise ValueError(f"unknown --tropo-missing {value!r} (choices: {', '.join(TROPO_MISSING_CHOICES)})")
    if token == "era5" and tropo_method != "opera":
        raise ValueError("--tropo-missing era5 is for --tropo-method opera")
    return token


def _deramp(value: object) -> str:
    """Ramp removed from the dolphin time series; auto is linear."""
    token = str(value if value is not None else "").strip().strip("'\"").lower()
    if token in {"", "auto", "none"}:
        return "linear"
    if token not in DERAMP_CHOICES:
        raise ValueError(f"unknown dolphin.deramp {value!r} (choices: {', '.join(DERAMP_CHOICES)})")
    return token


def _whole_frame(value: object) -> bool:
    """minsar.download: whole-frame for the whole GSLC; aoi, auto or empty for the AOI rows and columns only."""
    token = str(value if value is not None else "").strip().strip("'\"").lower()
    if token == "whole-frame":
        return True
    if token in {"", "auto", "aoi"}:
        return False
    if token == "frame":
        raise ValueError("minsar.download = frame is no longer a value: use minsar.download = whole-frame")
    raise ValueError(f"minsar.download must be aoi / whole-frame / auto: {value!r}")


def _download_parallel(value: object) -> int:
    """Downloads at once; auto or empty is DEFAULT_DOWNLOAD_PARALLEL."""
    token = str(value if value is not None else "").strip().strip("'\"").lower()
    if token in {"", "auto", "none"}:
        return DEFAULT_DOWNLOAD_PARALLEL
    if not token.isdigit() or int(token) < 1:
        raise ValueError(f"downloads at once must be a positive integer: {value!r}")
    return int(token)


def _public_data_type(workflow: str) -> str:
    return "disp-s1" if workflow == "disp" else workflow


def _template_platform(template_file: Path) -> str:
    """S1 or NISAR from asf.platform of a template (S1 when the key is missing)."""
    match = re.search(r"^\s*asf\.platform\s*=\s*([^\s#]+)", template_file.read_text(), re.MULTILINE)
    return _normalize_platform(match.group(1)) if match else "S1"


def _resolve_platform(args: argparse.Namespace) -> str:
    """--platform, else asf.platform of the template, else the orbit label of NAME, else S1."""
    if args.platform:
        return _normalize_platform(args.platform)
    input_path = Path(args.input).expanduser()
    if input_path.is_file():
        return _template_platform(input_path)
    label = _ORBIT_LABEL_SUFFIX_RE.search(str(args.name or ""))
    return "NISAR" if label and label.group("sat").lower() == "nisar" else "S1"


def aoi_basename(name: str, argv: list[str], platform: str = "S1") -> str:
    """NAME plus the SAFE/CSLC/DISPS1, dolphin-config and Opera tokens of this run, without the orbit label.

    The default data type of NISAR (gslc) adds no token.
    """
    args, _ = create_parser().parse_known_args(["aoi", name, *argv])
    workflow = _workflow_name(args, _normalize_platform(platform))
    inferred_type, inferred_mode, inferred_config = infer_dataset_from_name(name)
    if not (args.data_type or args.safe or args.cslc or args.disp) and inferred_type:
        workflow = inferred_type
    explicit_mode = any(token == "--dolphin-mode" or token.startswith("--dolphin-mode=") for token in argv)
    mode = args.dolphin_mode if explicit_mode else (inferred_mode or args.dolphin_mode)
    config = args.dolphin_config_preset if _dolphin_config_in_argv(argv) else (inferred_config or args.dolphin_config_preset)
    return _aoi_name_with_data_type(name, workflow, dolphin_mode=mode, dolphin_config=config)


def _resolve_project_name(args: argparse.Namespace) -> str:
    """Return the SCRATCHDIR project stem for template or AOI input."""
    input_path = Path(args.input).expanduser()
    if input_path.is_file():
        return input_path.stem.replace(".template", "")
    if not args.name:
        raise ValueError("AOI input requires a project NAME")
    if not args.flight_dir:
        raise ValueError("AOI input requires --flight-dir asc or desc")
    platform = _resolve_platform(args)
    workflow = _workflow_name(args, platform)
    return _aoi_project_name(
        args.name,
        workflow,
        args.input,
        args.flight_dir,
        args.track,
        dolphin_mode=args.dolphin_mode,
        dolphin_config=getattr(args, "dolphin_config_preset", DEFAULT_DOLPHIN_CONFIG),
        platform=platform,
    )


def _run_isce3_workflow(work_dir: Path, end_step: int) -> int:
    """Run the generated workflow from step 1 through end_step in the project directory."""
    runner = Path(__file__).resolve().parent / "run_isce3_workflow.bash"
    if not runner.is_file():
        raise RuntimeError(f"run_isce3_workflow.bash not found: {runner}")
    os.chdir(work_dir)
    command = [str(runner), RUN_FILES_DIRNAME, "--start", "1", "--end", str(end_step)]
    print(f"cd $SCRATCHDIR/{work_dir.name}")
    print(f"Running: {' '.join(command)}")
    completed = subprocess.run(command, check=False)
    return completed.returncode


def _normalize_platform(value: str) -> str:
    token = value.strip().upper().replace("-", "")
    if token in {"S1", "SENTINEL1", "SEN"} or token.startswith("SENTINEL1"):
        return "S1"
    if token in {"NI", "NISAR"}:
        return "NISAR"
    raise ValueError(f"unknown platform {value!r}; use S1 or NISAR")


def _parse_c_memory_mb(raw: str, *, path: Path, line_number: int) -> int:
    """Parse job_defaults.cfg c_memory; 'all' means $MAX_MEMORY_PER_NODE (same as scale_memory)."""
    token = raw.strip()
    if token.lower() == "all":
        env = os.getenv("MAX_MEMORY_PER_NODE")
        if not env:
            raise ValueError(
                f"{path}:{line_number}: c_memory is 'all' but MAX_MEMORY_PER_NODE is unset; "
                "source setup/environment.bash first"
            )
        return int(float(env))
    try:
        return int(token)
    except ValueError as exc:
        raise ValueError(f"{path}:{line_number}: invalid c_memory {raw!r}") from exc


def _read_profiles(path: Path) -> dict[str, ResourceProfile]:
    columns = [
        "jobname",
        "c_walltime",
        "s_walltime",
        "seconds_factor",
        "c_memory",
        "s_memory",
        "num_threads",
        "io_load",
        "rerun_walltime_factor",
        "switch_queue",
        "rerun_walltime_factor_switch",
        "execution_mode",
        "queue_class",
        "memory_grid",
    ]
    profiles: dict[str, ResourceProfile] = {}
    header_found = False
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        text = line.strip()
        if not text or text.startswith("#") or text.startswith("-"):
            continue
        fields = text.split()
        if fields[0] == "jobname":
            if fields != columns:
                raise ValueError(f"{path}:{line_number}: unexpected column header")
            header_found = True
            continue
        if not header_found:
            raise ValueError(f"{path}:{line_number}: data found before jobname header")
        if len(fields) != len(columns):
            raise ValueError(f"{path}:{line_number}: expected {len(columns)} columns, found {len(fields)}")
        values = dict(zip(columns, fields))
        name = values["jobname"]
        mode = values["execution_mode"]
        if mode not in {"sequential", "single-multicore", "launcher-task-list"}:
            raise ValueError(f"{path}:{line_number}: unsupported execution mode {mode!r}")
        queue_class = values["queue_class"]
        if queue_class not in {"short", "long"}:
            raise ValueError(f"{path}:{line_number}: unsupported queue class {queue_class!r}")
        profiles[name] = ResourceProfile(
            mode,
            values["c_walltime"],
            _parse_c_memory_mb(values["c_memory"], path=path, line_number=line_number),
            int(values["num_threads"]),
            queue_class,
        )
    if not header_found:
        raise ValueError(f"{path}: missing jobname header")
    if "default" not in profiles:
        raise ValueError(f"{path}: missing default profile")
    return profiles


def _ssaraopt_date_yyyymmdd(options: dict, key: str) -> str:
    """Return template ssaraopt date as YYYYMMDD, or '' if missing/invalid."""
    from minsar.utils.ssaraopt_to_mintpy_plot import parse_ssaraopt_date

    parsed = parse_ssaraopt_date(options.get(key))
    if parsed is None:
        return ""
    return parsed.strftime("%Y%m%d")


def _end_date_is_auto(args: argparse.Namespace, options: dict) -> bool:
    """True when neither --end-date nor asf.endDate gives a date."""
    from minsar.utils.ssaraopt_to_mintpy_plot import parse_ssaraopt_date

    return parse_ssaraopt_date(args.end_date or options.get("asf.endDate"), allow_auto=False) is None


def _template_context(template_file: Path, args: argparse.Namespace) -> dict[str, object]:
    from minsar.objects.dataset_template import Template
    from minsar.utils.generate_sweets_config import flight_direction_from_template

    from minsar.scripts.set_minsar_aoi import main as set_minsar_aoi
    from minsar.utils.process_utilities import check_removed_keys, is_area_given

    if set_minsar_aoi([str(template_file)]):
        raise ValueError(f"area options in {template_file}")
    template = Template(str(template_file))
    template.get_options()
    options = template.options
    check_removed_keys(options)
    project = template_file.stem.replace(".template", "")
    aoi = str(options["minsar.aoi"]).strip().strip("'\"")
    crop = options.get("dolphin.subset.lalo")
    crop = str(crop).strip().strip("'\"") if is_area_given(crop) else aoi
    start_date = args.start_date or _ssaraopt_date_yyyymmdd(options, "asf.startDate")
    end_date = args.end_date or _ssaraopt_date_yyyymmdd(options, "asf.endDate")
    flight_dir = args.flight_dir or flight_direction_from_template(str(template_file)) or ""
    return {
        "project": project,
        "template": str(template_file.resolve()),
        "aoi": aoi,
        "crop": crop,
        "unwrap_method": normalize_unwrap_method(options.get("dolphin.unwrap.method", "auto")),
        "tropo_method": normalize_tropo_method(options.get("dolphin.troposphericDelay.method", "auto")),
        "tropo_missing": options.get("dolphin.troposphericDelay.missingDates", "auto"),
        "iono_method": options.get("dolphin.ionosphericDelay.method", "auto"),
        "iono_exclude": _iono_date12(options, "dolphin.ionosphericDelay.excludeDate12"),
        "iono_repair": _iono_date12(options, "dolphin.ionosphericDelay.repairDate12"),
        "deramp": options.get("dolphin.deramp", "auto"),
        "whole_frame": options.get("minsar.download", "auto"),
        "backscatter": str(options.get("minsar.backscatter_flag", "auto")).lower() != "false",
        "download_parallel": options.get("minsar.downloadParallel", "auto"),
        "strides": parse_strides(options.get("dolphin.strides", "auto")),
        "half_window": parse_strides(options.get("dolphin.halfWindow", "auto")),
        "platform": _template_platform(template_file),
        "frame": str(options.get("asf.frame") or "").strip(),
        "start_date": start_date or "",
        "end_date": end_date or "",
        "end_date_auto": _end_date_is_auto(args, options),
        "track": _resolve_track_for_context(args, options),
        "track_source": _track_source_for_context(args, options),
        "frame_id": str(args.frame_id or ""),
        "flight_direction": flight_dir,
    }


def _aoi_context(args: argparse.Namespace) -> dict[str, object]:
    if not args.name:
        raise ValueError("AOI input requires a project NAME")
    if not args.flight_dir:
        raise ValueError("AOI input requires --flight-dir asc or desc")
    return {
        "project": args.name,
        "template": "",
        "aoi": args.input,
        "crop": args.input,
        "start_date": args.start_date or "",
        "end_date": args.end_date or "",
        "track": str(args.track or ""),
        "track_source": "cli" if args.track is not None else "",
        "frame_id": str(args.frame_id or ""),
        "flight_direction": args.flight_dir,
    }


def _templates_dir() -> Path:
    """Return $TEMPLATES or $TE. AOI templates are always written here."""
    raw = os.environ.get("TEMPLATES") or os.environ.get("TE")
    if not raw:
        raise ValueError("TEMPLATES or TE must be set; source setup/environment.bash")
    return Path(raw).expanduser()


def _create_template_from_aoi(args: argparse.Namespace) -> Path:
    """Create the MinSAR template under $TE, independent of the invocation directory.

    ``create_template`` writes ``{NAME}{SenA/D##}.template`` (e.g. HawaiiPunaSAFESenD87).
    That full stem is the project directory name.
    """
    from minsar.scripts.create_template import main as create_template

    if not args.name:
        raise ValueError("AOI input requires a project NAME")
    if not args.flight_dir:
        raise ValueError("AOI input requires --flight-dir asc or desc")
    te_dir = _templates_dir()
    te_dir.mkdir(parents=True, exist_ok=True)
    command = [args.input, args.name, "--flight-dir", args.flight_dir, "--platform", _resolve_platform(args)]
    if args.start_date:
        command.extend(["--start-date", args.start_date])
    if args.end_date:
        command.extend(["--end-date", args.end_date])
    cwd = Path.cwd()
    os.chdir(te_dir)
    try:
        status, template_file, _, _ = create_template(command)
    finally:
        os.chdir(cwd)
    if status or template_file is None:
        raise RuntimeError("create_template.py could not resolve the AOI into a MinSAR template")
    return Path(template_file).resolve()


def _runner_command(command: str) -> str:
    from minsar.utils.sweets_pixi import SWEETS_PATH_EXPORT

    return f"{SWEETS_PATH_EXPORT}\n{command}"


def _use_dolphin_split(workflow: str, no_dolphin_split: bool) -> bool:
    """Return True when SAFE/CSLC should use split dolphin stages (default)."""
    return workflow in DOLPHIN_WORKFLOWS and not no_dolphin_split


def _dolphin_stage_specs(split_dolphin: bool) -> list[tuple[str, str]]:
    if split_dolphin:
        return [
            ("dolphin_wrapped", "Run Dolphin per-burst phase linking"),
            ("dolphin_unwrap", "Stitch burst interferograms and unwrap"),
            ("dolphin_timeseries", "Run Dolphin timeseries inversion"),
        ]
    return [("dolphin", "Run Dolphin displacement processing")]


def _build_stage_specs(
    workflow: str,
    context: dict[str, object],
    split_dolphin: bool = False,
    dolphin_mode: str = DEFAULT_DOLPHIN_MODE,
) -> list[tuple[str, str, str]]:
    dolphin_specs = [(name, title, "") for name, title in _dolphin_stage_specs(split_dolphin)]
    opera_science = [
        (
            "disp_s1_process",
            "Produce OPERA DISP-S1 NetCDF products locally (sequential ministacks)",
            "",
        ),
        (
            "reformat_disp",
            "Reformat locally produced DISP-S1 products into a stack",
            "",
        ),
        ("dolphin_2_he5", "Convert DISP-S1 stack to HDF-EOS5", ""),
        ("ingest_insarmaps", "Ingest HDF-EOS5 product into InsarMaps", ""),
        ("upload", "Upload HDF-EOS5 and insarmaps.log", ""),
    ]
    if workflow == "safe":
        if dolphin_mode == "opera":
            return [
                ("download_safe", "Download and verify SAFE data, then prepare COMPASS runconfigs", ""),
                ("create_cslc", "Create CSLCs and static layers with COMPASS", ""),
                *opera_science,
            ]
        return [
            ("download_safe", "Download and verify SAFE data, then prepare COMPASS runconfigs", ""),
            ("create_cslc", "Create CSLCs and static layers with COMPASS", ""),
            *dolphin_specs,
            ("dolphin_2_he5", "Convert dolphin timeseries to HDF-EOS5", ""),
            ("ingest_insarmaps", "Ingest HDF-EOS5 product into InsarMaps", ""),
            ("upload", "Upload HDF-EOS5 and insarmaps.log", ""),
        ]
    if workflow == "cslc":
        if dolphin_mode == "opera":
            return [
                ("download_cslc", "Download and verify OPERA CSLCs, then prepare geometry", ""),
                *opera_science,
            ]
        return [
            ("download_cslc", "Download and verify OPERA CSLCs, then prepare geometry", ""),
            *dolphin_specs,
            ("dolphin_2_he5", "Convert dolphin timeseries to HDF-EOS5", ""),
            ("ingest_insarmaps", "Ingest HDF-EOS5 product into InsarMaps", ""),
            ("upload", "Upload HDF-EOS5 and insarmaps.log", ""),
        ]
    if workflow == "gslc":
        return [
            ("download_gslc", "Download NISAR GSLCs (and GUNWs for the ionosphere), then prepare geometry", ""),
            ("mintpy", "MintPy time series of the GUNWs", ""),
            ("upload_mintpy", "Ingest the MintPy HDF-EOS5 into InsarMaps, upload the MintPy directory", ""),
            *dolphin_specs,
            ("dolphin_2_he5", "Convert dolphin timeseries to HDF-EOS5", ""),
            ("ingest_insarmaps", "Ingest HDF-EOS5 product into InsarMaps", ""),
            ("upload", "Upload HDF-EOS5 and insarmaps.log", ""),
        ]
    template = str(context["template"])
    generate = "" if template else "true"
    return [
        ("download_disp", "Download and verify OPERA DISP-S1 products", generate),
        ("reformat_disp", "Reformat DISP-S1 products into a stack", generate),
        ("dolphin_2_he5", "Convert stack to HDF-EOS5", generate),
        ("ingest_insarmaps", "Ingest HDF-EOS5 product into InsarMaps", generate),
        ("upload", "Upload HDF-EOS5 and insarmaps.log", generate),
    ]


def _profile_for(name: str, profiles: dict[str, ResourceProfile]) -> ResourceProfile:
    return profiles.get(STAGE_PROFILE_NAMES.get(name, name), profiles["default"])


def _mintpy_unavailable(args: argparse.Namespace, context: dict[str, object]) -> str:
    """Why the GUNWs of this run cannot feed MintPy before dolphin, or '' when they can."""
    if context.get("stack_dir"):
        return "with --stack the GUNWs are linked in dolphin_wrapped"
    method = getattr(args, "iono_method", None)
    if method != "gunw":
        return f"ionosphere method is {method}"
    return ""


def _mintpy_asked(args: argparse.Namespace) -> bool:
    """True when --start, --end or --dostep names a MintPy step."""
    asked = {isce3_steps.normalize_step(step) for step in (getattr(args, "dostep", None), getattr(args, "step_start", None), getattr(args, "step_end", None)) if step}
    return bool(asked & set(isce3_steps.MINTPY_STAGES))


def _without_mintpy_stages(args: argparse.Namespace, context: dict[str, object], specs: list, selected: frozenset[str]) -> tuple[list, frozenset[str]]:
    """Specs and selection without the MintPy stages when the run has no linked GUNWs before dolphin; stops when one was asked for."""
    reason = _mintpy_unavailable(args, context)
    if not reason:
        return specs, selected
    if _mintpy_asked(args):
        periods = [f"--start-date {first} --end-date {last} ({n_dates} dates)" for first, last, n_dates, _ in context.get("gunw_periods") or []]
        raise ValueError(f"mintpy needs the GUNW pairs: {reason}" + (f". The GUNW pairs are connected for {' or '.join(periods)}" if periods else ""))
    return [spec for spec in specs if spec[0] not in isce3_steps.MINTPY_STAGES], selected - set(isce3_steps.MINTPY_STAGES)


def _mintpy_stage_bodies(template: str) -> dict[str, str]:
    """Run files of the MintPy stages: commands and directory name are those of minsarApp.bash."""
    template = shlex.quote(template)
    # the directory name holds the GUNW dates, on disk only after the download
    head = [
        "#!/usr/bin/env bash",
        "set -eo pipefail",
        'source "$MINSAR_HOME/minsar/lib/minsarApp_specifics.sh"',
        f"create_template_array {template}",
        'WORK_DIR="$PWD"',
        'mintpy_dir="$(get_mintpy_dir_name)"',
    ]
    mintpy = [
        # run_isce3_workflow.bash unsets these; the GDAL of MintPy's environment finds no proj.db without them
        '_p="$(dirname "$(dirname "$(command -v smallbaselineApp.py)")")"',
        'export PROJ_LIB="$_p/share/proj" PROJ_DATA="$_p/share/proj" GDAL_DATA="$_p/share/gdal"',
        # templates name ../DEM/dem.tif (minsarApp.bash); this workflow makes dem.tif
        "[[ -e DEM/dem.tif ]] || { mkdir -p DEM; ln -s ../dem.tif DEM/dem.tif; }",
        f'create_mintpy_jobfile.py {template} "$mintpy_dir"',
        "bash smallbaseline_wrapper.job",
    ]
    upload = [
        'if [[ "${template[minsar.insarmaps_flag]:-}" == "True" ]]; then',
        '    ingest_insarmaps.bash "$mintpy_dir" --dataset geo --quiet-summary',
        "fi",
        'upload_data_products.py "$mintpy_dir" ${template[minsar.upload_option]:-} --quiet-summary',
    ]
    return {"mintpy": "\n".join(head + mintpy) + "\n", "upload_mintpy": "\n".join(head + upload) + "\n"}


def _write_run_file(path: Path, title: str, command: str, task_list: bool = False, raw: bool = False) -> None:
    if task_list:
        text = command if command.endswith("\n") else f"{command}\n"
        path.write_text(text)
        return
    if raw:
        text = command if command.endswith("\n") else f"{command}\n"
        path.write_text(text)
        if text.startswith("#!"):
            _make_executable(path)
        return
    path.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"{command}\n"
    )
    _make_executable(path)


def _create_files(
    args: argparse.Namespace,
    workflow: str,
    context: dict[str, object],
    profiles: dict[str, ResourceProfile],
    work_dir: Path,
    *,
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    yaml_name: str = "dolphin_config.yaml",
    extra_flags: str = "",
    embed_config: bool = True,
) -> list[Stage]:
    run_dir = _isce3_run_dir(work_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    split_dolphin = _use_dolphin_split(workflow, args.no_dolphin_split)
    selected = _resolve_selected_stages(args, workflow, split_dolphin)
    dolphin_mode = getattr(args, "dolphin_mode", DEFAULT_DOLPHIN_MODE)
    all_specs = _build_stage_specs(
        workflow,
        context,
        split_dolphin=split_dolphin,
        dolphin_mode=dolphin_mode,
    )
    # run file numbers stay those of the full step list
    number_by_name = {name: number for number, (name, _, _) in enumerate(all_specs, 1)}
    if workflow == "gslc":
        all_specs, selected = _without_mintpy_stages(args, context, all_specs, selected)
    dolphin_profile_name = "dolphin_wrapped" if split_dolphin else "dolphin"
    dolphin_profile = _profile_for(dolphin_profile_name, profiles)
    dolphin_queue = args.queue if dolphin_profile.queue_class == "short" else args.long_queue
    science_stage_names = {"dolphin", *DOLPHIN_SPLIT_STAGES}
    if dolphin_mode == "opera":
        science_stage_names = set(OPERA_DOLPHIN_STAGES)
    need_dolphin_cpus = any(
        _stage_selected(name, selected) and name in science_stage_names
        for name, _, _ in all_specs
    )
    dolphin_cpus = 1
    dolphin_memory_mb = 0
    if need_dolphin_cpus:
        profile_name = "disp_s1_process" if dolphin_mode == "opera" else dolphin_profile_name
        profile = _profile_for(profile_name, profiles)
        queue = args.queue if profile.queue_class == "short" else args.long_queue
        dolphin_job = _make_job_submit(work_dir, run_dir, queue, profile)
        dolphin_cpus = int(dolphin_job.number_of_cores_per_node)
        dolphin_memory_mb = int(dolphin_job.max_memory_per_node)
    if workflow == "disp":
        bodies = _disp_stage_bodies(context, work_dir, reference_method=args.reference_method)
    elif workflow in DOLPHIN_WORKFLOWS:
        bodies = _sweets_stage_bodies(
            workflow,
            context,
            dolphin_cpus,
            work_dir,
            memory_mb=dolphin_memory_mb,
            split_dolphin=split_dolphin,
            preset=args.preset,
            preset_naming=args.preset_naming,
            burst_count_method=args.burst_count_method,
            selected_stages=selected,
            dolphin_dir=dolphin_dir,
            yaml_name=yaml_name,
            extra_flags=extra_flags,
            embed_config=embed_config,
            half_window=getattr(args, "half_window_yx", None),
            strides=getattr(args, "strides_yx", None),
            ministack_size=(
                int(args.ministack_size) if getattr(args, "ministack_size", None) else None
            ),
            dolphin_mode=dolphin_mode,
            reference_method=args.reference_method,
            dolphin_config=getattr(args, "dolphin_config_preset", DEFAULT_DOLPHIN_CONFIG),
            unwrap_method=getattr(args, "unwrap_method", None),
            tropo_method=getattr(args, "tropo_method", None),
            tropo_missing=getattr(args, "tropo_missing", None),
            iono_method=getattr(args, "iono_method", None),
            whole_frame=bool(getattr(args, "whole_frame", False)),
            download_parallel=getattr(args, "download_parallel", None) or DEFAULT_DOWNLOAD_PARALLEL,
        )
    else:
        bodies = None
    he5_glob = "S1*.he5"
    if workflow == "gslc":
        he5_glob = _gslc_he5_glob(
            _he5_method_string(
                args.preset,
                args.preset_naming,
                dolphin_config=getattr(args, "dolphin_config_preset", DEFAULT_DOLPHIN_CONFIG),
                unwrap_method=getattr(args, "unwrap_method", None),
                iono_method=getattr(args, "iono_method", None),
            )
        )
    if bodies is not None:
        bodies = dict(bodies)
        bodies["upload"] = _upload_command(workflow, dolphin_mode, dolphin_dir, he5_glob)
        missing = [
            name
            for name, _, _ in all_specs
            if _stage_selected(name, selected) and name not in bodies
        ]
        if missing:
            raise RuntimeError(f"{workflow} stage commands missing: {', '.join(missing)}")
        specs = [
            (name, title, bodies[name])
            for name, title, _ in all_specs
            if _stage_selected(name, selected)
        ]
    else:
        specs = [
            (name, title, command)
            for name, title, command in all_specs
            if _stage_selected(name, selected)
        ]
    phase_names = {name for name, _, _ in specs}
    expected_names = set()
    deferred_stage_names = set()
    for name, _, _ in specs:
        number = number_by_name[name]
        run_name = _run_basename_for_stage(name, number)
        expected_names.add(run_name)
        if name in DEFERRED_TASK_LIST_STAGES or name in RUN_ONLY_STAGES:
            deferred_stage_names.add(name)
        else:
            expected_names.add(f"{run_name}.job")
    if "create_cslc" in phase_names:
        expected_names.add(CREATE_CSLC_QUEUE_META)
    for path in sorted(run_dir.glob("run_[0-9][0-9]_run_disp_s1_process*")):
        path.unlink(missing_ok=True)
    candidates = [
        path
        for path in run_dir.glob("run_[0-9][0-9]_*")
        if path.suffix in {"", ".job"}
        and path.name not in expected_names
        and not _is_deferred_batch_job(path, deferred_stage_names)
    ]
    for basename in LEGACY_UNNUMBERED_RUN_BASENAMES:
        for suffix in ("", ".job"):
            path = run_dir / f"{basename}{suffix}"
            if path.exists() and path.name not in expected_names:
                candidates.append(path)
    if len(selected) == len(all_specs):
        stale_files = sorted(candidates)
    else:
        stale_files = sorted(
            path for path in candidates if _run_file_stage_name(path) in phase_names
        )
    for path in stale_files:
        path.unlink()
    stages: list[Stage] = []
    for name, title, command in specs:
        if name == "upload":
            command = _upload_command(workflow, dolphin_mode, dolphin_dir, he5_glob)
        number = number_by_name[name]
        profile = _profile_for(name, profiles)
        run_name = _run_basename_for_stage(name, number)
        job_name = f"{run_name}.job"
        run_file = run_dir / run_name
        job_file = run_dir / job_name
        stage = Stage(
            number,
            name,
            title,
            profile.execution_mode,
            str(run_file.relative_to(work_dir)),
            str(job_file.relative_to(work_dir)),
            command,
            _stage_queue(name, profile, args),
            profile.walltime,
            profile.memory_mb,
            profile.num_threads,
        )
        run_command = command
        if name == "disp_s1_process":
            run_command = _disp_s1_run_script(command)
        elif name in PIXI_STAGES and profile.execution_mode != "launcher-task-list":
            if name in _DOLPHIN_PIXI_PLOT_TAIL_STAGES:
                backscatter_command = _backscatter_command(workflow, name, context, work_dir, dolphin_dir)
                run_command = _pixi_run_script_with_tail(command, _dolphin_plot_commands(dolphin_dir, backscatter_command))
            else:
                run_command = _pixi_run_script(command)
        _write_run_file(
            run_file,
            title,
            run_command,
            task_list=profile.execution_mode == "launcher-task-list",
            raw=_run_file_uses_raw_body(name, profile, run_command),
        )
        if name in DEFERRED_TASK_LIST_STAGES:
            (run_dir / CREATE_CSLC_QUEUE_META).write_text(stage.queue + "\n")
        elif name not in RUN_ONLY_STAGES:
            Isce3JobAdapter(
                work_dir, run_dir, stage.queue, profile, sleep_secs=args.sleep
            ).render(stage, run_file, job_file, workflow)
        stages.append(stage)
    return stages


NISAR_ESTIMATE_STEPS = ("dolphin_wrapped", "dolphin_unwrap", "dolphin_timeseries", "dolphin_2_he5")


def _seconds(text: str) -> float:
    seconds = 0.0
    for part in text.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def _nisar_size_lines(context: dict[str, object], strides: tuple[int, int] | None, work_dir: Path, config: Path) -> list[str]:
    """Grid, dates and a rough memory/walltime estimate of the dolphin steps from the nisar_* rows of job_defaults.cfg."""
    import math

    from minsar.utils.memory_units import NOMINAL_BURST_SIZE_SAMPLES

    west, south, east, north = (float(v) for v in _dolphin_bounds(context))
    metres_per_degree = 111_320.0
    length = int((north - south) * metres_per_degree / NISAR_GSLC_POSTING_M)
    width = int((east - west) * metres_per_degree * math.cos(math.radians((north + south) / 2)) / NISAR_GSLC_POSTING_M)
    stride_y, stride_x = strides or (1, 1)
    out_length, out_width = length // stride_y, width // stride_x
    units = out_length * out_width / NOMINAL_BURST_SIZE_SAMPLES
    dates = _gslc_dates_on_disk(context, work_dir)
    lines = [f"Size: input {length} x {width} ({length * width / 1e6:.1f} M px), output {out_length} x {out_width} ({out_length * out_width / 1e6:.1f} M px, "
             f"{units:.3f} units), {len(dates) if dates else 'n/a (no GSLCs yet)'} dates"]
    rows = {}
    for line in config.read_text().splitlines():
        fields = line.split()
        if fields and fields[0].startswith("nisar_"):
            rows[fields[0].removeprefix("nisar_")] = fields
    estimates = []
    for step in NISAR_ESTIMATE_STEPS:
        if step not in rows:
            estimates.append(f"{step} n/a")
            continue
        fields = rows[step]
        memory_gb = (float(fields[4]) + units * float(fields[5])) / 1000
        minutes = (_seconds(fields[1]) + units * (_seconds(fields[2]) if fields[2] != "0" else 0)) / 60
        estimates.append(f"{step} {memory_gb:.0f} GB {minutes:.0f} min")
    lines.append("Estimate (nisar_* rows of job_defaults.cfg, rough): " + ", ".join(estimates))
    return lines


def _print_plan(
    workflow: str,
    platform: str,
    context: dict[str, object],
    stages: list[Stage] | None,
    specs: list[tuple[str, str, str]] | None = None,
    queue: str | None = None,
    long_queue: str | None = None,
    preset: str | None = None,
    preset_naming: bool = True,
    dolphin_dir: str | None = None,
    phase: str | None = None,
    layer: str | None = None,
    dolphin_mode: str | None = None,
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    reference_method: str | None = None,
    unwrap_method: str | None = None,
    dolphin_config: str | None = None,
    tropo_method: str | None = None,
    tropo_missing: str | None = None,
    iono_method: str | None = None,
    iono_note: str | None = None,
    resolution_note: str | None = None,
    whole_frame: bool = False,
    download_parallel: int | None = None,
    size_lines: list[str] | None = None,
) -> None:
    """Print resolved project summary as soon as names are known.

    Under ``minsarIsce3App.bash`` the generator runs with ``2>&1 | tee`` and
    ``PYTHONUNBUFFERED=1``, so one stdout stream stays live and ordered.
    """
    del stages, specs, queue, long_queue, phase, layer

    def _out(msg: str) -> None:
        # One write avoids stdout/stderr mid-line interleaving under tee.
        sys.stdout.write(msg + "\n")
        sys.stdout.flush()

    data_type_label = {"safe": "safe", "cslc": "cslc", "disp": "disp-s1"}.get(workflow, workflow)
    if platform != "S1":
        _out(f"Platform: {platform}")
    _out(f"Data type: {data_type_label}")
    _out(f"Project: {context['project']}")
    start = str(context.get("start_date") or "").strip()
    end = str(context.get("end_date") or "").strip()
    if start or end:
        _out(f"Dates: {start or '?'} – {end or '?'}" + (f" ({context['end_date_note']})" if context.get("end_date_note") else ""))
    if dolphin_mode and workflow in DOLPHIN_WORKFLOWS:
        _out(f"Dolphin mode: {dolphin_mode}")
    if dolphin_dir and workflow in DOLPHIN_WORKFLOWS:
        _out(f"Dolphin dir: {dolphin_dir}")
    nisar_posting = (NISAR_GSLC_POSTING_M, NISAR_GSLC_POSTING_M) if workflow == "gslc" else None
    if resolution_note:
        _out(f"Resolution: {resolution_note}")
    if workflow in DOLPHIN_WORKFLOWS and half_window is not None:
        _out(f"Half-window: {half_window[0]} {half_window[1]}" + (f" ({pixel_and_window_m(None, half_window, nisar_posting)})" if nisar_posting else ""))
    if workflow in DOLPHIN_WORKFLOWS and strides is not None:
        _out(f"Stride: {strides[0]} {strides[1]}" + (f" ({pixel_and_window_m(strides, None, nisar_posting)})" if nisar_posting else ""))
    if workflow in DOLPHIN_WORKFLOWS and dolphin_mode == "single-run" and unwrap_method:
        _out(f"Unwrap method: {unwrap_method}")
    if workflow in DOLPHIN_WORKFLOWS and dolphin_mode == "single-run" and tropo_method:
        _out(f"Tropospheric correction: {tropo_method}" + (f", missing dates: {tropo_missing}" if tropo_method != "no" and tropo_missing else ""))
    if workflow == "gslc":
        _out(f"Ionospheric correction: {iono_method}" + (f" ({iono_note})" if iono_note else ""))
        _out(f"Download: {'whole frame' if whole_frame else 'AOI'}, {download_parallel} at once")
    for line in size_lines or []:
        _out(line)
    if dolphin_config and workflow in DOLPHIN_WORKFLOWS and dolphin_mode == "single-run":
        _out(f"Dolphin config preset: {dolphin_config}")
    if workflow == "disp" or (workflow in DOLPHIN_WORKFLOWS and preset is not None):
        if workflow == "disp":
            _out(f"HE5 name: {OPERA_DISP_METHOD_STRING}")
        elif dolphin_mode == "opera":
            _out(f"HE5 name: {MODE_OPERA_DISP_METHOD_STRING}")
        else:
            method = _he5_method_string(
                preset,
                preset_naming,
                dolphin_config=dolphin_config or DEFAULT_DOLPHIN_CONFIG,
                unwrap_method=unwrap_method,
                iono_method=iono_method,
            )
            note = " (--no-preset-naming)" if not preset_naming else ""
            _out(f"HE5 name: {method}{note}")
    if reference_method and (workflow == "disp" or dolphin_mode == "opera"):
        _out(f"Reference method: {reference_method}")

def _run_in_sweets(work_dir: Path, command: list[str]) -> None:
    """Run one command with sweets pixi env binaries on PATH (no ``pixi run``)."""
    from minsar.utils.sweets_pixi import sweets_env_environ

    minsar_home = Path(os.environ.get("MINSAR_HOME", Path(__file__).resolve().parents[4]))
    env = sweets_env_environ()
    env["MINSAR_HOME"] = str(minsar_home)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(minsar_home) if not existing else f"{minsar_home}{os.pathsep}{existing}"
    subprocess.run(command, cwd=work_dir, env=env, check=True)


def _configure_sweets(workflow: str, template: Path, work_dir: Path) -> None:
    """Build and run only the SWEETS config command, leaving processing split by stage."""
    from minsar.utils.generate_sweets_config import build_from_template

    source = "burst" if workflow == "safe" else "cslc"
    command, _ = build_from_template(str(template), source)
    config_command = command.splitlines()[0] + " --overwrite"
    transparent_command = _runner_command(config_command)
    config_script = work_dir / "sweets_config_command.bash"
    config_script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        + transparent_command
        + "\n"
    )
    _make_executable(config_script)
    subprocess.run([str(config_script)], cwd=work_dir, check=True)


def _write_sweets_config(workflow: str, context: dict[str, object], work_dir: Path) -> None:
    """Write sweets_config.yaml on the login node (download run files start at sweets_download)."""
    line = _sweets_config_line(workflow, context)
    _run_in_sweets(work_dir, ["bash", "-c", line])


def _sweets_config_line(workflow: str, context: dict[str, object]) -> str:
    """Return the one-line sweets config command with --overwrite."""
    from minsar.utils.generate_sweets_config import build_from_template

    template = str(context["template"])
    if not template:
        raise ValueError(f"{workflow} workflow requires a MinSAR template")
    source = "burst" if workflow == "safe" else "cslc"
    start_date = str(context["start_date"] or "") or None
    end_date = str(context["end_date"] or "") or None
    track_raw = str(context["track"] or "")
    track = int(track_raw) if track_raw else None
    flight_direction = str(context["flight_direction"] or "") or None
    if workflow == "gslc":
        from minsar.utils.generate_sweets_config import nisar_gslc_config_command

        if track is None:
            raise ValueError(f"asf.relativeOrbit is not set in {template}")
        frames = _nisar_frames(context)
        # sweets holds one frame; several go to nisar_download.py --frames
        return nisar_gslc_config_command(str(context["aoi"]), start_date, end_date, track, frames[0] if len(frames) == 1 else None) + " --overwrite"
    command, _ = build_from_template(
        template,
        source,
        start_date=start_date,
        end_date=end_date,
        track=track,
        flight_direction=flight_direction,
    )
    line = command.splitlines()[0]
    if "--overwrite" not in line.split():
        line += " --overwrite"
    return line


def _bash_script(*commands: str) -> str:
    """Shebang script with set -e, one command per line."""
    return "#!/usr/bin/env bash\nset -e\n" + "".join(f"{command}\n" for command in commands)


def _cslc_dolphin_script(
    dolphin_bounds: tuple[str, str, str, str],
    cpus_per_node: int,
    n_bursts: int,
    context: dict[str, object],
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    extra_flags: str = "",
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    yaml_name: str = "dolphin_config.yaml",
    embed_config: bool = True,
) -> str:
    """Commands for CSLC dolphin config + run."""
    return (
        "\n".join(
            _cslc_dolphin_commands(
                dolphin_bounds,
                cpus_per_node,
                n_bursts,
                context,
                half_window=half_window,
                strides=strides,
                extra_flags=extra_flags,
                dolphin_dir=dolphin_dir,
                yaml_name=yaml_name,
                embed_config=embed_config,
            )
        )
        + "\n"
    )


def _sweets_download_script(kind: str) -> str:
    """Download/check/retry script for SAFE or CSLC (sweets_config.yaml already written)."""
    cfg = SWEETS_CONFIG
    steps = [
        f"sweets_download.py --config {cfg}",
        f"check_sweets_download.py --config {cfg} --kind {kind} --delete --redownload",
        f"check_sweets_download.py --config {cfg} --kind {kind}",
    ]
    if kind == "cslc":
        steps.append(f"filter_cslc_missing_data.py --config {cfg}")
    return _bash_script(*steps)


def _sweets_stage_bodies(
    workflow: str,
    context: dict[str, object],
    cpus_per_node: int,
    work_dir: Path,
    memory_mb: int = 0,
    split_dolphin: bool = False,
    preset: str = DEFAULT_PRESET,
    preset_naming: bool = True,
    burst_count_method: str = "sar_coverage",
    selected_stages: frozenset[str] | None = None,
    dolphin_dir: str = DEFAULT_DOLPHIN_DIR,
    yaml_name: str = "dolphin_config.yaml",
    extra_flags: str = "",
    embed_config: bool = True,
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    ministack_size: int | None = None,
    dolphin_mode: str = DEFAULT_DOLPHIN_MODE,
    reference_method: str = DEFAULT_REFERENCE_METHOD,
    dolphin_config: str = DEFAULT_DOLPHIN_CONFIG,
    unwrap_method: str | None = None,
    tropo_method: str | None = None,
    tropo_missing: str | None = None,
    iono_method: str | None = None,
    whole_frame: bool = False,
    download_parallel: int = DEFAULT_DOWNLOAD_PARALLEL,
) -> dict[str, str]:
    """Resolve concrete SAFE, CSLC or NISAR GSLC run-file bodies at generate time."""
    selected = selected_stages or frozenset(
        isce3_steps.workflow_stage_names(workflow, dolphin_mode, split_dolphin=split_dolphin)
    )
    dolphin_bounds = _dolphin_bounds(context)
    kind = "safe" if workflow == "safe" else "cslc"
    cfg = SWEETS_CONFIG
    if workflow == "gslc":
        return _gslc_stage_bodies(
            context,
            cpus_per_node,
            work_dir,
            memory_mb=memory_mb,
            split_dolphin=split_dolphin,
            preset=preset,
            preset_naming=preset_naming,
            dolphin_dir=dolphin_dir,
            yaml_name=yaml_name,
            extra_flags=extra_flags,
            embed_config=embed_config,
            half_window=half_window,
            strides=strides,
            dolphin_config=dolphin_config,
            unwrap_method=unwrap_method,
            tropo_method=tropo_method,
            tropo_missing=tropo_missing,
            iono_method=iono_method,
            whole_frame=whole_frame,
            download_parallel=download_parallel,
        )
    download = _sweets_download_script(kind)
    he5 = isce3_steps.he5_run_body(
        _he5_command(
            preset,
            preset_naming,
            dolphin_dir=dolphin_dir,
            dolphin_config=dolphin_config,
            unwrap_method=unwrap_method,
            tropo_method=tropo_method,
            tropo_missing=tropo_missing,
        ),
        isce3_steps.dolphin_he5_plot_commands(dolphin_dir),
    )
    ingest = f"ingest_insarmaps.bash {dolphin_dir}/timeseries"
    geom = _geometry_stitch_command(strides, cfg)
    if isce3_steps.post_only_selection(selected, workflow, dolphin_mode):
        if dolphin_mode == "opera" and workflow in DOLPHIN_WORKFLOWS:
            bodies = {
                "reformat_disp": _reformat_disp_command(context, reference_method=reference_method) + "\n",
                "dolphin_2_he5": isce3_steps.he5_run_body(
                    _opera_he5_command(context), isce3_steps.opera_he5_plot_commands()
                ),
                "ingest_insarmaps": _opera_ingest_command(),
            }
        else:
            bodies = {
                "dolphin_2_he5": he5,
                "ingest_insarmaps": ingest,
            }
        return {name: body for name, body in bodies.items() if name in selected}
    if dolphin_mode == "opera" and workflow in DOLPHIN_WORKFLOWS:
        if workflow == "safe":
            cslc_dir = "gslcs"
            gslc_glob = "t*.h5"
            download_body = download.rstrip("\n") + f"\nprepare_compass_runconfigs.py --config {cfg}\n"
            download_key = "download_safe"
        else:
            cslc_dir = "data"
            gslc_glob = "OPERA_L2_CSLC-S1_*.h5"
            download_body = download.rstrip("\n") + f"\n{geom}\n"
            download_key = "download_cslc"
        disp_s1_process = _disp_s1_process_command(
            context,
            ministack_size=ministack_size,
            half_window=half_window,
            strides=strides,
            cslc_dir=cslc_dir,
            gslc_glob=gslc_glob,
        )
        reformat_disp = _reformat_disp_command(context, reference_method=reference_method) + "\n"
        if isce3_steps.download_only_selection(selected, workflow):
            if workflow == "safe":
                bodies = {
                    download_key: download_body,
                    "create_cslc": "",
                }
            else:
                bodies = {download_key: download_body}
            return {name: body for name, body in bodies.items() if name in selected}
        bodies = {
            download_key: download_body,
            "disp_s1_process": disp_s1_process,
            "reformat_disp": reformat_disp,
            "dolphin_2_he5": isce3_steps.he5_run_body(
                _opera_he5_command(context), isce3_steps.opera_he5_plot_commands()
            ),
            "ingest_insarmaps": _opera_ingest_command(),
        }
        if workflow == "safe":
            bodies["create_cslc"] = ""
        return bodies
    disp_s1_process = ""
    reformat_disp = ""
    if isce3_steps.download_only_selection(selected, workflow):
        if workflow == "safe":
            bodies = {
                "download_safe": download.rstrip("\n") + f"\nprepare_compass_runconfigs.py --config {cfg}\n",
                "create_cslc": "",
            }
        else:
            bodies = {"download_cslc": download.rstrip("\n") + f"\n{geom}\n"}
        return {name: body for name, body in bodies.items() if name in selected}
    n_bursts = _resolve_n_bursts_for_dolphin(
        work_dir, context, burst_count_method=burst_count_method
    )
    slc_files = _safe_slc_files_arg(work_dir, context) if workflow == "safe" else _cslc_slc_files_arg(context)
    if not embed_config:
        flags = extra_flags
        if split_dolphin:
            stop = _dolphin_stop_after_stitch_flags()
            flags = f"{extra_flags} {stop}".strip() if extra_flags else stop
        yaml_cmd = _dolphin_config_line(
            dolphin_bounds,
            cpus_per_node,
            n_bursts,
            slc_files,
            extra_flags=flags,
            outfile=yaml_name,
            half_window=half_window,
            strides=strides,
            runtime_workers=False,
            dolphin_dir=dolphin_dir,
        )
        _run_in_sweets(work_dir, ["bash", "-c", yaml_cmd])
    # Interferograms linked from another dolphin dir (--from-dolphin-dir) are already stitched.
    stitched_inputs_linked = (work_dir / dolphin_dir / "interferograms").is_symlink()
    unwrap_cmds = "\n".join(_cslc_dolphin_unwrap_commands(yaml_name, dolphin_dir, stitch=not stitched_inputs_linked)) + "\n"
    ts_cmds = "\n".join(_cslc_dolphin_timeseries_commands(yaml_name)) + "\n"
    if workflow == "safe":
        bodies: dict[str, str] = {
            "download_safe": download.rstrip("\n") + f"\nprepare_compass_runconfigs.py --config {cfg}\n",
            "create_cslc": "",
            "dolphin_2_he5": he5,
            "ingest_insarmaps": ingest,
        }
        if split_dolphin:
            wrapped = _dolphin_body_commands(
                dolphin_bounds=dolphin_bounds,
                cpus_per_node=cpus_per_node,
                n_bursts=n_bursts,
                slc_files=slc_files,
                half_window=half_window,
                strides=strides,
                extra_flags=(
                    f"{extra_flags} {_dolphin_stop_after_stitch_flags()}".strip()
                    if extra_flags
                    else _dolphin_stop_after_stitch_flags()
                ),
                dolphin_dir=dolphin_dir,
                yaml_name=yaml_name,
                embed_config=embed_config,
                prefix=[geom],
                wrapped_only=True,
            )
            bodies["dolphin_wrapped"] = "\n".join(wrapped) + "\n"
            bodies["dolphin_unwrap"] = unwrap_cmds
            bodies["dolphin_timeseries"] = ts_cmds
        else:
            bodies["dolphin"] = _bash_script(
                *_dolphin_body_commands(
                    dolphin_bounds=dolphin_bounds,
                    cpus_per_node=cpus_per_node,
                    n_bursts=n_bursts,
                    slc_files=slc_files,
                    half_window=half_window,
                    strides=strides,
                    extra_flags=extra_flags,
                    dolphin_dir=dolphin_dir,
                    yaml_name=yaml_name,
                    embed_config=embed_config,
                    prefix=[geom],
                )
            )
        return bodies
    if split_dolphin:
        return {
            "download_cslc": download.rstrip("\n") + f"\n{geom}\n",
            "dolphin_wrapped": "\n".join(
                _cslc_dolphin_wrapped_commands(
                    dolphin_bounds,
                    cpus_per_node,
                    n_bursts,
                    context,
                    half_window=half_window,
                    strides=strides,
                    extra_flags=extra_flags,
                    dolphin_dir=dolphin_dir,
                    yaml_name=yaml_name,
                    embed_config=embed_config,
                )
            )
            + "\n",
            "dolphin_unwrap": unwrap_cmds,
            "dolphin_timeseries": ts_cmds,
            "dolphin_2_he5": he5,
            "ingest_insarmaps": ingest,
        }
    return {
        "download_cslc": download.rstrip("\n") + f"\n{geom}\n",
        "dolphin": _cslc_dolphin_script(
            dolphin_bounds,
            cpus_per_node,
            n_bursts,
            context,
            half_window=half_window,
            strides=strides,
            extra_flags=extra_flags,
            dolphin_dir=dolphin_dir,
            yaml_name=yaml_name,
            embed_config=embed_config,
        ),
        "dolphin_2_he5": he5,
        "ingest_insarmaps": ingest,
    }


def _template_date_flags(context: dict[str, object]) -> str:
    """--start-date/--end-date from asf.startDate/asf.endDate of the template, for the steps that select dates from files on disk."""
    flags = ""
    for key, flag in (("start_date", "--start-date"), ("end_date", "--end-date")):
        value = str(context.get(key) or "").replace("-", "")
        if re.fullmatch(r"\d{8}", value):
            flags += f" {flag} {value}"
    return flags


def newest_file(path_glob: str) -> str:
    """Shell expression for the newest file matching path_glob: a rerun may leave an older .he5 next to the new one."""
    return f'"$(ls -t {path_glob} | head -1)"'


def _gslc_he5_glob(method: str) -> str:
    """The .he5 of one method label; the NoIono file has its own label."""
    return f"*_{method}_*.he5"


def _frame_worker_flags_command(
    cpus_per_node: int,
    memory_mb: int,
    date_flags: str,
    strides: tuple[int, int],
    half_window: tuple[int, int] | None,
    extra_flags: str,
) -> str:
    """Assignment of NISAR_WORKER_FLAGS (block size, blocks at once) for one frame, run before dolphin config.

    Evaluated at run time: the dates are known only after the download. A separate assignment so that set -e stops on failure.
    """
    import shlex

    hy, hx = half_window if half_window is not None else DEFAULT_HALF_WINDOW
    passed = dict(parse_passthrough_pairs(shlex.split(extra_flags)))
    ministack = passed.get("phase-linking.ministack-size") or DOLPHIN_MINISTACK_SIZE
    compressed = passed.get("phase-linking.max-num-compressed") or DOLPHIN_MAX_NUM_COMPRESSED
    return (
        f"NISAR_WORKER_FLAGS=$(dolphin_presets.py --cpus {cpus_per_node} --memory-mb {memory_mb} --dates $(nisar_gslc_files.py data{date_flags} | wc -w) "
        f"--strides {strides[0]} {strides[1]} --half-window {hy} {hx} --ministack-size {ministack} --max-num-compressed {compressed})"
    )


def _gslc_stage_bodies(
    context: dict[str, object],
    cpus_per_node: int,
    work_dir: Path,
    *,
    memory_mb: int,
    split_dolphin: bool,
    preset: str,
    preset_naming: bool,
    dolphin_dir: str,
    yaml_name: str,
    extra_flags: str,
    embed_config: bool,
    half_window: tuple[int, int] | None,
    strides: tuple[int, int] | None,
    dolphin_config: str,
    unwrap_method: str | None,
    tropo_method: str | None,
    tropo_missing: str | None,
    iono_method: str | None,
    whole_frame: bool,
    download_parallel: int,
) -> dict[str, str]:
    """NISAR GSLC run-file bodies: one frame is one dolphin stack, no COMPASS and no burst stitching inputs."""
    from minsar.utils.sweets_pixi import SWEETS_PATH_EXPORT

    cfg = SWEETS_CONFIG
    dolphin_bounds = _dolphin_bounds(context)
    sy, sx = strides if strides is not None else DEFAULT_STRIDES
    date_flags = _template_date_flags(context)
    slc_files = f"$(nisar_gslc_files.py data{date_flags})"
    frames = _nisar_frames(context)
    frames_flag = f" --frames {','.join(map(str, frames))}" if len(frames) > 1 else ""
    iono_parent_dir = context.get("iono_parent_dir")
    # the parent's corrections need neither GUNWs nor frequency B
    download_iono = "no" if iono_parent_dir else iono_method or "no"
    stack_dir = context.get("stack_dir")
    download_commands = (
        f"sweets_download.py --config {cfg}",
        f"nisar_download.py --config {cfg}{' --whole-frame' if whole_frame else ''} --parallel {download_parallel}{frames_flag} --iono-method {download_iono}"
        + (f" --stack {stack_dir}" if stack_dir else ""),
    )
    # --stack has no download step: dolphin links the parent's GSLCs first
    link_commands = download_commands if stack_dir else ()
    method = _he5_method_string(preset, preset_naming, dolphin_config=dolphin_config, unwrap_method=unwrap_method, iono_method=iono_method)
    he5_glob = _gslc_he5_glob(method)
    geometry = f"(\n  {SWEETS_PATH_EXPORT}\n  prepare_nisar_geometry.py {dolphin_dir}\n)"
    he5_cmd = _he5_command(
        preset,
        preset_naming,
        dolphin_dir=dolphin_dir,
        dolphin_config=dolphin_config,
        unwrap_method=unwrap_method,
        tropo_method=tropo_method,
        tropo_missing=tropo_missing,
        iono_method=iono_method,
        iono_parent_dir=str(iono_parent_dir) if iono_parent_dir else None,
        iono_exclude=context.get("iono_exclude") if iono_method == "gunw" else None,
        iono_repair=context.get("iono_repair") if iono_method == "gunw" else None,
        date_flags=date_flags,
        deramp=_deramp(context.get("deramp")),
    )
    he5 = isce3_steps.he5_run_body(f"{geometry}\n{he5_cmd}", isce3_steps.dolphin_he5_plot_commands(dolphin_dir, he5_glob, newest=True))
    stop = _dolphin_stop_after_stitch_flags()
    worker_flags_assignment = _frame_worker_flags_command(cpus_per_node, memory_mb, date_flags, (sy, sx), half_window, extra_flags)
    worker_flags = "$NISAR_WORKER_FLAGS"
    prefix = [f"nisar_gslc_files.py data{date_flags} --check-strides {sy} {sx}"]
    if embed_config:
        prefix.append(worker_flags_assignment)
    common = dict(
        dolphin_bounds=dolphin_bounds,
        cpus_per_node=cpus_per_node,
        n_bursts=1,
        slc_files=slc_files,
        half_window=half_window,
        strides=strides,
        dolphin_dir=dolphin_dir,
        yaml_name=yaml_name,
        embed_config=embed_config,
        prefix=prefix,
        input_flags=NISAR_DOLPHIN_INPUT_FLAGS,
        worker_flags=worker_flags,
    )
    wrapped_flags = f"{extra_flags} {stop}".strip() if split_dolphin else extra_flags
    if not embed_config:
        yaml_cmd = _dolphin_config_line(
            dolphin_bounds,
            cpus_per_node,
            1,
            slc_files,
            extra_flags=wrapped_flags,
            outfile=yaml_name,
            half_window=half_window,
            strides=strides,
            dolphin_dir=dolphin_dir,
            input_flags=NISAR_DOLPHIN_INPUT_FLAGS,
            worker_flags=worker_flags,
        )
        _run_in_sweets(work_dir, ["bash", "-c", f"set -eo pipefail; {worker_flags_assignment}; {yaml_cmd}"])
    bodies = {
        "dolphin_2_he5": he5,
        "ingest_insarmaps": f"ingest_insarmaps.bash {newest_file(f'{dolphin_dir}/timeseries/{he5_glob}')}",
    }
    bodies.update(_mintpy_stage_bodies(str(context["template"])))
    if not stack_dir:
        bodies["download_gslc"] = _bash_script(*download_commands)
    if split_dolphin:
        stitched_inputs_linked = (work_dir / dolphin_dir / "interferograms").is_symlink()
        bodies["dolphin_wrapped"] = "\n".join([*link_commands, *_dolphin_body_commands(**common, extra_flags=wrapped_flags, wrapped_only=True)]) + "\n"
        bodies["dolphin_unwrap"] = "\n".join(_cslc_dolphin_unwrap_commands(yaml_name, dolphin_dir, stitch=not stitched_inputs_linked)) + "\n"
        bodies["dolphin_timeseries"] = "\n".join(_cslc_dolphin_timeseries_commands(yaml_name)) + "\n"
    else:
        bodies["dolphin"] = _bash_script(*link_commands, *_dolphin_body_commands(**common, extra_flags=extra_flags))
    return bodies


def _dolphin_bounds(context: dict[str, object]) -> tuple[str, str, str, str]:
    """West south east north of dolphin.subset.lalo (default minsar.aoi)."""
    from minsar.utils.generate_sweets_config import bbox_wsene

    return bbox_wsene(str(context["crop"]))


def _config_looks(text: str, key: str) -> tuple[int, int] | None:
    """(y, x) of a strides: or half_window: block of a dolphin config YAML."""
    match = re.search(rf"^\s*{key}:\s*$", text, re.MULTILINE)
    if not match:
        return None
    block = text[match.end():]
    y_val = re.search(r"^\s*y:\s*(\d+)", block, re.MULTILINE)
    x_val = re.search(r"^\s*x:\s*(\d+)", block, re.MULTILINE)
    return (int(y_val.group(1)), int(x_val.group(1))) if y_val and x_val else None


PHASE_LINKING_STAGES = frozenset({"dolphin", "dolphin_wrapped"})
DOLPHIN_DIR_STAGES = PHASE_LINKING_STAGES | {"dolphin_unwrap", "dolphin_timeseries", "dolphin_2_he5"}


def _check_dolphin_dir_looks(work_dir: Path, dolphin_dir: str, yaml_name: str, half_window: tuple[int, int] | None, strides: tuple[int, int] | None) -> None:
    """Stop when DOLPHIN_DIR holds phase linking of other strides or half-window: dolphin would keep it and label it with the new ones."""
    config = Path(work_dir) / yaml_name
    if not (Path(work_dir) / dolphin_dir / "phase_linking").is_dir() or not config.is_file():
        return
    text = config.read_text(errors="replace")
    old = {"strides": _config_looks(text, "strides"), "half-window": _config_looks(text, "half_window")}
    new = {"strides": tuple(strides) if strides else None, "half-window": tuple(half_window) if half_window else None}
    differ = [f"{key} {old[key][0]},{old[key][1]} (now {new[key][0]},{new[key][1]})" for key in old if old[key] and new[key] and old[key] != new[key]]
    if differ:
        raise ValueError(f"{dolphin_dir}/ holds phase linking with {', '.join(differ)}; use another --dolphin-dir")


def _nisar_search_args(context: dict) -> tuple:
    """(bbox, start, end, track, frames) of the template for the ASF searches."""
    from datetime import date

    from minsar.utils.generate_sweets_config import NISAR_START_DEFAULT, bbox_wsene, iso_date

    track_raw = str(context.get("track") or "")
    if not track_raw:
        raise ValueError(f"asf.relativeOrbit is not set in {context.get('template')}")
    start = date.fromisoformat(iso_date(str(context.get("start_date") or "") or None, default=NISAR_START_DEFAULT))
    end = date.fromisoformat(iso_date(str(context.get("end_date") or "") or None, default=date.today().strftime("%Y-%m-%d")))
    return bbox_wsene(str(context["aoi"])), start, end, int(track_raw), _nisar_frames(context) or None


def _yx_token(yx: tuple[int, int]) -> str:
    return f"{yx[0]}-{yx[1]}"


def strides_window_dolphin_dir(workflow: str, strides: tuple[int, int], half_window: tuple[int, int], ministack_size: int) -> str:
    """Work directory named after the strides, half-window and ministack size, so runs with different ones never share a directory.

    dolphin_<NAME>_ms<N> for a NISAR --resolution preset, or a Sentinel-1 --half-window-preset at the default strides;
    else dolphin_s<strides>_hw<half-window>_ms<N>.
    """
    strides, half_window = tuple(strides), tuple(half_window)
    if workflow == "gslc":
        for name, preset in NISAR_RESOLUTION_PRESETS.items():
            if strides == preset["strides"] and half_window == preset["half_window"]:
                return f"dolphin_{name}_ms{ministack_size}"
    elif strides == DEFAULT_STRIDES:
        for name, preset_half_window in DOLPHIN_PRESETS.items():
            if half_window == preset_half_window:
                return f"dolphin_{name}_ms{ministack_size}"
    return f"dolphin_s{_yx_token(strides)}_hw{_yx_token(half_window)}_ms{ministack_size}"


def _resolve_auto_nisar_resolution(context: dict) -> tuple[str, str]:
    """coarse when the AOI holds a whole frame (WHOLE_FRAME_PART of its footprint), else fine; with the reason."""
    from minsar.utils.nisar_download import frame_part_in_aoi

    parts = frame_part_in_aoi(*_nisar_search_args(context))
    frame, part = max(parts.items(), key=lambda item: item[1])
    name = "coarse" if part >= WHOLE_FRAME_PART else "fine"
    return name, f"auto: {name}, the AOI holds {part:.0%} of frame {frame}"


def _gslc_dates_on_disk(context: dict, work_dir: Path) -> set[str]:
    """GSLC dates in data/ (the --stack parent's) within asf.startDate and asf.endDate."""
    data_dir = Path(str(context["stack_dir"])) / "data" if context.get("stack_dir") else work_dir / "data"
    start, end = str(context.get("start_date") or "").replace("-", ""), str(context.get("end_date") or "").replace("-", "")
    dates = {m.group(1) for f in data_dir.glob("**/NISAR_L2_*_GSLC_*.h5") for m in [re.search(r"_(\d{8})T", f.name)] if m}
    return {d for d in dates if (not start or d >= start) and (not end or d <= end)}


def _timeseries_dates(context: dict) -> set[str]:
    """Dates of the time series the HE5 step will read (context["timeseries_dir"], set when dolphin is not rerun); empty otherwise."""
    if not context.get("timeseries_dir"):
        return set()
    stems = [path.stem for path in Path(str(context["timeseries_dir"])).glob("*.tif") if re.fullmatch(r"\d{8}_\d{8}", path.stem)]
    return {date for stem in stems for date in stem.split("_")}


def _parent_iono_dir(stack_dir: Path, dates: set[str]) -> tuple[Path, str] | None:
    """The --stack parent's newest ionosphere corrections (dolphin*/iono_*/iono.log) that cover all dates, and their method;
    None when the parent has none; stops when none covers the dates."""
    from minsar.utils.dolphin_he5_utils import read_correction_log

    logs = sorted(stack_dir.glob("dolphin*/iono_*/iono.log"), key=lambda log: log.stat().st_mtime, reverse=True)
    if not logs:
        return None
    ranges = []
    for log in logs:
        iono_dir = log.parent
        values = read_correction_log(iono_dir, "iono")
        covered = {values.get("reference_date", "")} | {path.stem.removeprefix("iono_correction_") for path in iono_dir.glob("iono_correction_*.tif")}
        if dates <= covered:
            if values.get("method") not in ("gunw", "split"):
                raise ValueError(f"--stack: unknown method {values.get('method')!r} in {log}")
            return iono_dir, values["method"]
        span = sorted(d for d in covered if d)
        ranges.append(f"{iono_dir.relative_to(stack_dir)} {span[0]}-{span[-1]}" if span else str(iono_dir.relative_to(stack_dir)))
    raise ValueError(
        f"--stack: no ionosphere correction of {stack_dir.name} covers the {len(dates)} dates {min(dates)}-{max(dates)} "
        f"({'; '.join(ranges)}); use --start-date/--end-date within one of them, or --iono-method gunw, split or no"
    )


def _resolve_auto_nisar_end_date(context: dict, work_dir: Path) -> None:
    """End date auto: the last date with a GUNW at the ASF; stays today when there is none. Sets context["end_date"] and ["end_date_note"]."""
    from minsar.utils.nisar_download import gunw_network, last_gunw_date

    _, dates, pairs = gunw_network(*_nisar_search_args(context))
    last = last_gunw_date(pairs)
    if not last:
        return
    newer = [date for date in dates if date > last]
    on_disk = sorted(date for date in _gslc_dates_on_disk({**context, "end_date": ""}, work_dir) if date > last)
    context["end_date"] = last
    note = "auto: last date with a GUNW"
    if newer:
        note += f"; left out, no GUNW yet: {' '.join(newer)}"
    context["end_date_note"] = note
    if on_disk:
        print(f"WARNING: GSLCs after {last} in {work_dir / 'data'}, which the dolphin steps would still use: {' '.join(on_disk)}")


def _iono_date12(options: dict, key: str) -> list[str]:
    """Pairs of a template key (comma or space separated); empty for auto and no."""
    pairs = str(options.get(key) or "").replace(",", " ").split()
    if [pair.lower() for pair in pairs] in ([], ["auto"], ["no"]):
        return []
    wrong = [pair for pair in pairs if not re.fullmatch(r"\d{8}_\d{8}", pair)]
    if wrong:
        raise ValueError(f"{key} requires YYYYMMDD_YYYYMMDD, got {' '.join(wrong)}")
    return pairs


def _resolve_auto_iono_method(context: dict) -> tuple[str, str]:
    """The method of the --stack parent's corrections (context["iono_parent_dir"] is set); else gunw when the GUNW pairs at the ASF
    link every GSLC date of the template's AOI, track, frames and dates, else split. With the reason."""
    from minsar.utils.nisar_download import gunw_network, linked_periods, missing_gunw_links

    no_parent = ""
    if context.get("stack_dir") and (context.get("iono_exclude") or context.get("iono_repair")):
        no_parent = "excludeDate12 or repairDate12 is set, so not the parent's correction, "
    elif context.get("stack_dir"):
        stack_dir = Path(str(context["stack_dir"]))
        parent = _parent_iono_dir(stack_dir, _timeseries_dates(context) or _gslc_dates_on_disk(context, stack_dir))
        if parent is not None:
            context["iono_parent_dir"] = str(parent[0])
            return parent[1], f"from {parent[0].relative_to(stack_dir.parent)}"
        no_parent = f"no correction in {stack_dir.name}, "
    _, dates, pairs = gunw_network(*_nisar_search_args(context))
    unlinked = missing_gunw_links(dates, pairs)
    if not unlinked:
        return "gunw", f"auto: {no_parent}GUNW pairs link all {len(dates)} dates"
    context["gunw_network"] = (dates, pairs)
    context["gunw_periods"] = linked_periods(dates, pairs)
    return "split", f"auto: {no_parent}no GUNW pair links {len(unlinked)} of {len(dates)} dates, {unlinked[0]} … {unlinked[-1]}"


def _check_gunw_links(context: dict) -> None:
    """For --iono-method gunw: sets context["gunw_network"] and ["gunw_periods"] when the GUNW pairs at the ASF leave dates unlinked."""
    from minsar.utils.nisar_download import gunw_network, linked_periods, missing_gunw_links

    _, dates, pairs = gunw_network(*_nisar_search_args(context))
    if missing_gunw_links(dates, pairs):
        context["gunw_network"] = (dates, pairs)
        context["gunw_periods"] = linked_periods(dates, pairs)


def _missing_gunw_report(context: dict, shorten: bool) -> list[str]:
    """Lines on the missing GUNWs, the periods the others link, and the dates this run uses."""
    from datetime import datetime

    from minsar.utils.nisar_download import gunw_gaps

    dates, pairs = context["gunw_network"]
    periods = context["gunw_periods"]
    lines = [f"Missing GUNW: {context['project']}, track {context.get('track')} frame {context.get('frame') or 'auto'}, {len(dates)} GSLC dates {dates[0]}-{dates[-1]}", "No GUNW pair at the ASF connects:"]
    for first, second in gunw_gaps(dates, pairs):
        days = (datetime.strptime(second, "%Y%m%d") - datetime.strptime(first, "%Y%m%d")).days
        lines.append(f"  {first} - {second}  ({days} days)")
    if context.get("end_date_note"):
        lines.append(f"End date {context['end_date']} ({context['end_date_note']})")
    lines.append("Periods connected by GUNW pairs:" if periods else "Periods connected by GUNW pairs: none")
    lines += [f"  --start-date {first} --end-date {last}  ({n_dates} dates, {n_pairs} pairs)" for first, last, n_dates, n_pairs in periods]
    if shorten:
        first, last, n_dates, _ = periods[0]
        lines.append(f"USED: the longest period, {first}-{last} ({n_dates} of {len(dates)} dates)")
    elif periods:
        lines.append("USED: all dates, with the split-spectrum ionosphere and without mintpy, which needs the GUNWs")
    return lines


def _handle_missing_gunws(context: dict, work_dir: Path, needs_gunw: bool, dry_run: bool) -> bool:
    """Report the missing GUNWs on the screen and in MISSING_GUNW_FILE; when the run needs GUNWs use the longest connected period,
    in context and, as --start-date and --end-date do, in the template. True when the dates were shortened."""
    from minsar.utils.set_template_options import set_option

    periods = context["gunw_periods"]
    shorten = needs_gunw and bool(periods)
    lines = _missing_gunw_report(context, shorten)
    print("\n".join(["#" * 80, *lines, "#" * 80]))
    if not dry_run:
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / MISSING_GUNW_FILE).write_text("\n".join([f"Checked at the ASF: {time.strftime('%Y-%m-%d %H:%M')}", *lines]) + "\n")
        print(f"Written: {work_dir / MISSING_GUNW_FILE}")
    if not shorten:
        return False
    dates = context["gunw_network"][0]
    first, last = periods[0][:2]
    changed = {}
    if first != dates[0]:
        context["start_date"] = changed["asf.startDate"] = first
    if last != dates[-1]:
        context["end_date"] = changed["asf.endDate"] = last
    context["end_date_note"] = f"longest period connected by GUNW pairs, see {MISSING_GUNW_FILE}"
    template = Path(str(context.get("template") or ""))
    if template.is_file() and not dry_run:
        text = template.read_text()
        for key, value in changed.items():
            text = set_option(text, key, value)
        template.write_text(text)
        print(f"{template.name}: {', '.join(f'{key} = {value}' for key, value in changed.items())}")
    unused = [path.name for path in sorted((work_dir / "interferograms").glob("NISAR*.h5")) if any(not first <= date <= last for date in re.findall(r"_(\d{8})T", path.name))]
    if unused:
        print(f"WARNING: {len(unused)} GUNWs outside {first}-{last} in {work_dir / 'interferograms'}, which mintpy would still load: move them away")
    return True


def _nisar_frames(context: dict) -> list[int]:
    """Frame numbers of asf.frame (one or a comma list); empty when not set."""
    frame = str(context.get("frame") or "").strip()
    tokens = [token.strip() for token in frame.split(",") if token.strip()]
    if not all(token.isdigit() for token in tokens):
        raise ValueError(f"asf.frame must be a frame number or comma list of frame numbers in {context.get('template')}, got {frame!r}")
    return [int(token) for token in tokens]


def _extent_from_aoi(aoi: str) -> str:
    """Return disp_s1_process --extent value from S:N,W:E subset string."""
    from minsar.utils.generate_sweets_config import bbox_wsene

    west, south, east, north = bbox_wsene(aoi)
    return f"{west},{south} : {east},{north}"


def _stage_queue(name: str, profile: ResourceProfile, args: argparse.Namespace) -> str:
    """Queue for a stage from job_defaults queue_class and --queue / --long-queue."""
    return args.queue if profile.queue_class == "short" else args.long_queue


def _run_file_uses_raw_body(name: str, profile: ResourceProfile, run_command: str) -> bool:
    """True when the run file body is written verbatim (pixi script, task list, or existing bash script)."""
    if name == "disp_s1_process":
        return True
    if profile.execution_mode == "launcher-task-list":
        return True
    if name in PIXI_STAGES:
        return True
    return run_command.lstrip().startswith("#!")


def _resolve_disp_s1_frame_id(context: dict[str, object]) -> int:
    """OPERA DISP-S1 frame ID from CLI or largest-overlap frame for the AOI."""
    frame_raw = str(context.get("frame_id") or "").strip()
    if frame_raw:
        return int(frame_raw)
    from minsar.utils.generate_sweets_config import bbox_wsene

    module = runpy.run_path(str(_disp_module_path()))
    resolve_frame_id = module["resolve_frame_id"]
    aoi = str(context["aoi"])
    bbox = bbox_wsene(aoi)
    track_raw = str(context.get("track") or "")
    track = int(track_raw) if track_raw else None
    flight = str(context.get("flight_direction") or "") or None
    return resolve_frame_id(bbox, track=track, flight_direction=flight)


def _disp_s1_stride_window_flags(
    half_window: tuple[int, int] | None,
    strides: tuple[int, int] | None,
) -> str:
    """CLI flags for disp_s1_process half-window and output strides."""
    parts: list[str] = []
    if half_window is not None:
        parts.append(f" --half-window {half_window[0]} {half_window[1]}")
    if strides is not None:
        parts.append(f" --stride {strides[0]} {strides[1]}")
    return "".join(parts)


def _disp_s1_process_command(
    context: dict[str, object],
    *,
    ministack_size: int | None = None,
    cslc_dir: str = "data",
    work_subdir: str = DISP_S1_PRODUCE_DIR,
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    gslc_glob: str = "OPERA_L2_CSLC-S1_*.h5",
) -> str:
    """Shell command for tools/disp-s1/scripts/disp_s1_process.py (process stage only)."""
    frame_id = _resolve_disp_s1_frame_id(context)
    extent = _extent_from_aoi(str(context["aoi"]))
    ms = int(ministack_size) if ministack_size is not None else DEFAULT_DISP_S1_MINISTACK_SIZE
    args = (
        f" --cslc-dir {cslc_dir}"
        f" --work-dir {work_subdir}"
        f" --frame-id {frame_id}"
        f' --extent "{extent}"'
        f" --gslc-glob '{gslc_glob}'"
        f" --ministack-size {ms}"
        f" --buffer 500"
        f" --stages process"
        f"{_disp_s1_stride_window_flags(half_window, strides)}"
    )
    return (
        f"{DISP_S1_PROCESS_CMD}{args}"
    )


def _reformat_disp_command(
    context: dict[str, object],
    *,
    work_subdir: str = DISP_S1_PRODUCE_DIR,
    reference_method: str = DEFAULT_REFERENCE_METHOD,
) -> str:
    """Shell command to reformat disp_s1_process .nc outputs into one stack (same as disp workflow reformat)."""
    module = runpy.run_path(str(_disp_module_path()))
    format_reformat = module["format_disp_s1_reformat_command"]
    project = str(context["project"])
    return format_reformat(
        input_files=f"{work_subdir}/output_*/OPERA*.nc",
        output_name=f"{project}-stack.nc",
        reference_method=reference_method,
    )


def _disp_module_path() -> Path:
    minsar_home = Path(os.environ.get("MINSAR_HOME", Path(__file__).resolve().parents[4]))
    return minsar_home / "minsar/utils/generate_disp-s1_commands.py"


def _disp_stage_bodies(
    context: dict[str, object],
    work_dir: Path,
    *,
    reference_method: str = DEFAULT_REFERENCE_METHOD,
) -> dict[str, str]:
    """Resolve concrete DISP-S1 run-file bodies at generate time."""
    template = str(context["template"])
    if not template:
        raise ValueError("DISP workflow requires a MinSAR template")
    start_date = str(context["start_date"] or "") or None
    end_date = str(context["end_date"] or "") or None
    frame_raw = str(context["frame_id"] or "")
    frame_id = int(frame_raw) if frame_raw else None
    module_path = _disp_module_path()
    kwargs = {
        "start_date": start_date,
        "end_date": end_date,
        "frame_id": frame_id,
        "url_type": "HTTPS",
        "reference_method": reference_method,
    }

    def build_here() -> dict[str, str]:
        module = runpy.run_path(str(module_path))
        return module["build_stage_commands_from_template"](template, **kwargs)

    try:
        return build_here()
    except (ImportError, ModuleNotFoundError):
        pass
    except RuntimeError as exc:
        if "opera-utils" not in str(exc) and "disp extra" not in str(exc):
            raise

    out_json = work_dir / ".isce3_disp_stage_commands.json"
    code = (
        "import json,runpy,sys;"
        "from pathlib import Path;"
        "m=runpy.run_path(sys.argv[1]);"
        "stages=m['build_stage_commands_from_template'](sys.argv[2],start_date=sys.argv[3] or None,"
        "end_date=sys.argv[4] or None,frame_id=int(sys.argv[5]) if sys.argv[5] else None,url_type='HTTPS',"
        "reference_method=sys.argv[6] or 'HIGH_COHERENCE');"
        "Path(sys.argv[7]).write_text(json.dumps(stages))"
    )
    try:
        _run_in_sweets(
            work_dir,
            [
                "python",
                "-c",
                code,
                str(module_path),
                template,
                start_date or "",
                end_date or "",
                frame_raw,
                reference_method,
                str(out_json),
            ],
        )
        stages = json.loads(out_json.read_text(encoding="utf-8"))
    finally:
        out_json.unlink(missing_ok=True)
    return stages


def _disp_script(
    template: Path | None,
    start_date: str,
    end_date: str,
    frame_id: int | None,
    work_dir: Path,
    force: bool = False,
) -> Path:
    """Create or return the transparent combined DISP-S1 command source."""
    path = work_dir / "disp-s1_commands.bash"
    if path.exists() and not force:
        return path
    if template is None:
        raise ValueError("--template is required to create disp-s1_commands.bash")
    frame = str(frame_id or "")
    module_path = _disp_module_path()
    code = (
        "import runpy,sys;"
        "from pathlib import Path;"
        "m=runpy.run_path(sys.argv[1]);"
        "command,_=m['build_from_template'](sys.argv[2],start_date=sys.argv[3] or None,"
        "end_date=sys.argv[4] or None,frame_id=int(sys.argv[5]) if sys.argv[5] else None,url_type='HTTPS');"
        "Path(sys.argv[6]).write_text(command)"
    )
    _run_in_sweets(
        work_dir,
        [
            "python",
            "-c",
            code,
            str(module_path),
            str(template),
            start_date,
            end_date,
            frame,
            str(path),
        ],
    )
    _make_executable(path)
    return path


def _run_disp_action(
    action: str,
    work_dir: Path,
    template: Path | None,
    start_date: str,
    end_date: str,
    frame_id: int | None,
    delete: bool = False,
) -> None:
    force_script = action in {"download-disp", "reformat-disp"}
    lines = [
        line.strip()
        for line in _disp_script(template, start_date, end_date, frame_id, work_dir, force=force_script).read_text().splitlines()
        if line.strip() and not line.startswith("#") and not line.startswith("set ")
    ]
    if action == "download-disp":
        downloads = [line for line in lines if "disp-s1-download" in line]
        selected = [line for line in lines if line.startswith("mkdir ")] + downloads[:1]
    elif action == "check-disp":
        selected = [
            line
            for line in lines
            if "check_opera_download.py" in line and (("--delete" in line) == delete)
        ]
    elif action == "reformat-disp":
        for path in work_dir.glob("*stack.nc"):
            path.unlink()
        selected = [line for line in lines if "disp-s1-reformat" in line]
    else:
        raise ValueError(f"unknown DISP-S1 action {action!r}")
    if not selected:
        raise RuntimeError(f"no commands found for {action} in disp-s1_commands.bash")
    minsar_home = Path(os.environ.get("MINSAR_HOME", Path(__file__).resolve().parents[4]))
    checker = minsar_home / "minsar/utils/check_opera_download.py"
    selected = [line.replace("check_opera_download.py", f"python {_q(checker)}", 1) for line in selected]
    _run_in_sweets(work_dir, ["bash", "-c", "set -euo pipefail\n" + "\n".join(selected)])


def _run_sweets_check(action: str, work_dir: Path, delete: bool) -> int:
    """Run a SAFE or CSLC checker inside the SWEETS environment."""
    from minsar.utils.check_sweets_download import check_download

    kind = "safe" if action == "check-safe" else "cslc"
    return check_download(work_dir, delete, kind=kind)


def _execute_stage(
    action: str,
    workflow: str,
    template: Path | None,
    start_date: str,
    end_date: str,
    frame_id: int | None,
    delete: bool = False,
) -> int:
    work_dir = Path.cwd().resolve()
    if action in {"check-safe", "check-cslc"}:
        kind = "safe" if action == "check-safe" else "cslc"
        command = [
            "python",
            "-m",
            "minsar.utils.check_sweets_download",
            "--config",
            SWEETS_CONFIG,
            "--kind",
            kind,
        ]
        if delete:
            command.append("--delete")
        _run_in_sweets(work_dir, command)
        return 0
    if action in {"download-disp", "check-disp", "reformat-disp"}:
        _run_disp_action(action, work_dir, template, start_date, end_date, frame_id, delete=delete)
        return 0
    if action in {"download-safe", "download-cslc"}:
        if template is None:
            raise ValueError(f"--template is required for {action}")
        _configure_sweets(workflow, template, work_dir)
        _run_in_sweets(work_dir, ["python", "-m", "minsar.utils.sweets_download", "--config", SWEETS_CONFIG])
        return 0
    if action == "prepare-safe-runconfigs":
        _run_in_sweets(
            work_dir,
            ["python", "-m", "minsar.utils.prepare_compass_runconfigs", "--config", SWEETS_CONFIG],
        )
        return 0
    if action == "prepare-cslc-geometry":
        _run_in_sweets(
            work_dir,
            ["python", "-m", "minsar.utils.stitch_sweets_geometry", "--config", SWEETS_CONFIG],
        )
        return 0
    run_dir = _isce3_run_dir(work_dir)
    if action == "dolphin":
        dolphin_files = sorted(run_dir.glob("run_*_dolphin"))
        if not dolphin_files:
            raise RuntimeError(
                f"dolphin run file not found under {RUN_FILES_DIRNAME}/; "
                "run create_isce3_runfiles.py first"
            )
        subprocess.run(["bash", str(dolphin_files[-1])], cwd=work_dir, check=True)
        return 0
    if action in DOLPHIN_SPLIT_STAGES:
        stage_files = sorted(run_dir.glob(f"run_*_{action}"))
        if not stage_files:
            raise RuntimeError(
                f"{action} run file not found under {RUN_FILES_DIRNAME}/; "
                "run create_isce3_runfiles.py first"
            )
        subprocess.run(["bash", str(stage_files[-1])], cwd=work_dir, check=True)
        return 0
    if action in ("dolphin-2-he5", "dolphin_2_he5", "dolphin-2-hdfeos5", "dolphin_2_hdfeos5"):
        stage_files = sorted(run_dir.glob("run_*_dolphin_2_he5"))
        if not stage_files:
            stage_files = sorted(run_dir.glob("run_*_dolphin_2_hdfeos5"))
        if not stage_files:
            raise RuntimeError(
                f"dolphin_2_he5 run file not found under {RUN_FILES_DIRNAME}/; "
                "run create_isce3_runfiles.py first"
            )
        subprocess.run(["bash", str(stage_files[-1])], cwd=work_dir, check=True)
        return 0
    if action == "ingest-insarmaps":
        stage_files = sorted(run_dir.glob("run_*_ingest_insarmaps"))
        if not stage_files:
            raise RuntimeError(
                f"ingest_insarmaps run file not found under {RUN_FILES_DIRNAME}/; "
                "run create_isce3_runfiles.py first"
            )
        subprocess.run(["bash", str(stage_files[-1])], cwd=work_dir, check=True)
        return 0
    raise ValueError(f"unknown internal stage action {action!r}")


def main(iargs: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if iargs is None else iargs)
    internal = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    internal.add_argument("--execute-stage")
    internal.add_argument("--run-sweets-check")
    internal.add_argument("--workflow", choices=WORKFLOW_CHOICES)
    internal.add_argument("--template", type=Path)
    internal.add_argument("--start-date", default="")
    internal.add_argument("--end-date", default="")
    internal.add_argument("--frame-id", type=int)
    internal.add_argument("--delete", action="store_true")
    internal_args, _ = internal.parse_known_args(argv)
    if internal_args.run_sweets_check:
        return _run_sweets_check(internal_args.run_sweets_check, Path.cwd().resolve(), internal_args.delete)
    if internal_args.execute_stage:
        if not internal_args.workflow:
            raise ValueError("--execute-stage requires --workflow")
        return _execute_stage(
            internal_args.execute_stage,
            internal_args.workflow,
            internal_args.template,
            internal_args.start_date,
            internal_args.end_date,
            internal_args.frame_id,
            delete=internal_args.delete,
        )

    argv, dolphin_flags = _split_dolphin_config_flags(argv)
    argv = fix_argv_for_negative_bbox_sn_we(argv, **ARGV_FIX_KW, multiple_initial_positionals=True)
    args, extras = create_parser().parse_known_args(argv)
    extras = [*extras, *dolphin_flags]
    try:
        if args.print_project:
            parse_passthrough_pairs(extras)
            print(_resolve_project_name(args))
            return 0
        if any(token == "--preset" or token.startswith("--preset=") for token in (*argv, *extras)):
            raise ValueError("use --half-window-preset, not --preset")
        if any(token == "--window-preset" or token.startswith("--window-preset=") for token in (*argv, *extras)):
            raise ValueError("use --half-window-preset, not --window-preset")
        if any(token == "--copy-dolphin-inputs" or token.startswith("--copy-dolphin-inputs=") for token in (*argv, *extras)):
            raise ValueError("removed --copy-dolphin-inputs; inputs are always symlinked")
        if args.dostep and (args.step_start or args.step_end):
            raise ValueError("--dostep cannot be combined with --start or --end")
        half_window_cli = None
        if args.half_window is not None:
            half_window_cli = _parse_yx_pair(args.half_window, "--half-window")
        strides_cli = None
        if args.stride is not None:
            strides_cli = _parse_yx_pair(args.stride, "--stride")
        args.half_window_yx, args.strides_yx = resolve_half_window_strides(
            args.preset,
            half_window=half_window_cli,
            strides=strides_cli,
        )
        parse_passthrough_pairs(extras)
        passthrough = list(extras)
        if getattr(args, "ministack_size", None):
            passthrough = ["--phase-linking.ministack-size", str(args.ministack_size), *passthrough]
        platform = _resolve_platform(args)
        workflow = _workflow_name(args, platform)
        if platform == "NISAR":
            if args.dolphin_mode == "opera":
                raise ValueError("--dolphin-mode opera is for Sentinel-1")
            if _half_window_preset_in_argv(argv):
                raise ValueError("--half-window-preset is for Sentinel-1; use --half-window Y X or dolphin.halfWindow")
        single_run = workflow in DOLPHIN_WORKFLOWS and args.dolphin_mode != "opera"
        if getattr(args, "unwrap_method", None):
            args.unwrap_method = normalize_unwrap_method(args.unwrap_method)
            if not single_run:
                passthrough = ["--unwrap-options.unwrap-method", args.unwrap_method.upper(), *passthrough]
        if _dolphin_config_in_argv(argv):
            if args.dolphin_mode == "opera":
                raise ValueError("--dolphin-config applies only to --dolphin-mode single-run")
            if workflow == "disp":
                raise ValueError("--dolphin-config applies only to SAFE/CSLC single-run Dolphin")
        if workflow in DOLPHIN_WORKFLOWS and args.dolphin_mode != "opera":
            passthrough = single_run_science_passthrough(args.dolphin_config_preset, passthrough)
        extra_flags = passthrough_cli_flags(passthrough)
        if not args.queue:
            raise ValueError("No queue: set QUEUENAME or pass --queue")
        if args.run and args.dry_run:
            raise ValueError("--run cannot be combined with --dry-run")
        if args.sleep is not None and args.sleep < 0:
            raise ValueError("--sleep must be a non-negative integer")
        invocation_dir = Path.cwd().resolve()
        if args.dolphin_mode == "opera" and workflow == "disp":
            raise ValueError("--dolphin-mode opera cannot be used with --data-type disp-s1")
        if args.dolphin_mode == "opera" and args.no_dolphin_split:
            raise ValueError("--no-dolphin-split does not apply to --dolphin-mode opera")
        split_dolphin = _use_dolphin_split(workflow, args.no_dolphin_split)
        input_path = Path(args.input).expanduser()
        input_is_template = input_path.is_file()
        if not input_is_template and args.name:
            if args.dry_run:
                # Full project name for the plan (create_template is skipped on dry-run).
                args.name = _aoi_project_name(
                    args.name,
                    workflow,
                    args.input,
                    args.flight_dir,
                    args.track,
                    dolphin_mode=args.dolphin_mode,
                    dolphin_config=args.dolphin_config_preset,
                    platform=platform,
                )
            else:
                # create_template appends SenA/D##; keep data-type / config / Opera tokens here.
                args.name = _aoi_name_with_data_type(
                    args.name,
                    workflow,
                    dolphin_mode=args.dolphin_mode,
                    dolphin_config=args.dolphin_config_preset,
                )
        if input_is_template:
            context = _template_context(input_path.resolve(), args)
        elif args.dry_run:
            context = _aoi_context(args)
        else:
            context = _template_context(_create_template_from_aoi(args).resolve(), args)
            sys.stdout.flush()
            sys.stderr.flush()
        if single_run:
            # dolphin.unwrap.method and dolphin.strides apply unless given on the command line
            passed = dict(parse_passthrough_pairs(passthrough)).get("unwrap-options.unwrap-method")
            if passed:
                args.unwrap_method = normalize_unwrap_method(passed)
            else:
                args.unwrap_method = args.unwrap_method or context.get("unwrap_method") or DEFAULT_UNWRAP_METHOD
                passthrough = ["--unwrap-options.unwrap-method", args.unwrap_method.upper(), *passthrough]
                extra_flags = passthrough_cli_flags(passthrough)
            args.tropo_method = normalize_tropo_method(args.tropo_method or context.get("tropo_method") or "auto")
            args.tropo_missing = _tropo_missing(args.tropo_missing or context.get("tropo_missing"), args.tropo_method)
            if strides_cli is None and context.get("strides"):
                strides_cli = context["strides"]
                args.strides_yx = strides_cli
            if half_window_cli is None and context.get("half_window"):
                half_window_cli = context["half_window"]
                args.half_window_yx = half_window_cli
        if workflow == "gslc":
            args.iono_method = _normalize_choice(args.iono_method or context.get("iono_method"), IONO_METHODS, "ionospheric correction method")
            args.iono_note = None
            # split and no use no GUNW; with --stack the dates are those of PARENT
            if context.get("end_date_auto") and args.iono_method in ("auto", "gunw") and not args.stack:
                _resolve_auto_nisar_end_date(context, Path(os.environ["SCRATCHDIR"]).expanduser().resolve() / str(context["project"]))
            # neither --stride/--half-window nor the template: the resolution follows the AOI
            if strides_cli is None or half_window_cli is None:
                name, args.resolution_note = _resolve_auto_nisar_resolution(context)
                strides_cli = strides_cli or NISAR_RESOLUTION_PRESETS[name]["strides"]
                half_window_cli = half_window_cli or NISAR_RESOLUTION_PRESETS[name]["half_window"]
                args.strides_yx, args.half_window_yx = strides_cli, half_window_cli
            args.whole_frame = args.whole_frame or _whole_frame(context.get("whole_frame"))
            args.download_parallel = _download_parallel(args.download_parallel or context.get("download_parallel"))
        else:
            if args.iono_method and args.iono_method != "no":
                raise ValueError("--iono-method is for NISAR")
            if args.whole_frame:
                raise ValueError("--whole-frame is for NISAR")
            if args.download_parallel:
                raise ValueError("--parallel is for NISAR")
            args.iono_method = None
        scratch_dir = Path(os.environ["SCRATCHDIR"]).expanduser().resolve()
        work_dir = scratch_dir / str(context["project"])
        workflow = _apply_dataset_inference(
            args, workflow, argv, str(context["project"]), work_dir
        )
        if args.link_project_dir and not args.dry_run:
            work_dir.mkdir(parents=True, exist_ok=True)
            dolphin_link_dir = args.dolphin_dir or DEFAULT_DOLPHIN_DIR
            for dest in link_project_dir(work_dir, args.link_project_dir, dolphin_dir=dolphin_link_dir):
                print(f"Linked: {dest} -> {dest.resolve()}")
        split_dolphin = _use_dolphin_split(workflow, args.no_dolphin_split)
        selected = _resolve_selected_stages(args, workflow, split_dolphin)
        gslcs_link = work_dir / "gslcs"
        if not args.stack and gslcs_link.is_symlink():
            args.stack = gslcs_link.resolve().parent.name
            print(f"--stack {args.stack} from {gslcs_link}")
        if args.stack and workflow == "gslc":
            if isce3_steps.includes_download(selected, workflow):
                raise ValueError("--stack: the GSLCs come from PARENT; start at dolphin_wrapped or later")
            context["stack_dir"] = str(_check_nisar_stack_parent(scratch_dir / args.stack, context))
            args.whole_frame = True
        elif args.stack:
            if workflow != "safe" or args.dolphin_mode == "opera":
                raise ValueError("--stack is for --data-type safe with --dolphin-mode single-run, or NISAR")
            if isce3_steps.includes_download(selected, workflow):
                raise ValueError("--stack: the GSLCs come from PARENT; start at dolphin_wrapped or later")
            stack_dir = scratch_dir / args.stack
            context["stack_bursts"] = _check_stack_parent(stack_dir, context)
            if not args.dry_run:
                work_dir.mkdir(parents=True, exist_ok=True)
                for dest in link_stack(work_dir, stack_dir):
                    print(f"Linked: {dest} -> {dest.resolve()}")
        he5_config, he5_preset, he5_preset_naming = _resolve_he5_naming(work_dir, args, argv)
        args.dolphin_config_preset = he5_config
        args.preset = he5_preset
        args.preset_naming = he5_preset_naming
        if not _half_window_preset_in_argv(argv) and half_window_cli is None:
            args.half_window_yx, args.strides_yx = resolve_half_window_strides(
                he5_preset,
                half_window=half_window_cli,
                strides=strides_cli,
            )
        if workflow in DOLPHIN_WORKFLOWS and args.dolphin_mode != "opera" and not args.dolphin_dir:
            ministack_size = int(dict(parse_passthrough_pairs(passthrough)).get("phase-linking.ministack-size") or DOLPHIN_MINISTACK_SIZE)
            args.dolphin_dir = strides_window_dolphin_dir(workflow, args.strides_yx, args.half_window_yx, ministack_size)
        layer = "wrapped"
        dolphin_dir = DEFAULT_DOLPHIN_DIR
        yaml_name = "dolphin_config.yaml"
        embed_config = True
        if (
            isce3_steps.post_only_selection(selected, workflow, args.dolphin_mode)
            and not args.dolphin_dir
            and workflow in DOLPHIN_WORKFLOWS
            and args.dolphin_mode != "opera"
        ):
            sidecar_dir = read_run_slice_sidecar(work_dir).get("dolphin_dir")
            if sidecar_dir:
                args.dolphin_dir = sidecar_dir
        if workflow == "disp":
            if args.dolphin_dir:
                raise ValueError("--dolphin-dir does not apply to DISP-S1")
        elif workflow in DOLPHIN_WORKFLOWS and args.dolphin_mode == "opera":
            dolphin_dir = args.dolphin_dir or DISP_S1_PRODUCE_DIR
            yaml_name = config_yaml_name(dolphin_dir) if args.dolphin_dir else "dolphin_config.yaml"
            if isce3_steps.requires_on_disk_slc(selected, workflow) and not has_cslc_or_gslc(work_dir, workflow):
                raise ValueError(_missing_slc_message(workflow))
            data_ready = has_cslc_or_gslc(work_dir, workflow)
            embed_config = not (isce3_steps.needs_slc(selected) and data_ready)
        else:
            extra_pairs: list[tuple[str, str | None]] = []
            if args.preset and args.preset != DEFAULT_PRESET:
                extra_pairs.append(("preset", args.preset))
            dolphin_dir, _diffs, layer = resolve_dolphin_dir(
                explicit_dir=args.dolphin_dir,
                passthrough=passthrough,
                from_dir=args.from_dolphin_dir,
                work_dir=work_dir,
                extra_pairs=extra_pairs,
            )
            yaml_name = config_yaml_name(dolphin_dir)
            if DOLPHIN_DIR_STAGES & set(selected):
                _check_dolphin_dir_looks(work_dir, dolphin_dir, yaml_name, args.half_window_yx, args.strides_yx)
            # --stack: _check_stack_parent found the GSLCs (a dry run does not link them)
            if (
                isce3_steps.requires_on_disk_slc(selected, workflow)
                and not has_cslc_or_gslc(work_dir, workflow)
                and not args.stack
            ):
                raise ValueError(_missing_slc_message(workflow))
            data_ready = has_cslc_or_gslc(work_dir, workflow)
            embed_config = not (isce3_steps.needs_slc(selected) and data_ready)
            # the config describes the phase linking in DOLPHIN_DIR; only a phase-linking step may rewrite it
            if not (PHASE_LINKING_STAGES & set(selected)) and (work_dir / yaml_name).is_file():
                embed_config = True
        # after --stack and the dolphin directory: auto takes the parent's corrections for the dates of the time series
        if workflow == "gslc" and args.iono_method == "auto":
            ts_dir = work_dir / dolphin_dir / "timeseries"
            if ts_dir.is_dir() and not ({"dolphin", "dolphin_timeseries"} & set(selected)):
                context["timeseries_dir"] = str(ts_dir)
            args.iono_method, args.iono_note = _resolve_auto_iono_method(context)
        elif workflow == "gslc" and args.iono_method == "gunw" and not args.stack and isce3_steps.includes_download(selected, workflow):
            _check_gunw_links(context)
        needs_gunw = not args.stack and (args.iono_method == "gunw" or _mintpy_asked(args))
        if context.get("gunw_network") and (needs_gunw or isce3_steps.includes_download(selected, workflow)):
            if _handle_missing_gunws(context, work_dir, needs_gunw, args.dry_run):
                args.iono_method, args.iono_note = "gunw", "GUNW pairs link all dates of the period used"
        if workflow == "gslc" and (context.get("iono_exclude") or context.get("iono_repair")):
            if args.iono_method == "split":
                raise ValueError("dolphin.ionosphericDelay.excludeDate12 and repairDate12 are for ionosphere method gunw, this run uses split")
            if args.iono_method == "gunw":
                notes = [f"{what} {' '.join(context[key])}" for key, what in (("iono_exclude", "without the screens of"), ("iono_repair", "repaired screens of")) if context.get(key)]
                args.iono_note = "; ".join(filter(None, [args.iono_note, *notes]))
        config = args.config or Path(__file__).resolve().parents[3] / "defaults/job_defaults.cfg"
        _print_plan(
            workflow,
            platform,
            context,
            None,
            None,
            args.queue,
            args.long_queue,
            preset=args.preset,
            preset_naming=args.preset_naming,
            dolphin_dir=dolphin_dir,
            phase=args.phase,
            layer=layer,
            dolphin_mode=args.dolphin_mode,
            half_window=args.half_window_yx,
            strides=args.strides_yx,
            reference_method=args.reference_method,
            unwrap_method=getattr(args, "unwrap_method", None),
            dolphin_config=args.dolphin_config_preset if args.dolphin_mode != "opera" else None,
            tropo_method=getattr(args, "tropo_method", None),
            tropo_missing=getattr(args, "tropo_missing", None),
            iono_method=getattr(args, "iono_method", None),
            iono_note=getattr(args, "iono_note", None),
            resolution_note=getattr(args, "resolution_note", None),
            whole_frame=bool(getattr(args, "whole_frame", False)),
            download_parallel=getattr(args, "download_parallel", None),
            size_lines=_nisar_size_lines(context, args.strides_yx, work_dir, config) if workflow == "gslc" else None,
        )
        if args.dry_run:
            return 0
        profiles = _read_profiles(config)
        specs = _build_stage_specs(
            workflow, context, split_dolphin=split_dolphin, dolphin_mode=args.dolphin_mode
        )
        _log_command_line([invocation_dir, work_dir], Path(__file__).name, argv)
        work_dir.mkdir(parents=True, exist_ok=True)
        template_src = Path(str(context.get("template") or ""))
        if template_src.is_file():
            template_dest = work_dir / template_src.name
            if template_dest.resolve() != template_src.resolve():
                template_dest.write_text(template_src.read_text())
        os.chdir(work_dir)
        # A --stack child has no download step, but stitch_sweets_geometry.py reads its sweets_config.yaml.
        if isce3_steps.needs_sweets_config(selected, workflow) or (
            args.stack and isce3_steps.generation_needs_dolphin_science(selected)
        ):
            _write_sweets_config(workflow, context, work_dir)
        if workflow in DOLPHIN_WORKFLOWS and not isce3_steps.download_only_selection(selected, workflow):
            if (
                isce3_steps.generation_needs_dolphin_science(selected)
                and not (workflow in DOLPHIN_WORKFLOWS and args.dolphin_mode == "opera")
            ):
                stage_dolphin_inputs(
                    work_dir,
                    src_dir=args.from_dolphin_dir,
                    dst_dir=dolphin_dir,
                    layer=layer,
                )
            write_dolphin_dir_sidecar(work_dir, dolphin_dir)
            write_run_slice_sidecar(
                work_dir,
                dolphin_dir=dolphin_dir,
                layer=layer,
                phase=args.phase,
                yaml_name=yaml_name,
                dolphin_mode=args.dolphin_mode,
                data_type=workflow,
                dolphin_config=(
                    args.dolphin_config_preset if args.dolphin_mode == "single-run" else None
                ),
                half_window_preset=(
                    args.preset if args.dolphin_mode == "single-run" else None
                ),
                preset_naming=(
                    args.preset_naming if args.dolphin_mode == "single-run" else None
                ),
            )
        stages = _create_files(
            args,
            workflow,
            context,
            profiles,
            work_dir,
            dolphin_dir=dolphin_dir,
            yaml_name=yaml_name,
            extra_flags=extra_flags,
            embed_config=embed_config,
        )
        print(f"Wrote {len(stages)} run/job pairs under {RUN_FILES_DIRNAME}/")
        if args.run:
            if args.sleep:
                print(f"Sleeping {args.sleep} seconds before starting ...")
                time.sleep(args.sleep)
            return _run_isce3_workflow(work_dir, stages[-1].number)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
