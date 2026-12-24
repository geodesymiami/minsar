#!/usr/bin/env python3
"""Apply per-dataset template options and plan run_minsar.bash commands."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import sys
from pathlib import Path


def _ensure_repo_on_path() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_ensure_repo_on_path()

from minsar.utils.process_utilities import parse_subset_lalo
from minsar.utils.set_template_options import FAMILIES, check_keys, family_of
from minsar.utils.template_exclude_dates import normalize_exclude_dates_arg

ALLOWED_PREFIXES = ("mintpy.", "miaplpy.", "minsar.", "topsStack.", "stripmapStack.", "alos2Stack.", "asf.", "ssaraopt.", "dolphin.")
# run_minsar passes this key to minsarApp as the AOI.
AOI_KEY = "minsar.aoi"
LAUNCHER_KEYS = frozenset({"defaults"})
# keys of an asc/desc pair section such as [CerroAzulSen] or [CerroAzul]; read by horzvert, never written into a template
HORZVERT_PREFIX = "horzvert."
REF_LALO_KEY = "horzvert.refLalo"
EXCLUDE_KEYS = frozenset({"minsar.excludeDates", "topsStack.excludeDates"})
# create_template rewrites these on every AOI run.
SKIP_SAVE_KEYS = frozenset(
    {
        "asf.relativeOrbit",
        "asf.startDate",
        "asf.endDate",
        "mintpy.plot",
    }
)
_STEM_RE = re.compile(r"^(?P<project>.+?)(?P<sensor>Sen)(?P<letter>[AD])T?(?P<orbit>\d+)$")
_ISCE3_STEM_RE = re.compile(r"^(?P<project>.+?)(?P<sensor>Sen|Nisar)(?P<letter>[AD])T?(?P<orbit>\d+)$")
_TEMPLATE_SUFFIX = ".template"
_ASSIGN_RE = re.compile(r"^(?P<key>[A-Za-z][\w.]*)\s*=\s*(?P<val>\S+)\s*$")
_HEADER_RE = re.compile(r"^\[([^\]]+)\]\s*(?P<rest>.*)$")

_EXAMPLES = """Examples:
  custom_template_options.py apply $TE/GalapagosSenA106.template
  custom_template_options.py plan GalapagosSenA106 --start-date 20260101
  custom_template_options.py plan GalapagosSenA106.template --start-date 20260101
  custom_template_options.py plan $TE/GalapagosSenA106 --start-date 20260101
  custom_template_options.py plan GalapagosSenA106.template CerroAzulSenA106 --start-date 20260101 --queue pvc
  custom_template_options.py plan GalapagosSenD128 AlcedoSenD128 CerroAzulSenD128 --end-date 20261120
  custom_template_options.py plan AlcedoSenD128 CerroAzulSenD128 --stack GalapagosSenD128
  custom_template_options.py ref-lalo CerroAzul
  custom_template_options.py horzvert-plan CerroAzulSenA106 CerroAzulSenD128 AlcedoSenA106 AlcedoSenD128 --dataset DS
"""


def resolve_custom_path() -> Path | None:
    """Return the user's custom file, or None when no path is configured."""
    env = os.environ.get("CUSTOM_TEMPLATE_OPTIONS", "").strip()
    if env:
        path = Path(env).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Custom options file not found: {path}")
        return path
    cfg = Path.home() / ".minsar" / "config.cfg"
    if not cfg.is_file():
        return None
    for lineno, raw in enumerate(cfg.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or not line.startswith("custom_template_options"):
            continue
        if "=" not in line:
            raise ValueError(f"{cfg}:{lineno}: custom_template_options needs a path")
        val = line.split("=", 1)[1].split("#", 1)[0].strip()
        path = Path(val).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Custom options file not found: {path}")
        return path
    return None


def parse_sections(text: str) -> dict[str, dict[str, str]]:
    """Parse [section] blocks. A header may carry one assignment on its line: [Name]  key = value.

    Comments and blank lines are ignored.
    """
    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        code = line.split("#", 1)[0].strip()
        header = _HEADER_RE.match(code)
        if header:
            name = header.group(1).strip()
            if name in sections:
                raise ValueError(f"duplicate section [{name}]")
            current = name
            sections[name] = {}
            code = header.group("rest").strip()
            if not code:
                continue
        if current is None:
            raise ValueError(f"line {lineno}: assignment before a [section]")
        if "=" not in code:
            raise ValueError(f"line {lineno}: expected key = value")
        key, val = code.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            raise ValueError(f"line {lineno}: empty key")
        parts = val.split()
        if len(parts) != 1:
            raise ValueError(f"line {lineno}: {key} value must be one token")
        val = parts[0]
        sections[current][key] = val
    return sections


def _is_pair_section(section: dict[str, str]) -> bool:
    return bool(section) and all(key.startswith(HORZVERT_PREFIX) for key in section)


# ISCE3 projects carry the data type before the orbit label (AlcedoSAFESenD128); [AlcedoSenD128] covers them too.
_ISCE3_TOKENS_RE = re.compile(r"(?:SAFE|CSLC|DISPS1|DISP)(?:DispS1Downloaded|DispS1Process|Pydantic)?(?:Opera)?(?=Sen[AD]T?\d+$)")


def select_section(sections: dict[str, dict[str, str]], stem: str) -> str | None:
    """Longest header contained in *stem*, pair sections (horzvert keys only) left out. Equal-length matches are an error."""
    stem = _ISCE3_TOKENS_RE.sub("", stem)
    matches = [name for name in sections if name in stem and not _is_pair_section(sections[name])]
    if not matches:
        return None
    matches.sort(key=len, reverse=True)
    if len(matches) >= 2 and len(matches[0]) == len(matches[1]):
        raise ValueError(
            f"two headers of length {len(matches[0])} match {stem}: {matches[0]}, {matches[1]}"
        )
    return matches[0]


def parse_template_assignments(text: str) -> dict[str, str]:
    """Last uncommented assignment wins. Order, spacing, and comments do not matter."""
    found: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _ASSIGN_RE.match(line.split("#", 1)[0].strip())
        if match:
            found[match.group("key")] = match.group("val")
    return found


def parse_dataset_name(stem: str, pattern: re.Pattern = _STEM_RE) -> tuple[str, str, str]:
    """Return (project, flight-dir, relative orbit) from a SenA/SenD or SenAT/SenDT stem (_ISCE3_STEM_RE: also NisarA/NisarD)."""
    match = pattern.match(stem)
    if not match:
        raise ValueError(f"{stem} has no orbit label such as SenA106")
    flight = "asc" if match.group("letter") == "A" else "desc"
    return match.group("project"), flight, match.group("orbit")


_ASSIGN_KEY_RE = re.compile(r"^\s*([A-Za-z][\w.]*)\s*=")
BEGIN = "##### Begin custom options"
END = "##### End custom options"


def _assignment(key: str, value: str) -> str:
    """Template line aligned like the default templates: the = in column 38."""
    return f"{key:<36} = {value}"


def _key_of(line: str) -> str:
    return line.split("=", 1)[0].strip()


def _custom_on_top(text: str, assignments: list[str]) -> str:
    """Put *assignments* between markers at the top and delete every active line of those keys below."""
    keys = {_key_of(line) for line in assignments}
    rest: list[str] = []
    for line in text.splitlines(keepends=True):
        match = None if line.lstrip().startswith("#") else _ASSIGN_KEY_RE.match(line)
        if (match and match.group(1) in keys) or line.strip() in (BEGIN, END):
            continue
        rest.append(line)
    body = "".join(rest).lstrip("\n")
    return "\n".join([BEGIN, *assignments, END]) + "\n" + body


def _template_lines(section: dict[str, str]) -> list[str]:
    lines: list[str] = []
    for key, val in section.items():
        # the AOI of the run is on the command line; create_template has written it
        if key in LAUNCHER_KEYS or key in EXCLUDE_KEYS or key == AOI_KEY or key.startswith(HORZVERT_PREFIX):
            continue
        if not key.startswith(ALLOWED_PREFIXES):
            raise ValueError(f"unsupported custom key {key}")
        lines.append(_assignment(key, val))
    check_keys([_key_of(line) for line in lines if family_of(line) in FAMILIES])
    return lines


def _exclude_csv(section: dict[str, str]) -> str:
    dates = {key: section[key] for key in EXCLUDE_KEYS if key in section}
    if not dates:
        return ""
    values = set(dates.values())
    if len(values) != 1:
        raise ValueError("minsar.excludeDates and topsStack.excludeDates differ")
    return next(iter(values))


def apply_to_template(template_path: Path, custom_path: Path | None = None) -> list[str]:
    """Write the matching custom section onto *template_path*. Return applied keys."""
    path = custom_path if custom_path is not None else resolve_custom_path()
    if path is None:
        return []
    sections = parse_sections(path.read_text(encoding="utf-8"))
    name = select_section(sections, template_path.stem)
    if name is None:
        return []
    section = sections[name]
    exclude_csv = normalize_exclude_dates_arg(_exclude_csv(section))
    lines = [_assignment(key, exclude_csv) for key in sorted(EXCLUDE_KEYS)] if exclude_csv else []
    lines += _template_lines(section)
    if not lines:
        return []
    text = template_path.read_text(encoding="utf-8")
    updated = _custom_on_top(text, lines)
    if updated != text:
        template_path.write_text(updated, encoding="utf-8")
    print(f"custom_template_options: [{name}]")
    for line in lines:
        print(f"custom_template_options: {line}")
    return lines


def _dataset_stem(tok: str, pattern: re.Pattern = _STEM_RE) -> str | None:
    """Stem from a dataset argument. A path and a trailing .template are optional."""
    name = Path(tok).name
    if name.endswith(_TEMPLATE_SUFFIX):
        name = name[: -len(_TEMPLATE_SUFFIX)]
    if pattern.match(name):
        return name
    return None


def _split_run_args(argv: list[str], pattern: re.Pattern = _STEM_RE) -> tuple[list[str], list[str]]:
    """Dataset names and the options, in order. Options apply to every dataset, wherever given.

    A token is a dataset name unless it is an option or follows --stack (its value is a dataset name too).
    """
    if "--" in argv:
        raise ValueError("-- is no longer used; options apply to every dataset")
    stems: list[str] = []
    options: list[str] = []
    for i, tok in enumerate(argv):
        stem = None if tok.startswith("-") or (i > 0 and argv[i - 1] == "--stack") else _dataset_stem(tok, pattern)
        if stem is None:
            options.append(tok)
        else:
            stems.append(stem)
    if not stems:
        raise ValueError("give at least one dataset name")
    return stems, options


def _without_stack(options: list[str]) -> tuple[list[str], str | None]:
    """Options without --stack PARENT, and the stem of PARENT."""
    kept: list[str] = []
    parent = None
    i = 0
    while i < len(options):
        if options[i] == "--stack":
            if i + 1 >= len(options):
                raise ValueError("--stack requires a value")
            parent = options[i + 1]
            i += 2
            continue
        kept.append(options[i])
        i += 1
    return kept, parent


def _without_sleep(flags: list[str]) -> tuple[list[str], str | None]:
    """Flags without --sleep SECS (or --sleep=SECS), and the last SECS given."""
    kept: list[str] = []
    seconds = None
    i = 0
    while i < len(flags):
        if flags[i] == "--sleep":
            if i + 1 >= len(flags):
                raise ValueError("--sleep requires a value")
            seconds = flags[i + 1]
            i += 2
            continue
        if flags[i].startswith("--sleep="):
            seconds = flags[i].split("=", 1)[1]
        else:
            kept.append(flags[i])
        i += 1
    return kept, seconds


def _covering_stack(stacks, flight: str, orbit: str, snwe) -> str | None:
    """Project of the first earlier dataset of the same orbit whose AOI contains *snwe*."""
    south, north, west, east = snwe
    for project, stack_flight, stack_orbit, (s_south, s_north, s_west, s_east) in stacks:
        if (stack_flight, stack_orbit) != (flight, orbit):
            continue
        if south >= s_south and north <= s_north and west >= s_west and east <= s_east:
            return project
    return None


# minsarApp takes the AOI of a template without minsar.aoi from these keys, in this order.
_TEMPLATE_AOI_KEYS = (AOI_KEY, "mintpy.subset.lalo", "miaplpy.subset.lalo")


def _template_aoi(template: Path) -> str:
    found = parse_template_assignments(template.read_text(encoding="utf-8"))
    for key in _TEMPLATE_AOI_KEYS:
        if found.get(key, "auto").lower() not in ("auto", "none", "no"):
            return found[key]
    raise ValueError(f"{template} has none of {', '.join(_TEMPLATE_AOI_KEYS)}")


def _plan_datasets(argv: list[str], pattern: re.Pattern = _STEM_RE) -> tuple[list[dict], list[str], list[str]]:
    """Datasets of a run command, the options for every dataset, and the --sleep flags of the first one.

    Each dataset: stem, project, flight, orbit, aoi, template, and stack: the --stack PARENT value as given,
    or the stem of the earlier dataset of the same orbit whose AOI contains this one (None: own stack).
    A dataset without a custom section uses $TE/<stem>.template (template: its path, else None).
    NISAR datasets get a stack only from --stack: the parent must have whole-frame GSLCs.
    """
    _, sections = _custom_sections()
    stems, options = _split_run_args(argv, pattern)
    options, seconds = _without_sleep(options)
    sleep = ["--sleep", seconds] if seconds is not None else []
    options, stack_parent = _without_stack(options)
    parent_stem = _dataset_stem(stack_parent, pattern) if stack_parent else None
    datasets: list[dict] = []
    stacks: list[tuple[str, str, str, tuple[float, float, float, float]]] = []
    for stem in stems:
        project, flight, orbit = parse_dataset_name(stem, pattern)
        nisar = pattern.match(stem).group("sensor") == "Nisar"
        name = select_section(sections, stem)
        template = None
        if name is not None:
            aoi = sections[name].get(AOI_KEY, "")
            if not aoi:
                raise ValueError(f"[{name}] has no {AOI_KEY}")
            aoi_label = f"[{name}] {AOI_KEY}"
        elif (te_template := Path(os.environ.get("TE", "")) / f"{stem}{_TEMPLATE_SUFFIX}").is_file():
            template = str(te_template)
            aoi = "" if nisar else _template_aoi(te_template)
            aoi_label = template
        else:
            raise ValueError(f"no custom section is contained in {stem} and there is no $TE/{stem}{_TEMPLATE_SUFFIX}")
        if stack_parent and stem != parent_stem:
            stack = stack_parent
        elif nisar:
            stack = None
        else:
            snwe = parse_subset_lalo(aoi, aoi_label)
            stack = _covering_stack(stacks, flight, orbit, snwe)
            if stack is None:
                letter = "A" if flight == "asc" else "D"
                stacks.append((f"{project}Sen{letter}{orbit}", flight, orbit, snwe))
        datasets.append({"stem": stem, "project": project, "flight": flight, "orbit": orbit, "nisar": nisar, "aoi": aoi, "template": template, "stack": stack})
    return datasets, options, sleep


def plan_commands(argv: list[str]) -> list[str]:
    """Shell-quoted minsarApp commands. Every option goes to every command, except:

    --sleep SECS goes only to the first command.
    --stack PARENT goes to every dataset but PARENT. Without it, a dataset whose AOI lies inside the
    AOI of an earlier dataset of the same orbit gets --stack for that dataset (MiaplPy on its stack,
    no own download or ISCE run).
    """
    datasets, options, sleep = _plan_datasets(argv)
    commands: list[str] = []
    for dataset in datasets:
        if dataset["template"]:
            cmd = ["minsarApp.bash", dataset["template"]]
        else:
            cmd = ["minsarApp.bash", dataset["aoi"], dataset["project"], "--flight-dir", dataset["flight"], "--asf.relativeOrbit", dataset["orbit"]]
        if dataset["stack"]:
            cmd.extend(["--stack", dataset["stack"]])
        cmd.extend(options)
        if not commands:
            cmd.extend(sleep)
        commands.append(shlex.join(cmd))
    return commands


_ISCE3_DATA_TYPE_TOKENS = {"safe": "SAFE", "cslc": "CSLC", "disp-s1": "DISPS1"}
_ISCE3_NAME_TOKEN_RE = re.compile(r"SAFE|CSLC|DISP")


def isce3_project_name(stem: str, options: list[str]) -> str:
    """Project directory minsarIsce3App.bash uses for a dataset stem: NAME<SAFE|CSLC|DISPS1>Sen{A,D}NNN or NAMENisar{A,D}NNN."""
    if not _STEM_RE.match(stem):
        return stem
    project, flight, orbit = parse_dataset_name(stem)
    token = ""
    if not _ISCE3_NAME_TOKEN_RE.search(project):
        data_type = options[options.index("--data-type") + 1] if "--data-type" in options[:-1] else "safe"
        token = _ISCE3_DATA_TYPE_TOKENS.get(data_type, "SAFE")
    letter = "A" if flight == "asc" else "D"
    return f"{project}{token}Sen{letter}{orbit}"


def plan_isce3(argv: list[str]) -> list[dict]:
    """minsarIsce3App.bash commands for run_minsarIsce3.py: stem, project (expected directory), parent, command.

    Options go to every command. --stack as in plan_commands; the parent is given as its ISCE3 project.
    --sleep is left to the caller.
    """
    datasets, options, _ = _plan_datasets(argv, _ISCE3_STEM_RE)
    # a template run keeps the template name as its project
    from_template = {dataset["stem"].replace("SenAT", "SenA").replace("SenDT", "SenD"): dataset["stem"] for dataset in datasets if dataset["template"]}
    plans: list[dict] = []
    for dataset in datasets:
        if dataset["template"]:
            cmd = ["minsarIsce3App.bash", dataset["template"]]
            project = dataset["stem"]
        else:
            cmd = ["minsarIsce3App.bash", dataset["aoi"], dataset["project"], "--flight-dir", dataset["flight"], "--asf.relativeOrbit", dataset["orbit"]]
            if dataset["nisar"]:
                cmd += ["--platform", "NISAR"]
            project = isce3_project_name(dataset["stem"], options)
        parent = None
        if dataset["stack"]:
            parent_stem = _dataset_stem(dataset["stack"], _ISCE3_STEM_RE)
            parent = from_template.get(parent_stem) or (isce3_project_name(parent_stem, options) if parent_stem else dataset["stack"])
            cmd.extend(["--stack", parent])
        cmd.extend(options)
        plans.append({"stem": dataset["stem"], "project": project, "parent": parent, "command": cmd})
    return plans


def _custom_sections() -> tuple[Path, dict[str, dict[str, str]]]:
    custom = resolve_custom_path()
    if custom is None:
        raise FileNotFoundError(
            "Set CUSTOM_TEMPLATE_OPTIONS or custom_template_options in $HOME/.minsar/config.cfg"
        )
    return custom, parse_sections(custom.read_text(encoding="utf-8"))


def pair_ref_lalo(project: str) -> tuple[str, str]:
    """(LAT, LON) from horzvert.refLalo of the longest section contained in <project>Sen.

    For qCerroAzul: [CerroAzulSen] (Sentinel-1), else [CerroAzul] (any sensor).
    """
    custom, sections = _custom_sections()
    pair = f"{project}Sen"
    candidates = sorted((name for name in sections if name in pair and REF_LALO_KEY in sections[name]), key=len, reverse=True)
    if not candidates:
        raise ValueError(f"no {REF_LALO_KEY} for {pair} or {project} in {custom}")
    name = candidates[0]
    value = sections[name][REF_LALO_KEY]
    parts = [part.strip() for part in value.split(",")]
    if len(parts) != 2:
        raise ValueError(f"[{name}] {REF_LALO_KEY} must be LAT,LON: {value}")
    for part in parts:
        float(part)
    return parts[0], parts[1]


def horzvert_pairs(stems: list[str]) -> list[tuple[str, str, str]]:
    """(project, asc stem, desc stem) for each project, in the order of the first name of each project."""
    by_project: dict[str, dict[str, str]] = {}
    for stem in stems:
        project, flight, _ = parse_dataset_name(stem)
        directions = by_project.setdefault(project, {})
        if flight in directions:
            raise ValueError(f"two {flight} datasets of {project}: {directions[flight]}, {stem}")
        directions[flight] = stem
    pairs = []
    for project, directions in by_project.items():
        missing = {"asc", "desc"} - set(directions)
        if missing:
            raise ValueError(f"{next(iter(directions.values()))} has no {missing.pop()} dataset of {project}")
        pairs.append((project, directions["asc"], directions["desc"]))
    return pairs


def horzvert_commands(argv: list[str]) -> list[str]:
    """Shell-quoted horzvert_timeseries.bash commands, one per asc/desc pair."""
    stems, options = _split_run_args(argv)
    commands = []
    for project, asc, desc in horzvert_pairs(stems):
        lat, lon = pair_ref_lalo(project)
        commands.append(shlex.join(["horzvert_timeseries.bash", asc, desc, "--ref-lalo", lat, lon, "--submit", *options]))
    return commands


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="custom_template_options.py",
        description=(
            "Apply a matching section from the user's custom file, or print minsarApp commands. "
            "The file is CUSTOM_TEMPLATE_OPTIONS, or custom_template_options in $HOME/.minsar/config.cfg. "
            "A section applies when its header is contained in the template stem. The longest header wins."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_EXAMPLES,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    apply_p = sub.add_parser("apply", help="write the matching section onto TEMPLATE", epilog=_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    apply_p.add_argument("template", type=Path, help="template to update")
    plan_p = sub.add_parser("plan", help="print one minsarApp command per dataset", epilog=_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    plan_p.add_argument("datasets", nargs=argparse.REMAINDER, help="STEM[.template] ... [options for every dataset]")
    ref_p = sub.add_parser("ref-lalo", help="print LAT LON of horzvert.refLalo of the [<PROJECT>Sen] section, else [<PROJECT>]", epilog=_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    ref_p.add_argument("project", help="project name without SenA/SenD, e.g. CerroAzul")
    hv_p = sub.add_parser("horzvert-plan", help="print one horzvert_timeseries.bash command per asc/desc pair", epilog=_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    hv_p.add_argument("datasets", nargs=argparse.REMAINDER, help="STEM[.template] ... [horzvert options for every pair]")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.cmd == "apply":
            apply_to_template(args.template)
            return 0
        if args.cmd == "ref-lalo":
            print(" ".join(pair_ref_lalo(args.project)))
            return 0
        datasets = list(args.datasets)
        if datasets[:1] == ["--"]:
            datasets = datasets[1:]
        planner = plan_commands if args.cmd == "plan" else horzvert_commands
        for line in planner(datasets):
            print(line)
        return 0
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
