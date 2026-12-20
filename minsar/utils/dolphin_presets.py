#!/usr/bin/env python3
"""Dolphin CSLC preset names and parameters (lightweight; no h5py)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

# Default half-window / stride (also CLI help defaults). --half-window-preset names half-window only.
DEFAULT_HALF_WINDOW: tuple[int, int] = (6, 12)
DEFAULT_STRIDES: tuple[int, int] = (3, 6)
DEFAULT_PRESET = "standard"

# dolphin.unwrap.method / --unwrap-method. Dolphin's own default is snaphu.
DEFAULT_UNWRAP_METHOD = "whirlwind"
UNWRAP_METHODS = ("whirlwind", "snaphu", "spurt", "icu", "phass")

# dolphin.troposphericDelay.method / --tropo-method
DEFAULT_TROPO_METHOD = "opera"
TROPO_METHODS = ("opera", "era5", "no")

# Single-run science presets (--dolphin-config). pydantic: no extra flags (Dolphin CLI defaults).
DEFAULT_DOLPHIN_CONFIG = "disp-s1"
DOLPHIN_CONFIG_CHOICES = ("disp-s1", "disp-s1-downloaded", "disp-s1-process", "pydantic")
DOLPHIN_CONFIG_HELP = (
    "single-run science preset: disp-s1 (legacy unwrap knobs), "
    "disp-s1-downloaded (OPERA L3 science; ministack 100, interp-sim 0.4; "
    "always_first for continuous run), "
    "disp-s1-process (local opera make_cfg), pydantic (Dolphin package defaults)"
)

# Legacy single-run unwrap/PS knobs (does not set ministack / compressed-SLC plan).
DISP_S1_SCIENCE = {
    "amp_dispersion_threshold": 0.2,
    "interpolation_cor_threshold": 0.3,
    "interpolation_similarity_threshold": 0.25,
    "max_radius": 71,
}

# OPERA L3 downloaded product algorithm_parameters (frame F38247 / dolphin 0.37.0 epoch).
# OPERA YAML uses last_per_ministack per historical batch (one ministack per product).
# Continuous single-run dolphin run needs always_first when ministack_size < n_slcs.
DISP_S1_DOWNLOADED_SCIENCE = {
    "amp_dispersion_threshold": 0.2,
    "interpolation_cor_threshold": 0.3,
    "interpolation_similarity_threshold": 0.4,
    "max_radius": 71,
    "ministack_size": 100,
    "max_num_compressed": 100,
    "compressed_slc_plan": "ALWAYS_FIRST",
    "output_reference_idx": 0,
}

# additions/disp-s1/disp_s1_process.make_cfg local opera produce.
DISP_S1_PROCESS_SCIENCE = {
    "amp_dispersion_threshold": 0.25,
    "interpolation_cor_threshold": 0.001,
    "interpolation_similarity_threshold": 0.4,
    "max_radius": 150,
}

# Dolphin PsOptions / PreprocessOptions defaults (disp-s1-env; no flags passed for pydantic).
PYDANTIC_SCIENCE = {
    "amp_dispersion_threshold": 0.25,
    "interpolation_cor_threshold": 0.25,
    "interpolation_similarity_threshold": 0.3,
    "max_radius": 51,
}

DOLPHIN_CONFIG_SCIENCE: dict[str, dict[str, float | int | str]] = {
    "disp-s1": DISP_S1_SCIENCE,
    "disp-s1-downloaded": DISP_S1_DOWNLOADED_SCIENCE,
    "disp-s1-process": DISP_S1_PROCESS_SCIENCE,
    "pydantic": PYDANTIC_SCIENCE,
}

# Named phase-linking half-windows (Y, X). Stride is --stride (default 3 6).
DOLPHIN_PRESETS: dict[str, tuple[int, int]] = {
    "standard": DEFAULT_HALF_WINDOW,
    "dry": (5, 11),
    "wet": (9, 18),
    "arctic": (9, 19),
}

DOLPHIN_PRESET_CHOICES = tuple(DOLPHIN_PRESETS)

# --resolution NAME for NISAR: strides and half-window, each (Y, X), in pixels of the 5 x 5 m posting of 40 MHz GSLCs
NISAR_GSLC_POSTING_M = 5.0
NISAR_RESOLUTION_PRESETS: dict[str, dict[str, tuple[int, int]]] = {
    "vvfine": {"strides": (1, 1), "half_window": (6, 6)},
    "vfine": {"strides": (3, 3), "half_window": (6, 6)},
    "fine": {"strides": (6, 6), "half_window": (12, 12)},
    "coarse": {"strides": (20, 20), "half_window": (12, 12)},
    "vcoarse": {"strides": (40, 40), "half_window": (12, 12)},
}


def pixel_and_window_m(strides: tuple[int, int] | None, half_window: tuple[int, int] | None, posting_yx: tuple[float, float]) -> str:
    """'pixel 100 m, window 405 m' (or 'Y x X m' when not square) for strides and half-window at a posting (Y, X) in m."""

    def size(cells: tuple[float, float]) -> str:
        y, x = cells[0] * posting_yx[0], cells[1] * posting_yx[1]
        return f"{y:g} m" if y == x else f"{y:g} x {x:g} m"

    parts = []
    if strides is not None:
        parts.append(f"pixel {size(strides)}")
    if half_window is not None:
        parts.append(f"window {size((2 * half_window[0] + 1, 2 * half_window[1] + 1))}")
    return ", ".join(parts)

DOLPHIN_PRESET_HELP = (
    "phase-linking half-window: standard 6x12, dry 5x11, wet 9x18, arctic 9x19 "
    f"(Default: {DEFAULT_PRESET})"
)

NO_PRESET_NAMING_HELP = (
    "Omit half-window from HE5 method-string "
    "(default: dolphin / dolphinDispS1Downloaded / dolphinDispS1Process / …; "
    "with naming on, append Dry/Wet/Arctic)"
)

# HE5 label for downloaded --data-type disp-s1 (project token DISPS1).
OPERA_DISP_METHOD_STRING = "dispS1"
# HE5 label for --data-type {safe,cslc} --dolphin-mode opera (local DISP-S1 produce).
MODE_OPERA_DISP_METHOD_STRING = "dolphinModeOpera"

# Shared camelCase tokens for --dolphin-config (project name + HE5). Empty = default disp-s1.
DOLPHIN_CONFIG_METHOD_TOKENS: dict[str, str] = {
    "disp-s1": "",
    "disp-s1-downloaded": "DispS1Downloaded",
    "disp-s1-process": "DispS1Process",
    "pydantic": "Pydantic",
}

METHOD_STRING_HELP = (
    "HE5 post_processing_method label (e.g. dolphin, dolphinDispS1Downloaded, "
    "dolphinDispS1Process, dolphinDry, dispS1, dolphinModeOpera); used in .he5 filename "
    "and metadata (default: dolphin, dispS1, or dolphinModeOpera by input kind)"
)


def normalize_dolphin_config(value: str) -> str:
    token = str(value).strip().lower().replace("_", "-")
    if token not in DOLPHIN_CONFIG_CHOICES:
        raise ValueError(
            f"invalid --dolphin-config {value!r}; use {', '.join(DOLPHIN_CONFIG_CHOICES)}"
        )
    return token


def dolphin_config_passthrough_tokens(preset: str) -> list[str]:
    """Return dolphin config CLI tokens for a single-run science preset (empty for pydantic)."""
    key = normalize_dolphin_config(preset)
    if key == "pydantic":
        return []
    values = DOLPHIN_CONFIG_SCIENCE[key]
    tokens = [
        "--ps-options.amp-dispersion-threshold",
        str(values["amp_dispersion_threshold"]),
        "--unwrap-options.preprocess-options.interpolation-cor-threshold",
        str(values["interpolation_cor_threshold"]),
        "--unwrap-options.preprocess-options.interpolation-similarity-threshold",
        str(values["interpolation_similarity_threshold"]),
        "--unwrap-options.preprocess-options.max-radius",
        str(values["max_radius"]),
    ]
    if "ministack_size" in values:
        tokens.extend(["--phase-linking.ministack-size", str(values["ministack_size"])])
    if "max_num_compressed" in values:
        tokens.extend(["--phase-linking.max-num-compressed", str(values["max_num_compressed"])])
    if "compressed_slc_plan" in values:
        # dolphin config CLI expects enum names (LAST_PER_MINISTACK), not YAML snake_case.
        plan = str(values["compressed_slc_plan"]).upper()
        tokens.extend(["--phase-linking.compressed-slc-plan", plan])
    if "output_reference_idx" in values:
        tokens.extend(["--phase-linking.output-reference-idx", str(values["output_reference_idx"])])
    return tokens


def single_run_science_passthrough(
    preset: str,
    user_tokens: list[str] | None = None,
) -> list[str]:
    """Preset science flags for single-run; explicit user --section.option flags override."""
    from minsar.utils.isce3_dolphin_experiment import parse_passthrough_pairs

    defaults = dolphin_config_passthrough_tokens(preset)
    merged: dict[str, str | None] = dict(parse_passthrough_pairs(defaults))
    for key, val in parse_passthrough_pairs(user_tokens or []):
        merged[key] = val
    out: list[str] = []
    for key, val in merged.items():
        flag = f"--{key}"
        if val is None:
            out.append(flag)
        else:
            out.extend([flag, *val.split()])
    return out


def normalize_dolphin_preset(value: str) -> str:
    token = str(value).strip().lower().replace("_", "-")
    if token == "auto":
        raise ValueError("removed --half-window-preset auto; use --half-window 7 14 --stride 1 1")
    if token == "disp-s1":
        raise ValueError("removed --half-window-preset disp-s1; use --half-window 8 16")
    if token not in DOLPHIN_PRESETS:
        raise ValueError(f"invalid --half-window-preset {value!r}; use {', '.join(DOLPHIN_PRESET_CHOICES)}")
    return token


def dolphin_config_name_token(dolphin_config: str | None = None) -> str:
    """Project-name / HE5 middle token for --dolphin-config (empty for default disp-s1)."""
    key = normalize_dolphin_config(dolphin_config or DEFAULT_DOLPHIN_CONFIG)
    return DOLPHIN_CONFIG_METHOD_TOKENS[key]


def dolphin_method_string(
    preset: str,
    dolphin_config: str | None = None,
    *,
    preset_naming: bool = True,
    unwrap_method: str | None = None,
) -> str:
    """HE5 post_processing_method for single-run Dolphin.

    Combines --dolphin-config and --half-window-preset: disp-s1 + standard → dolphin;
    disp-s1-downloaded → dolphinDispS1Downloaded; disp-s1-process → dolphinDispS1Process;
    wet → …Wet. preset_naming=False skips the half-window token only.
    A non-default unwrap method adds its name (dolphinSnaphu).
    """
    config_token = dolphin_config_name_token(dolphin_config)
    window_key = normalize_dolphin_preset(preset) if preset_naming else DEFAULT_PRESET
    window_token = "" if window_key == DEFAULT_PRESET else window_key.capitalize()
    unwrap_token = ""
    if unwrap_method and unwrap_method.lower() != DEFAULT_UNWRAP_METHOD:
        unwrap_token = normalize_unwrap_method(unwrap_method).capitalize()
    return "dolphin" + config_token + window_token + unwrap_token


def normalize_unwrap_method(value: str) -> str:
    """Lower-case unwrap method; auto is the default."""
    token = str(value).strip().strip("'\"").lower()
    if token in {"", "auto"}:
        return DEFAULT_UNWRAP_METHOD
    if token not in UNWRAP_METHODS:
        raise ValueError(f"unknown unwrap method {value!r} (choices: {', '.join(UNWRAP_METHODS)})")
    return token


def normalize_tropo_method(value: str) -> str:
    """Lower-case tropospheric correction method; auto is the default."""
    token = str(value).strip().strip("'\"").lower()
    if token in {"", "auto"}:
        return DEFAULT_TROPO_METHOD
    if token not in TROPO_METHODS:
        raise ValueError(f"unknown tropospheric correction method {value!r} (choices: {', '.join(TROPO_METHODS)})")
    return token


def parse_strides(value: object) -> tuple[int, int] | None:
    """(y, x) from a dolphin.strides value Y,X. None for auto."""
    token = str(value if value is not None else "").strip().strip("'\"")
    if token.lower() in {"", "auto"}:
        return None
    parts = token.replace(",", " ").split()
    if len(parts) != 2 or not all(part.isdigit() and int(part) >= 1 for part in parts):
        raise ValueError(f"dolphin.strides must be two positive integers Y,X, got {value!r}")
    return int(parts[0]), int(parts[1])


def normalize_method_string(value: str) -> str:
    """Validate HE5 method label (alphanumeric, e.g. dolphin or dolphinModeOpera)."""
    token = str(value).strip()
    if not token or not re.fullmatch(r"[A-Za-z0-9]+", token):
        raise ValueError(
            f"invalid method-string {value!r}; use alphanumeric labels like dolphin, dolphinDry, dolphinModeOpera"
        )
    return token


def half_window_yx_from_mapping(data: dict) -> tuple[int, int] | None:
    """Return (y, x) from phase_linking.half_window, or None."""
    pl = data.get("phase_linking")
    if not isinstance(pl, dict):
        return None
    hw = pl.get("half_window")
    if not isinstance(hw, dict):
        return None
    if "y" not in hw or "x" not in hw:
        return None
    return int(hw["y"]), int(hw["x"])


def strides_yx_from_mapping(data: dict) -> tuple[int, int] | None:
    """Return (y, x) from output_options.strides, or None."""
    out = data.get("output_options")
    if not isinstance(out, dict):
        return None
    strides = out.get("strides")
    if not isinstance(strides, dict):
        return None
    if "y" not in strides or "x" not in strides:
        return None
    return int(strides["y"]), int(strides["x"])


def resolve_half_window_strides(
    preset: str,
    *,
    half_window: tuple[int, int] | None = None,
    strides: tuple[int, int] | None = None,
    imported: dict | None = None,
) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Resolve effective (half_window_yx, strides_yx).

    Order: --half-window-preset half-window and default stride → imported YAML → explicit CLI.
    """
    key = normalize_dolphin_preset(preset)
    hw = DOLPHIN_PRESETS[key]
    st = DEFAULT_STRIDES
    if imported is not None:
        imp_hw = half_window_yx_from_mapping(imported)
        imp_st = strides_yx_from_mapping(imported)
        if imp_hw is not None:
            hw = imp_hw
        if imp_st is not None:
            st = imp_st
    if half_window is not None:
        hw = half_window
    if strides is not None:
        st = strides
    return hw, st


def dolphin_window_cli_flags(
    half_window: tuple[int, int] | None,
    strides: tuple[int, int] | None,
    *,
    run_interpolation: bool = True,
) -> str:
    """CLI flags for run_interpolation plus optional strides and half-window."""
    parts: list[str] = []
    if run_interpolation:
        parts.append("--unwrap-options.run-interpolation")
    if strides is not None:
        sy, sx = strides
        parts.append(f"--sy {sy} --sx {sx}")
    if half_window is not None:
        hwy, hwx = half_window
        parts.append(f"--hwy {hwy} --hwx {hwx}")
    return " ".join(parts)


_OPERA_BURST_TAG_RE = re.compile(r"T\d+-\d+-IW\d+", re.IGNORECASE)


def count_opera_cslc_bursts(data_dir: Path | str = "data") -> int:
    """Return distinct OPERA burst count under data/ (frame + IW, minimum 1)."""
    burst_tags: set[str] = set()
    root = Path(data_dir)
    for path in sorted(root.glob("OPERA_L2_CSLC-S1_*.h5")):
        match = _OPERA_BURST_TAG_RE.search(path.name)
        if match:
            burst_tags.add(match.group(0).upper())
    return max(1, len(burst_tags))


def dolphin_worker_counts(cpus_per_node: int, n_bursts_aoi: int) -> tuple[int, int, int]:
    """Return (n_parallel_bursts, threads_per_worker, n_parallel_jobs)."""
    cpus = max(1, int(cpus_per_node))
    n_bursts = max(1, int(n_bursts_aoi))
    # One burst or frame: dolphin phase-links blocks serially unless n_parallel_bursts > 1.
    n_parallel = max(1, cpus // 4) if n_bursts == 1 else max(1, min(n_bursts, cpus // 4))
    threads = max(1, cpus // n_parallel)
    n_unwrap = max(1, cpus // 4)
    return n_parallel, threads, n_unwrap


def dolphin_worker_cli_flags(cpus_per_node: int, n_bursts_aoi: int) -> str:
    """dolphin config CLI flags for burst/thread parallelism on one node."""
    n_parallel, threads, n_unwrap = dolphin_worker_counts(cpus_per_node, n_bursts_aoi)
    return (
        f"--n-parallel-bursts {n_parallel} "
        f"--worker-settings.threads-per-worker {threads} "
        f"--unwrap-options.n-parallel-jobs {n_unwrap}"
    )


PHASE_LINKING_BLOCK = 2048  # larger blocks re-read less halo of the gzip GSLCs
PHASE_LINKING_MIN_BLOCK = 256
PHASE_LINKING_MEMORY_FRACTION = 0.85
PHASE_LINKING_BLOCK_OVERHEAD_MB = 6000
# blocks are threads of one process and barely run in parallel: more at once is slower and costs memory
# (docs/dolphin_phase_linking_parallelism.md); 4 was fastest at strides 6, 1 at strides 1
PHASE_LINKING_MAX_BLOCKS = 4
PHASE_LINKING_MAX_BLOCKS_DENSE = 1
PHASE_LINKING_DENSE_STRIDE_PIXELS = 36  # strides y * x below this: one block at a time
DOLPHIN_MINISTACK_SIZE = 15
DOLPHIN_MAX_NUM_COMPRESSED = 10


def slcs_per_ministack(n_dates: int, ministack_size: int, max_num_compressed: int) -> int:
    """Largest number of SLCs one ministack phase-links: its real SLCs plus the compressed SLCs of the earlier ones."""
    if n_dates < 1:
        return ministack_size
    n_ministacks = -(-n_dates // ministack_size)
    return min(n_dates, ministack_size) + min(n_ministacks - 1, max_num_compressed)


def phase_linking_block_memory_mb(block: int, strides: tuple[int, int], half_window: tuple[int, int], n_slc: int) -> float:
    """Peak memory of one phase-linking block.

    dolphin's covariance (JAX vmap over dynamic_slice) holds the window of every output pixel of the block at once.
    Fitted to NISAR runs at 1024 and 2048 blocks (docs/memory_issues.md).
    """
    sy, sx = strides
    hy, hx = half_window
    output_pixels = -(-block // sy) * -(-block // sx)
    window_bytes = output_pixels * n_slc * (2 * hy + 1) * (2 * hx + 1) * 8
    return window_bytes / 1e6 + PHASE_LINKING_BLOCK_OVERHEAD_MB


def frame_phase_linking_workers(
    cpus_per_node: int, memory_mb: int, n_slc: int, strides: tuple[int, int], half_window: tuple[int, int]
) -> tuple[int, int, int, int]:
    """(n_parallel_bursts, threads_per_worker, n_parallel_jobs, block) for one frame on one node.

    Keeps 2048 blocks, a smaller block only when one 2048 block does not fit. Blocks at once: at most 4 (1 when
    strides y * x < 36), fewer when they do not fit in the node memory; the cores are shared among them.
    """
    cpus = max(1, int(cpus_per_node))
    budget_mb = memory_mb * PHASE_LINKING_MEMORY_FRACTION
    block = PHASE_LINKING_BLOCK
    while block > PHASE_LINKING_MIN_BLOCK and phase_linking_block_memory_mb(block, strides, half_window, n_slc) > budget_mb:
        block //= 2
    fit = int(budget_mb // phase_linking_block_memory_mb(block, strides, half_window, n_slc))
    most = PHASE_LINKING_MAX_BLOCKS_DENSE if strides[0] * strides[1] < PHASE_LINKING_DENSE_STRIDE_PIXELS else PHASE_LINKING_MAX_BLOCKS
    n_parallel = max(1, min(most, cpus // 4, fit))
    return n_parallel, max(1, cpus // n_parallel), max(1, cpus // 4), block


def frame_phase_linking_cli_flags(
    cpus_per_node: int, memory_mb: int, n_slc: int, strides: tuple[int, int], half_window: tuple[int, int]
) -> str:
    """dolphin config CLI flags for block size and block/thread parallelism of one frame on one node."""
    n_parallel, threads, n_unwrap, block = frame_phase_linking_workers(cpus_per_node, memory_mb, n_slc, strides, half_window)
    return (
        f"--n-parallel-bursts {n_parallel} "
        f"--worker-settings.threads-per-worker {threads} "
        f"--worker-settings.block-shape {block} {block} "
        f"--unwrap-options.n-parallel-jobs {n_unwrap}"
    )


EXAMPLE = """Examples:
  dolphin_presets.py --cpus 96
  dolphin_presets.py --count-bursts --data-dir data
  dolphin_presets.py --cpus 96 --memory-mb 1000000 --dates 30 --strides 1 1 --half-window 6 6
  dolphin_presets.py --cpus 48 --memory-mb 192000 --dates 30 --strides 6 6 --half-window 12 12 --ministack-size 20
"""


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Print dolphin config worker flags for one node. With --memory-mb (one NISAR frame) also the block size and the blocks at once (at most 4, 1 for strides y * x < 36, fewer if memory is short).",
        epilog=EXAMPLE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--count-bursts", action="store_true", help="print burst count from --data-dir")
    parser.add_argument("--data-dir", default="data", help="OPERA CSLC directory (default: data)")
    parser.add_argument("--cpus", type=int, help="node CPUs for worker CLI flags")
    parser.add_argument("--n-bursts", type=int, help="burst count (default: from --data-dir)")
    parser.add_argument("--memory-mb", type=int, help="node memory (MB): size blocks of one frame")
    parser.add_argument("--dates", type=int, default=0, help="SLC dates of the stack (default: 0, unknown)")
    parser.add_argument("--strides", type=int, nargs=2, metavar=("Y", "X"), default=DEFAULT_STRIDES, help="output strides (default: %(default)s)")
    parser.add_argument("--half-window", type=int, nargs=2, metavar=("Y", "X"), default=DEFAULT_HALF_WINDOW, help="phase-linking half-window (default: %(default)s)")
    parser.add_argument("--ministack-size", type=int, default=DOLPHIN_MINISTACK_SIZE, help="SLCs per ministack (default: %(default)s)")
    parser.add_argument("--max-num-compressed", type=int, default=DOLPHIN_MAX_NUM_COMPRESSED, help="compressed SLCs kept (default: %(default)s)")
    return parser


def main() -> int:
    parser = create_parser()
    args = parser.parse_args()
    if args.count_bursts:
        print(count_opera_cslc_bursts(args.data_dir))
        return 0
    if args.cpus is None:
        parser.error("--cpus is required unless --count-bursts is set")
    if args.memory_mb is not None:
        n_slc = slcs_per_ministack(args.dates, args.ministack_size, args.max_num_compressed)
        print(frame_phase_linking_cli_flags(args.cpus, args.memory_mb, n_slc, tuple(args.strides), tuple(args.half_window)))
        return 0
    n_bursts = args.n_bursts if args.n_bursts is not None else count_opera_cslc_bursts(args.data_dir)
    print(dolphin_worker_cli_flags(args.cpus, n_bursts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
