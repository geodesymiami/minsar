#!/usr/bin/env python3
"""Apply per-dataset template options and plan run_minsar.bash commands."""

from __future__ import annotations

import argparse
import contextlib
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
# run_minsar.bash and run_minsarIsce3.py pass this key to the app as --stack.
STACK_KEY = "minsar.stack"
LAUNCHER_KEYS = frozenset({"defaults", STACK_KEY})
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
_ANY_STEM_RE = re.compile(r"^(?P<project>.+?)(?P<sensor>Sen|Alos2|Nisar|Csk|Tsx)(?P<letter>[AD])T?(?P<orbit>\d+)$")
_ISCE3_STEM_RE = re.compile(r"^(?P<project>.+?)(?P<sensor>Sen|Nisar)(?P<letter>[AD])T?(?P<orbit>\d+)$")
_TEMPLATE_SUFFIX = ".template"
_ASSIGN_RE = re.compile(r"^(?P<key>[A-Za-z][\w.]*)\s*=\s*(?P<val>\S+)\s*$")
_HEADER_RE = re.compile(r"^\[([^\]]+)\]\s*(?P<rest>.*)$")

_EXAMPLES = """Examples:
  custom_template_options.py apply $TE/GalapagosSenA106.template
  custom_template_options.py plan GalapagosSenA106 --start-date 20260101
  custom_template_options.py plan $TE/GalapagosSenA106.template $TE/GalapagosSenD128 --queue pvc
  custom_template_options.py plan -0.425:-0.319,-91.641:-91.449 FernandinaTry1 --start-date 20260701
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
    """Dataset names and the options, in order. Options apply to every dataset, wherever given."""
    if "--" in argv:
        raise ValueError("-- is no longer used; options apply to every dataset")
    stems: list[str] = []
    options: list[str] = []
    for tok in argv:
        stem = None if tok.startswith("-") else _dataset_stem(tok, pattern)
        if stem is None:
            options.append(tok)
        else:
            stems.append(stem)
    if not stems:
        raise ValueError("give at least one dataset name")
    return stems, options


def _reject_stack(argv: list[str]) -> None:
    if any(tok.split("=", 1)[0] == "--stack" for tok in argv):
        raise ValueError(f"--stack is an option of minsarApp.bash and minsarIsce3App.bash only; here it is {STACK_KEY} in the custom section of the dataset")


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


def _stem_key(name: str) -> str:
    """Dataset name without path, .template and the T of SenAT/SenDT."""
    name = Path(name).name.removesuffix(_TEMPLATE_SUFFIX)
    return re.sub(r"(Sen[AD])T(\d+)$", r"\1\2", name)


def _parents_first(datasets: list[dict]) -> list[dict]:
    """Same order, but a dataset follows the one whose stack it uses. parent: its stem, None when not in this command."""
    by_key = {_stem_key(dataset["stem"]): dataset for dataset in datasets}
    ordered: list[dict] = []

    def add(dataset: dict, children: tuple[str, ...]) -> None:
        if dataset["stem"] in children:
            raise ValueError(f"{STACK_KEY} loop: {' -> '.join((*children, dataset['stem']))}")
        parent = by_key.get(_stem_key(dataset["stack"])) if dataset["stack"] else None
        dataset["parent"] = parent["stem"] if parent else None
        if parent:
            add(parent, (*children, dataset["stem"]))
        if dataset not in ordered:
            ordered.append(dataset)

    for dataset in datasets:
        add(dataset, ())
    return ordered


def _plan_datasets(names: list[str], pattern: re.Pattern, template_stem=lambda stem: stem) -> list[dict]:
    """Datasets of a run command, parents of a stack first.

    Each dataset: stem, project, sensor, flight, orbit, template (path of the existing template, else None),
    aoi (of the custom section, for a dataset without template), stack (minsar.stack of the section) and parent.
    A template file outside $TE is used as given; otherwise the template is $TE/<template_stem(stem)>.template.
    """
    custom = resolve_custom_path()
    sections = parse_sections(custom.read_text(encoding="utf-8")) if custom else {}
    datasets: list[dict] = []
    for tok in names:
        stem = _dataset_stem(tok, pattern)
        if any(_stem_key(dataset["stem"]) == _stem_key(stem) for dataset in datasets):
            raise ValueError(f"{stem} is given twice")
        project, flight, orbit = parse_dataset_name(stem, pattern)
        name = select_section(sections, stem)
        section = sections[name] if name else {}
        te = Path(os.environ.get("TE", ""))
        template = Path(tok).expanduser()
        if template.name == tok or template.suffix != _TEMPLATE_SUFFIX or not template.is_file() or template.parent.resolve() == te.resolve():
            template = te / f"{template_stem(stem)}{_TEMPLATE_SUFFIX}"
        aoi = ""
        if not template.is_file():
            if name is None:
                raise ValueError(f"no template {template} and no section for {stem} in {custom}")
            aoi = section.get(AOI_KEY, "")
            if not aoi:
                raise ValueError(f"no template {template}, and [{name}] in {custom} has no {AOI_KEY}")
            parse_subset_lalo(aoi, f"[{name}] {AOI_KEY}")
        datasets.append({
            "stem": stem, "project": project, "sensor": pattern.match(stem).group("sensor"), "flight": flight, "orbit": orbit,
            "template": None if aoi else str(template.resolve()), "aoi": aoi, "stack": section.get(STACK_KEY),
        })
    return _parents_first(datasets)


# create_template.py --platform of a dataset without template
_PLATFORMS = {"Sen": None, "Alos2": "ALOS2", "Nisar": "NISAR"}


def _app_command(app: str, dataset: dict) -> list[str]:
    """The app on the template, or in AOI mode (which writes the template from the custom section)."""
    if dataset["template"]:
        return [app, dataset["template"]]
    if dataset["sensor"] not in _PLATFORMS:
        raise ValueError(f"no $TE/{dataset['stem']}{_TEMPLATE_SUFFIX}; {dataset['sensor']} templates are not written from a custom section")
    cmd = [app, dataset["aoi"], dataset["project"], "--flight-dir", dataset["flight"], "--asf.relativeOrbit", dataset["orbit"]]
    platform = _PLATFORMS[dataset["sensor"]]
    return cmd + (["--platform", platform] if platform else [])


def _split_minsar_args(argv: list[str]) -> tuple[list[str], list[str]]:
    """Dataset names and options of run_minsar.bash; the options are those of minsarApp.bash."""
    from minsar.scripts.minsarapp_aoi_entry import _option_kind, _option_name, _take_option_cluster
    from minsar.utils.bbox_cli_argv import MINSAR_APP_ARGV_KW, SHARED_AOI_BRIDGE_OPTIONS, TEMPLATE_OPTION_PREFIXES, get_create_template_argv_kw

    names: list[str] = []
    options: list[str] = []
    template_only: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if not tok.startswith("-"):
            if _dataset_stem(tok, _ANY_STEM_RE) is None:
                raise ValueError(f"{tok} is not a dataset name such as GalapagosSenA106")
            names.append(tok)
            i += 1
            continue
        name = _option_name(tok)
        kind = _option_kind(name, MINSAR_APP_ARGV_KW)
        if kind is None and (name in SHARED_AOI_BRIDGE_OPTIONS or name in ("--start-date", "--end-date") or name.startswith((*TEMPLATE_OPTION_PREFIXES, "--asf."))):
            kind = "one"
        if kind is None:
            kind = _option_kind(name, get_create_template_argv_kw())
            template_only.append(name)
        if kind is None:
            raise ValueError(f"unknown option {name}")
        cluster, i = _take_option_cluster(argv, i, kind)
        options.extend(cluster)
    if not names:
        raise ValueError("give at least one dataset name, or AOI and NAME")
    if template_only:
        raise ValueError(f"{template_only[0]} is only for AOI and NAME")
    return names, options


@contextlib.contextmanager
def _stdout_to_stderr():
    """Also for child processes: stdout holds only the plan."""
    sys.stdout.flush()
    saved = os.dup(1)
    os.dup2(2, 1)
    try:
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved, 1)
        os.close(saved)


def _is_aoi(tok: str) -> bool:
    return not tok.startswith("--") and not tok.endswith(_TEMPLATE_SUFFIX) and ("," in tok or tok.upper().startswith("POLYGON"))


def _write_aoi_templates(argv: list[str]) -> tuple[list[str], list[str]]:
    """AOI NAME [options]: write the template of each flight direction, with its custom section. Returns the templates and the minsarApp options."""
    from minsar.scripts.create_template import main as create_template
    from minsar.scripts.minsarapp_aoi_entry import partition_aoi_bridge_argv, pop_template_dir
    from minsar.utils.bbox_cli_argv import MINSAR_APP_ARGV_KW, fix_argv_for_negative_bbox_sn_we, get_create_template_argv_kw, union_argv_kw

    argv, template_dir = pop_template_dir(argv)
    kw = union_argv_kw(get_create_template_argv_kw(), MINSAR_APP_ARGV_KW)
    template_args, options, _ = partition_aoi_bridge_argv(fix_argv_for_negative_bbox_sn_we(argv, **kw, multiple_initial_positionals=True))
    directory = (template_dir or Path(os.environ["TE"])).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    os.chdir(directory)
    with _stdout_to_stderr():
        code, primary, opposite, _ = create_template(iargs=template_args)
        if code != 0 or primary is None:
            raise ValueError("create_template.py failed")
        templates = [Path(path) for path in (primary, opposite) if path is not None]
        for template in templates:
            apply_to_template(template)
    return [str(template) for template in templates], options


def _option_of(options: list[str], *names: str) -> str | None:
    """Value of the last of *names* in options."""
    value = None
    for i, tok in enumerate(options):
        name, equals, text = tok.partition("=")
        if name in names:
            value = text if equals else (options[i + 1] if i + 1 < len(options) else None)
    return value


def _time_series(options: list[str], stack: bool) -> set[str]:
    """mintpy and/or miaplpy: the time series a minsarApp.bash run with these options finishes."""
    start = _option_of(options, "--start", "--dostep")
    stop = _option_of(options, "--stop", "--end", "--dostep")
    if stack or (start is None and _option_of(options, "--miaplpy-start", "--miaplpy-step")):
        start = "miaplpy"
    out: set[str] = set()
    if start not in ("miaplpy", "sarvey") and stop in (None, "mintpy", "miaplpy", "sarvey") and "--no-mintpy" not in options and not _option_of(options, "--isce-stop", "--isce-step"):
        out.add("mintpy")
    miaplpy = start == "miaplpy" or "--miaplpy" in options or _option_of(options, "--miaplpy-start", "--miaplpy-stop", "--miaplpy-step")
    last = _option_of(options, "--miaplpy-stop", "--miaplpy-step")
    if miaplpy and start != "sarvey" and stop in (None, "miaplpy", "sarvey") and "--no-miaplpy" not in options and last in (None, "9"):
        out.add("miaplpy")
    return out


def _horzvert_plan(datasets: list[dict], options: list[str]) -> list[tuple[str, ...]]:
    """One horzvert line for each project with an asc and a desc dataset, or a note why there is none."""
    projects: dict[tuple[str, str], list[dict]] = {}
    for dataset in datasets:
        projects.setdefault((dataset["project"], dataset["sensor"]), []).append(dataset)
    lines: list[tuple[str, ...]] = []
    for (project, _), members in projects.items():
        if {member["flight"] for member in members} != {"asc", "desc"}:
            continue
        if len(members) > 2:
            lines.append(("note", f"no horzvert for {project}: more than one dataset of a flight direction"))
            continue
        asc, desc = sorted(members, key=lambda member: member["flight"])
        made = [_time_series(options, bool(member["stack"])) for member in (asc, desc)]
        common = made[0] & made[1]
        if not common:
            if made[0] and made[1]:
                lines.append(("note", f"no horzvert for {project}: one dataset ends in MintPy, the other in MiaplPy"))
            continue
        try:
            lat, lon = pair_ref_lalo(project)
        except (OSError, ValueError) as exc:
            lines.append(("note", f"no horzvert for {project}: {exc}"))
            continue
        cmd = ["horzvert_timeseries.bash", asc["stem"], desc["stem"], "--miaplpy" if "miaplpy" in common else "--mintpy", "--ref-lalo", lat, lon]
        queue = _option_of(options, "--queue")
        cmd += (["--queue", queue] if queue else []) + [flag for flag in ("--no-insarmaps", "--no-upload") if flag in options] + ["--submit"]
        lines.append(("horzvert", project, asc["stem"], desc["stem"], shlex.join(cmd)))
    return lines


def plan_minsar(argv: list[str]) -> list[tuple[str, ...]]:
    """What run_minsar.bash runs, as tab-separated lines:

    sleep SECS | note TEXT | run STEM PARENT COMMAND (PARENT: dataset of this command whose stack it uses, or -) |
    horzvert PROJECT ASC DESC COMMAND
    """
    _reject_stack(argv)
    horzvert = "--no-horzvert" not in argv
    argv, seconds = _without_sleep([tok for tok in argv if tok not in ("--no-horzvert", "--dry-run")])
    if argv and _is_aoi(argv[0]):
        names, options = _write_aoi_templates(argv)
    else:
        names, options = _split_minsar_args(argv)
    datasets = _plan_datasets(names, _ANY_STEM_RE)
    lines: list[tuple[str, ...]] = [("sleep", seconds)] if seconds is not None else []
    for dataset in datasets:
        cmd = _app_command("minsarApp.bash", dataset) + (["--stack", dataset["stack"]] if dataset["stack"] else []) + options
        lines.append(("run", dataset["stem"], dataset["parent"] or "-", shlex.join(cmd)))
    return lines + (_horzvert_plan(datasets, options) if horzvert else [])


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

    Options go to every command. The parent (minsar.stack) is given as its ISCE3 project.
    --sleep is left to the caller.
    """
    _reject_stack(argv)
    names = [tok for tok in argv if not tok.startswith("-") and _dataset_stem(tok, _ISCE3_STEM_RE)]
    _, options = _split_run_args(argv, _ISCE3_STEM_RE)
    options, _ = _without_sleep(options)
    # AlcedoSAFESenD128.template: AlcedoSenD128.template belongs to the ISCE2 project
    datasets = _plan_datasets(names, _ISCE3_STEM_RE, lambda stem: isce3_project_name(stem, options))
    # a template run has the template name as its project
    projects = {_stem_key(dataset["stem"]): Path(dataset["template"]).stem if dataset["template"] else isce3_project_name(dataset["stem"], options) for dataset in datasets}
    plans: list[dict] = []
    for dataset in datasets:
        cmd = _app_command("minsarIsce3App.bash", dataset)
        parent = None
        if dataset["stack"]:
            key = _stem_key(dataset["stack"])
            parent = projects.get(key) or (isce3_project_name(key, options) if _ISCE3_STEM_RE.match(key) else key)
            cmd.extend(["--stack", parent])
        cmd.extend(options)
        plans.append({"stem": dataset["stem"], "project": projects[_stem_key(dataset["stem"])], "parent": parent, "command": cmd})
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
            "Apply a matching section from the user's custom file, or print the plan of run_minsar.bash. "
            "The file is CUSTOM_TEMPLATE_OPTIONS, or custom_template_options in $HOME/.minsar/config.cfg. "
            "A section applies when its header is contained in the template stem. The longest header wins."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_EXAMPLES,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    apply_p = sub.add_parser("apply", help="write the matching section onto TEMPLATE", epilog=_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    apply_p.add_argument("template", type=Path, help="template to update")
    plan_p = sub.add_parser("plan", help="print what run_minsar.bash runs, tab-separated; AOI NAME writes the templates", epilog=_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    plan_p.add_argument("datasets", nargs=argparse.REMAINDER, help="STEM[.template] ... or AOI NAME, and options for every dataset")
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
        lines = ["\t".join(line) for line in plan_minsar(datasets)] if args.cmd == "plan" else horzvert_commands(datasets)
        for line in lines:
            print(line)
        return 0
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
