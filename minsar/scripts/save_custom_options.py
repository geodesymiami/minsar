#!/usr/bin/env python3
"""Write a finished template's extra keys into the user's custom options file."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _ensure_repo_on_path() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_ensure_repo_on_path()

from minsar.utils.custom_template_options import (
    AOI_KEY,
    SKIP_SAVE_KEYS,
    parse_template_assignments,
    resolve_custom_path,
)

_EXAMPLES = """Examples:
  save_custom_options.py $ATE/TamboraSenD134.template
  save_custom_options.py $TE/CerroAzulSenA106.template
"""


def _is_alos2(options: dict[str, str]) -> bool:
    """True when asf.platform (or stripmapStack.sensor) is ALOS2."""
    raw = options.get("asf.platform", "")
    token = raw.split()[0].upper().replace("-", "") if raw else ""
    if token and token != "NONE":
        return token == "ALOS2"
    sensor = options.get("stripmapStack.sensor", "")
    sensor_token = sensor.split()[0].upper().replace("-", "") if sensor else ""
    return sensor_token == "ALOS2"


def _defaults_path(template_text: str) -> Path:
    """Sentinel-1 and ALOS-2 templates are compared to their own skeletons."""
    options = parse_template_assignments(template_text)
    name = "processing_Alos2.template" if _is_alos2(options) else "processing_Sentinel1.template"
    return Path(__file__).resolve().parents[1] / "defaults" / name


# Prefix order follows the blocks in the processing skeletons. The AOI key is first.
_GROUP_ORDER = ("asf", "ssaraopt", "alos2Stack", "topsStack", "mintpy", "miaplpy", "minsar")
_LAUNCHER_FIRST = (AOI_KEY,)
_LAUNCHER_LAST = ("defaults",)


def _prefix(key: str) -> str:
    return key.split(".", 1)[0]


def _sort_group(keys: list[str], key_order: dict[str, int]) -> list[str]:
    def position(item: tuple[int, str]) -> tuple[int, int]:
        index, key = item
        if key in key_order:
            return (0, key_order[key])
        return (1, index)

    indexed = list(enumerate(keys))
    indexed.sort(key=position)
    return [key for _, key in indexed]


def _section_text(stem: str, fields: list[tuple[str, str]], key_order: dict[str, int]) -> str:
    """One dataset section. Keys follow processing.template order, one group after another."""
    values = dict(fields)
    groups: list[list[str]] = []
    first = [key for key in _LAUNCHER_FIRST if key in values]
    if first:
        groups.append(first)
    for prefix in _GROUP_ORDER:
        keys = _sort_group([key for key in values if _prefix(key) == prefix and key not in first], key_order)
        if keys:
            groups.append(keys)
    known = set(_GROUP_ORDER) | set(_LAUNCHER_FIRST) | set(_LAUNCHER_LAST)
    other = _sort_group([key for key in values if key not in known and _prefix(key) not in _GROUP_ORDER], key_order)
    if other:
        groups.append(other)
    last = [key for key in _LAUNCHER_LAST if key in values]
    if last:
        groups.append(last)
    lines = [f"[{stem}]"]
    for group in groups:
        lines.extend(f"{key} = {values[key]}" for key in group)
    return "\n".join(lines) + "\n"


def _header_name(line: str) -> str | None:
    """Active [section] name. A line that starts with # is not a header."""
    head = line.strip().split("#", 1)[0].strip()
    if len(head) > 2 and head.startswith("[") and head.endswith("]"):
        return head[1:-1].strip()
    return None


def _section_spans(lines: list[str]) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    index = 0
    while index < len(lines):
        name = _header_name(lines[index])
        if name is None:
            index += 1
            continue
        end = index + 1
        while end < len(lines) and _header_name(lines[end]) is None:
            end += 1
        spans.append((index, end, name))
        index = end
    return spans


def _upsert_section(text: str, stem: str, block: str) -> str:
    """Replace every active [stem] section with *block*. Old keys in that section are not kept."""
    if not block.endswith("\n"):
        block += "\n"
    lines = text.splitlines(keepends=True)
    matches = [(start, end) for start, end, name in _section_spans(lines) if name == stem]
    if not matches:
        if not text:
            return block
        if not text.endswith("\n"):
            text += "\n"
        if not text.endswith("\n\n"):
            text += "\n"
        return text + block
    start = matches[0][0]
    drop = {index for begin, end in matches for index in range(begin, end)}
    before = "".join(line for index, line in enumerate(lines) if index < start and index not in drop)
    after = "".join(line for index, line in enumerate(lines) if index >= start and index not in drop)
    if after and not after.startswith("\n") and not block.endswith("\n\n"):
        block += "\n"
    return before + block + after


def save(template: Path) -> Path:
    custom = resolve_custom_path()
    if custom is None:
        raise FileNotFoundError(
            "Set MINSAR_CUSTOM_OPTIONS or custom_template_options in $HOME/.minsar/config.cfg"
        )
    template_text = template.read_text(encoding="utf-8")
    defaults = parse_template_assignments(_defaults_path(template_text).read_text(encoding="utf-8"))
    current = parse_template_assignments(template_text)
    # create_template fills only miaplpy.subset.lalo for Sentinel-1.
    aoi = current.get(AOI_KEY) or current.get("miaplpy.subset.lalo", "")
    if not aoi:
        raise ValueError(f"{template} has no {AOI_KEY} or miaplpy.subset.lalo")
    fields: list[tuple[str, str]] = [(AOI_KEY, aoi)]
    for key, val in current.items():
        if key in SKIP_SAVE_KEYS or key == AOI_KEY:
            continue
        if key == "miaplpy.subset.lalo":
            if val != aoi:
                fields.append((key, val))
            continue
        if defaults.get(key) != val:
            fields.append((key, val))
    key_order = {key: index for index, key in enumerate(defaults)}
    block = _section_text(template.stem, fields, key_order)
    previous = custom.read_text(encoding="utf-8") if custom.is_file() else ""
    custom.parent.mkdir(parents=True, exist_ok=True)
    custom.write_text(_upsert_section(previous, template.stem, block), encoding="utf-8")
    print(f"Wrote [{template.stem}] to {custom}")
    return custom


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="save_custom_options.py",
        description=(
            "Replace one dataset section from a finished template. A second run replaces that section. "
            "Keys are compared to processing_Sentinel1.template or processing_Alos2.template. Order, extra spaces, and comments do not matter. "
            "mintpy.subset.lalo is always saved (it is the AOI for run_minsar.bash), from miaplpy.subset.lalo when the template has none; miaplpy.subset.lalo only when it differs. "
            "Orbit, dates, coregistration, alos2Stack.boundingBox, and mintpy.plot stay with create_template."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_EXAMPLES,
    )
    parser.add_argument("template", type=Path, help="finished template, under $ATE or $TE")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    try:
        save(args.template)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
