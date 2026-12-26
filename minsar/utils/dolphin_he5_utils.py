"""Library helpers for Dolphin/sweets GeoTIFF stacks ↔ MintPy HDF-EOS5.

Used by ``dolphin2he5.py`` (forward and ``--reverse``). Independent of
``minsar.src.minsar.cli.create_dolphin_files``.
"""

from __future__ import annotations

import argparse
import glob
import importlib.util
import inspect
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import h5py
import numpy as np
import rasterio
from affine import Affine
from rasterio.transform import xy as rasterio_xy
from rasterio.warp import Resampling, reproject, transform as warp_transform
from mintpy.utils import writefile
from pyproj import CRS

from minsar.src.minsar.helper_functions import convert_to_utm, get_utm_crs_from_bbox, utm_to_lonlat

DATASET_NAME_RE = re.compile(
    r"(?P<project>.+?)(?P<sat>Sen|S1|Nisar|TSX|ALOS2|CSK|RS2|ENV)(?P<pass>[AD])(?P<orbit>\d+)$",
    re.IGNORECASE,
)
SAT_TO_MISSION = {
    "SEN": "S1",
    "S1": "S1",
    "NISAR": "NISAR",
    "TSX": "TSX",
    "ALOS2": "ALOS2",
    "CSK": "CSK",
    "RS2": "RS2",
    "ENV": "ENV",
}
SKIP_DIR_NAMES = {
    "timeseries",
    "dolphin",
    "mintpy",
    "miaplpy",
    "geometry",
    "gslcs",
    "data",
    "JSON",
    "outputs",
    "interferograms",
    "unwrapped",
}
S1_WAVELENGTH = 0.05546576
MASK_SOURCES = ("recommended", "tc", "similarity", "tc+sim", "recommendedDensity", "psDensity")
RECOMMENDED_VMIN = 0.6
RECOMMENDED_VMIN_SIM = 0.4
TC_VMIN = 0.6
SIMILARITY_VMIN = 0.4
RECOMMENDED_DENSITY_VMIN = 0.9
PS_DENSITY_VMIN = 0.0
from minsar.utils.dolphin_presets import (
    dolphin_method_string,
    normalize_dolphin_preset as normalize_dolphin_preset_name,
)
DOLPHIN2HE5_EXAMPLES = """Examples:
  dolphin2he5.py dolphin
  dolphin2he5.py dolphin --watermask dolphin/unwrapped/warped_watermask.tif
  dolphin2he5.py dolphin -m recommended
  dolphin2he5.py dolphin --method-string dolphin
  dolphin2he5.py dolphin --method-string dolphin --tropo-dir dolphin/tropo_opera
  dolphin2he5.py dolphin --method-string dolphin --end-date 20261015
  dolphin2he5.py dolphin --method-string dolphin --deramp quadratic
  dolphin2he5.py stack.nc --method-string dispS1 --watermask stack.nc
  dolphin2he5.py dolphin -m tc --vmin 0.7
  dolphin2he5.py dolphin -m similarity --vmin 0.5
  dolphin2he5.py dolphin -m tc+sim --vmin 0.7 --vmin-sim 0.5
  dolphin2he5.py dolphin -m recommendedDensity
  dolphin2he5.py dolphin -m recommendedDensity --vmin 0.95
  dolphin2he5.py stack.nc --method-string dispS1 -m psDensity
  dolphin2he5.py stack.nc --method-string dispS1 -m psDensity --vmin 0.5
  dolphin2he5.py --reverse S1_file.he5
  dolphin2he5.py --reverse S1_file.he5 -o out-stack.nc
"""
REMASK_HE5_EXAMPLES = """Examples:
  remask_he5.py S1_….he5 -m tc --vmin 0.7
  remask_he5.py S1_….he5 -m similarity --vmin 0.5
  remask_he5.py S1_….he5 -m tc+sim --vmin 0.7 --vmin-sim 0.5
  remask_he5.py S1_….he5 -m recommendedDensity
  remask_he5.py S1_….he5 -m recommendedDensity --vmin 0.95
  remask_he5.py S1_….he5 -m psDensity
  remask_he5.py S1_….he5 -m psDensity --vmin 0.5
  remask_he5.py S1_…_tc070sim050.he5 -m recommended
  remask_he5.py S1_….he5 -m tc --vmin 0.85 --overwrite
"""
# One underscore-separated token after the MintPy stem (also strip older tcNNN_simNNN).
MASK_SUFFIX_RE = re.compile(
    r"_(?:tc\d{3}_sim\d{3}|tc\d{3}sim\d{3}|tc\d{3}|sim\d{3}|dens\d{3}|ps\d{3}|rec\d{3}(?:_\d{3})?|coh\d{3}(?:_sim\d{3})?)$"
)
HE5_QUALITY = "HDFEOS/GRIDS/timeseries/quality"
HE5_OBS = "HDFEOS/GRIDS/timeseries/observation"
HE5_GEOM = "HDFEOS/GRIDS/timeseries/geometry"
HE5_DEMERR_PATHS = (
    f"{HE5_QUALITY}/demErr",
    f"{HE5_QUALITY}/demError",
    f"{HE5_GEOM}/demErr",
    f"{HE5_GEOM}/demError",
)
STACK_TIME_UNITS = "seconds since 2010-01-01"
STACK_TIME_EPOCH = datetime(2010, 1, 1)


def normalize_dolphin_preset(value: str) -> str:
    """Normalize CSLC dolphin preset name (standard, dry, wet, arctic)."""
    return normalize_dolphin_preset_name(value)


def dolphin_he5_method_name(
    preset: str,
    preset_naming: bool = True,
    dolphin_config: str | None = None,
) -> str:
    """HE5 post_processing_method from --dolphin-config and --half-window-preset."""
    return dolphin_method_string(preset, dolphin_config, preset_naming=preset_naming)


def add_mask_arguments(parser: argparse.ArgumentParser) -> None:
    """Shared -m / --vmin / --vmin-sim (MintPy mask.py style)."""
    parser.add_argument(
        "-m",
        "--mask-source",
        choices=MASK_SOURCES,
        default="recommended",
        metavar="MASK",
        help=(
            "{recommended,tc,similarity,tc+sim,recommendedDensity,psDensity} (default: recommended).\n"
            "recommended: fixed OPERA 0.6/0.4 (no --vmin/--vmin-sim).\n"
            "tc+sim: same OR rule with --vmin/--vmin-sim.\n"
            "recommendedDensity: keep if recommended_mask is 1 on >= --vmin of dates.\n"
            "psDensity: keep if a persistent scatterer on more than --vmin of dates\n"
            "(OPERA persistent_scatterer_mask). Default --vmin 0 = PS on at least one date;\n"
            "--vmin 0.5 = PS on more than half of the dates"
        ),
    )
    parser.add_argument(
        "--vmin",
        type=float,
        default=None,
        help=(
            "Cutoff for -m (not used with -m recommended).\n"
            "Defaults: tc+sim/tc 0.6, similarity 0.4, recommendedDensity 0.9, psDensity 0.\n"
            "For -m psDensity this is the fraction of dates the pixel must be a persistent scatterer:\n"
            "0 keeps pixels that were PS at least once; 0.5 keeps pixels that were PS on more than half of the dates"
        ),
    )
    parser.add_argument(
        "--vmin-sim",
        type=float,
        default=None,
        dest="vmin_sim",
        help="Similarity cutoff for -m tc+sim (default: 0.4)",
    )


HE5_TS_GROUP = "HDFEOS/GRIDS/timeseries"


def apply_mask_provenance(
    metadata: dict,
    source: str,
    vmin: float,
    vmin_sim: float | None,
) -> None:
    """Record mask rule in HE5 metadata dict (writefile.write root/group attrs)."""
    metadata["maskSource"] = source
    metadata["maskVmin"] = str(vmin)
    if vmin_sim is not None:
        metadata["maskVminSim"] = str(vmin_sim)
    else:
        metadata.pop("maskVminSim", None)
    if source == "tc":
        metadata["minTempCoh"] = str(vmin)
    note = f"mask -m {source} --vmin {vmin}"
    if vmin_sim is not None:
        note += f" --vmin-sim {vmin_sim}"
    stamp = date.today().isoformat()
    prev = metadata.get("history", "")
    metadata["history"] = f"{prev}; {note} ({stamp})" if prev else f"{note} ({stamp})"


def _write_mask_provenance_attrs(h5obj, source: str, vmin: float, vmin_sim: float | None) -> None:
    h5obj.attrs["maskSource"] = source
    h5obj.attrs["maskVmin"] = str(vmin)
    if vmin_sim is not None:
        h5obj.attrs["maskVminSim"] = str(vmin_sim)
    elif "maskVminSim" in h5obj.attrs:
        del h5obj.attrs["maskVminSim"]
    if source == "tc":
        h5obj.attrs["minTempCoh"] = str(vmin)
    note = f"mask -m {source} --vmin {vmin}"
    if vmin_sim is not None:
        note += f" --vmin-sim {vmin_sim}"
    stamp = date.today().isoformat()
    prev = _he5_attr_str(h5obj.attrs, "history")
    h5obj.attrs["history"] = f"{prev}; {note} ({stamp})" if prev else f"{note} ({stamp})"


def apply_mask_provenance_h5(
    h5_path: Path,
    source: str,
    vmin: float,
    vmin_sim: float | None,
) -> None:
    """Write mask provenance on HDF-EOS5 root and MintPy metadata groups."""
    with h5py.File(h5_path, "r+") as f:
        _write_mask_provenance_attrs(f, source, vmin, vmin_sim)
        if HE5_TS_GROUP in f:
            _write_mask_provenance_attrs(f[HE5_TS_GROUP], source, vmin, vmin_sim)
        if HE5_OBS in f:
            _write_mask_provenance_attrs(f[HE5_OBS], source, vmin, vmin_sim)


def resolve_mask_thresholds(source: str, vmin: float | None, vmin_sim: float | None) -> tuple[float, float | None]:
    """Fill defaults for -m / --vmin / --vmin-sim."""
    if source == "recommended":
        if vmin is not None or vmin_sim is not None:
            raise ValueError(
                "-m recommended uses fixed OPERA cutoffs 0.6/0.4; "
                "use -m tc+sim --vmin … --vmin-sim … to change them"
            )
        return RECOMMENDED_VMIN, RECOMMENDED_VMIN_SIM
    if source == "tc+sim":
        return (
            RECOMMENDED_VMIN if vmin is None else vmin,
            RECOMMENDED_VMIN_SIM if vmin_sim is None else vmin_sim,
        )
    if source == "tc":
        return (TC_VMIN if vmin is None else vmin), vmin_sim
    if source == "similarity":
        if vmin is not None and vmin_sim is not None and vmin != vmin_sim:
            raise ValueError("for -m similarity, --vmin and --vmin-sim must match when both are set")
        cutoff = SIMILARITY_VMIN
        if vmin is not None:
            cutoff = vmin
        elif vmin_sim is not None:
            cutoff = vmin_sim
        return cutoff, cutoff
    if source == "recommendedDensity":
        return (RECOMMENDED_DENSITY_VMIN if vmin is None else vmin), vmin_sim
    if source == "psDensity":
        return (PS_DENSITY_VMIN if vmin is None else vmin), vmin_sim
    raise ValueError(f"unknown mask source: {source}")


def _pct3(value: float) -> str:
    return f"{int(round(float(value) * 100)):03d}"


def mask_filename_suffix(source: str, vmin: float, vmin_sim: float | None) -> str | None:
    """Filename suffix from mask cutoffs. None only for -m recommended (fixed 0.6/0.4)."""
    if source == "recommended":
        return None
    if source == "tc+sim":
        sim = RECOMMENDED_VMIN_SIM if vmin_sim is None else vmin_sim
        return f"tc{_pct3(vmin)}sim{_pct3(sim)}"
    if source == "tc":
        return f"tc{_pct3(vmin)}"
    if source == "similarity":
        return f"sim{_pct3(vmin)}"
    if source == "recommendedDensity":
        return f"dens{_pct3(vmin)}"
    if source == "psDensity":
        return f"ps{_pct3(vmin)}"
    raise ValueError(f"unknown mask source: {source}")


def strip_mask_suffix(stem: str) -> str:
    """Remove trailing mask suffix from an HE5 stem."""
    return MASK_SUFFIX_RE.sub("", stem)


def apply_mask_suffix(path: Path, suffix: str | None) -> Path:
    """New HE5 path with mask suffix (strips a previous mask suffix). No suffix → stripped stem only."""
    path = Path(path)
    stem = strip_mask_suffix(path.stem)
    if not suffix:
        return path.with_name(f"{stem}.he5")
    return path.with_name(f"{stem}_{suffix}.he5")


def _iso_date(ymd):
    """Convert YYYYMMDD to YYYY-MM-DD."""
    s = str(ymd).strip()
    if isinstance(ymd, (bytes, np.bytes_)):
        s = ymd.decode("utf-8").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def _load_save_hdfeos5():
    """Prefer MinSAR additions/mintpy save_hdfeos5 over upstream MintPy."""
    minsar_home = os.environ.get("MINSAR_HOME", "")
    if minsar_home:
        he5_path = Path(minsar_home) / "additions" / "mintpy" / "save_hdfeos5.py"
        if he5_path.is_file():
            spec = importlib.util.spec_from_file_location("minsar_save_hdfeos5", he5_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    import mintpy.save_hdfeos5 as mod
    return mod


def he5_output_filename(metadata, update_mode=True, subset_mode=True, suffix=None):
    """MintPy/MiaplPy HE5 name via save_hdfeos5.get_output_filename."""
    mod = _load_save_hdfeos5()
    kwargs = {"update_mode": update_mode, "subset_mode": subset_mode, "suffix": suffix}
    if "template" in inspect.signature(mod.get_output_filename).parameters:
        return mod.get_output_filename(metadata, {}, **kwargs)
    return mod.get_output_filename(metadata, **kwargs)


def parse_dataset_name(name: str) -> dict:
    """Parse MinSAR dataset name like HawaiiPunaSweetsSenA124."""
    name = str(name).strip()
    match = DATASET_NAME_RE.search(name)
    if not match:
        return {"PROJECT_NAME": name}
    sat = match.group("sat").upper()
    if sat == "SEN":
        sat_key = "SEN"
        platform = "Sen"
    else:
        sat_key = sat
        platform = "Nisar" if sat == "NISAR" else sat
    pass_code = match.group("pass").upper()
    orbit = int(match.group("orbit"))
    orbit_direction = "ASCENDING" if pass_code == "A" else "DESCENDING"
    return {
        "PROJECT_NAME": name,
        "mission": SAT_TO_MISSION.get(sat_key, sat_key),
        "PLATFORM": platform,
        "ORBIT_DIRECTION": orbit_direction,
        "flight_direction": pass_code,
        "relative_orbit": orbit,
    }


def _normalize_orbit_direction(value) -> str | None:
    """Return ASCENDING/DESCENDING from A/D/asc/desc-like strings."""
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    if text.startswith("A"):
        return "ASCENDING"
    if text.startswith("D"):
        return "DESCENDING"
    return None


def _h5_scalar(group, name: str):
    """Return a decoded scalar from an h5py group dataset, or None."""
    if group is None or name not in group:
        return None
    obj = group[name]
    val = obj[()] if hasattr(obj, "shape") else obj
    if isinstance(val, (bytes, np.bytes_)):
        return val.decode("utf-8")
    if isinstance(val, np.generic):
        return val.item()
    return val


def _orbit_from_cslc(dataset_dir: Path) -> dict:
    """ORBIT_DIRECTION / relative_orbit from the first OPERA CSLC H5 under dataset_dir."""
    patterns = (
        dataset_dir / "data" / "OPERA*.h5",
        dataset_dir / "CSLC" / "OPERA*.h5",
        dataset_dir / "OPERA*.h5",
    )
    files: list[str] = []
    for pattern in patterns:
        files = sorted(glob.glob(str(pattern)))
        if files:
            break
    if not files:
        return {}
    out: dict = {}
    with h5py.File(files[0], "r") as hf:
        idg = hf.get("identification")
        direction = _normalize_orbit_direction(_h5_scalar(idg, "orbit_pass_direction"))
        track = _h5_scalar(idg, "track_number")
        if direction:
            out["ORBIT_DIRECTION"] = direction
            out["flight_direction"] = "A" if direction.startswith("A") else "D"
        if track is not None:
            out["relative_orbit"] = int(track)
    return out


def _orbit_from_project_config(dataset_dir: Path) -> dict:
    """relative_orbit / ORBIT_DIRECTION from sweets_config.yaml or *.template."""
    out: dict = {}
    sweets = dataset_dir / "sweets_config.yaml"
    if sweets.is_file():
        text = sweets.read_text(errors="replace")
        match = re.search(r"^\s*relativeOrbit:\s*(\d+)\s*$", text, re.MULTILINE)
        if match:
            out["relative_orbit"] = int(match.group(1))
    for tmpl in sorted(dataset_dir.glob("*.template")):
        text = tmpl.read_text(errors="replace")
        if "relative_orbit" not in out:
            match = re.search(r"^\s*asf\.relativeOrbit\s*=\s*(\d+)", text, re.MULTILINE)
            if match:
                out["relative_orbit"] = int(match.group(1))
        for key in ("asf.flightDirection", "flightDirection", "orbitDirection"):
            match = re.search(rf"^\s*{re.escape(key)}\s*=\s*(\S+)", text, re.MULTILINE | re.IGNORECASE)
            if not match:
                continue
            direction = _normalize_orbit_direction(match.group(1))
            if direction:
                out["ORBIT_DIRECTION"] = direction
                out["flight_direction"] = "A" if direction.startswith("A") else "D"
            break
    return out


def resolve_orbit_metadata(dataset_dir: Path, parsed: dict) -> dict:
    """Fill missing orbit fields from CSLC H5 or project config (ISCE3 AOI names)."""
    merged = dict(parsed)
    need_dir = not merged.get("ORBIT_DIRECTION")
    need_orbit = merged.get("relative_orbit") is None
    if not need_dir and not need_orbit:
        return merged
    for source in (_orbit_from_cslc(dataset_dir), _orbit_from_project_config(dataset_dir)):
        for key, value in source.items():
            if merged.get(key) is None:
                merged[key] = value
        if merged.get("ORBIT_DIRECTION") and merged.get("relative_orbit") is not None:
            break
    return merged


def infer_dataset_name(run_dir: Path) -> str:
    """Walk parents to the MinSAR dataset directory name."""
    for parent in [run_dir, *run_dir.parents]:
        if parent.name in SKIP_DIR_NAMES or not parent.name:
            continue
        if DATASET_NAME_RE.search(parent.name):
            return parent.name
    return run_dir.name if run_dir.name not in SKIP_DIR_NAMES else run_dir.resolve().name


def _is_dolphin_work_dir(path: Path) -> bool:
    """True for ``dolphin`` or auto-named dirs like ``dolphin_standard`` / ``dolphin_disps1``."""
    name = path.name
    return name == "dolphin" or name.startswith("dolphin_")


def resolve_run_paths(input_path: Path) -> tuple[Path, Path, Path]:
    """Return (dataset_dir, dolphin_dir, timeseries_dir).

    ``input_path`` is typically ``dolphin`` / ``dolphin_standard`` or an absolute path.
    Dataset name (HawaiiPunaSweetsSenA124) is taken from the parent folder.
    """
    path = input_path.expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Input path does not exist: {path}")
    if path.is_file():
        path = path.parent
    if path.name == "timeseries":
        ts_dir = path
        dolphin_dir = path.parent
        dataset_dir = dolphin_dir.parent if _is_dolphin_work_dir(dolphin_dir) else dolphin_dir
        return dataset_dir, dolphin_dir, ts_dir
    if (path / "timeseries").is_dir() and _is_dolphin_work_dir(path):
        return path.parent, path, path / "timeseries"
    if (path / "dolphin" / "timeseries").is_dir():
        return path, path / "dolphin", path / "dolphin" / "timeseries"
    if (path / "timeseries").is_dir():
        return path, path, path / "timeseries"
    raise FileNotFoundError(
        f"No timeseries/ directory in {path} (pass the dolphin dir, e.g. dolphin2he5.py dolphin)"
    )


def find_geometry_path(path=None):
    """Return a geometry directory next to ``path`` or a parent."""
    path = Path(path) if path else Path.cwd()
    for candidate in (path / "geometry", path.parent / "geometry", path.parent.parent / "geometry"):
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(f"No geometry directory found near {path}")


def _read_geotiff(path: Path) -> np.ndarray:
    with rasterio.open(path) as src:
        return src.read(1)


def _timeseries_tifs(ts_dir: Path) -> tuple[list[Path], list[Path]]:
    pair_files = sorted(
        p for p in ts_dir.iterdir()
        if p.suffix.lower() in {".tif", ".tiff"} and re.fullmatch(r"\d{8}_\d{8}", p.stem)
    )
    date_files = sorted(
        p for p in ts_dir.iterdir()
        if p.suffix.lower() in {".tif", ".tiff"} and re.fullmatch(r"\d{8}", p.stem)
    )
    return pair_files, date_files


def collect_timeseries(ts_dir: Path):
    """Stack Dolphin timeseries GeoTIFFs. Pair names get a zero reference slice."""
    pair_files, date_files = _timeseries_tifs(ts_dir)
    first = date_files or pair_files
    if not first:
        raise FileNotFoundError(f"No YYYYMMDD.tif or YYYYMMDD_YYYYMMDD.tif in {ts_dir}")

    with rasterio.open(first[0]) as src:
        height, width = src.height, src.width
        transform = src.transform
        crs = src.crs
        bounds = src.bounds

    slices = []
    if date_files:
        for path in date_files:
            slices.append((path.stem, _read_geotiff(path)))
    else:
        ref_dates = {p.stem.split("_")[0] for p in pair_files}
        if len(ref_dates) != 1:
            print(
                f"Warning: pair rasters do not share one reference date: {sorted(ref_dates)}"
            )
        ref_date = sorted(ref_dates)[0]
        slices.append((ref_date, np.zeros((height, width), dtype=np.float32)))
        for path in pair_files:
            _ref, sec = path.stem.split("_")
            slices.append((sec, _read_geotiff(path)))

    slices.sort(key=lambda item: item[0])
    date_list = np.array([item[0] for item in slices])
    stack = np.stack([np.asarray(item[1], dtype=np.float32) for item in slices])
    grid = {
        "LENGTH": height,
        "WIDTH": width,
        "transform": transform,
        "crs": crs,
        "bbox": bounds,
    }
    return stack, date_list, grid


def _first_existing_file(candidates) -> Path | None:
    for path in candidates:
        if Path(path).is_file():
            return Path(path)
    return None


def _missing_looked_for(candidates) -> str:
    paths = [str(path) for path in candidates]
    if len(paths) == 1:
        return paths[0]
    return f"{paths[0]} (also looked for: {', '.join(paths[1:])})"


def _geometry_dir(dataset_dir: Path, dolphin_dir: Path, ts_dir: Path) -> Path | None:
    for candidate in (
        dolphin_dir / "geometry",
        ts_dir / "geometry",
        dataset_dir / "geometry",
    ):
        if candidate.is_dir():
            return candidate
    try:
        return Path(find_geometry_path(ts_dir))
    except FileNotFoundError:
        return None


def _temporal_coherence_candidates(dolphin_dir: Path, ts_dir: Path) -> list[Path]:
    ifg_dir = dolphin_dir / "interferograms"
    return [
        ts_dir / "temporal_coherence_average.tif",
        ts_dir / "temporal_coherence.tif",
        ifg_dir / "*temporal*coherence*average*",
        ifg_dir / "temporal_coherence_*.tif",
    ]


def _watermask_candidates(dataset_dir: Path, dolphin_dir: Path, ts_dir: Path) -> list[Path]:
    return [
        ts_dir / "warped_watermask.tif",
        dolphin_dir / "unwrapped" / "warped_watermask.tif",
        dolphin_dir / "warped_watermask.tif",
        dataset_dir / "watermask.tif",
    ]


def read_watermask(path: Path, shape: tuple[int, int]) -> np.ndarray:
    """Load a water mask GeoTIFF or NetCDF ``water_mask`` on the given grid."""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Watermask not found: {path}")
    suffix = path.suffix.lower()
    if suffix in {".tif", ".tiff"}:
        return _read_required_tif(path, shape)
    if suffix == ".nc":
        return _read_watermask_nc(path, shape)
    raise ValueError(f"Unsupported watermask format {path.suffix} (use .tif or .nc): {path}")


def _read_watermask_nc(path: Path, shape: tuple[int, int]) -> np.ndarray:
    with h5py.File(path, "r") as f:
        if "water_mask" not in f:
            raise ValueError(f"{path} has no water_mask dataset")
        data = np.asarray(f["water_mask"][:], dtype=np.float32)
    if data.ndim == 3:
        data = data[0]
    if data.ndim != 2:
        raise ValueError(f"{path} water_mask has shape {data.shape}, expected 2D matching {shape}")
    if tuple(data.shape) != tuple(shape):
        raise ValueError(f"{path} water_mask has shape {data.shape}, expected {shape}")
    return data


def _glob_existing(pattern: Path) -> list[Path]:
    return [Path(path) for path in sorted(glob.glob(str(pattern)))]


def resolve_required_files(
    dataset_dir: Path,
    dolphin_dir: Path,
    ts_dir: Path,
    watermask_path: Path | None = None,
) -> dict:
    """Locate required Dolphin rasters. Raise FileNotFoundError listing missing paths."""
    missing = []
    files = {}

    pair_files, date_files = _timeseries_tifs(ts_dir)
    ts_files = date_files or pair_files
    if ts_files:
        files["timeseries"] = ts_files
    else:
        missing.append(str(ts_dir / "YYYYMMDD*.tif"))

    temp_files = []
    for candidate in (
        ts_dir / "temporal_coherence_average.tif",
        ts_dir / "temporal_coherence.tif",
    ):
        if candidate.is_file():
            temp_files = [candidate]
            break
    if not temp_files:
        ifg_dir = dolphin_dir / "interferograms"
        temp_files = _glob_existing(ifg_dir / "*temporal*coherence*average*")
        if not temp_files:
            temp_files = _glob_existing(ifg_dir / "temporal_coherence_*.tif")
    if temp_files:
        files["temporal_coherence"] = temp_files
    else:
        missing.append(_missing_looked_for(_temporal_coherence_candidates(dolphin_dir, ts_dir)))

    if watermask_path is not None:
        wm = Path(watermask_path).expanduser().resolve()
        if not wm.is_file():
            raise FileNotFoundError(f"Watermask not found: {wm}")
        files["watermask"] = wm
    else:
        watermask = _first_existing_file(_watermask_candidates(dataset_dir, dolphin_dir, ts_dir))
        if watermask is not None:
            files["watermask"] = watermask
        else:
            missing.append(_missing_looked_for(_watermask_candidates(dataset_dir, dolphin_dir, ts_dir)))

    conn_path = ts_dir / "conncomp_intersection.tif"
    if conn_path.is_file():
        files["conncomp"] = conn_path
    else:
        missing.append(str(conn_path))

    geom_dir = _geometry_dir(dataset_dir, dolphin_dir, ts_dir)
    geom_expected = geom_dir if geom_dir is not None else dolphin_dir / "geometry"
    files["geometry_dir"] = geom_dir
    for key, name in (
        ("height", "height.tif"),
        ("los_east", "los_east.tif"),
        ("los_north", "los_north.tif"),
    ):
        path = geom_expected / name
        if path.is_file():
            files[key] = path
        else:
            missing.append(str(path))

    shadow_path = geom_expected / "layover_shadow_mask.tif"
    files["shadow"] = shadow_path if shadow_path.is_file() else None
    avg_paths = _glob_existing(dolphin_dir / "interferograms" / "*.int.cor.tif")
    files["avg_spatial"] = avg_paths or None
    sim_paths = _glob_existing(dolphin_dir / "interferograms" / "similarity_full_*.tif")
    if not sim_paths:
        sim_paths = _glob_existing(dolphin_dir / "interferograms" / "similarity_*.tif")
        sim_paths = [p for p in sim_paths if "full" not in p.name]
    files["similarity"] = sim_paths or None
    ref_path = ts_dir / "reference_point.txt"
    files["reference_point"] = ref_path if ref_path.is_file() else None

    if missing:
        raise FileNotFoundError("missing required files:\n  " + "\n  ".join(missing))
    return files


def _read_required_tif(path: Path, shape: tuple[int, int]) -> np.ndarray:
    data = _read_geotiff(path)
    if data.shape != tuple(shape):
        raise ValueError(f"{path} has shape {data.shape}, expected {shape}")
    return data.astype(np.float32, copy=False)


def _mean_matching_tif(paths, shape: tuple[int, int], required: bool) -> np.ndarray | None:
    arrays = []
    first_bad = None
    for path in paths:
        data = _read_geotiff(Path(path))
        if data.shape == shape:
            arrays.append(data.astype(np.float32))
        elif first_bad is None:
            first_bad = (Path(path), data.shape)
    if arrays:
        return np.nanmean(np.stack(arrays), axis=0)
    if required:
        if first_bad is not None:
            path, got = first_bad
            raise ValueError(f"{path} has shape {got}, expected {shape}")
        raise ValueError(f"no rasters matched expected shape {shape}")
    return None


def los_vector_to_angles(east: np.ndarray, north: np.ndarray):
    """MintPy incidence and azimuth angle (degree) of the unit vector from ground to satellite.

    Azimuth is anti-clockwise from north. Incidence is from the ellipsoid normal, without terrain slope.
    """
    valid = (east != 0) | (north != 0)
    incidence = np.where(valid, np.rad2deg(np.arcsin(np.clip(np.hypot(east, north), 0, 1))), np.nan)
    azimuth = np.where(valid, np.rad2deg(np.arctan2(-east, north)), np.nan)
    return incidence.astype(np.float32), azimuth.astype(np.float32)


def load_quality_layers(
    dataset_dir: Path,
    dolphin_dir: Path,
    ts_dir: Path,
    shape: tuple[int, int],
    files: dict | None = None,
):
    """Load required mask/geometry layers. Missing required files raise FileNotFoundError."""
    if files is None:
        files = resolve_required_files(dataset_dir, dolphin_dir, ts_dir)

    temp_paths = files["temporal_coherence"]
    if len(temp_paths) == 1:
        temp_coh = _read_required_tif(temp_paths[0], shape)
    else:
        temp_coh = _mean_matching_tif(temp_paths, shape, required=True)

    watermask = read_watermask(files["watermask"], shape)
    conncomp = _read_required_tif(files["conncomp"], shape)
    height = _read_required_tif(files["height"], shape)
    los_east = _read_required_tif(files["los_east"], shape)
    los_north = _read_required_tif(files["los_north"], shape)
    incidence, azimuth = los_vector_to_angles(los_east, los_north)

    shadow = None
    if files["shadow"] is not None:
        shadow = same_shape(_read_geotiff(files["shadow"]), shape)
    avg_coh = None
    if files["avg_spatial"]:
        avg_coh = _mean_matching_tif(files["avg_spatial"], shape, required=False)
    phase_sim = None
    if files.get("similarity"):
        if len(files["similarity"]) == 1:
            phase_sim = same_shape(_read_geotiff(files["similarity"][0]), shape)
        else:
            phase_sim = _mean_matching_tif(files["similarity"], shape, required=False)

    return {
        "temporal_coherence": temp_coh,
        "avg_spatial_coherence": avg_coh,
        "phase_similarity": phase_sim,
        "watermask": watermask,
        "conncomp": conncomp,
        "recommended_density": None,
        "persistent_scatterer_density": None,
        "shadow": shadow,
        "height": height,
        "incidence": incidence,
        "azimuth": azimuth,
        "geometry_dir": files["geometry_dir"],
        "files": files,
    }


def same_shape(arr, shape):
    if arr is None:
        return None
    if np.asarray(arr).shape != tuple(shape):
        print(f"Warning: skip raster with shape {np.asarray(arr).shape}, expected {shape}")
        return None
    return arr


def reference_yx_from_he5(he5_path: Path) -> tuple[int, int] | None:
    """MintPy REF_Y/REF_X from an existing HE5 (root or timeseries group attrs)."""
    he5_path = Path(he5_path)
    with h5py.File(he5_path, "r") as f:
        candidates = [f]
        if HE5_TS_GROUP in f:
            candidates.append(f[HE5_TS_GROUP])
        if HE5_OBS in f:
            candidates.append(f[HE5_OBS])
        for obj in candidates:
            ry = _he5_attr_str(obj.attrs, "REF_Y")
            rx = _he5_attr_str(obj.attrs, "REF_X")
            if ry and rx:
                return int(float(ry)), int(float(rx))
    return None


def build_mask(
    shape,
    stack,
    quality,
    source="recommended",
    vmin=0.6,
    vmin_sim=0.4,
    ref_yx: tuple[int, int] | None = None,
) -> np.ndarray:
    """Build quality/mask from base layers (water, finite, all-zero) plus -m rule."""
    mask = np.ones(shape, dtype=bool)
    watermask = quality.get("watermask")
    if watermask is not None and np.asarray(watermask).shape == shape:
        mask &= np.asarray(watermask) != 0

    if stack is not None:
        arr = np.asarray(stack)
        if arr.ndim == 3:
            # All dates must be finite for InsarMaps ingest (hdfeos5_2json_mbtiles
            # skips NaN only on the first date; NaN in later dates breaks JSON).
            mask &= np.all(np.isfinite(arr), axis=0)
            # Dolphin unwrap nodata is 0.0, not NaN. Exact zeros on every date are
            # not a real time series (the reference epoch is 0 for all pixels, but
            # other dates are not). OPERA writes those as NaN in the product.
            zero_all = np.all(arr == 0, axis=0)
            if ref_yx is not None:
                ry, rx = ref_yx
                if 0 <= ry < shape[0] and 0 <= rx < shape[1] and zero_all[ry, rx]:
                    zero_all[ry, rx] = False
                    print(
                        f"All-zero:   keep REF_Y={ry} REF_X={rx} "
                        "(spatial reference; zero on every date)"
                    )
            n_zero = int(np.count_nonzero(zero_all))
            if n_zero:
                print(f"All-zero:   drop {n_zero} pixels with displacement 0 on every date")
            mask &= ~zero_all
        else:
            mask &= np.isfinite(arr[0])

    if source in ("recommended", "tc+sim"):
        tc = quality.get("temporal_coherence")
        sim = quality.get("phase_similarity")
        if tc is None or np.asarray(tc).shape != shape:
            raise ValueError(f"-m {source} requires temporal coherence")
        if sim is None or np.asarray(sim).shape != shape:
            raise ValueError(f"-m {source} requires phase similarity")
        tc = np.asarray(tc)
        sim = np.asarray(sim)
        sim_cut = RECOMMENDED_VMIN_SIM if vmin_sim is None else vmin_sim
        # OPERA: keep unless both are below cutoffs (TC high OR similarity high)
        mask &= ~((tc < vmin) & (sim < sim_cut))
    elif source == "tc":
        tc = quality.get("temporal_coherence")
        if tc is None or np.asarray(tc).shape != shape:
            raise ValueError("-m tc requires temporal coherence")
        tc = np.asarray(tc)
        mask &= np.isfinite(tc) & (tc > vmin)
    elif source == "similarity":
        sim = quality.get("phase_similarity")
        if sim is None or np.asarray(sim).shape != shape:
            raise ValueError("-m similarity requires phase similarity")
        sim = np.asarray(sim)
        mask &= np.isfinite(sim) & (sim > vmin)
    elif source == "recommendedDensity":
        dens = quality.get("recommended_density")
        if dens is None or np.asarray(dens).shape != shape:
            raise ValueError(
                "-m recommendedDensity requires quality/recommendedDensity "
                "(OPERA DISP per-date recommended_mask; not available for sweets/dolphin)"
            )
        dens = np.asarray(dens)
        mask &= np.isfinite(dens) & (dens >= vmin)
    elif source == "psDensity":
        dens = quality.get("persistent_scatterer_density")
        if dens is None or np.asarray(dens).shape != shape:
            raise ValueError(
                "-m psDensity requires quality/persistentScattererDensity "
                "(OPERA DISP persistent_scatterer_mask; not available for sweets/dolphin). "
                "Re-run dolphin2he5.py on the *-stack.nc to add that layer"
            )
        dens = np.asarray(dens)
        mask &= np.isfinite(dens) & (dens > vmin)
    else:
        raise ValueError(f"unknown mask source: {source}")
    return mask


def apply_mask_to_displacement(stack: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """NaN-fill masked pixels in a displacement cube (MintPy mask: True = valid)."""
    out = np.asarray(stack, dtype=np.float32).copy()
    m = np.asarray(mask, dtype=bool)
    if out.ndim == 3 and m.ndim == 2:
        out[:, ~m] = np.nan
    return out


def read_reference_point(ts_dir: Path, shape: tuple[int, int]) -> tuple[int, int] | None:
    ref_file = ts_dir / "reference_point.txt"
    if not ref_file.is_file():
        return None
    text = ref_file.read_text().strip().replace(" ", "")
    if "," not in text:
        return None
    row_s, col_s = text.split(",", 1)
    row, col = int(float(row_s)), int(float(col_s))
    if not (0 <= row < shape[0] and 0 <= col < shape[1]):
        raise ValueError(
            f"reference_point.txt ({row},{col}) outside grid {shape} in {ref_file}"
        )
    return row, col


def read_correction_log(correction_dir: Path, kind: str) -> dict:
    """method, weather_model, reference_date, era5_dates and uncorrected_dates written by dolphin_tropo.py (kind tropo) or dolphin_iono.py (kind iono)."""
    log = correction_dir / f"{kind}.log"
    if not log.is_file():
        raise FileNotFoundError(f"Missing {log} (run dolphin_{kind}.py first)")
    info = {}
    for line in log.read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("method", "weather_model", "reference_date", "era5_dates", "uncorrected_dates"):
            info[key] = value.strip()
    return info


DERAMP_CHOICES = ("no", "linear", "quadratic")
# enough pixels for a stable fit of six coefficients, without the cost of the full grid
DERAMP_MAX_FIT_PIXELS = 1_000_000


def _ramp_terms(rows, cols, shape: tuple[int, int], ramp: str) -> list:
    """Ramp terms 1, x, y (and x², y², xy for quadratic) on coordinates scaled to 0-1."""
    y = rows / max(shape[0] - 1, 1)
    x = cols / max(shape[1] - 1, 1)
    terms = [np.ones_like(x * y), x, y]
    if ramp == "quadratic":
        terms += [x * x, y * y, x * y]
    return terms


def _ramp_design(rows: np.ndarray, cols: np.ndarray, shape: tuple[int, int], ramp: str) -> np.ndarray:
    return np.stack(np.broadcast_arrays(*_ramp_terms(rows, cols, shape, ramp)), axis=-1)


def remove_ramp(stack: np.ndarray, mask: np.ndarray, ref_yx: tuple[int, int], ramp: str) -> np.ndarray:
    """Subtract from each date a linear or quadratic ramp fitted over mask, zero at ref_yx. Zero stays zero (dolphin nodata)."""
    if ramp not in DERAMP_CHOICES:
        raise ValueError(f"unknown --deramp {ramp!r} (choices: {', '.join(DERAMP_CHOICES)})")
    if ramp == "no":
        return stack
    shape = stack.shape[1:]
    # broadcast column and row vectors: the full-grid design matrix would take GBs at fine resolution
    rows_all = np.arange(shape[0], dtype=np.float32)[:, None]
    cols_all = np.arange(shape[1], dtype=np.float32)[None, :]
    terms_all = _ramp_terms(rows_all, cols_all, shape, ramp)
    design_ref = _ramp_design(np.float32(ref_yx[0]), np.float32(ref_yx[1]), shape, ramp)
    rng = np.random.default_rng(0)
    deramped = stack.astype(np.float32, copy=True)
    for index in range(stack.shape[0]):
        layer = deramped[index]
        has_data = np.isfinite(layer) & (layer != 0)
        rows, cols = np.nonzero(mask & has_data)
        if len(rows) < design_ref.size * 10:
            continue
        if len(rows) > DERAMP_MAX_FIT_PIXELS:
            pick = rng.choice(len(rows), DERAMP_MAX_FIT_PIXELS, replace=False)
            rows, cols = rows[pick], cols[pick]
        design = _ramp_design(rows.astype(np.float32), cols.astype(np.float32), shape, ramp)
        coefficients, *_ = np.linalg.lstsq(design, layer[rows, cols], rcond=None)
        ramp_surface = sum(c * t for c, t in zip(coefficients, terms_all)) - design_ref @ coefficients
        layer[has_data] -= ramp_surface[has_data].astype(np.float32)
    return deramped


def subtract_corrections(stack: np.ndarray, date_list, correction_dir: Path, ref_yx: tuple[int, int], kind: str):
    """Subtract the corrections of dolphin_tropo.py or dolphin_iono.py, re-referenced to ref_yx, from the displacement stack.

    Zero stays zero (dolphin nodata). Dates in the log's uncorrected_dates stay as they are.
    Returns (stack, uncorrected) where uncorrected marks pixels with data but no correction on some corrected date.
    """
    dates = [d.decode("utf-8") if isinstance(d, (bytes, np.bytes_)) else str(d) for d in date_list]
    info = read_correction_log(correction_dir, kind)
    if info.get("reference_date") != dates[0]:
        raise ValueError(f"Corrections in {correction_dir} are relative to {info.get('reference_date')}, time series starts {dates[0]}")
    files = {}
    for date in dates[1:]:
        matches = sorted(correction_dir.glob(f"{kind}_correction_{date}*.tif"))
        if matches:
            files[date] = matches[0]
    without_model_data = set(info.get("uncorrected_dates", "").split())
    missing = [d for d in dates[1:] if d not in files and d not in without_model_data]
    if missing:
        raise FileNotFoundError(f"No {kind} correction in {correction_dir} for: {' '.join(missing)}")

    row, col = ref_yx
    corrected = stack.astype(np.float32, copy=True)
    uncorrected = np.zeros(stack.shape[1:], dtype=bool)
    for index, date in enumerate(dates[1:], start=1):
        if date not in files:
            continue
        with rasterio.open(files[date]) as src:
            correction = src.read(1).astype(np.float32)
            nodata = src.nodata
        if correction.shape != stack.shape[1:]:
            raise ValueError(f"{files[date].name} is {correction.shape}, time series is {stack.shape[1:]}")
        if nodata is not None and not np.isnan(nodata):
            correction[correction == nodata] = np.nan
        if not np.isfinite(correction[row, col]):
            raise ValueError(f"{files[date].name} has no value at the reference point ({row},{col})")
        correction -= correction[row, col]
        has_data = np.isfinite(corrected[index]) & (corrected[index] != 0)
        valid = has_data & np.isfinite(correction)
        corrected[index][valid] -= correction[valid]
        uncorrected |= has_data & ~valid
    return corrected, uncorrected


def latlon_grids(grid: dict) -> tuple[np.ndarray, np.ndarray]:
    """2D WGS84 lat/lon for each pixel center from the native GeoTIFF CRS."""
    length, width = int(grid["LENGTH"]), int(grid["WIDTH"])
    transform = grid["transform"]
    rows, cols = np.meshgrid(np.arange(length), np.arange(width), indexing="ij")
    xs, ys = rasterio_xy(transform, rows, cols, offset="center")
    # rasterio 1.4+ and pyproj flatten 2-D inputs; restore (length, width)
    xs = np.asarray(xs, dtype=np.float64).reshape(length, width)
    ys = np.asarray(ys, dtype=np.float64).reshape(length, width)
    crs = grid["crs"]
    if crs is None or crs.to_epsg() == 4326 or (crs.is_geographic if hasattr(crs, "is_geographic") else False):
        return ys.astype(np.float32), xs.astype(np.float32)
    lon, lat = utm_to_lonlat(xs, ys, crs)
    lat_a = np.asarray(lat, dtype=np.float32).reshape(length, width)
    lon_a = np.asarray(lon, dtype=np.float32).reshape(length, width)
    return lat_a, lon_a


def snwe_wkt(south, north, west, east) -> str:
    return (
        f"POLYGON(({west} {south},{west} {north},{east} {north},"
        f"{east} {south},{west} {south}))"
    )


def degree_geotransform(latitude: np.ndarray, longitude: np.ndarray) -> dict:
    """MintPy Y_FIRST/X_FIRST are the UL corner; input lat/lon are pixel centers."""
    lat_c = float(latitude[0, 0])
    lon_c = float(longitude[0, 0])
    x_step = float(longitude[0, 1] - longitude[0, 0]) if longitude.shape[1] > 1 else 0.0
    y_step = float(latitude[1, 0] - latitude[0, 0]) if latitude.shape[0] > 1 else 0.0
    return {
        "X_FIRST": str(lon_c - 0.5 * x_step),
        "Y_FIRST": str(lat_c - 0.5 * y_step),
        "X_STEP": str(x_step),
        "Y_STEP": str(y_step),
        "X_UNIT": "degrees",
        "Y_UNIT": "degrees",
    }


def corner_attrs(latitude: np.ndarray, longitude: np.ndarray) -> dict:
    """LAT/LON_REF1..4: first-line near/far, last-line near/far."""
    return {
        "LAT_REF1": str(float(latitude[0, 0])),
        "LON_REF1": str(float(longitude[0, 0])),
        "LAT_REF2": str(float(latitude[0, -1])),
        "LON_REF2": str(float(longitude[0, -1])),
        "LAT_REF3": str(float(latitude[-1, 0])),
        "LON_REF3": str(float(longitude[-1, 0])),
        "LAT_REF4": str(float(latitude[-1, -1])),
        "LON_REF4": str(float(longitude[-1, -1])),
    }


# Continuous layers. Masks and labels stay nearest so class ids are not blended.
_BILINEAR_LAYERS = (
    "temporal_coherence",
    "avg_spatial_coherence",
    "phase_similarity",
    "recommended_density",
    "persistent_scatterer_density",
    "dem_err",
    "height",
    "incidence",
    "azimuth",
)
_NEAREST_LAYERS = ("shadow", "watermask", "conncomp")


def _crs_is_geographic(crs) -> bool:
    """True for missing CRS, EPSG:4326, or any geographic CRS."""
    if crs is None:
        return True
    if getattr(crs, "is_geographic", False):
        return True
    try:
        return crs.to_epsg() == 4326
    except Exception:
        return False


def _rasterio_crs(crs):
    """rasterio CRS from a rasterio or pyproj CRS."""
    if isinstance(crs, rasterio.crs.CRS):
        return crs
    return rasterio.crs.CRS.from_wkt(crs.to_wkt())


def _meters_per_degree(lat_deg: float) -> tuple[float, float]:
    """Meridional and prime-vertical meters per degree at lat_deg."""
    lat = np.deg2rad(float(lat_deg))
    m_lat = 111132.92 - 559.82 * np.cos(2.0 * lat) + 1.175 * np.cos(4.0 * lat)
    m_lon = 111412.84 * np.cos(lat) - 93.5 * np.cos(3.0 * lat)
    return float(m_lat), float(m_lon)


def _matches_grid(arr, height: int, width: int) -> bool:
    if arr is None:
        return False
    shape = np.asarray(arr).shape
    return len(shape) in (2, 3) and shape[-2:] == (height, width)


def _warp_plane(src, src_transform, src_crs, dst_transform, dst_crs, dst_shape, resampling, fill, nodata):
    """Warp one 2D band. Destination starts as fill; samples outside the source stay fill."""
    dst = np.full(dst_shape, fill, dtype=np.float32)
    kwargs = {}
    if nodata is not None:
        kwargs["src_nodata"] = nodata
        kwargs["dst_nodata"] = nodata
    reproject(
        source=np.ascontiguousarray(src, dtype=np.float32),
        destination=dst,
        src_transform=src_transform,
        src_crs=src_crs,
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        resampling=resampling,
        **kwargs,
    )
    return dst


def _warp_array(arr, src_transform, src_crs, dst_transform, dst_crs, dst_shape, resampling, fill, nodata):
    """Warp a 2D array or a (time, y, x) cube."""
    data = np.asarray(arr)
    if data.ndim == 2:
        return _warp_plane(
            data, src_transform, src_crs, dst_transform, dst_crs, dst_shape, resampling, fill, nodata
        )
    bands = [
        _warp_plane(
            data[i], src_transform, src_crs, dst_transform, dst_crs, dst_shape, resampling, fill, nodata
        )
        for i in range(data.shape[0])
    ]
    return np.stack(bands, axis=0)


def _warp_nearest(arr, src_transform, src_crs, dst_transform, dst_crs, dst_shape):
    """Nearest-neighbor warp. Float bands keep NaN; integer bands fill outside with 0."""
    src = np.asarray(arr)
    if np.issubdtype(src.dtype, np.floating):
        return _warp_array(
            src, src_transform, src_crs, dst_transform, dst_crs, dst_shape,
            Resampling.nearest, np.nan, np.nan,
        )
    warped = _warp_array(
        src, src_transform, src_crs, dst_transform, dst_crs, dst_shape,
        Resampling.nearest, 0.0, None,
    )
    return np.rint(warped).astype(src.dtype)


def _ref_on_degree_grid(ref_lat, ref_lon, west, north, dlon, dlat, n_row, n_col, mask):
    """Nearest output pixel to a source lat/lon, then the nearest valid mask pixel."""
    col = int(np.round((ref_lon - west) / dlon - 0.5))
    row = int(np.round((north - ref_lat) / dlat - 0.5))
    row = int(np.clip(row, 0, n_row - 1))
    col = int(np.clip(col, 0, n_col - 1))
    if mask is None or mask[row, col]:
        return row, col
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return row, col
    k = int(np.argmin((ys - row) ** 2 + (xs - col) ** 2))
    return int(ys[k]), int(xs[k])


def geographic_grid(src_transform, src_crs, height, width):
    """EPSG:4326 grid covering a projected raster, with the pixel size of the source in metres.

    Returns (dst_crs, dst_transform, (n_row, n_col)).
    """
    dst_crs = rasterio.crs.CRS.from_epsg(4326)
    dx_m = float(np.hypot(src_transform.a, src_transform.d))
    dy_m = float(np.hypot(src_transform.b, src_transform.e))
    if dx_m <= 0.0 or dy_m <= 0.0:
        raise ValueError(f"source pixel size must be positive, got dx={dx_m} dy={dy_m}")

    corners = ((0, 0), (width, 0), (width, height), (0, height))
    xs, ys = [], []
    for col, row in corners:
        x, y = src_transform * (col, row)
        xs.append(x)
        ys.append(y)
    lons, lats = warp_transform(src_crs, dst_crs, xs, ys)
    west, east = float(np.min(lons)), float(np.max(lons))
    south, north = float(np.min(lats)), float(np.max(lats))
    m_lat, m_lon = _meters_per_degree(float(np.mean(lats)))
    dlat = dy_m / m_lat
    dlon = dx_m / m_lon
    n_col = max(1, int(np.ceil((east - west) / dlon - 1e-9)))
    n_row = max(1, int(np.ceil((north - south) / dlat - 1e-9)))
    dst_transform = Affine.translation(west, north) * Affine.scale(dlon, -dlat)
    return dst_crs, dst_transform, (n_row, n_col)


def regrid_to_geographic(stack, mask, quality, latitude, longitude, grid, ref_y, ref_x):
    """Resample a projected raster onto a regular WGS84 grid.

    MintPy places geocoded data with Y_FIRST/X_STEP only, so each row must be
    one latitude. UTM rows are not parallels; resampling is required. A grid
    that is already geographic is returned unchanged.
    """
    crs = grid.get("crs")
    if _crs_is_geographic(crs):
        return stack, mask, quality, latitude, longitude, grid, int(ref_y), int(ref_x)

    src_transform = grid["transform"]
    height, width = int(grid["LENGTH"]), int(grid["WIDTH"])
    src_crs = _rasterio_crs(crs)
    dst_crs, dst_transform, dst_shape = geographic_grid(src_transform, src_crs, height, width)
    n_row, n_col = dst_shape
    west, north, dlon, dlat = dst_transform.c, dst_transform.f, dst_transform.a, -dst_transform.e

    stack_out = _warp_array(
        stack, src_transform, src_crs, dst_transform, dst_crs, dst_shape,
        Resampling.bilinear, np.nan, np.nan,
    )
    mask_f = _warp_array(
        np.asarray(mask, dtype=np.float32), src_transform, src_crs, dst_transform, dst_crs, dst_shape,
        Resampling.nearest, 0.0, None,
    )
    mask_out = mask_f >= 0.5

    quality_out = dict(quality)
    for key in _BILINEAR_LAYERS:
        arr = quality.get(key)
        if not _matches_grid(arr, height, width):
            continue
        quality_out[key] = _warp_array(
            arr, src_transform, src_crs, dst_transform, dst_crs, dst_shape,
            Resampling.bilinear, np.nan, np.nan,
        )
    for key in _NEAREST_LAYERS:
        arr = quality.get(key)
        if not _matches_grid(arr, height, width):
            continue
        quality_out[key] = _warp_nearest(
            arr, src_transform, src_crs, dst_transform, dst_crs, dst_shape
        )

    cols = np.arange(n_col, dtype=np.float64)
    rows = np.arange(n_row, dtype=np.float64)
    lon_out = np.broadcast_to(west + (cols + 0.5) * dlon, dst_shape).copy()
    lat_out = np.broadcast_to((north - (rows + 0.5) * dlat)[:, np.newaxis], dst_shape).copy()

    ref_y, ref_x = int(ref_y), int(ref_x)
    if not (0 <= ref_y < height and 0 <= ref_x < width):
        ref_y, ref_x = height // 2, width // 2
    x_c, y_c = src_transform * (ref_x + 0.5, ref_y + 0.5)
    ref_lon_a, ref_lat_a = warp_transform(src_crs, dst_crs, [x_c], [y_c])
    new_y, new_x = _ref_on_degree_grid(
        float(ref_lat_a[0]), float(ref_lon_a[0]), west, north, dlon, dlat, n_row, n_col, mask_out
    )

    src_epsg = src_crs.to_epsg()
    src_label = f"EPSG:{src_epsg}" if src_epsg else src_crs.to_string()
    print(
        f"Regrid:     {height}x{width} {src_label} -> {n_row}x{n_col} EPSG:4326"
        f"  dlat={dlat:.8f} dlon={dlon:.8f}"
    )
    print(f"Regrid:     REF pixel ({ref_y}, {ref_x}) -> ({new_y}, {new_x})")

    new_grid = {
        "LENGTH": n_row,
        "WIDTH": n_col,
        "transform": dst_transform,
        "crs": CRS.from_epsg(4326),
        "bbox": None,
    }
    return stack_out, mask_out, quality_out, lat_out, lon_out, new_grid, new_y, new_x


def refresh_geo_metadata(metadata, latitude, longitude, ref_y, ref_x) -> dict:
    """Overwrite MintPy geo attributes so they match a regular lat/lon grid."""
    lat = np.asarray(latitude)
    lon = np.asarray(longitude)
    south = float(lat[-1, 0])
    north = float(lat[0, 0])
    west = float(lon[0, 0])
    east = float(lon[0, -1])
    if south > north:
        south, north = north, south
    if west > east:
        west, east = east, west
    footprint = snwe_wkt(south, north, west, east)
    metadata.update(degree_geotransform(lat, lon))
    metadata.update(corner_attrs(lat, lon))
    metadata["LENGTH"] = str(lat.shape[0])
    metadata["WIDTH"] = str(lon.shape[1])
    metadata["REF_Y"] = str(int(ref_y))
    metadata["REF_X"] = str(int(ref_x))
    metadata["REF_LAT"] = float(lat[int(ref_y), int(ref_x)])
    metadata["REF_LON"] = float(lon[int(ref_y), int(ref_x)])
    metadata["data_footprint"] = footprint
    metadata["scene_footprint"] = footprint
    return metadata


def _latlon_is_axis_aligned(latitude, longitude, tol_deg: float = 1e-5) -> bool:
    """True when each row is one latitude and each column is one longitude."""
    lat = np.asarray(latitude, dtype=np.float64)
    lon = np.asarray(longitude, dtype=np.float64)
    if lat.ndim == 1 and lon.ndim == 1:
        return True
    if lat.ndim != 2 or lon.ndim != 2 or lat.shape != lon.shape:
        return False
    if not (np.isfinite(lat).any() and np.isfinite(lon).any()):
        return False
    if lat.shape[1] > 1:
        row_span = np.nanmax(lat, axis=1) - np.nanmin(lat, axis=1)
        if float(np.nanmax(row_span)) > tol_deg:
            return False
    if lon.shape[0] > 1:
        col_span = np.nanmax(lon, axis=0) - np.nanmin(lon, axis=0)
        if float(np.nanmax(col_span)) > tol_deg:
            return False
    return True


def geographic_xy_from_latlon(latitude, longitude):
    """Pixel-center longitude/latitude axes, EPSG:4326, and GDAL affine."""
    lat = np.asarray(latitude, dtype=np.float64)
    lon = np.asarray(longitude, dtype=np.float64)
    if lat.ndim == 1 and lon.ndim == 1:
        y, x = lat, lon
    else:
        y = np.nanmean(lat, axis=1)
        x = np.nanmean(lon, axis=0)
    dx = float(x[1] - x[0]) if x.size > 1 else 0.0
    dy = float(y[1] - y[0]) if y.size > 1 else 0.0
    transform = Affine.translation(float(x[0]) - dx / 2.0, float(y[0]) - dy / 2.0) * Affine.scale(dx, dy)
    return x, y, CRS.from_epsg(4326), transform


def read_dolphin_wavelength(dataset_dir: Path, dolphin_dir: Path, ts_dir: Path) -> float | None:
    name = "dolphin_config.yaml" if dolphin_dir.name == "dolphin" else f"{dolphin_dir.name}_config.yaml"
    for cfg in (
        dataset_dir / name,
        dolphin_dir / "dolphin_config.yaml",
        ts_dir / "dolphin_config.yaml",
        dataset_dir / "dolphin_config.yaml",
    ):
        if not cfg.is_file():
            continue
        text = cfg.read_text(errors="replace")
        match = re.search(r"^\s*wavelength:\s*([0-9.eE+-]+)", text, re.MULTILINE)
        if match:
            return float(match.group(1))
    return None


def read_dolphin_unwrap_method(dataset_dir: Path, dolphin_dir: Path) -> str | None:
    """unwrap_method (lower case) from the dolphin config YAML of this dolphin directory."""
    name = "dolphin_config.yaml" if dolphin_dir.name == "dolphin" else f"{dolphin_dir.name}_config.yaml"
    for cfg in (dataset_dir / name, dolphin_dir / "dolphin_config.yaml"):
        if not cfg.is_file():
            continue
        match = re.search(r"^\s*unwrap_method:\s*(\w+)", cfg.read_text(errors="replace"), re.MULTILINE)
        if match:
            return match.group(1).lower()
    return None


def _config_yx(text: str, key: str) -> tuple[int, int] | None:
    """(y, x) integers of a dolphin config block such as strides: or half_window:."""
    match = re.search(rf"^\s*{key}:\s*$", text, re.MULTILINE)
    if not match:
        return None
    block = text[match.end():]
    y_val = re.search(r"^\s*y:\s*(\d+)", block, re.MULTILINE)
    x_val = re.search(r"^\s*x:\s*(\d+)", block, re.MULTILINE)
    if not (y_val and x_val):
        return None
    return int(y_val.group(1)), int(x_val.group(1))


def read_dolphin_window_strides(dataset_dir: Path, dolphin_dir: Path) -> str | None:
    """<ministack size>-<window az>-<window rg>-<stride az>-<stride rg> from the dolphin config YAML (full window = 2 * half + 1)."""
    name = "dolphin_config.yaml" if dolphin_dir.name == "dolphin" else f"{dolphin_dir.name}_config.yaml"
    for cfg in (dataset_dir / name, dolphin_dir / "dolphin_config.yaml"):
        if not cfg.is_file():
            continue
        text = cfg.read_text(errors="replace")
        half_window = _config_yx(text, "half_window")
        strides = _config_yx(text, "strides")
        ministack = re.search(r"^\s*ministack_size:\s*(\d+)", text, re.MULTILINE)
        if half_window and strides and ministack:
            return f"{ministack.group(1)}-{2 * half_window[0] + 1}-{2 * half_window[1] + 1}-{strides[0]}-{strides[1]}"
    return None


def populate_insarmaps_metadata(metadata, date_list, latitude, longitude, ref_row, ref_col):
    """Fill insarmaps-essential UNAVCO attributes without overwriting existing values."""
    dates_str = [
        d.decode("utf-8") if isinstance(d, (bytes, np.bytes_)) else str(d)
        for d in date_list
    ]
    lat_arr = np.asarray(latitude)
    lon_arr = np.asarray(longitude)
    if lat_arr.ndim == 2 and lon_arr.ndim == 2:
        ref_lat, ref_lon = float(lat_arr[ref_row, ref_col]), float(lon_arr[ref_row, ref_col])
    elif lat_arr.ndim == 1 and lon_arr.ndim == 1:
        ref_lat, ref_lon = float(lat_arr[ref_row]), float(lon_arr[ref_col])
    else:
        ref_lat, ref_lon = float(np.nanmean(lat_arr)), float(np.nanmean(lon_arr))

    rel_orbit = metadata.get("relative_orbit", metadata.get("track_number"))
    if rel_orbit is None:
        proj = str(metadata.get("PROJECT_NAME", ""))
        match = DATASET_NAME_RE.search(proj)
        if match:
            rel_orbit = int(match.group("orbit"))
        else:
            match = re.search(r"[ADad](\d+)$", proj)
            if match:
                rel_orbit = int(match.group(1))

    defaults = {
        "processing_type": "LOS_TIMESERIES",
        "first_date": _iso_date(dates_str[0]),
        "last_date": _iso_date(dates_str[-1]),
        "history": date.today().isoformat(),
        "atmos_correct_method": "None",
        "first_frame": 0,
        "last_frame": 0,
        "REF_LAT": ref_lat,
        "REF_LON": ref_lon,
        "look_direction": metadata.get("look_direction") or "R",
        "data_footprint": metadata.get("data_footprint") or metadata.get("scene_footprint") or "",
        "scene_footprint": metadata.get("scene_footprint") or metadata.get("data_footprint") or "",
    }
    if rel_orbit is not None:
        defaults["relative_orbit"] = int(rel_orbit)
    for key, value in defaults.items():
        if key not in metadata or metadata[key] in (None, ""):
            metadata[key] = value
    return metadata


def create_hdfeos_output(
    ts_data: np.ndarray,
    mask: np.ndarray,
    latitude: np.ndarray,
    longitude: np.ndarray,
    date_list: np.ndarray,
    output_path: str,
    temporal_coherence: np.ndarray = None,
    height: np.ndarray = None,
    azimuth: np.ndarray = None,
    incidence: np.ndarray = None,
    slant_range: np.ndarray = None,
    bperp: np.ndarray = None,
    shadow_mask: np.ndarray = None,
    avg_spatial_coherence: np.ndarray = None,
    watermask: np.ndarray = None,
    conncomp: np.ndarray = None,
    phase_similarity: np.ndarray = None,
    recommended_density: np.ndarray = None,
    persistent_scatterer_density: np.ndarray = None,
    dem_err: np.ndarray = None,
    metadata: dict = None,
    mask_source: str | None = None,
    mask_vmin: float | None = None,
    mask_vmin_sim: float | None = None,
):
    """Write a MintPy-style HDF-EOS5 file from Dolphin/OPERA arrays."""
    if metadata is None:
        metadata = {}
    if not output_path.endswith(".he5"):
        output_path = output_path.replace(".h5", ".he5")

    if metadata:
        length, width = int(metadata["LENGTH"]), int(metadata["WIDTH"])
    else:
        length, width = ts_data.shape[1], ts_data.shape[2]

    if latitude.ndim == 1:
        lat_grid = np.tile(latitude[:, np.newaxis], (1, width))
    else:
        lat_grid = latitude
    if longitude.ndim == 1:
        lon_grid = np.tile(longitude, (length, 1))
    else:
        lon_grid = longitude

    if bperp is None:
        bperp = np.zeros(len(date_list))

    ts_data = apply_mask_to_displacement(ts_data, mask)

    hdfeos_dict = {
        f"{HE5_GEOM}/latitude": lat_grid.astype("float32"),
        f"{HE5_GEOM}/longitude": lon_grid.astype("float32"),
        f"{HE5_GEOM}/shadowMask": (
            np.zeros((length, width), dtype="uint8")
            if shadow_mask is None
            else np.asarray(shadow_mask).astype("uint8")
        ),
        f"{HE5_GEOM}/height": (
            np.full((length, width), np.nan, dtype="float32")
            if height is None
            else height.astype("float32")
        ),
        f"{HE5_GEOM}/azimuthAngle": (
            np.full((length, width), np.nan, dtype="float32")
            if azimuth is None
            else azimuth.astype("float32")
        ),
        f"{HE5_GEOM}/incidenceAngle": (
            np.full((length, width), np.nan, dtype="float32")
            if incidence is None
            else incidence.astype("float32")
        ),
        f"{HE5_GEOM}/slantRangeDistance": (
            np.full((length, width), np.nan, dtype="float32")
            if slant_range is None
            else slant_range.astype("float32")
        ),
        f"{HE5_OBS}/bperp": bperp.astype("float32"),
        f"{HE5_OBS}/date": np.asarray(date_list).astype("S8"),
        f"{HE5_OBS}/displacement": ts_data.astype("float32"),
        f"{HE5_QUALITY}/avgSpatialCoherence": (
            np.full((length, width), np.nan, dtype="float32")
            if avg_spatial_coherence is None
            else np.asarray(avg_spatial_coherence).astype("float32")
        ),
        f"{HE5_QUALITY}/mask": mask.astype("bool"),
        f"{HE5_QUALITY}/temporalCoherence": (
            np.full((length, width), np.nan, dtype="float32")
            if temporal_coherence is None
            else temporal_coherence.astype("float32")
        ),
    }
    if watermask is not None:
        hdfeos_dict[f"{HE5_QUALITY}/waterMask"] = np.asarray(watermask).astype("float32")
    if conncomp is not None:
        hdfeos_dict[f"{HE5_QUALITY}/conncomp"] = np.asarray(conncomp).astype("float32")
    if phase_similarity is not None:
        hdfeos_dict[f"{HE5_QUALITY}/phaseSimilarity"] = np.asarray(phase_similarity).astype("float32")
    if recommended_density is not None:
        hdfeos_dict[f"{HE5_QUALITY}/recommendedDensity"] = np.asarray(recommended_density).astype("float32")
    if persistent_scatterer_density is not None:
        hdfeos_dict[f"{HE5_QUALITY}/persistentScattererDensity"] = np.asarray(persistent_scatterer_density).astype("float32")
    if dem_err is not None:
        hdfeos_dict[f"{HE5_QUALITY}/demErr"] = np.asarray(dem_err).astype("float32")

    if "vert" in output_path:
        metadata["displacementType"] = "VERTICAL"
    elif "hor" in output_path:
        metadata["displacementType"] = "HORIZONTAL"
    metadata["FILE_TYPE"] = "HDFEOS"
    metadata["FILE_PATH"] = output_path
    metadata["WIDTH"] = str(width)
    metadata["LENGTH"] = str(length)
    if not metadata.get("PROCESSOR"):
        metadata["PROCESSOR"] = "dolphin"
    if not metadata.get("PROJECT_NAME"):
        parent = os.path.dirname(output_path)
        if os.path.basename(parent) in ("timeseries", "mintpy", "miaplpy", "dolphin"):
            metadata["PROJECT_NAME"] = os.path.basename(os.path.dirname(parent))
        else:
            metadata["PROJECT_NAME"] = os.path.basename(parent)
    metadata["REF_DATE"] = str(date_list[0])
    if mask_source is not None and mask_vmin is not None:
        apply_mask_provenance(metadata, mask_source, mask_vmin, mask_vmin_sim)

    writefile.write(hdfeos_dict, out_file=output_path, metadata=metadata)
    print(f"\n HDFEOS file created: {output_path}")
    return output_path


def build_metadata(
    dataset_dir: Path,
    dolphin_dir: Path,
    ts_dir: Path,
    date_list,
    latitude,
    longitude,
    ref_y,
    ref_x,
    processor: str = "dolphin",
    require_orbit: bool = True,
    post_processing_method: str | None = None,
) -> dict:
    """Build HE5 metadata from the dataset directory name and dolphin/OPERA outputs."""
    dataset_name = infer_dataset_name(dataset_dir)
    parsed = resolve_orbit_metadata(dataset_dir, parse_dataset_name(dataset_name))
    dates_str = [
        d.decode("utf-8") if isinstance(d, (bytes, np.bytes_)) else str(d)
        for d in date_list
    ]
    first_ymd = dates_str[0]
    last_ymd = dates_str[-1]
    first_iso = f"{first_ymd[0:4]}-{first_ymd[4:6]}-{first_ymd[6:8]}"
    last_iso = f"{last_ymd[0:4]}-{last_ymd[4:6]}-{last_ymd[6:8]}"

    geo = degree_geotransform(latitude, longitude)
    south = float(latitude[-1, 0])
    north = float(latitude[0, 0])
    west = float(longitude[0, 0])
    east = float(longitude[0, -1])
    if south > north:
        south, north = north, south
    if west > east:
        west, east = east, west
    footprint = snwe_wkt(south, north, west, east)

    wavelength = read_dolphin_wavelength(dataset_dir, dolphin_dir, ts_dir)
    if wavelength is None:
        if parsed.get("mission", "S1") != "S1":
            raise ValueError(f"No wavelength in the dolphin config of {dolphin_dir}")
        wavelength = S1_WAVELENGTH
    relative_orbit = parsed.get("relative_orbit")
    if relative_orbit is None:
        relative_orbit = 0

    orbit_direction = parsed.get("ORBIT_DIRECTION")
    if not orbit_direction:
        if require_orbit:
            raise ValueError(
                f"Cannot determine ORBIT_DIRECTION for {dataset_name!r} "
                "(need SenA/SenD in the dataset name, OPERA CSLC identification, "
                "or flightDirection in the template)."
            )
        orbit_direction = "ASCENDING"
    flight = parsed.get("flight_direction")
    if not flight and orbit_direction:
        flight = "A" if str(orbit_direction).upper().startswith("A") else "D"

    mission = parsed.get("mission") or "S1"
    platform = parsed.get("PLATFORM") or ("Sen" if mission == "S1" else mission)
    project_name = parsed.get("PROJECT_NAME") or dataset_name
    is_nisar = mission == "NISAR"

    ref_lat = float(latitude[ref_y, ref_x])
    ref_lon = float(longitude[ref_y, ref_x])
    method_name = post_processing_method if post_processing_method is not None else processor

    metadata = {
        "FILE_TYPE": "HDFEOS",
        "UNIT": "m",
        "PROCESSOR": processor,
        "processing_software": processor,
        "post_processing_method": method_name,
        "processing_type": "LOS_TIMESERIES",
        "PROJECT_NAME": project_name,
        "mission": mission,
        "PLATFORM": platform,
        "beam_mode": "SM" if is_nisar else "IW",
        "beam_swath": 0,
        "relative_orbit": int(relative_orbit),
        "ORBIT_DIRECTION": orbit_direction,
        "flight_direction": flight or "Unknown",
        "look_direction": "L" if is_nisar else "R",
        "polarization": "HH" if is_nisar else "VV",
        "WAVELENGTH": wavelength,
        "wavelength": wavelength,
        "LENGTH": str(latitude.shape[0]),
        "WIDTH": str(latitude.shape[1]),
        "REF_DATE": first_ymd,
        "START_DATE": first_ymd,
        "END_DATE": last_ymd,
        "first_date": first_iso,
        "last_date": last_iso,
        "REF_Y": str(ref_y),
        "REF_X": str(ref_x),
        "REF_LAT": ref_lat,
        "REF_LON": ref_lon,
        "data_footprint": footprint,
        "scene_footprint": footprint,
        "history": date.today().isoformat(),
        "atmos_correct_method": "None",
        "unwrap_method": read_dolphin_unwrap_method(dataset_dir, dolphin_dir) or "unknown",
        "first_frame": 0,
        "last_frame": 0,
        "prf": 0,
        **geo,
        **corner_attrs(latitude, longitude),
    }
    populate_insarmaps_metadata(metadata, dates_str, latitude, longitude, ref_y, ref_x)
    metadata["PROJECT_NAME"] = project_name
    metadata["mission"] = mission
    metadata["relative_orbit"] = int(relative_orbit)
    metadata["post_processing_method"] = method_name
    window_strides = read_dolphin_window_strides(dataset_dir, dolphin_dir)
    if window_strides:
        metadata["post_processing_looks"] = window_strides
    metadata["PROCESSOR"] = processor
    metadata["ORBIT_DIRECTION"] = orbit_direction
    metadata["flight_direction"] = metadata.get("flight_direction") or flight
    metadata["data_footprint"] = footprint
    metadata["scene_footprint"] = footprint
    return metadata


def detect_input_kind(input_path: Path) -> str:
    """Return 'dolphin' or 'opera-disp' from path layout."""
    path = input_path.expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Input path does not exist: {path}")
    if path.is_file() and path.suffix.lower() == ".nc":
        return "opera-disp"
    if path.is_dir():
        stacks = sorted(path.glob("*-stack.nc")) or sorted(path.glob("*stack*.nc"))
        if stacks:
            return "opera-disp"
        try:
            resolve_run_paths(path)
            return "dolphin"
        except FileNotFoundError:
            pass
        if any(path.glob("*.nc")):
            return "opera-disp"
    raise FileNotFoundError(
        f"Unrecognized input {path} (need dolphin/timeseries/*.tif or OPERA *-stack.nc)"
    )


def find_opera_stack_nc(input_path: Path) -> Path:
    """Locate OPERA reformatted stack NetCDF."""
    path = input_path.expanduser().resolve()
    if path.is_file() and path.suffix.lower() == ".nc":
        return path
    if not path.is_dir():
        raise FileNotFoundError(f"OPERA stack path not found: {path}")
    for pattern in ("*-stack.nc", "*stack*.nc", "*.nc"):
        matches = sorted(path.glob(pattern))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"No *.nc stack in {path}")


def _cf_seconds_to_yyyymmdd(values: np.ndarray, units: str) -> np.ndarray:
    """Convert CF 'seconds since …' to YYYYMMDD strings."""
    if " since " not in units:
        raise ValueError(f"Unrecognized time units: {units}")
    base_s = units.split(" since ", 1)[1].strip().replace("Z", "")
    if "T" in base_s:
        base = datetime.fromisoformat(base_s)
    else:
        try:
            base = datetime.strptime(base_s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            base = datetime.strptime(base_s[:10], "%Y-%m-%d")
    out = []
    for sec in np.asarray(values, dtype=np.float64):
        dt = base + timedelta(seconds=float(sec))
        out.append(dt.strftime("%Y%m%d"))
    return np.array(out)


def _opera_geometry_from_dir(geom_dir: Path | None, shape: tuple[int, int]):
    """Load DEM / LOS / shadow from OPERA STATIC geometry TIFFs if present."""
    height = incidence = azimuth = shadow = None
    if geom_dir is None or not geom_dir.is_dir():
        return height, incidence, azimuth, shadow
    dem = next(iter(sorted(geom_dir.glob("*dem.tif"))), None)
    los = next(iter(sorted(geom_dir.glob("*los_enu.tif"))), None)
    sh = next(iter(sorted(geom_dir.glob("*layover_shadow_mask.tif"))), None)
    if dem is not None:
        height = same_shape(_read_geotiff(dem), shape)
    if los is not None:
        with rasterio.open(los) as src:
            if src.count >= 3 and src.shape == shape:
                east = src.read(1).astype(np.float32)
                north = src.read(2).astype(np.float32)
                incidence, azimuth = los_vector_to_angles(east, north)
    if sh is not None:
        shadow = same_shape(_read_geotiff(sh), shape)
    return height, incidence, azimuth, shadow


def _persistent_scatterer_density(ps_mask: np.ndarray) -> np.ndarray:
    """2D fraction of dates a pixel is PS (1). 255/other is nodata and is left out of the mean."""
    ps = np.asarray(ps_mask)
    is_ps = ps == 1
    is_valid = (ps == 0) | (ps == 1)
    n_valid = np.sum(is_valid, axis=0)
    n_ps = np.sum(is_ps, axis=0)
    dens = np.full(ps.shape[1:], np.nan, dtype=np.float32)
    ok = n_valid > 0
    dens[ok] = (n_ps[ok] / n_valid[ok]).astype(np.float32)
    return dens


def load_opera_stack(
    stack_nc: Path,
    run_dir: Path | None = None,
    watermask_path: Path | None = None,
):
    """Load displacement + quality layers from an OPERA reformatted stack NetCDF."""
    stack_nc = Path(stack_nc).expanduser().resolve()
    run_dir = Path(run_dir).expanduser().resolve() if run_dir else stack_nc.parent
    with h5py.File(stack_nc, "r") as f:
        disp = np.asarray(f["displacement"][:], dtype=np.float32)
        length, width = int(disp.shape[1]), int(disp.shape[2])
        shape = (length, width)
        time_ds = f["time"]
        units = time_ds.attrs.get("units", b"")
        if isinstance(units, (bytes, np.bytes_)):
            units = units.decode("utf-8")
        date_list = _cf_seconds_to_yyyymmdd(time_ds[:], str(units))
        x = np.asarray(f["x"][:], dtype=np.float64)
        y = np.asarray(f["y"][:], dtype=np.float64)
        crs_wkt = f["spatial_ref"].attrs.get("crs_wkt", None)
        if isinstance(crs_wkt, (bytes, np.bytes_)):
            crs_wkt = crs_wkt.decode("utf-8")
        if "average_temporal_coherence" in f:
            temp_coh = np.asarray(f["average_temporal_coherence"][:], dtype=np.float32)
        else:
            temp_coh = np.nanmean(np.asarray(f["temporal_coherence"][:], dtype=np.float32), axis=0)
        phase_sim = np.nanmean(np.asarray(f["phase_similarity"][:], dtype=np.float32), axis=0)
        watermask = np.asarray(f["water_mask"][:], dtype=np.float32) if "water_mask" in f else None
        rec = np.asarray(f["recommended_mask"][:], dtype=np.float32)
        recommended_density = np.mean(np.isfinite(rec) & (rec > 0.5), axis=0).astype(np.float32)
        persistent_scatterer_density = None
        if "persistent_scatterer_mask" in f:
            persistent_scatterer_density = _persistent_scatterer_density(f["persistent_scatterer_mask"][:])
        conncomp = None
        if "connected_component_labels" in f:
            cc = np.asarray(f["connected_component_labels"][:], dtype=np.float32)
            # intersection-like: nonzero on all epochs where finite
            conncomp = np.min(np.where(np.isfinite(cc), cc, 0), axis=0).astype(np.float32)
        bperp = (
            np.asarray(f["perpendicular_baseline"][:], dtype=np.float32)
            if "perpendicular_baseline" in f
            else np.zeros(disp.shape[0], dtype=np.float32)
        )
        dem_err = None
        for key in ("demErr", "dem_error", "demError"):
            if key not in f:
                continue
            dem_err = np.asarray(f[key][:], dtype=np.float32)
            if dem_err.ndim == 3:
                dem_err = np.nanmean(dem_err, axis=0).astype(np.float32)
            break

    # Fallback MintPy density file
    mintpy_dens = run_dir / "mintpy" / "recommended_mask_90thresh.h5"
    if not np.any(np.isfinite(recommended_density)) and mintpy_dens.is_file():
        with h5py.File(mintpy_dens, "r") as mf:
            key = "recommendedMask" if "recommendedMask" in mf else list(mf.keys())[0]
            recommended_density = np.asarray(mf[key][:], dtype=np.float32)

    dx = float(x[1] - x[0]) if len(x) > 1 else 30.0
    dy = float(y[1] - y[0]) if len(y) > 1 else -30.0
    transform = Affine.translation(x[0] - dx / 2.0, y[0] - dy / 2.0) * Affine.scale(dx, dy)
    crs = CRS.from_wkt(crs_wkt) if crs_wkt else CRS.from_epsg(4326)
    grid = {"LENGTH": length, "WIDTH": width, "transform": transform, "crs": crs, "bbox": None}
    geom_dir = run_dir / "geometry" if (run_dir / "geometry").is_dir() else None
    height, incidence, azimuth, shadow = _opera_geometry_from_dir(geom_dir, shape)
    if watermask_path is not None:
        watermask = read_watermask(watermask_path, shape)
    quality = {
        "temporal_coherence": temp_coh,
        "avg_spatial_coherence": None,
        "phase_similarity": phase_sim,
        "watermask": watermask,
        "conncomp": conncomp,
        "recommended_density": recommended_density,
        "persistent_scatterer_density": persistent_scatterer_density,
        "shadow": shadow,
        "height": height,
        "incidence": incidence,
        "azimuth": azimuth,
        "dem_err": dem_err,
        "geometry_dir": geom_dir,
        "files": {"stack_nc": stack_nc},
    }
    return disp, date_list, grid, quality, bperp


def quality_from_he5(he5_path: Path) -> tuple[np.ndarray, np.ndarray, dict]:
    """Load displacement stack and quality layers from an existing HE5."""
    he5_path = Path(he5_path)
    with h5py.File(he5_path, "r") as f:
        stack = np.asarray(f[f"{HE5_OBS}/displacement"][:], dtype=np.float32)
        shape = stack.shape[1:]
        quality = {
            "temporal_coherence": _he5_get(f, f"{HE5_QUALITY}/temporalCoherence"),
            "phase_similarity": _he5_get(f, f"{HE5_QUALITY}/phaseSimilarity"),
            "watermask": _he5_get(f, f"{HE5_QUALITY}/waterMask"),
            "conncomp": _he5_get(f, f"{HE5_QUALITY}/conncomp"),
            "recommended_density": _he5_get(f, f"{HE5_QUALITY}/recommendedDensity"),
            "persistent_scatterer_density": _he5_get(f, f"{HE5_QUALITY}/persistentScattererDensity"),
            "avg_spatial_coherence": _he5_get(f, f"{HE5_QUALITY}/avgSpatialCoherence"),
            "mask": _he5_get(f, f"{HE5_QUALITY}/mask"),
            "dem_err": _he5_get_first(f, HE5_DEMERR_PATHS),
        }
    return stack, shape, quality


def _he5_attr_str(attrs, key: str, default: str = "") -> str:
    val = attrs.get(key, default)
    if val is None:
        return default
    if isinstance(val, (bytes, np.bytes_)):
        return val.decode("utf-8").strip()
    return str(val).strip()


def _he5_attr_float(attrs, key: str):
    text = _he5_attr_str(attrs, key)
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _he5_get(h5f, path: str):
    if path not in h5f:
        return None
    return np.asarray(h5f[path][:])


def _he5_get_first(h5f, paths):
    """Return the first existing HE5 dataset among ``paths``, or None."""
    for path in paths:
        data = _he5_get(h5f, path)
        if data is not None:
            return data
    return None


def _decode_he5_dates(raw) -> list[str]:
    """Decode observation/date values to YYYYMMDD strings."""
    out = []
    for value in np.asarray(raw):
        if isinstance(value, (bytes, np.bytes_)):
            text = value.decode("utf-8").strip()
        else:
            text = str(value).strip()
        if len(text) >= 8 and text[:8].isdigit():
            out.append(text[:8])
        else:
            raise ValueError(f"Unrecognized HE5 date value: {value!r}")
    return out


def _yyyymmdd_to_cf_seconds(dates: list[str]) -> np.ndarray:
    """Convert YYYYMMDD strings to CF seconds since 2010-01-01."""
    seconds = []
    for ymd in dates:
        dt = datetime.strptime(ymd, "%Y%m%d")
        seconds.append((dt - STACK_TIME_EPOCH).total_seconds())
    return np.asarray(seconds, dtype=np.float64)


def _has_finite(arr) -> bool:
    if arr is None:
        return False
    data = np.asarray(arr)
    if data.size == 0:
        return False
    if np.issubdtype(data.dtype, np.floating):
        return bool(np.any(np.isfinite(data)))
    return True


def _as_time_cube(arr: np.ndarray, n_time: int) -> np.ndarray:
    """Return a (n_time, y, x) cube, broadcasting a 2D layer if needed."""
    data = np.asarray(arr)
    if data.ndim == 3:
        if data.shape[0] != n_time:
            raise ValueError(f"cube time length {data.shape[0]} != {n_time}")
        return data
    if data.ndim != 2:
        raise ValueError(f"expected 2D or 3D array, got shape {data.shape}")
    return np.repeat(data[np.newaxis, ...], n_time, axis=0)


def _reduce_dem_err(arr: np.ndarray) -> np.ndarray:
    """DEM error is a 2D map; average a 3D cube if that is what HE5 stored."""
    data = np.asarray(arr, dtype=np.float32)
    if data.ndim == 3:
        return np.nanmean(data, axis=0).astype(np.float32)
    return data


def _complete_he5_latlon(latitude: np.ndarray, longitude: np.ndarray, attrs) -> tuple[np.ndarray, np.ndarray]:
    """Fill NaN lat/lon from MintPy X_FIRST/Y_FIRST (UL corner, degree grid)."""
    lat = np.asarray(latitude, dtype=np.float64)
    lon = np.asarray(longitude, dtype=np.float64)
    if lat.ndim == 1 and lon.ndim == 1:
        lon, lat = np.meshgrid(lon, lat)
    if lat.ndim != 2 or lon.ndim != 2:
        raise ValueError(f"latitude/longitude must be 2D, got {lat.shape} and {lon.shape}")
    if np.isfinite(lat).all() and np.isfinite(lon).all():
        return lat, lon
    x_first = _he5_attr_float(attrs, "X_FIRST")
    y_first = _he5_attr_float(attrs, "Y_FIRST")
    x_step = _he5_attr_float(attrs, "X_STEP")
    y_step = _he5_attr_float(attrs, "Y_STEP")
    x_unit = _he5_attr_str(attrs, "X_UNIT", "degrees").lower()
    if None in (x_first, y_first, x_step, y_step) or x_step == 0 or y_step == 0:
        return lat, lon
    if "deg" not in x_unit:
        return lat, lon
    length, width = lat.shape
    lon_1d = x_first + (np.arange(width, dtype=np.float64) + 0.5) * x_step
    lat_1d = y_first + (np.arange(length, dtype=np.float64) + 0.5) * y_step
    lon_grid, lat_grid = np.meshgrid(lon_1d, lat_1d)
    return lat_grid, lon_grid


def _projected_axis_step(coords: np.ndarray, axis: int, fallback: float) -> float:
    """Median finite pixel spacing along rows (axis=0) or columns (axis=1)."""
    if coords.shape[axis] <= 1:
        return fallback
    delta = np.diff(coords, axis=axis)
    finite = delta[np.isfinite(delta)]
    if finite.size == 0:
        return np.nan
    nonzero = finite[np.abs(finite) > 1e-3]
    if nonzero.size == 0:
        return np.nan
    return float(np.median(nonzero))


def _projected_origin(xs: np.ndarray, ys: np.ndarray, dx: float, dy: float):
    """UTM of pixel (0, 0) from the first finite column/row, else any valid pixel."""
    valid = np.isfinite(xs) & np.isfinite(ys)
    if not np.any(valid):
        return np.nan, np.nan
    col0 = xs[:, 0]
    row0 = ys[0, :]
    if np.isfinite(col0).any():
        x0 = float(np.nanmedian(col0))
    else:
        i, j = np.argwhere(valid)[0]
        x0 = float(xs[i, j] - j * dx)
    if np.isfinite(row0).any():
        y0 = float(np.nanmedian(row0))
    else:
        i, j = np.argwhere(valid)[0]
        y0 = float(ys[i, j] - i * dy)
    return x0, y0


def projected_xy_from_latlon(latitude: np.ndarray, longitude: np.ndarray):
    """Regular UTM x/y (pixel centers), CRS, and GDAL affine from HE5 lat/lon."""
    lat = np.asarray(latitude, dtype=np.float64)
    lon = np.asarray(longitude, dtype=np.float64)
    if lat.ndim == 1 and lon.ndim == 1:
        lon, lat = np.meshgrid(lon, lat)
    length, width = lat.shape
    xs, ys = convert_to_utm(lon, lat)
    xs = np.asarray(xs, dtype=np.float64).reshape(length, width)
    ys = np.asarray(ys, dtype=np.float64).reshape(length, width)
    dx = _projected_axis_step(xs, axis=1, fallback=30.0)
    dy = _projected_axis_step(ys, axis=0, fallback=-30.0)
    x0, y0 = _projected_origin(xs, ys, dx, dy)
    if abs(dx) >= 0.5:
        dx = float(np.round(dx))
    if abs(dy) >= 0.5:
        dy = float(np.round(dy))
    x0 = float(np.round(x0)) if np.isfinite(x0) else x0
    y0 = float(np.round(y0)) if np.isfinite(y0) else y0
    x = x0 + np.arange(width, dtype=np.float64) * dx
    y = y0 + np.arange(length, dtype=np.float64) * dy
    crs = get_utm_crs_from_bbox(float(np.nanmean(lon)), float(np.nanmean(lat)))
    transform = Affine.translation(x0 - dx / 2.0, y0 - dy / 2.0) * Affine.scale(dx, dy)
    return x, y, crs, transform


def stack_nc_output_path(he5_path: Path, outfile: str | None = None) -> Path:
    """Default ``<he5-stem>-stack.nc`` next to the HE5, or ``outfile``."""
    he5_path = Path(he5_path)
    if outfile:
        out_path = Path(outfile).expanduser().resolve()
        if out_path.suffix.lower() != ".nc":
            out_path = out_path.with_suffix(".nc")
        return out_path
    return he5_path.with_name(f"{he5_path.stem}-stack.nc")


def load_he5_stack(he5_path: Path) -> dict:
    """Load displacement, dates, lat/lon, and quality/geometry from an HE5."""
    he5_path = Path(he5_path).expanduser().resolve()
    if not he5_path.is_file():
        raise FileNotFoundError(f"HE5 not found: {he5_path}")
    with h5py.File(he5_path, "r") as f:
        if f"{HE5_OBS}/displacement" not in f:
            raise ValueError(f"No {HE5_OBS}/displacement in {he5_path}")
        if f"{HE5_GEOM}/latitude" not in f or f"{HE5_GEOM}/longitude" not in f:
            raise ValueError(f"No geometry latitude/longitude in {he5_path}")
        displacement = np.asarray(f[f"{HE5_OBS}/displacement"][:], dtype=np.float32)
        date_list = _decode_he5_dates(f[f"{HE5_OBS}/date"][:])
        bperp = (
            np.asarray(f[f"{HE5_OBS}/bperp"][:], dtype=np.float32)
            if f"{HE5_OBS}/bperp" in f
            else np.zeros(displacement.shape[0], dtype=np.float32)
        )
        latitude = np.asarray(f[f"{HE5_GEOM}/latitude"][:], dtype=np.float64)
        longitude = np.asarray(f[f"{HE5_GEOM}/longitude"][:], dtype=np.float64)
        latitude, longitude = _complete_he5_latlon(latitude, longitude, dict(f.attrs))
        dem_err = _he5_get_first(f, HE5_DEMERR_PATHS)
        layers = {
            "temporal_coherence": _he5_get(f, f"{HE5_QUALITY}/temporalCoherence"),
            "phase_similarity": _he5_get(f, f"{HE5_QUALITY}/phaseSimilarity"),
            "watermask": _he5_get(f, f"{HE5_QUALITY}/waterMask"),
            "conncomp": _he5_get(f, f"{HE5_QUALITY}/conncomp"),
            "recommended_density": _he5_get(f, f"{HE5_QUALITY}/recommendedDensity"),
            "persistent_scatterer_density": _he5_get(f, f"{HE5_QUALITY}/persistentScattererDensity"),
            "avg_spatial_coherence": _he5_get(f, f"{HE5_QUALITY}/avgSpatialCoherence"),
            "mask": _he5_get(f, f"{HE5_QUALITY}/mask"),
            "dem_err": None if dem_err is None else _reduce_dem_err(dem_err),
            "height": _he5_get(f, f"{HE5_GEOM}/height"),
            "incidence": _he5_get(f, f"{HE5_GEOM}/incidenceAngle"),
            "azimuth": _he5_get(f, f"{HE5_GEOM}/azimuthAngle"),
            "shadow": _he5_get(f, f"{HE5_GEOM}/shadowMask"),
        }
    return {
        "displacement": displacement,
        "date_list": date_list,
        "bperp": bperp,
        "latitude": latitude,
        "longitude": longitude,
        "layers": layers,
    }


def _spatial_ref_attrs(crs: CRS, transform: Affine) -> dict:
    """CF grid_mapping attributes plus GDAL GeoTransform."""
    attrs = dict(crs.to_cf())
    attrs["crs_wkt"] = crs.to_wkt()
    gt = transform.to_gdal()
    attrs["GeoTransform"] = " ".join(str(float(v)) for v in gt)
    attrs["long_name"] = "Dummy variable with geo-referencing metadata in attributes"
    attrs["units"] = "unitless"
    return attrs


def _stack_encoding(ds) -> dict:
    """zlib encoding for 2D/3D variables, chunks capped to shape."""
    encoding = {}
    for name, da in ds.data_vars.items():
        if da.ndim < 2:
            continue
        chunks = (4, 256, 256) if da.ndim == 3 else (256, 256)
        capped = tuple(min(c, s) for c, s in zip(chunks, da.shape))
        encoding[name] = {"zlib": True, "complevel": 6, "chunksizes": capped}
    return encoding


def _xy_axis_attrs(crs: CRS) -> tuple[dict, dict]:
    """CF attributes for the x and y axes of a stack NetCDF."""
    if _crs_is_geographic(crs):
        x_attrs = {"standard_name": "longitude", "long_name": "longitude", "units": "degrees_east"}
        y_attrs = {"standard_name": "latitude", "long_name": "latitude", "units": "degrees_north"}
        return x_attrs, y_attrs
    x_attrs = {
        "standard_name": "projection_x_coordinate",
        "long_name": "x coordinate of projection",
        "units": "m",
    }
    y_attrs = {
        "standard_name": "projection_y_coordinate",
        "long_name": "y coordinate of projection",
        "units": "m",
    }
    return x_attrs, y_attrs


def write_opera_stack_nc(he5_path: Path, out_path: Path) -> Path:
    """Write an opera-utils-style *-stack.nc from an HDF-EOS5 file.

    Axis-aligned degree grids stay in EPSG:4326. Other lat/lon grids are
    written as a regular UTM grid, which matches a native projected HE5.
    """
    import xarray as xr

    he5_path = Path(he5_path).expanduser().resolve()
    out_path = Path(out_path).expanduser().resolve()
    loaded = load_he5_stack(he5_path)
    disp = loaded["displacement"]
    n_time, length, width = disp.shape
    if _latlon_is_axis_aligned(loaded["latitude"], loaded["longitude"]):
        x, y, crs, transform = geographic_xy_from_latlon(loaded["latitude"], loaded["longitude"])
    else:
        x, y, crs, transform = projected_xy_from_latlon(loaded["latitude"], loaded["longitude"])
    if not (np.isfinite(x).all() and np.isfinite(y).all()):
        raise ValueError(
            f"Could not build x/y from HE5 geometry in {he5_path.name} "
            "(latitude/longitude are NaN and X_FIRST/Y_FIRST are missing or invalid)"
        )
    x_attrs, y_attrs = _xy_axis_attrs(crs)
    time_sec = _yyyymmdd_to_cf_seconds(loaded["date_list"])
    layers = loaded["layers"]
    bperp = np.asarray(loaded["bperp"], dtype=np.float32)
    if bperp.shape[0] != n_time:
        raise ValueError(f"bperp length {bperp.shape[0]} != {n_time} dates")

    time_attrs = {
        "standard_name": "time",
        "long_name": "Time corresponding to beginning of secondary acquisition",
        "units": STACK_TIME_UNITS,
        "calendar": "standard",
    }
    ref_time_attrs = {
        "standard_name": "time",
        "long_name": "Time corresponding to beginning of reference acquisition",
        "units": STACK_TIME_UNITS,
        "calendar": "standard",
    }
    grid_attrs = {"grid_mapping": "spatial_ref"}
    coords = {
        "time": ("time", time_sec, time_attrs),
        "y": ("y", y, y_attrs),
        "x": ("x", x, x_attrs),
    }
    data_vars = {
        "spatial_ref": (
            ("time",),
            np.zeros(n_time, dtype=np.int64),
            _spatial_ref_attrs(crs, transform),
        ),
        "reference_time": (
            ("time",),
            np.full(n_time, time_sec[0], dtype=np.float64),
            ref_time_attrs,
        ),
        "perpendicular_baseline": (
            ("time",),
            bperp,
            {
                "units": "meters",
                "long_name": "Perpendicular Baseline",
                "grid_mapping": "spatial_ref",
                "description": "Perpendicular baseline between reference and secondary acquisitions.",
            },
        ),
        "displacement": (
            ("time", "y", "x"),
            disp.astype(np.float32),
            {
                **grid_attrs,
                "units": "meters",
                "long_name": "Line-of-sight displacement",
                "description": (
                    "Displacement along the radar Line-of-Sight (LOS) direction. "
                    "Positive values indicate apparent motion towards the platform."
                ),
                "coordinates": "spatial_ref",
            },
        ),
    }

    watermask = layers.get("watermask")
    if watermask is not None:
        data_vars["water_mask"] = (
            ("y", "x"),
            np.asarray(watermask, dtype=np.float32),
            {
                **grid_attrs,
                "units": "unitless",
                "long_name": "Water Mask",
                "description": "Binary mask created to ignore water during processing.",
            },
        )

    temp_coh = layers.get("temporal_coherence")
    if _has_finite(temp_coh):
        tc = np.asarray(temp_coh, dtype=np.float32)
        if tc.ndim == 3:
            avg_tc = np.nanmean(tc, axis=0).astype(np.float32)
            tc_cube = tc
        else:
            avg_tc = tc
            tc_cube = _as_time_cube(tc, n_time)
        data_vars["average_temporal_coherence"] = (
            ("y", "x"),
            avg_tc,
            {**grid_attrs, "units": "unitless", "long_name": "Temporal Coherence", "description": "Temporal coherence of phase inversion"},
        )
        data_vars["temporal_coherence"] = (("time", "y", "x"), tc_cube.astype(np.float32), dict(grid_attrs))

    phase_sim = layers.get("phase_similarity")
    if _has_finite(phase_sim):
        sim_cube = _as_time_cube(np.asarray(phase_sim, dtype=np.float32), n_time)
        data_vars["phase_similarity"] = (("time", "y", "x"), sim_cube.astype(np.float32), dict(grid_attrs))

    rec_mask = layers.get("mask")
    if rec_mask is not None:
        mask_u8 = np.asarray(rec_mask).astype(np.uint8)
        data_vars["recommended_mask"] = (("time", "y", "x"), _as_time_cube(mask_u8, n_time), dict(grid_attrs))

    rec_dens = layers.get("recommended_density")
    if _has_finite(rec_dens):
        data_vars["recommended_density"] = (
            ("y", "x"),
            np.asarray(rec_dens, dtype=np.float32),
            {**grid_attrs, "units": "unitless", "long_name": "Recommended mask density"},
        )

    ps_dens = layers.get("persistent_scatterer_density")
    if _has_finite(ps_dens):
        ps = np.asarray(ps_dens, dtype=np.float32)
        data_vars["persistent_scatterer_density"] = (
            ("y", "x"),
            ps,
            {**grid_attrs, "units": "unitless", "long_name": "Persistent scatterer density"},
        )
        ps_mask = np.where(np.isfinite(ps) & (ps > 0), 1, 0).astype(np.uint8)
        data_vars["persistent_scatterer_mask"] = (("time", "y", "x"), _as_time_cube(ps_mask, n_time), dict(grid_attrs))

    conncomp = layers.get("conncomp")
    if conncomp is not None:
        cc = np.asarray(conncomp)
        cc_u16 = np.where(np.isfinite(cc), cc, 0).astype(np.uint16)
        data_vars["connected_component_labels"] = (("time", "y", "x"), _as_time_cube(cc_u16, n_time), dict(grid_attrs))

    dem_err = layers.get("dem_err")
    if _has_finite(dem_err):
        data_vars["demErr"] = (
            ("y", "x"),
            np.asarray(dem_err, dtype=np.float32),
            {**grid_attrs, "units": "meters", "long_name": "DEM error"},
        )

    extra_2d = (
        ("height", layers.get("height"), "meters", "Height"),
        ("incidence_angle", layers.get("incidence"), "degrees", "Incidence angle"),
        ("azimuth_angle", layers.get("azimuth"), "degrees", "Azimuth angle"),
        ("avg_spatial_coherence", layers.get("avg_spatial_coherence"), "unitless", "Average spatial coherence"),
    )
    for name, arr, units, long_name in extra_2d:
        if _has_finite(arr):
            data_vars[name] = (("y", "x"), np.asarray(arr, dtype=np.float32), {**grid_attrs, "units": units, "long_name": long_name})

    shadow = layers.get("shadow")
    if shadow is not None and np.any(np.asarray(shadow) != 0):
        data_vars["shadow_mask"] = (("y", "x"), np.asarray(shadow).astype(np.uint8), dict(grid_attrs))

    ds = xr.Dataset(data_vars=data_vars, coords=coords)
    ds.attrs = {
        "Conventions": "CF-1.8",
        "title": "DISP stack from HDF-EOS5",
        "history": f"converted from {he5_path.name} by dolphin2he5.py --reverse",
        "source": str(he5_path),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.name}.tmp")
    try:
        ds.to_netcdf(tmp_path, engine="netcdf4", encoding=_stack_encoding(ds), mode="w")
        tmp_path.replace(out_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    print(f"\n stack NetCDF created: {out_path}")
    print(f"  dates:  {n_time}  grid: {length}x{width}  CRS: {crs.to_epsg() or crs.to_string()}")
    print(f"  layers: {', '.join(name for name in ds.data_vars if name != 'spatial_ref')}")
    return out_path


def remask_he5_file(
    in_path: Path,
    out_path: Path,
    source: str,
    vmin: float,
    vmin_sim: float | None,
) -> Path:
    """Copy HE5, replace quality/mask and displacement, write to out_path."""
    import os
    import shutil

    in_path = Path(in_path).expanduser().resolve()
    out_path = Path(out_path).expanduser().resolve()
    stack, shape, quality = quality_from_he5(in_path)
    ref_yx = reference_yx_from_he5(in_path)
    mask = build_mask(
        shape, stack, quality, source=source, vmin=vmin, vmin_sim=vmin_sim, ref_yx=ref_yx
    )
    if ref_yx is not None:
        ry, rx = ref_yx
        if 0 <= ry < shape[0] and 0 <= rx < shape[1]:
            mask[ry, rx] = True
    stack = apply_mask_to_displacement(stack, mask)
    inplace = in_path == out_path
    if inplace:
        work_path = out_path.with_name(f".{out_path.name}.remask.tmp")
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        work_path = out_path
    try:
        shutil.copy2(in_path, work_path)
        with h5py.File(work_path, "r+") as f:
            dset = f[f"{HE5_QUALITY}/mask"]
            dset[...] = mask.astype(dset.dtype)
            f[f"{HE5_OBS}/displacement"][...] = stack
            _write_mask_provenance_attrs(f, source, vmin, vmin_sim)
            if HE5_TS_GROUP in f:
                _write_mask_provenance_attrs(f[HE5_TS_GROUP], source, vmin, vmin_sim)
            if HE5_OBS in f:
                _write_mask_provenance_attrs(f[HE5_OBS], source, vmin, vmin_sim)
        if inplace:
            os.replace(work_path, out_path)
    except Exception:
        if inplace and work_path.exists():
            work_path.unlink()
        raise
    print(f"\n HDFEOS file remasked: {out_path}")
    return out_path
