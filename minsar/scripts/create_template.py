#!/usr/bin/env python3
"""
Create a MinSAR template file for an AOI and project name.

Runs get_sar_coverage.py --select to determine ascending/descending orbit labels,
reads minsar/defaults/processing_Sentinel1.template (processing_Alos2.template for
--platform ALOS2, processing_Nisar.template for --platform NISAR), fills in asf.relativeOrbit, minsar.aoi
(NISAR: mintpy.subset.lalo),
and date range (optional: --quick-run, --period, --start-date/--end-date, or
--last-year for the full previous calendar year), writes the template to CWD.
A resolved window is written to asf.startDate/endDate and
miaplpy.load.startDate/endDate. --start-date or --end-date alone writes auto
for the omitted side. Concrete dates are passed to get_sar_coverage.py --select.
Sets ``mintpy.plot`` to yes when the asf date span is ``<= 365`` days (else no);
``--mintpy-plot`` / ``--mintpy-no-plot`` override that rule.
With dual-pass ``--flight-dir`` values (``asc,desc`` default; also ``desc,asc`` or
legacy ``both``), it also runs create_opposite_orbit_template to write the
complementary pass when both directions have coverage. If only one direction
exists for the AOI, a note is printed and a single template is written for that
pass (equivalent to ``--flight-dir asc`` or ``desc``). With explicit single-pass
``--flight-dir asc`` or ``desc``, only that pass is written.
``--asf.relativeOrbit N`` (also ``--relative-orbit``, ``--path``) uses orbit N instead of the selected one and writes
one template; the direction comes from the coverage of that orbit. For Sentinel-1
with ``--flight-dir asc`` or ``desc`` as well, get_sar_coverage.py is not run and
coregistration stays NESD unless given.

AOI may be lat_min:lat_max,lon_min:lon_max (S:N,W:E), WKT POLYGON((lon lat,...)),
or other formats accepted by convert_bbox.py (e.g. GoogleEarth points).

ISCE topsStack coregistration defaults to NESD. When get_sar_coverage.py --select
reports one burst on that orbit, the template uses geometry.
``--coregistration`` (or ``--topsstack.coregistration``) or ``--geometry`` overrides that burst rule.

Optional MintPy / MinSAR template overrides:

``--tropo METHOD`` / ``--mintpy.troposphericDelay.method METHOD`` (e.g. ``no``, ``auto``, ``pyaps``)
``--insarmaps-dataset DATASET`` / ``--minsar.insarmaps_dataset DATASET`` (e.g. ``DS``, ``filt*DS``, ``geo``)
``--minsar.excludeDates DATES`` / ``--exclude-dates DATES`` (comma-separated YYYYMMDD; also sets topsStack.excludeDates)
"""

from __future__ import annotations

import argparse
import calendar
import os
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from minsar.utils.bbox_cli_argv import (
    fix_argv_for_negative_bbox_sn_we,
    get_create_template_argv_kw,
)
from minsar.utils.convert_bbox import _input_to_bounds
from minsar.utils.exclude_season import parse_exclude_season
from minsar.utils.template_exclude_dates import patch_template_text, normalize_exclude_dates_arg
from minsar.utils.ssaraopt_to_mintpy_plot import apply_mintpy_plot_line, resolve_mintpy_plot_value
from minsar.utils.sar_platform import SAR_PLATFORM_KNOWN, normalize_sar_platform_token
from minsar.utils.template_looks import add_looks_arguments, check_option_spellings, set_looks_in_template_text, stack_prefix


def _get_minsar_home() -> Path:
    """Return MINSAR_HOME or infer from script location."""
    home = os.environ.get("MINSAR_HOME")
    if home:
        return Path(home).resolve()
    script_dir = Path(__file__).resolve().parent
    return script_dir.parent.parent


def _get_dummy_template_path(platform: str = "S1") -> Path:
    """Return the Sentinel-1, ALOS-2 or NISAR processing skeleton."""
    name = {"ALOS2": "processing_Alos2.template", "NISAR": "processing_Nisar.template"}.get(platform, "processing_Sentinel1.template")
    return _get_minsar_home() / "minsar" / "defaults" / name


def _aoi_to_subset_lalo(aoi_raw: str) -> str:
    """Convert AOI (bounds, POLYGON WKT, or GoogleEarth-style) to S:N,W:E subset string."""
    min_lat, max_lat, min_lon, max_lon = _input_to_bounds(aoi_raw)
    return (
        f"{round(min_lat, 3)}:{round(max_lat, 3)},"
        f"{round(min_lon, 3)}:{round(max_lon, 3)}"
    )


def _coverage_has_asc(coverage: dict[str, str | int]) -> bool:
    return "asc_relorbit" in coverage and "asc_label" in coverage


def _coverage_has_desc(coverage: dict[str, str | int]) -> bool:
    return "desc_relorbit" in coverage and "desc_label" in coverage


def _validate_coverage_pairs(coverage: dict[str, str | int], stdout: str) -> None:
    """Ensure no half-printed direction from get_sar_coverage --select."""
    for prefix in ("asc", "desc"):
        rel, lab = f"{prefix}_relorbit", f"{prefix}_label"
        has_r, has_l = rel in coverage, lab in coverage
        if has_r != has_l:
            raise RuntimeError(
                f"get_sar_coverage.py set {rel} but not {lab} (or vice versa).\nstdout:\n{stdout}"
            )


def _coverage_select_line(prefix: str, coverage: dict[str, str | int]) -> str:
    """One stderr line: relative orbit and scene count. The label is not printed."""
    parts = [f"{prefix}_relorbit={coverage[f'{prefix}_relorbit']}"]
    nimages = coverage.get(f"{prefix}_nimages")
    if nimages is not None:
        parts.append(f"{prefix}_nimages={nimages}")
    return "  " + " ".join(parts)


def _log_coverage_for_effective_mode(
    coverage: dict[str, str | int],
    flight_dir_eff: str,
) -> None:
    """Print orbit lines only for passes relevant to ``flight_dir_eff`` (no alarming extras)."""
    dual = flight_dir_eff in ("both", "asc,desc", "desc,asc")
    if dual:
        if _coverage_has_asc(coverage):
            print(_coverage_select_line("asc", coverage), file=sys.stderr)
        if _coverage_has_desc(coverage):
            print(_coverage_select_line("desc", coverage), file=sys.stderr)
        return
    if flight_dir_eff == "asc" and _coverage_has_asc(coverage):
        print(_coverage_select_line("asc", coverage), file=sys.stderr)
        return
    if flight_dir_eff == "desc" and _coverage_has_desc(coverage):
        print(_coverage_select_line("desc", coverage), file=sys.stderr)


def _effective_flight_dir_for_coverage(
    requested: str,
    coverage: dict[str, str | int],
    sensor: str = "Sentinel-1",
) -> str:
    """If dual-pass was requested but only one direction exists, fall back to that pass.

    Prints a short note to stderr (not an error). Otherwise returns ``requested`` unchanged.
    """
    has_asc = _coverage_has_asc(coverage)
    has_desc = _coverage_has_desc(coverage)
    dual = requested in ("both", "asc,desc", "desc,asc")
    if not dual or (has_asc and has_desc):
        return requested
    if has_desc and not has_asc:
        print(
            f"Note: this AOI has descending {sensor} coverage only; "
            "writing one descending template (same as --flight-dir desc).",
            file=sys.stderr,
        )
        return "desc"
    if has_asc and not has_desc:
        print(
            f"Note: this AOI has ascending {sensor} coverage only; "
            "writing one ascending template (same as --flight-dir asc).",
            file=sys.stderr,
        )
        return "asc"
    return requested


def _validate_coverage_for_flight_dir(
    coverage: dict[str, str | int],
    flight_dir: str,
) -> str | None:
    """Return an error message if coverage does not satisfy --flight-dir; else None."""
    has_asc = _coverage_has_asc(coverage)
    has_desc = _coverage_has_desc(coverage)
    if not has_asc and not has_desc:
        return (
            "get_sar_coverage.py reported no ascending or descending orbit for this AOI "
            "(check platform and bounds)."
        )

    dual = flight_dir in ("both", "asc,desc", "desc,asc")
    if dual:
        if not has_asc or not has_desc:
            return (
                "Dual-pass templates require ascending and descending coverage for this AOI."
            )
        return None

    if flight_dir == "asc" and not has_asc:
        return (
            "Ascending coverage is missing for this AOI. "
            "Use --flight-dir desc if only descending exists."
        )
    if flight_dir == "desc" and not has_desc:
        return (
            "Descending coverage is missing for this AOI. "
            "Use --flight-dir asc if only ascending exists."
        )
    return None


def _run_get_sar_coverage(
    aoi: str,
    platform: str = "S1",
    *,
    flight_dir: str,
    start_date: str | None = None,
    end_date: str | None = None,
    relative_orbit: int | None = None,
) -> dict[str, str | int]:
    """Run get_sar_coverage.py --platform <platform> --flight-dir <dir> --select and parse stdout.

    flight_dir is required (asc, desc, both, asc,desc, or desc,asc). start_date and
    end_date are YYYYMMDD. Each date that is set is passed through so orbit selection
    uses the same window as asf.startDate / endDate.

    Returns a dict that may include only ascending, only descending, or both, plus
    optional processing_subset. At least one full direction (relorbit + label) is
    required; see _validate_coverage_for_flight_dir for --flight-dir checks.
    """
    get_sar = Path(__file__).resolve().parent / "get_sar_coverage.py"
    if not get_sar.exists():
        raise FileNotFoundError(f"get_sar_coverage.py not found: {get_sar}")

    args = [aoi, "--platform", platform, "--flight-dir", flight_dir, "--select"]
    if start_date:
        args.extend(["--start-date", start_date])
    if end_date:
        args.extend(["--end-date", end_date])
    if relative_orbit is not None:
        args.extend(["--relative-orbit", str(relative_orbit)])
    print(f"Running.... get_sar_coverage.py {' '.join(args)}", file=sys.stderr)
    proc = subprocess.run(
        [sys.executable, str(get_sar), *args],
        capture_output=True,
        text=True,
        cwd=Path.cwd(),
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"get_sar_coverage.py failed (exit {proc.returncode}):\n{proc.stderr}"
        )

    result: dict[str, str | int] = {}
    for line in proc.stdout.strip().splitlines():
        line = line.strip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key == "asc_relorbit":
            result["asc_relorbit"] = int(val)
        elif key == "asc_label":
            result["asc_label"] = val
        elif key == "desc_relorbit":
            result["desc_relorbit"] = int(val)
        elif key == "desc_label":
            result["desc_label"] = val
        elif key in ("processing_subset", "asc_frame", "desc_frame"):
            result[key] = val
        elif key in ("asc_nimages", "desc_nimages", "asc_nbursts", "desc_nbursts"):
            try:
                result[key] = int(val)
            except ValueError as exc:
                raise RuntimeError(
                    f"get_sar_coverage.py set {key}={val!r}; expected an integer"
                ) from exc

    _validate_coverage_pairs(result, proc.stdout)
    if not _coverage_has_asc(result) and not _coverage_has_desc(result):
        raise RuntimeError(
            "get_sar_coverage.py did not set any complete ascending or descending orbit "
            f"(need relorbit + label per direction).\nstdout:\n{proc.stdout}"
        )
    return result


def _quick_run_dates(year: int) -> tuple[str, str]:
    """Return (startDate, endDate) as YYYYMMDD for Jan 1 through end of Feb."""
    start = f"{year}0101"
    _, last_day = calendar.monthrange(year, 2)
    end = f"{year}02{last_day:02d}"
    return start, end


def _last_calendar_year_full_range(ref: date | None = None) -> tuple[str, str]:
    """Return (startDate, endDate) as YYYYMMDD for the full previous calendar year.

    Uses ``ref``'s calendar year minus one (default: today's date).
    """
    d = ref if ref is not None else date.today()
    y = d.year - 1
    return f"{y}0101", f"{y}1231"


def _parse_cli_date_to_yyyymmdd(s: str) -> str:
    """Normalize a user date to YYYYMMDD for asf (startDate / endDate).

    Detects format and validates the calendar day:

    - **YYYY-MM-DD** — if the string contains ``-``, three numeric parts
    - **YYYYMMDD** — eight digits, no hyphens (e.g. ``20230101``)

    Raises ValueError with a short message if the value is not valid.
    """
    t = s.strip()
    if not t:
        raise ValueError(f"Empty date: {s!r}")
    if "-" in t:
        # Disallow strptime "flex" forms like 2023-1-1 — require YYYY-MM-DD with zero-padded m/d.
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", t):
            raise ValueError(f"Invalid date (use YYYY-MM-DD or YYYYMMDD): {s!r}")
        try:
            dt = datetime.strptime(t, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(
                f"Invalid date (use YYYY-MM-DD or YYYYMMDD): {s!r}"
            ) from exc
        return dt.strftime("%Y%m%d")
    if len(t) == 8 and t.isdigit():
        try:
            dt = datetime.strptime(t, "%Y%m%d")
        except ValueError as exc:
            raise ValueError(
                f"Invalid date (use YYYY-MM-DD or YYYYMMDD): {s!r}"
            ) from exc
        return dt.strftime("%Y%m%d")
    raise ValueError(f"Invalid date (use YYYY-MM-DD or YYYYMMDD): {s!r}")


def _period_date_to_yyyymmdd(s: str) -> str:
    """Accept YYYYMMDD or YYYY-MM-DD; return YYYYMMDD (for --period substrings)."""
    return _parse_cli_date_to_yyyymmdd(s)


def normalize_flight_dir(value: str) -> str:
    """Normalize ``--flight-dir`` for argparse: strip, lower-case, allow commas with spaces."""
    raw = value.strip().lower()
    if raw == "both":
        return "both"
    if raw in ("asc", "desc"):
        return raw
    if "," not in raw:
        raise argparse.ArgumentTypeError(
            f"Invalid --flight-dir {value!r}; use asc, desc, both, asc,desc, or desc,asc"
        )
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(
            f"Invalid --flight-dir {value!r}; expected two comma-separated directions"
        )
    a, b = parts
    for p in (a, b):
        if p not in ("asc", "desc"):
            raise argparse.ArgumentTypeError(
                f"Invalid --flight-dir {value!r}; each part must be asc or desc"
            )
    return f"{a},{b}"


def _parse_period(period: str) -> tuple[str, str]:
    """Parse --period into (startDate, endDate) as YYYYMMDD.

    Accepts:
      YYYY — full calendar year (YYYY0101–YYYY1231)
      YYYYMMDD:YYYYMMDD
      YYYY-MM-DD:YYYY-MM-DD
    """
    period = period.strip()
    if ":" in period:
        left, _, right = period.partition(":")
        # Support YYYY-MM-DD:... where first ':' is inside date — use split once from right? 
        # Actually "2021-01-01:2022-12-31" has only one ':' between dates if we use - for dates.
        # "20210101:20221231" — single colon between dates.
        # "2021-01-01:2022-12-31" — the colon between dates is the only colon... 
        # Wait 2021-01-01 has no colon in the middle of the first date. Good.
        # Edge: "20210101:2022-12-31" — partition(":") gives left=20210101, right=2022-12-31. OK.
        start = _period_date_to_yyyymmdd(left)
        end = _period_date_to_yyyymmdd(right)
        return start, end
    if len(period) == 4 and period.isdigit():
        return f"{period}0101", f"{period}1231"
    raise ValueError(
        f"--period must be YYYY, or START:END with dates YYYYMMDD or YYYY-MM-DD; got: {period!r}"
    )


_MINTPY_TROPOSPHERIC_DELAY_METHODS = frozenset(
    {"no", "auto", "pyaps", "height_correlation", "base_trop_cor"}
)


def _validate_mintpy_tropospheric_delay_method(value: str) -> str:
    """Normalize and validate ``mintpy.troposphericDelay.method`` CLI value."""
    v = value.strip().lower()
    if v not in _MINTPY_TROPOSPHERIC_DELAY_METHODS:
        allowed = ", ".join(sorted(_MINTPY_TROPOSPHERIC_DELAY_METHODS))
        raise ValueError(
            f"Invalid --tropo / --mintpy.troposphericDelay.method {value!r}; "
            f"use one of: {allowed}"
        )
    return v


def _validate_minsar_insarmaps_dataset(value: str) -> str:
    """Validate ``minsar.insarmaps_dataset`` CLI value."""
    v = value.strip()
    if not v:
        raise ValueError("Invalid --insarmaps-dataset: empty value")
    if re.search(r"\s", v):
        raise ValueError(
            f"Invalid --insarmaps-dataset {value!r}: must not contain whitespace"
        )
    return v


def _resolve_coregistration(
    *,
    coregistration: str | None,
    geometry_mode: bool,
) -> tuple[str | None, str | None]:
    """Return ``(topsStack_coregistration_value, error_message_or_None)``."""
    if geometry_mode:
        if coregistration is not None and coregistration != "geometry":
            return (
                None,
                "--geometry conflicts with "
                f"--coregistration {coregistration!r} (omit one or use --coregistration geometry).",
            )
        return "geometry", None
    if coregistration is None:
        return "NESD", None
    return coregistration, None


def coregistration_for_burst_count(
    *,
    explicit_mode: str | None,
    burst_count: int | None,
) -> str:
    """Return topsStack.coregistration for one orbit.

    An explicit mode wins. Otherwise one burst writes geometry.
    A missing count stays NESD.
    """
    if explicit_mode is not None:
        return explicit_mode
    if burst_count == 1:
        return "geometry"
    return "NESD"


def _coverage_burst_count(coverage: dict[str, str | int], prefix: str) -> int | None:
    """Return ``asc_nbursts`` or ``desc_nbursts`` when ``--select`` reported it."""
    key = f"{prefix}_nbursts"
    if key not in coverage:
        return None
    return int(coverage[key])


def _with_tops_stack_coregistration(content: str, mode: str) -> str:
    """Set ``topsStack.coregistration`` on an existing template text."""
    lines = []
    for line in content.splitlines():
        if re.match(r"^\s*topsStack\.coregistration\s*=", line):
            line = re.sub(r"=\s*[^\s#]+", f"= {mode}", line)
        lines.append(line)
    text = "\n".join(lines)
    if content.endswith("\n") or content == "":
        text += "\n"
    return text


def _replace_assignment_value(line: str, value: str) -> str:
    """Replace the assignment value, keeping a trailing comment."""
    match = re.match(r"^(\s*\S+\s*=)\s*([^#]*?)(\s*#.*)?\s*$", line)
    if not match:
        return line
    comment = match.group(3) or ""
    return f"{match.group(1)} {value}{comment}"


ASSIGNMENT = re.compile(r"^\s*([A-Za-z][\w.]*)\s*=\s*([^#]*?)\s*(?:#.*)?$")


def _keep_values_set_after_creation(content: str, existing: str, reset_keys: set[str] = frozenset()) -> str:
    """Return content with the values that later steps wrote into the existing template.

    minsarApp writes template options (set_template_options.py) after create_template.
    A key that content sets to auto keeps the
    existing value, unless it is in reset_keys; a key that content lacks is appended. Values content sets explicitly win.
    """
    existing_values = {}
    for line in existing.splitlines():
        match = ASSIGNMENT.match(line)
        if match:
            existing_values[match.group(1)] = match.group(2)
    lines = content.splitlines()
    seen = set()
    for i, line in enumerate(lines):
        match = ASSIGNMENT.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2)
        seen.add(key)
        old = existing_values.get(key)
        if value == "auto" and old not in (None, "", "auto") and key not in reset_keys:
            lines[i] = _replace_assignment_value(line, old)
    lines += [f"{key:<36} = {value}" for key, value in existing_values.items() if key not in seen]
    return "\n".join(lines) + "\n"


def _without_derived_miaplpy_subset(existing: str, new_aoi: str) -> str:
    """Existing template text for _keep_values_set_after_creation when minsar.aoi changes.

    A miaplpy.subset.lalo that only repeats the old minsar.aoi is dropped, so it follows the new one.
    """
    values = {m.group(1): m.group(2) for m in map(ASSIGNMENT.match, existing.splitlines()) if m}
    old_aoi = values.get("minsar.aoi")
    if old_aoi in (None, new_aoi):
        return existing
    print(f"minsar.aoi changed: {old_aoi} -> {new_aoi}", flush=True)
    if values.get("miaplpy.subset.lalo") != old_aoi:
        return existing
    return "\n".join(line for line in existing.splitlines() if not re.match(r"^\s*miaplpy\.subset\.lalo\s*=", line)) + "\n"


def _substitute_template(
    content: str,
    *,
    relative_orbit: int,
    subset_lalo: str,
    start_date: str | None,
    end_date: str | None,
    exclude_season: str | None,
    tops_stack_coregistration: str = "NESD",
    mintpy_plot: str = "no",
    mintpy_tropospheric_delay_method: str | None = None,
    minsar_insarmaps_dataset: str | None = None,
    write_mintpy_plot: bool = True,
    frame: str | None = None,
) -> str:
    """Replace orbit/AOI/date options, optionally adding asf.excludeSeason.

    start_date and end_date, when set, are written to both asf and
    miaplpy.load. A value of auto leaves that side open.
    """
    lines = content.splitlines()
    out = []
    exclude_added = False
    exclude_matched = False
    tropo_matched = False
    insarmaps_matched = False
    frame_written = False
    for line in lines:
        if re.match(r"^\s*asf\.relativeOrbit\s*=", line):
            line = re.sub(r"=\s*[0-9]+", f"= {relative_orbit}", line)
            if frame is not None:
                out.append(line)
                out.append(f"asf.frame                            = {frame}")
                frame_written = True
                continue
        elif frame is not None and re.match(r"^\s*asf\.frame\s*=", line):
            continue
        elif re.match(r"^\s*topsStack\.coregistration\s*=", line):
            line = re.sub(
                r"=\s*[^\s#]+",
                f"= {tops_stack_coregistration}",
                line,
            )
        elif re.match(r"^\s*minsar\.aoi\s*=", line):
            line = _replace_assignment_value(line, subset_lalo)
        elif re.match(r"^\s*mintpy\.subset\.lalo\s*=", line):   # NISAR
            line = _replace_assignment_value(line, subset_lalo)
        elif start_date is not None and re.match(r"^\s*asf\.startDate\s*=", line):
            line = re.sub(r"=\s*[^\s#]+", f"= {start_date}", line)
        elif end_date is not None and re.match(r"^\s*asf\.endDate\s*=", line):
            line = re.sub(r"=\s*[^\s#]+", f"= {end_date}", line)
            if exclude_season is not None:
                out.append(line)
                out.append(f"asf.excludeSeason             = {exclude_season}")
                exclude_added = True
                continue
        elif start_date is not None and re.match(r"^\s*miaplpy\.load\.startDate\s*=", line):
            line = re.sub(r"=\s*[^\s#]+", f"= {start_date}", line)
        elif end_date is not None and re.match(r"^\s*miaplpy\.load\.endDate\s*=", line):
            line = re.sub(r"=\s*[^\s#]+", f"= {end_date}", line)
        elif re.match(r"^\s*asf\.excludeSeason\s*=", line):
            exclude_matched = True
            if exclude_season is not None:
                line = re.sub(r"=\s*[^\s#]+", f"= {exclude_season}", line)
        elif (
            mintpy_tropospheric_delay_method is not None
            and re.match(r"^\s*mintpy\.troposphericDelay\.method\s*=", line)
        ):
            tropo_matched = True
            line = re.sub(
                r"=\s*[^\s#]+",
                f"= {mintpy_tropospheric_delay_method}",
                line,
            )
        elif (
            minsar_insarmaps_dataset is not None
            and re.match(r"^\s*minsar\.insarmaps_dataset\s*=", line)
        ):
            insarmaps_matched = True
            line = re.sub(r"=\s*[^\s#]+", f"= {minsar_insarmaps_dataset}", line)
        out.append(line)
    if frame is not None and not frame_written:
        out.append(f"asf.frame                            = {frame}")
    if exclude_season is not None and not exclude_added and not exclude_matched:
        out.append(f"asf.excludeSeason             = {exclude_season}")
    if mintpy_tropospheric_delay_method is not None and not tropo_matched:
        out.append(f"mintpy.troposphericDelay.method      = {mintpy_tropospheric_delay_method}")
    if minsar_insarmaps_dataset is not None and not insarmaps_matched:
        out.append(f"minsar.insarmaps_dataset             = {minsar_insarmaps_dataset}")
    text = "\n".join(out) + "\n"
    if not write_mintpy_plot:
        return text
    return apply_mintpy_plot_line(text, mintpy_plot)


def _run_create_opposite_orbit(
    template_path: Path,
    outdir: Path,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    platform: str = "S1",
) -> None:
    """Run create_opposite_orbit_template.bash.

    start_date and end_date are YYYYMMDD and are forwarded to its get_sar_coverage --select.
    """
    script = Path(__file__).resolve().parent / "create_opposite_orbit_template.bash"
    if not script.exists():
        raise FileNotFoundError(f"create_opposite_orbit_template.bash not found: {script}")

    cmd = ["bash", str(script), "--outdir", str(outdir), "--platform", platform]
    if start_date:
        cmd.extend(["--start-date", start_date])
    if end_date:
        cmd.extend(["--end-date", end_date])
    cmd.append(str(template_path))

    env = os.environ.copy()
    python_bin = Path(sys.executable).resolve().parent
    env["PATH"] = f"{python_bin}{os.pathsep}{env.get('PATH', '')}"
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=Path.cwd(),
        env=env,
    )
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        raise RuntimeError(
            f"create_opposite_orbit_template.bash failed (exit {proc.returncode})"
        )
    if proc.stdout:
        print(proc.stdout.rstrip())


def _frame_arg(value: str) -> str:
    """Return --frame as a comma list of 4-digit frame numbers (2800 or 2800,2850)."""
    frames = [frame for frame in re.split(r"[,\s]+", value) if frame]
    if not frames or any(not re.fullmatch(r"\d{4}", frame) for frame in frames):
        raise argparse.ArgumentTypeError(f"frame must be 4-digit frame numbers, e.g. 2800 or 2800,2850; got {value!r}")
    return ",".join(frames)


def create_parser(
    *,
    add_help: bool = True,
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Create a MinSAR template for an AOI. By default, also create the "
            "opposite-orbit template in the same directory."
        ),
        add_help=add_help,
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  create_template.py 36.331:36.486,25.318:25.492 Santorini
  create_template.py 36.331:36.486,25.318:25.492 Santorini --quick-run 2026
  create_template.py 36.331:36.486,25.318:25.492 Santorini --last-year
  create_template.py 36.331:36.486,25.318:25.492 Santorini --start-date 20230101 --end-date 20241231
  create_template.py 36.331:36.486,25.318:25.492 Santorini --period 20210101:20221231
  create_template.py 36.331:36.486,25.318:25.492 Santorini --exclude-season 1101-0430
  create_template.py 36.331:36.486,25.318:25.492 Santorini --exclude-dates 20260619
  create_template.py 36.331:36.486,25.318:25.492 Santorini --minsar.excludeDates 20260619,20260207
  create_template.py 36.331:36.486,25.318:25.492 Santorini --flight-dir asc
  create_template.py 36.331:36.486,25.318:25.492 Santorini --platform S1
  create_template.py 4.19:4.25,9.158:9.221 par7Cameroon --platform ALOS2
  create_template.py 39.123:41.736,-124.514:-120.956 Eureka --platform ALOS2 --asf.relativeOrbit 170
  create_template.py 39.123:41.736,-124.514:-120.956 BouldersCreek --platform ALOS2 --flight-dir desc --asf.relativeOrbit 169 --frame 2800
  create_template.py 19.3:19.5,-155.4:-155.1 Kilauea --platform NISAR --flight-dir desc
  create_template.py 36.331:36.486,25.318:25.492 Santorini --geometry
  create_template.py 36.331:36.486,25.318:25.492 Santorini --coregistration NESD
  create_template.py 36.331:36.486,25.318:25.492 Santorini --topsstack.coregistration geometry
  create_template.py 36.331:36.486,25.318:25.492 Santorini --quick-run 2026 --mintpy-no-plot
  create_template.py 36.331:36.486,25.318:25.492 Santorini --period 20210101:20221231 --mintpy-plot
  create_template.py 36.331:36.486,25.318:25.492 Santorini --mintpy.troposphericDelay.method no --minsar.insarmaps_dataset DS
  create_template.py 36.331:36.486,25.318:25.492 Santorini --tropo no --insarmaps-dataset DS
""",
    )
    parser.add_argument("aoi", metavar="AOI", help="AOI: S:N,W:E; WKT POLYGON; Minus-first lat: quote AOI or argv normalization.")
    parser.add_argument("name", help="Project name; output is NAME<orbit_label>.template (e.g. Santorini)")
    parser.add_argument("--type", default="miaplpy", choices=["miaplpy"], help="Template type (default: miaplpy)")
    parser.add_argument("--start-date", metavar="DATE", help="asf and miaplpy.load start; YYYY-MM-DD or YYYYMMDD; omitted end is auto")
    parser.add_argument("--end-date", metavar="DATE", help="asf and miaplpy.load end; YYYY-MM-DD, YYYYMMDD or auto (latest data); omitted start is auto")
    parser.add_argument("--period", metavar="SPEC", help="asf dates: YYYY full year; or START:END as YYYYMMDD:YYYYMMDD or YYYY-MM-DD:YYYY-MM-DD")
    parser.add_argument("--quick-run", type=int, metavar="YEAR", nargs="?", const=2026, default=None, help="Jan 1 to Feb 28 for YEAR (default: 2026)")
    parser.add_argument("--last-year", action="store_true", help="full previous year")
    parser.add_argument("--exclude-season", metavar="MMDD-MMDD", help="asf.excludeSeason (e.g. 1101-0430 excludes Nov 1-Apr 30)")
    parser.add_argument(
        "--minsar.excludeDates",
        "--exclude-dates",
        dest="minsar_exclude_dates",
        metavar="DATES",
        default=None,
        help="Comma-separated YYYYMMDD to exclude (sets minsar.excludeDates and topsStack.excludeDates)",
    )
    parser.add_argument("--flight-dir", dest="flight_dir", default="asc,desc", type=normalize_flight_dir, metavar="DIR", help="asc, desc, asc,desc, desc,asc, both (Default: asc,desc)")
    parser.add_argument("--asf.relativeOrbit", "--relative-orbit", "--path", dest="relative_orbit", type=int, metavar="N", help="use this relative orbit (one template; direction from coverage). S1 with --flight-dir asc or desc: no coverage search")
    parser.add_argument("--asf.frame", "--frame", dest="frame", type=_frame_arg, metavar="FRAMES", help="ALOS-2 or NISAR frame(s) to download and process, e.g. 2800 or 2800,2850 (asf.frame); needs --asf.relativeOrbit")
    parser.add_argument("--platform", default="S1", metavar="NAME", help="get_sar_coverage sensor (default S1). S1, ALOS2 or NISAR (GUNW interferograms)")
    parser.add_argument(
        "--coregistration", "--topsstack.coregistration", "--topsStack.coregistration",
        dest="tops_coregistration", default=None, choices=["geometry", "NESD"], metavar="MODE",
        help="topsStack.coregistration; Default: NESD, or geometry if one burst",
    )
    parser.add_argument("--geometry", dest="geometry_mode", action="store_true", help="Same as --coregistration geometry")
    plot_grp = parser.add_mutually_exclusive_group()
    plot_grp.add_argument("--mintpy-plot", dest="mintpy_plot_cli", action="store_const", const="yes", default=None, help="Force mintpy.plot = yes (overrides date-span rule)")
    plot_grp.add_argument("--mintpy-no-plot", dest="mintpy_plot_cli", action="store_const", const="no", help="Force mintpy.plot = no (overrides date-span rule)")
    parser.add_argument("--tropo", "--mintpy.troposphericDelay.method", dest="mintpy_tropospheric_delay_method", metavar="METHOD", default=None, help="mintpy.troposphericDelay.method: no, auto, pyaps, height_correlation, base_trop_cor")
    parser.add_argument("--insarmaps-dataset", "--insarmaps_dataset", "--minsar.insarmaps_dataset", dest="minsar_insarmaps_dataset", metavar="DATASET", default=None, help="minsar.insarmaps_dataset (e.g. DS, filt*DS, geo, PS, PSDS, all)")
    add_looks_arguments(parser)
    return parser


def main(
    iargs: list[str] | None = None,
) -> tuple[int, Path | None, Path | None, str]:
    argv = sys.argv[1:] if iargs is None else list(iargs)
    argv = fix_argv_for_negative_bbox_sn_we(
        argv,
        **get_create_template_argv_kw(),
        multiple_initial_positionals=True,
    )
    parser = create_parser()
    inps = parser.parse_args(argv)

    aoi = inps.aoi.strip()
    name = inps.name.strip()

    tops_co, tops_err = _resolve_coregistration(
        coregistration=inps.tops_coregistration,
        geometry_mode=inps.geometry_mode,
    )
    if tops_err:
        print(f"Error: {tops_err}", file=sys.stderr)
        return 1, None, None, ""

    mintpy_tropospheric_delay_method = None
    if inps.mintpy_tropospheric_delay_method is not None:
        try:
            mintpy_tropospheric_delay_method = _validate_mintpy_tropospheric_delay_method(
                inps.mintpy_tropospheric_delay_method
            )
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""

    minsar_insarmaps_dataset = None
    if inps.minsar_insarmaps_dataset is not None:
        try:
            minsar_insarmaps_dataset = _validate_minsar_insarmaps_dataset(
                inps.minsar_insarmaps_dataset
            )
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""

    date_cli = inps.start_date is not None or inps.end_date is not None
    if date_cli and inps.period is not None:
        print(
            "Error: --start-date/--end-date cannot be combined with --period",
            file=sys.stderr,
        )
        return 1, None, None, ""
    if date_cli and inps.quick_run is not None:
        print(
            "Error: --start-date/--end-date cannot be combined with --quick-run",
            file=sys.stderr,
        )
        return 1, None, None, ""

    if inps.last_year:
        conflicts: list[str] = []
        if inps.quick_run is not None:
            conflicts.append("--quick-run")
        if inps.period is not None:
            conflicts.append("--period")
        if date_cli:
            conflicts.append("--start-date/--end-date")
        if conflicts:
            print(
                f"Error: --last-year cannot be combined with: {', '.join(conflicts)}",
                file=sys.stderr,
            )
            return 1, None, None, ""

    start_date = None
    end_date = None
    exclude_season = None

    if inps.exclude_season:
        try:
            parsed_exclude = parse_exclude_season(inps.exclude_season)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""
        if parsed_exclude:
            exclude_season = f"{parsed_exclude[0]}-{parsed_exclude[1]}"

    if inps.last_year:
        start_date, end_date = _last_calendar_year_full_range()
        y = start_date[:4]
        print(
            f"Last calendar year: {start_date} to {end_date} (full year {y})",
            file=sys.stderr,
        )
    elif inps.quick_run is not None:
        year = inps.quick_run
        start_date, end_date = _quick_run_dates(year)
        print(f"Quick-run: {start_date} to {end_date} (Jan–Feb {year})", file=sys.stderr)
    elif inps.period is not None:
        try:
            start_date, end_date = _parse_period(inps.period)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""
        print(f"Period: {start_date} to {end_date}", file=sys.stderr)
    else:
        if inps.start_date:
            try:
                start_date = _parse_cli_date_to_yyyymmdd(inps.start_date)
            except ValueError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1, None, None, ""
        if inps.end_date and inps.end_date != "auto":
            try:
                end_date = _parse_cli_date_to_yyyymmdd(inps.end_date)
            except ValueError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1, None, None, ""

    platform_for_coverage = normalize_sar_platform_token(inps.platform)
    if platform_for_coverage not in SAR_PLATFORM_KNOWN:
        print(
            "Error: unknown --platform "
            f"{inps.platform!r}. Use the same names as get_sar_coverage.py "
            "(S1, Sentinel-1, Sen, NISAR/Nisar, ALOS2/ALOS).",
            file=sys.stderr,
        )
        return 1, None, None, ""

    is_alos2 = platform_for_coverage == "ALOS2"
    is_s1 = platform_for_coverage == "S1"
    sensor_name = {"ALOS2": "ALOS-2", "NISAR": "NISAR"}.get(platform_for_coverage, "Sentinel-1")
    if inps.frame is not None and (is_s1 or inps.relative_orbit is None):
        print("Error: --frame needs --platform ALOS2 or NISAR and --asf.relativeOrbit", file=sys.stderr)
        return 1, None, None, ""

    if platform_for_coverage == "S1" and inps.relative_orbit is not None and inps.flight_dir in ("asc", "desc"):
        # Orbit and direction are given, so there is nothing to select. No burst count: coregistration stays NESD unless given.
        print(f"Orbit {inps.relative_orbit} ({inps.flight_dir}) given; get_sar_coverage.py not run", file=sys.stderr)
        letter = "A" if inps.flight_dir == "asc" else "D"
        coverage = {
            f"{inps.flight_dir}_relorbit": inps.relative_orbit,
            f"{inps.flight_dir}_label": f"Sen{letter}{inps.relative_orbit}",
        }
    else:
        try:
            coverage = _run_get_sar_coverage(
                aoi,
                platform_for_coverage,
                flight_dir=inps.flight_dir,
                start_date=start_date,
                end_date=end_date,
                relative_orbit=inps.relative_orbit,
            )
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""

    if inps.relative_orbit is not None:
        orbit_dir = "asc" if _coverage_has_asc(coverage) else "desc"
        if inps.flight_dir in ("asc", "desc") and inps.flight_dir != orbit_dir:
            print(f"Error: relative orbit {inps.relative_orbit} is {orbit_dir}, not {inps.flight_dir}", file=sys.stderr)
            return 1, None, None, ""
        flight_dir_eff = orbit_dir
    else:
        flight_dir_eff = _effective_flight_dir_for_coverage(inps.flight_dir, coverage, sensor_name)
    msg = _validate_coverage_for_flight_dir(coverage, flight_dir_eff)
    if msg:
        print(f"Error: {msg}", file=sys.stderr)
        return 1, None, None, ""

    try:
        subset_lalo = coverage.get("processing_subset") or _aoi_to_subset_lalo(aoi)
    except ValueError as exc:
        print(f"Error: cannot derive minsar.aoi from AOI: {exc}", file=sys.stderr)
        return 1, None, None, ""

    _log_coverage_for_effective_mode(coverage, flight_dir_eff)

    if flight_dir_eff in ("desc", "desc,asc"):
        primary_prefix = "desc"
        primary_relorbit = int(coverage["desc_relorbit"])
        primary_label = str(coverage["desc_label"])
    else:
        primary_prefix = "asc"
        primary_relorbit = int(coverage["asc_relorbit"])
        primary_label = str(coverage["asc_label"])

    explicit_mode = None
    primary_mode = "NESD"
    if is_s1:
        explicit_mode = tops_co if (inps.geometry_mode or inps.tops_coregistration is not None) else None
        primary_n = _coverage_burst_count(coverage, primary_prefix)
        primary_mode = coregistration_for_burst_count(
            explicit_mode=explicit_mode,
            burst_count=primary_n,
        )
        if explicit_mode is None and primary_mode == "geometry":
            print(
                f"Single burst on orbit {primary_relorbit} ({primary_prefix}); topsStack.coregistration = geometry",
                file=sys.stderr,
            )

    dummy_path = _get_dummy_template_path(platform_for_coverage)
    if not dummy_path.exists():
        print(f"Error: dummy template not found: {dummy_path}", file=sys.stderr)
        return 1, None, None, ""

    mintpy_plot = resolve_mintpy_plot_value(
        start_date,
        end_date,
        cli_override=inps.mintpy_plot_cli,
    )
    print(
        f"mintpy.plot = {mintpy_plot} "
        f"(CLI override={inps.mintpy_plot_cli!r}; span from asf dates)",
        file=sys.stderr,
        flush=True,
    )

    content = dummy_path.read_text()
    write_start = start_date
    write_end = end_date
    if inps.start_date is not None or inps.end_date is not None:
        # ALOS-2 and NISAR keep asf.startDate from their processing template
        if write_start is None and is_s1:
            write_start = "auto"
        if write_end is None:
            write_end = "auto"
    content = _substitute_template(
        content,
        relative_orbit=primary_relorbit,
        subset_lalo=subset_lalo,
        start_date=write_start,
        end_date=write_end,
        exclude_season=exclude_season,
        tops_stack_coregistration=primary_mode,
        mintpy_plot=mintpy_plot,
        mintpy_tropospheric_delay_method=mintpy_tropospheric_delay_method,
        minsar_insarmaps_dataset=minsar_insarmaps_dataset,
        frame=inps.frame or coverage.get(f"{primary_prefix}_frame"),
    )
    if inps.range_looks is not None or inps.azimuth_looks is not None:
        try:
            check_option_spellings(sys.argv[1:] if iargs is None else iargs, stack_prefix(content))
            content, _ = set_looks_in_template_text(content, inps.range_looks, inps.azimuth_looks)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""

    if inps.minsar_exclude_dates is not None:
        try:
            exclude_dates_csv = normalize_exclude_dates_arg(inps.minsar_exclude_dates)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1, None, None, ""
        if exclude_dates_csv:
            content = patch_template_text(content, exclude_dates_csv, merge=False)

    out_base = f"{name}{primary_label}"
    out_dir = Path.cwd()
    try:
        if dummy_path.parent.exists() and dummy_path.parent.samefile(Path.cwd()):
            out_dir = dummy_path.parent
    except Exception:
        out_dir = Path.cwd()

    out_path = out_dir / f"{out_base}.template"
    if out_path.is_file():
        # --end-date auto replaces an end date of an earlier run
        reset_keys = {"asf.endDate", "miaplpy.load.endDate"} if inps.end_date == "auto" else set()
        content = _keep_values_set_after_creation(content, _without_derived_miaplpy_subset(out_path.read_text(), subset_lalo), reset_keys)
    if out_path.is_file() and out_path.read_text() == content:
        print(f"Unchanged {out_path}", flush=True)
    else:
        out_path.write_text(content)
        print(f"Wrote {out_path}", flush=True)

    if flight_dir_eff in ("both", "asc,desc", "desc,asc"):
        same_dir = out_path.parent
        print(f"Creating opposite-orbit template in {same_dir} ...", file=sys.stderr)
        opposite_kwargs = {}
        if start_date:
            opposite_kwargs["start_date"] = start_date
        if end_date:
            opposite_kwargs["end_date"] = end_date
        if platform_for_coverage != "S1":
            opposite_kwargs["platform"] = platform_for_coverage
        _run_create_opposite_orbit(out_path, same_dir, **opposite_kwargs)
        # Complementary-pass basename: same convention as create_opposite_orbit_template.bash (name + other label).
        if flight_dir_eff in ("desc", "desc,asc"):
            opposite_prefix = "asc"
            opposite_relorbit = int(coverage["asc_relorbit"])
            opposite_label = str(coverage["asc_label"])
        else:
            opposite_prefix = "desc"
            opposite_relorbit = int(coverage["desc_relorbit"])
            opposite_label = str(coverage["desc_label"])
        opposite_n = _coverage_burst_count(coverage, opposite_prefix)
        opposite_mode = coregistration_for_burst_count(
            explicit_mode=explicit_mode,
            burst_count=opposite_n,
        )
        opposite_path = (out_path.parent / f"{name}{opposite_label}.template").resolve()
        if not is_s1:
            return 0, out_path.resolve(), opposite_path, flight_dir_eff
        if opposite_mode != primary_mode:
            if not opposite_path.is_file():
                print(f"Error: opposite-orbit template not found: {opposite_path}", file=sys.stderr)
                return 1, None, None, ""
            opposite_path.write_text(
                _with_tops_stack_coregistration(opposite_path.read_text(), opposite_mode)
            )
        if explicit_mode is None and opposite_mode == "geometry":
            print(
                f"Single burst on orbit {opposite_relorbit} ({opposite_prefix}); topsStack.coregistration = geometry",
                file=sys.stderr,
            )
        elif explicit_mode is None and primary_mode == "geometry" and opposite_mode == "NESD":
            n_show = opposite_n if opposite_n is not None else "unknown"
            print(
                f"Orbit {opposite_relorbit} ({opposite_prefix}) has {n_show} bursts; topsStack.coregistration = NESD",
                file=sys.stderr,
            )
        return 0, out_path.resolve(), opposite_path, flight_dir_eff

    return 0, out_path.resolve(), None, flight_dir_eff


if __name__ == "__main__":
    r = main()
    if isinstance(r, tuple):
        code = r[0]
    else:
        code = r
    sys.exit(int(code))
