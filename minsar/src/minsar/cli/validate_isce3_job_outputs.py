#!/usr/bin/env python3
"""Validate expected outputs for ISCE3 SLURM job files."""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from pathlib import Path

from minsar.utils.isce3_dolphin_experiment import read_dolphin_dir_sidecar, read_run_slice_sidecar

DEFAULT_VALIDATION_FILE = Path(__file__).resolve().parents[3] / "defaults/isce3_validation.json"
_JOB_STEM_RE = re.compile(r"^run_(\d{2})_(.+)$")
_UNNUMBERED_JOB_STEMS = {
    "run_disp_s1_process": "disp_s1_process",
    "run_reformat_disp": "reformat_disp",
}
# SAFE/CSLC opera / DISP stack HE5+ingest live in the project root (not dolphin/timeseries/).
_OPERA_DISP_PATTERN_STEPS = ("dolphin_2_he5", "ingest_insarmaps")
# Matches create_isce3_runfiles.RUN_ONLY_STAGES: no output patterns to check.
_NON_VALIDATED_STEPS = frozenset({"upload"})


def create_parser() -> argparse.ArgumentParser:
    epilog = """Examples:
 validate_isce3_job_outputs.py run_files_isce3/run_02_dolphin_wrapped.job
 validate_isce3_job_outputs.py run_files_isce3/run_01_download_cslc.job
 validate_isce3_job_outputs.py --step dolphin
 validate_isce3_job_outputs.py --data-type disp --step 2
 validate_isce3_job_outputs.py --json validation_report.json"""
    parser = argparse.ArgumentParser(
        description="Validate generated ISCE3 step outputs for one or more SLURM job files.",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("job_files", nargs="*", help="SLURM job file(s), e.g. run_files_isce3/run_NN_stage.job")
    parser.add_argument("--data-type", choices=("safe", "cslc", "disp", "gslc"), help="workflow type; inferred from job files by default")
    parser.add_argument("--step", action="append", help="step name or number to check; may be repeated")
    parser.add_argument("--json", dest="json_output", type=Path, help="write a machine-readable report")
    parser.add_argument("--allow-empty", action="store_true", help="return success when outputs are missing")
    return parser


def _canonical_step_name(rest: str) -> str:
    if re.fullmatch(r".+_\d+$", rest):
        return re.sub(r"_\d+$", "", rest)
    return rest


def _parse_job_path(job_path: Path) -> tuple[int, str, str]:
    stem = job_path.stem if job_path.suffix == ".job" else job_path.name
    sidecar_name = _UNNUMBERED_JOB_STEMS.get(stem)
    if sidecar_name is not None:
        return 0, sidecar_name, stem
    match = _JOB_STEM_RE.match(stem)
    if not match:
        raise ValueError(f"invalid job filename: {job_path}")
    number = int(match.group(1))
    rest = match.group(2)
    return number, _canonical_step_name(rest), stem


def _resolve_job_path(work_dir: Path, job_file: str | Path) -> Path:
    path = Path(job_file).expanduser()
    if not path.is_absolute():
        path = work_dir / path
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"job file not found: {path}")
    return path


def _discover_steps(work_dir: Path) -> list[dict[str, object]]:
    """Discover ordered workflow steps from generated job filenames."""
    steps_by_number: dict[int, dict[str, object]] = {}
    run_dir = work_dir / "run_files_isce3"
    for job_file in sorted(run_dir.glob("run_[0-9][0-9]_*.job")):
        number, name, stem = _parse_job_path(job_file)
        if number not in steps_by_number:
            steps_by_number[number] = {"number": number, "name": name, "run_file": stem}
    steps = list(steps_by_number.values())
    for stem, name in _UNNUMBERED_JOB_STEMS.items():
        job_file = run_dir / f"{stem}.job"
        if job_file.is_file() and not any(str(step["name"]) == name for step in steps):
            steps.append({"number": 0, "name": name, "run_file": stem})
    if not steps:
        raise ValueError(f"no ISCE3 job files found in {run_dir}")
    return steps


def _validated_step_names(steps: list[dict[str, object]], workflows: dict[str, object]) -> set[str]:
    """Step names that participate in workflow inference (exclude run-only stages like upload)."""
    all_rules: set[str] = set()
    for rules in workflows.values():
        if isinstance(rules, dict):
            all_rules.update(rules)
    discovered = {str(step["name"]) for step in steps}
    return (discovered - _NON_VALIDATED_STEPS) & all_rules


def _infer_data_type_from_project(work_dir: Path) -> str | None:
    """Resolve safe/cslc/disp from the project directory name."""
    from minsar.src.minsar.cli.create_isce3_runfiles import infer_dataset_from_name

    workflow, _mode, _cfg = infer_dataset_from_name(work_dir.name)
    return workflow


def _pick_workflow(
    work_dir: Path,
    candidates: list[str],
    explicit: str | None,
) -> str:
    """Choose one workflow when job files alone are ambiguous (e.g. --start dolphin)."""
    if not candidates:
        raise ValueError("could not infer one workflow from the generated job files; use --data-type")
    if explicit:
        if explicit not in candidates and candidates:
            raise ValueError(f"--data-type {explicit} does not match generated job files")
        return explicit
    sidecar_type = read_run_slice_sidecar(work_dir).get("data_type")
    if sidecar_type in candidates:
        return sidecar_type
    inferred = _infer_data_type_from_project(work_dir)
    if inferred in candidates:
        return inferred
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError("could not infer one workflow from the generated job files; use --data-type")


def _workflow_rules(
    config: dict[str, object],
    steps: list[dict[str, object]],
    data_type: str | None,
    work_dir: Path,
) -> tuple[str, dict[str, list[str]]]:
    workflows = config.get("workflows")
    if not isinstance(workflows, dict):
        raise ValueError("validation defaults are missing workflows")
    step_names = _validated_step_names(steps, workflows)
    if not step_names:
        raise ValueError("no validated steps found in generated job files")
    if data_type:
        candidates = [data_type]
    else:
        candidates = [
            name
            for name, rules in workflows.items()
            if isinstance(rules, dict) and step_names.issubset(set(rules))
        ]
    workflow = _pick_workflow(work_dir, candidates, data_type)
    rules = workflows.get(workflow)
    if not isinstance(rules, dict):
        raise ValueError(f"validation defaults contain no {workflow} workflow")
    missing = sorted(step_names - set(rules))
    if missing:
        raise ValueError(f"{workflow} validation defaults contain no rules for: {', '.join(missing)}")
    return workflow, rules


def _selected(step: dict[str, object], values: list[str] | None) -> bool:
    if not values:
        return True
    return any(value in {str(step["name"]), str(step["number"]), str(step["run_file"])} for value in values)


def _read_dolphin_mode(work_dir: Path) -> str:
    mode = read_run_slice_sidecar(work_dir).get("dolphin_mode", "single-run").strip().lower()
    return mode if mode in {"single-run", "opera"} else "single-run"


def _effective_rules(
    workflow: str,
    rules: dict[str, list[str]],
    workflows: dict[str, object],
    dolphin_mode: str,
) -> dict[str, list[str]]:
    """Use DISP project-root HE5/ingest patterns for SAFE/CSLC opera stack steps."""
    if workflow not in {"cslc", "safe"} or dolphin_mode != "opera":
        return rules
    disp_rules = workflows.get("disp")
    if not isinstance(disp_rules, dict):
        return rules
    out = dict(rules)
    for step in _OPERA_DISP_PATTERN_STEPS:
        patterns = disp_rules.get(step)
        if isinstance(patterns, list) and step in out:
            out[step] = list(patterns)
    return out


def _validate_step(
    step: dict[str, object],
    rules: dict[str, list[str]],
    work_dir: Path,
    dolphin_dir: str = "dolphin",
) -> dict[str, object]:
    checks = []
    for pattern in rules[str(step["name"])]:
        resolved = str(pattern).replace("{DIR}", dolphin_dir)
        absolute_pattern = str(work_dir / resolved)
        matches = sorted(glob.glob(absolute_pattern, recursive=True))
        checks.append({"pattern": resolved, "matches": matches, "ok": bool(matches)})
    ok = all(check["ok"] for check in checks)
    marker = "OK" if ok else "MISSING"
    print(f"[{marker:7}] {step['number']:02d} {step['name']}")
    for check in checks:
        print(f"          {check['pattern']}: {len(check['matches'])}")
    return {"number": step["number"], "name": step["name"], "ok": ok, "checks": checks}


def main(iargs: list[str] | None = None) -> int:
    args = create_parser().parse_args(iargs)
    try:
        work_dir = Path.cwd().resolve()
        config = json.loads(DEFAULT_VALIDATION_FILE.read_text())
        if config.get("schema_version") != 1:
            raise ValueError("unsupported validation schema")
        steps = _discover_steps(work_dir)
        workflows = config["workflows"]
        if not isinstance(workflows, dict):
            raise ValueError("validation defaults are missing workflows")
        workflow, rules = _workflow_rules(config, steps, args.data_type, work_dir)
        dolphin_dir = read_dolphin_dir_sidecar(work_dir)
        dolphin_mode = _read_dolphin_mode(work_dir)
        rules = _effective_rules(workflow, rules, workflows, dolphin_mode)

        step_filters: list[str] | None = list(args.step) if args.step else None
        if args.job_files:
            step_filters = []
            for job_file in args.job_files:
                job_path = _resolve_job_path(work_dir, job_file)
                number, name, stem = _parse_job_path(job_path)
                # Unnumbered sidecars all use number 0; filtering by "0" would select every
                # sidecar (e.g. run_disp_s1_process.job would also check reformat_disp).
                if stem in _UNNUMBERED_JOB_STEMS:
                    step_filters.extend([name, stem])
                else:
                    step_filters.extend([name, str(number), stem])

        results: list[dict[str, object]] = []
        for step in steps:
            if not _selected(step, step_filters):
                continue
            if str(step["name"]) not in rules:
                continue
            results.append(_validate_step(step, rules, work_dir, dolphin_dir=dolphin_dir))

        if step_filters and not results:
            selected = [step for step in steps if _selected(step, step_filters)]
            if not selected or any(str(step["name"]) in rules for step in selected):
                raise ValueError("none of the requested steps exist")
        report = {
            "data_type": workflow,
            "dolphin_mode": dolphin_mode,
            "work_dir": str(work_dir),
            "ok": all(item["ok"] for item in results),
            "steps": results,
        }
        if args.json_output:
            args.json_output.write_text(json.dumps(report, indent=2) + "\n")
        return 0 if report["ok"] or args.allow_empty else 1
    except (json.JSONDecodeError, KeyError, OSError, TypeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
