"""Backscatter frames (multilooked intensity in dB) of a coregistered SLC stack and the HTML viewer for them.

Radar stacks (ISCE2 topsStack, stripmapStack, ALOS-2 prepared stack) are read from merged*/SLC with the
lat/lon lookup files; NISAR GSLC stacks are read from the per-date VRTs in data/.
"""

from __future__ import annotations

import html
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from minsar.utils import nisar_gslc
from minsar.utils.process_utilities import is_area_given, is_nisar_template, parse_subset_lalo

RADAR_SUBSET_KEYS = ("miaplpy.subset.lalo", "mintpy.subset.lalo", "minsar.aoi")
GEOCODED_SUBSET_KEYS = ("dolphin.subset.lalo", "minsar.aoi")
LOOKUP_SAMPLES = 2000          # lat/lon lookup files are read decimated to about this many samples per side
STRIP_SAMPLES = 32_000_000     # complex samples read at once
STRETCH_DATES = 10
STRETCH_PERCENTILES = (2, 98)
JPEG_QUALITY = 85
GRID_CELLS = 16                # blocks along the longer frame side whose mean dB per date goes into the viewer
EARTH_RADIUS = 6371000.0
INC_LOCAL_BAND = 2             # ISCE incLocal.rdr: band 2 is the local incidence angle with the DEM slope
INC_LOCAL_LIMITS = (5.0, 85.0)  # degrees; tan() beyond these exaggerates layover and shadow
S1_DOWNLOAD_DIRS = ("SLC", "BURST")


@dataclass
class Window:
    """Pixel window of the subset, the ground spacing of one pixel in m and the flips that put north up."""
    xoff: int
    yoff: int
    xsize: int
    ysize: int
    x_spacing: float
    y_spacing: float
    flip_ud: bool = False
    flip_lr: bool = False


@dataclass
class Stack:
    """SLC files of one stack by date (YYYYMMDD)."""
    name: str                      # '' or swath<N>
    geocoded: bool
    files: dict[str, Path]
    lat_file: Path | None = None
    lon_file: Path | None = None
    inc_local_file: Path | None = None
    window: Window | None = field(default=None)


def processing_subset(options: dict, geocoded: bool) -> tuple[tuple[float, float, float, float], str]:
    """(S, N, W, E) and the template key of the area that MiaplPy / MintPy (radar stacks) or dolphin (NISAR GSLC) processes.

    TerraSAR-X and COSMO-SkyMed templates without these keys give the area as stripmapStack.boundingBox.
    """
    for key in GEOCODED_SUBSET_KEYS if geocoded else RADAR_SUBSET_KEYS:
        if is_area_given(options.get(key)):
            return parse_subset_lalo(options[key], key), key
    numbers = re.findall(r"-?\d+(?:\.\d+)?", str(options.get("stripmapStack.boundingBox", "")))
    if not geocoded and len(numbers) == 4 and is_area_given(options["stripmapStack.boundingBox"]):
        south, north, west, east = (float(number) for number in numbers)
        return (south, north, west, east), "stripmapStack.boundingBox"
    raise ValueError("no area in the template: set minsar.aoi")


def _first_existing(candidates) -> Path | None:
    return next((path for path in candidates if path.is_file()), None)


def _radar_stack(merged_dir: Path) -> Stack:
    files = {}
    for date_dir in sorted((merged_dir / "SLC").iterdir()):
        if re.fullmatch(r"\d{8}", date_dir.name):
            slc = _first_existing([date_dir / f"{date_dir.name}.slc.full.vrt", date_dir / f"{date_dir.name}.slc.vrt"])
            if slc:
                files[date_dir.name] = slc
    geom = merged_dir / "geom_reference"
    lat = _first_existing([geom / "lat.rdr.full.vrt", geom / "lat.rdr.vrt", *sorted(geom.glob("*_1rlks_1alks.lat.vrt"))])
    lon = _first_existing([geom / "lon.rdr.full.vrt", geom / "lon.rdr.vrt", *sorted(geom.glob("*_1rlks_1alks.lon.vrt"))])
    if not files:
        raise RuntimeError(f"No SLC in {merged_dir}/SLC")
    if not (lat and lon):
        raise RuntimeError(f"No lat/lon lookup files in {geom}")
    inc_local = _first_existing([geom / "incLocal.rdr.full.vrt", geom / "incLocal.rdr.vrt"])
    return Stack(merged_dir.name.removeprefix("merged").lstrip("_"), False, files, lat, lon, inc_local)


def find_stacks(project_dir: Path, options: dict) -> list[Stack]:
    """The SLC stacks of a project: one, or one per swath for an ALOS-2 stack prepared swath by swath."""
    if is_nisar_template(options):
        data_dir = project_dir / "data"
        files = {nisar_gslc.gslc_date(path): nisar_gslc.vrt_path(path) for path in nisar_gslc.gslc_files(data_dir)}
        files = {date: vrt for date, vrt in files.items() if vrt.is_file()}
        if not files:
            raise RuntimeError(f"No NISAR GSLC with VRT in {data_dir} (GUNW projects hold no SLC)")
        return [Stack("", True, files)]
    merged_dirs = [path for path in sorted(project_dir.glob("merged_swath*")) if (path / "SLC").is_dir()]
    if not merged_dirs and (project_dir / "merged" / "SLC").is_dir():
        merged_dirs = [project_dir / "merged"]
    if not merged_dirs:
        raise RuntimeError(f"No merged/SLC or merged_swath*/SLC in {project_dir}")
    return [_radar_stack(path) for path in merged_dirs]


def _read_decimated(dataset, region, step):
    xoff, yoff, xsize, ysize = region
    return dataset.GetRasterBand(1).ReadAsArray(xoff, yoff, xsize, ysize, buf_xsize=max(xsize // step, 1), buf_ysize=max(ysize // step, 1)).astype(np.float64)


def _ground_distance(lat1, lon1, lat2, lon2):
    mean_lat = np.radians((lat1 + lat2) / 2)
    return EARTH_RADIUS * np.hypot(np.radians(lat2 - lat1), np.radians(lon2 - lon1) * np.cos(mean_lat))


def radar_window(lat_file: Path, lon_file: Path, snwe: tuple[float, float, float, float]) -> Window:
    """Window of the radar grid that covers snwe, from the lat/lon lookup files.

    The lookup files are read decimated; a second pass over the first window gives the pixel-exact one.
    """
    from osgeo import gdal

    gdal.UseExceptions()
    south, north, west, east = snwe
    lat_ds, lon_ds = gdal.Open(str(lat_file)), gdal.Open(str(lon_file))
    region = (0, 0, lat_ds.RasterXSize, lat_ds.RasterYSize)
    for _ in range(2):
        xoff, yoff, xsize, ysize = region
        step = max(math.ceil(max(xsize, ysize) / LOOKUP_SAMPLES), 1)
        lat, lon = _read_decimated(lat_ds, region, step), _read_decimated(lon_ds, region, step)
        valid = np.isfinite(lat) & np.isfinite(lon) & ~((lat == 0) & (lon == 0))
        inside = valid & (lat >= south) & (lat <= north) & (lon >= west) & (lon <= east)
        if not inside.any():
            raise ValueError(f"area {south}:{north},{west}:{east} is outside the stack ({lat_file})")
        rows, cols = np.where(inside.any(axis=1))[0], np.where(inside.any(axis=0))[0]
        # one sample of margin on each side: the decimated read can miss the edge by up to one step
        x_scale, y_scale = xsize / lat.shape[1], ysize / lat.shape[0]
        x0 = xoff + int(max(cols[0] - 1, 0) * x_scale)
        x1 = xoff + min(int(math.ceil((cols[-1] + 2) * x_scale)), xsize)
        y0 = yoff + int(max(rows[0] - 1, 0) * y_scale)
        y1 = yoff + min(int(math.ceil((rows[-1] + 2) * y_scale)), ysize)
        if step == 1:
            x0, x1, y0, y1 = xoff + cols[0], xoff + cols[-1] + 1, yoff + rows[0], yoff + rows[-1] + 1
        region = (int(x0), int(y0), int(x1 - x0), int(y1 - y0))
    if lat.shape[0] < 2 or lat.shape[1] < 2:
        raise ValueError(f"area {south}:{north},{west}:{east} covers less than 2 x 2 pixels of the stack")
    lat[~valid], lon[~valid] = np.nan, np.nan
    x_spacing = float(np.nanmedian(_ground_distance(lat[:, :-1], lon[:, :-1], lat[:, 1:], lon[:, 1:]))) / x_scale
    y_spacing = float(np.nanmedian(_ground_distance(lat[:-1], lon[:-1], lat[1:], lon[1:]))) / y_scale
    flip_ud = bool(np.nanmedian(np.diff(lat, axis=0)) > 0)
    flip_lr = bool(np.nanmedian(np.diff(lon, axis=1)) < 0)
    return Window(*region, x_spacing, y_spacing, flip_ud, flip_lr)


def geocoded_window(slc_file: Path, snwe: tuple[float, float, float, float]) -> Window:
    """Window of a geocoded (projected, north-up) SLC that covers snwe."""
    from osgeo import gdal, osr

    gdal.UseExceptions()
    south, north, west, east = snwe
    dataset = gdal.Open(str(slc_file))
    x0, dx, _, y0, _, dy = dataset.GetGeoTransform()
    epsg = int(osr.SpatialReference(wkt=dataset.GetProjection()).GetAuthorityCode(None))
    grid = {"x": x0 + dx * (np.arange(dataset.RasterXSize) + 0.5), "y": y0 + dy * (np.arange(dataset.RasterYSize) + 0.5), "dx": dx, "dy": dy, "epsg": epsg}
    rows, cols = nisar_gslc.aoi_window(grid, (west, south, east, north))
    return Window(cols.start, rows.start, cols.stop - cols.start, rows.stop - rows.start, abs(dx), abs(dy))


def choose_looks(window: Window, max_size: int) -> tuple[int, int]:
    """(y looks, x looks) for roughly square ground pixels and an image of at most max_size pixels per side."""
    pixel = max(window.xsize * window.x_spacing / max_size, window.ysize * window.y_spacing / max_size, window.x_spacing, window.y_spacing)
    x_looks, y_looks = max(round(pixel / window.x_spacing), 1), max(round(pixel / window.y_spacing), 1)
    while window.xsize // x_looks > max_size:
        x_looks += 1
    while window.ysize // y_looks > max_size:
        y_looks += 1
    return y_looks, min(x_looks, window.xsize)


def _db(power_sum: np.ndarray, count: np.ndarray, window: Window) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        db = (10 * np.log10(power_sum / count)).astype(np.float32)
    db[(count == 0) | ~np.isfinite(db)] = np.nan
    if window.flip_ud:
        db = db[::-1]
    if window.flip_lr:
        db = db[:, ::-1]
    return db


def intensity_db(slc_file: Path, window: Window, y_looks: int, x_looks: int, inc_local_file: Path | None = None) -> dict[str, np.ndarray]:
    """Multilooked intensity of the window in dB, north up; NaN where there is no data.

    'intensity' is |slc|^2. With inc_local_file also 'flat': |slc|^2 * tan(local incidence angle), the
    angle-based approximation of terrain-flattened gamma0, which takes out the brightness of slopes facing the radar.
    """
    from osgeo import gdal

    gdal.UseExceptions()
    dataset = gdal.Open(str(slc_file))   # kept: the band is invalid once its dataset is released
    band = dataset.GetRasterBand(1)
    inc_dataset = gdal.Open(str(inc_local_file)) if inc_local_file else None
    n_cols, n_rows = window.xsize // x_looks, window.ysize // y_looks
    if not (n_cols and n_rows):
        raise ValueError(f"window of {window.xsize} x {window.ysize} pixels is smaller than {x_looks} x {y_looks} looks")
    names = ["intensity", "flat"] if inc_dataset else ["intensity"]
    power_sum = {name: np.zeros((n_rows, n_cols), dtype=np.float64) for name in names}
    count = {name: np.zeros((n_rows, n_cols), dtype=np.int64) for name in names}
    strip_rows = max(STRIP_SAMPLES // (n_cols * x_looks * y_looks), 1)
    for row in range(0, n_rows, strip_rows):
        rows = min(strip_rows, n_rows - row)
        box = (window.xoff, window.yoff + row * y_looks, n_cols * x_looks, rows * y_looks)
        slc = band.ReadAsArray(*box)
        power = slc.real.astype(np.float32) ** 2 + slc.imag.astype(np.float32) ** 2
        valid = np.isfinite(power) & (power > 0)
        strips = {"intensity": (power, valid)}
        if inc_dataset:
            angle = inc_dataset.GetRasterBand(INC_LOCAL_BAND).ReadAsArray(*box).astype(np.float32)
            flat_valid = valid & np.isfinite(angle) & (angle != 0)
            strips["flat"] = (power * np.tan(np.radians(np.clip(angle, *INC_LOCAL_LIMITS))), flat_valid)
        for name, (values, good) in strips.items():
            values[~good] = 0
            power_sum[name][row:row + rows] = values.reshape(rows, y_looks, n_cols, x_looks).sum(axis=(1, 3), dtype=np.float64)
            count[name][row:row + rows] = good.reshape(rows, y_looks, n_cols, x_looks).sum(axis=(1, 3))
    return {name: _db(power_sum[name], count[name], window) for name in names}


def sentinel1_calibration_db(project_dir: Path, dates: list[str]) -> list[float] | None:
    """Calibration constant of each date in dB (20 log10 of the betaNought table of its SAFE), None unless found for all dates.

    Subtracting it from the intensity in dB gives beta0. It differs between Sentinel-1 satellites.
    """
    import zipfile

    def beta_db(product: Path) -> float | None:
        if product.suffix == ".zip":
            with zipfile.ZipFile(product) as archive:
                names = sorted(name for name in archive.namelist() if "/annotation/calibration/calibration-" in name)
                text = archive.read(names[0]).decode() if names else ""
        else:
            files = sorted(product.glob("annotation/calibration/calibration-*.xml"))
            text = files[0].read_text() if files else ""
        values = [float(value) for vector in re.findall(r"<betaNought[^>]*>([^<]*)<", text) for value in vector.split()]
        return round(20 * math.log10(sum(values) / len(values)), 2) if values else None

    constants = []
    for date in dates:
        products = [path for name in S1_DOWNLOAD_DIRS for path in sorted((project_dir / name).glob(f"S1*_SLC__*_{date}T*")) if path.suffix in (".SAFE", ".zip")]
        constant = beta_db(products[0]) if products else None
        if constant is None:
            return None
        constants.append(constant)
    return constants


def db_range(frames: list[np.ndarray]) -> tuple[float, float]:
    """Gray scale limits in dB: the stretch percentiles over all valid pixels of the frames."""
    values = np.concatenate([frame[np.isfinite(frame)] for frame in frames])
    if not values.size:
        raise RuntimeError("no valid pixels in the area")
    low, high = np.percentile(values, STRETCH_PERCENTILES)
    return float(low), float(max(high, low + 1))


def write_jpeg(db: np.ndarray, vmin: float, vmax: float, path: Path) -> None:
    """Grayscale JPEG of a dB frame; no data is black."""
    from PIL import Image

    scaled = np.nan_to_num(np.clip((db - vmin) / (vmax - vmin), 0, 1), nan=0.0)
    Image.fromarray((scaled * 255).astype(np.uint8), mode="L").save(path, quality=JPEG_QUALITY)


def render_frame(task):
    """Worker: (date, dB frames by image set or None, error or None)."""
    date, slc_file, window, y_looks, x_looks, inc_local_file = task
    try:
        return date, intensity_db(slc_file, window, y_looks, x_looks, inc_local_file), None
    except Exception as exc:  # a date with missing or unreadable data is skipped, not fatal
        return date, None, str(exc).splitlines()[0] if str(exc) else type(exc).__name__


def is_readable(slc_file: Path, window: Window) -> str | None:
    """None when the center pixel of the window can be read, else the error."""
    from osgeo import gdal

    gdal.UseExceptions()
    try:
        dataset = gdal.Open(str(slc_file))
        dataset.GetRasterBand(1).ReadAsArray(window.xoff + window.xsize // 2, window.yoff + window.ysize // 2, 1, 1)
    except RuntimeError as exc:
        return str(exc).splitlines()[0]
    return None


def grid_cell(shape: tuple[int, int]) -> int:
    """Side in pixels of the square cells that divide the longer frame side into GRID_CELLS."""
    return max(math.ceil(max(shape) / GRID_CELLS), 1)


def block_means(db: np.ndarray, cell: int) -> list:
    """Mean dB of each cell x cell block, row by row, rounded to 0.1; None where a block has no data."""
    rows, cols = math.ceil(db.shape[0] / cell), math.ceil(db.shape[1] / cell)
    padded = np.full((rows * cell, cols * cell), np.nan, dtype=np.float32)
    padded[:db.shape[0], :db.shape[1]] = db
    blocks = padded.reshape(rows, cell, cols, cell)
    count = np.isfinite(blocks).sum(axis=(1, 3))
    means = np.nansum(blocks, axis=(1, 3)) / np.maximum(count, 1)
    return [round(float(value), 1) if n else None for value, n in zip(means.ravel(), count.ravel())]


VIEWER = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ backscatter</title>
<style>
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  body { margin: 0; background: #16181b; color: #e6e8ea; font: 15px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; }
  header { position: sticky; top: 0; z-index: 1; background: #1e2125; border-bottom: 1px solid #33383e; padding: 10px 16px; }
  h1 { margin: 0; font-size: 18px; font-weight: 600; }
  .meta { margin: 2px 0 8px; color: #9aa2ab; font-size: 13px; overflow-wrap: anywhere; }
  .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
  .controls + .controls { margin-top: 8px; }
  button, select { background: #2b3036; color: inherit; border: 1px solid #454c54; border-radius: 6px; padding: 6px 12px; font: inherit; cursor: pointer; }
  button:hover, select:hover { background: #363c44; }
  button:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid #6cb0ff; outline-offset: 2px; }
  .group { display: inline-flex; align-items: center; gap: 6px; }
  .group button { border-radius: 0; margin-left: -1px; padding: 4px 10px; font-size: 13px; }
  .group button:first-of-type { border-radius: 6px 0 0 6px; margin-left: 0; }
  .group button:last-of-type { border-radius: 0 6px 6px 0; }
  .group button[aria-pressed="true"] { background: #2f5f93; border-color: #6cb0ff; }
  .label, label { color: #9aa2ab; font-size: 13px; }
  #note { color: #ffd54a; font-size: 13px; font-variant-numeric: tabular-nums; }
  #play { min-width: 76px; }
  #slider { flex: 1 1 220px; min-width: 160px; accent-color: #6cb0ff; }
  #date { font-size: 26px; font-weight: 600; font-variant-numeric: tabular-nums; }
  #counter { color: #9aa2ab; font-variant-numeric: tabular-nums; min-width: 84px; }
  main { padding: 12px 16px; }
  #stage { position: relative; margin: 0 auto; overflow: hidden; background: #000; cursor: crosshair; touch-action: none; user-select: none; }
  #images { position: absolute; inset: 0; }
  #images img { position: absolute; max-width: none; }
  #frame { filter: url(#adjust); }
  #base { filter: url(#adjustBase); opacity: 0.5; display: none; }
  #selection, #refbox { position: absolute; display: none; pointer-events: none; }
  #selection { border: 1px solid #ffd54a; background: rgba(255, 213, 74, 0.15); }
  #refbox { border: 1px dashed #5fe0e6; }
  .keys { color: #6f7780; font-size: 12px; padding: 0 16px 12px; text-align: center; }
</style>
</head>
<body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true">
  <filter id="adjust" color-interpolation-filters="sRGB"><feComponentTransfer><feFuncR type="linear" slope="1" intercept="0"/><feFuncG type="linear" slope="1" intercept="0"/><feFuncB type="linear" slope="1" intercept="0"/></feComponentTransfer></filter>
  <filter id="adjustBase" color-interpolation-filters="sRGB"><feComponentTransfer><feFuncR type="linear" slope="-1" intercept="1"/><feFuncG type="linear" slope="-1" intercept="1"/><feFuncB type="linear" slope="-1" intercept="1"/></feComponentTransfer></filter>
</svg>
<header>
  <h1>__TITLE__ backscatter</h1>
  <p class="meta">__META__</p>
  <div class="controls">
    <button id="prev" title="previous date (left arrow)">&#9664;</button>
    <button id="play" title="play / pause (space)">Play</button>
    <button id="next" title="next date (right arrow)">&#9654;</button>
    <span id="date"></span>
    <span id="counter"></span>
    <input id="slider" type="range" min="0" value="0" aria-label="date">
    <button id="reset" hidden title="back to the full image (Esc or double click)">Full image</button>
    <label>speed <select id="fps"><option>1</option><option>2</option><option selected>5</option><option>10</option><option>20</option></select> fps</label>
  </div>
  <div class="controls">
    <span class="group" id="brightness"><span class="label">Brightness</span>
      <button data-value="measured" aria-pressed="true" title="one gray scale for all dates">As measured</button><button data-value="calibrated" id="calibrated" aria-pressed="false" title="subtract each date's calibration constant (beta0); it differs between satellites">Calibrated</button><button data-value="equalized" aria-pressed="false" title="subtract each date's median">Equalized</button><button data-value="reference" aria-pressed="false" title="subtract each date's level in a rectangle you draw on a stable area">Reference area</button>
    </span>
    <span class="group" id="imageset" hidden><span class="label">Image</span>
      <button data-value="intensity" aria-pressed="true">Intensity</button><button data-value="flat" aria-pressed="false" title="intensity x tan(local incidence angle): slopes facing the radar are no longer bright">Terrain-flattened</button>
    </span>
    <span class="group" id="display"><span class="label">Show</span>
      <button data-value="backscatter" aria-pressed="true">Backscatter</button><button data-value="mean" aria-pressed="false" title="difference from the mean of all dates">Change from mean</button><button data-value="previous" aria-pressed="false" title="difference from the date before">Change from previous</button>
    </span>
    <span id="note"></span>
  </div>
</header>
<main><div id="stage"><div id="images"><img id="frame" alt="backscatter" draggable="false"><img id="base" alt="" draggable="false"></div><div id="refbox"></div><div id="selection"></div></div></main>
<p class="keys">left / right arrow: step &middot; space: play / pause &middot; Home / End: first / last date &middot; drag a rectangle on the image: zoom &middot; double click or Esc: full image</p>
<script>
const DATES = __DATES__;
const SIZE = __SIZE__;     // frame width, height in pixels
// cell, grid: block size in pixels and [rows, columns]; calibration: dB per date or null;
// sets: per image set its directory, gray scale limits in dB, median dB per date and block means in dB per date
const STATS = __STATS__;
let imageSet = STATS.sets.intensity, RANGE = 1, stackMedian = 0;
const calibrationMedian = STATS.calibration ? median(STATS.calibration) : 0;
const CHANGE_DB = 6;       // change that maps to black / white
const PRELOAD = 20, KEEP = 200;
const frame = document.getElementById('frame'), base = document.getElementById('base'), images = document.getElementById('images'), slider = document.getElementById('slider');
const dateLabel = document.getElementById('date'), counter = document.getElementById('counter'), note = document.getElementById('note');
const playButton = document.getElementById('play'), fps = document.getElementById('fps');
const stage = document.getElementById('stage'), selection = document.getElementById('selection'), refbox = document.getElementById('refbox'), resetButton = document.getElementById('reset');
const cache = new Map();
let index = 0, playing = false, playToken = 0;
let view = {x: 0, y: 0, w: 1, h: 1};   // displayed part of the frame, as fractions of its width and height
let drag = null;
let brightness = 'measured', display = 'backscatter';
let reference = null, referenceLevels = null, referenceLevel = 0, referenceArmed = false;
slider.max = DATES.length - 1;

function median(values) {
  const sorted = values.filter((value) => value !== null).sort((a, b) => a - b);
  return sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0;
}
function useSet(name) {
  imageSet = STATS.sets[name];
  RANGE = imageSet.limits[1] - imageSet.limits[0];
  stackMedian = median(imageSet.median);
  cache.clear();
  if (reference) setReference(reference);
}

function setReference(rect) {
  // level of each date in the rectangle, from the block means; the nearest block when the rectangle holds no block center
  const rows = STATS.grid[0], cols = STATS.grid[1], picked = [];
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
    const x = (c + 0.5) * STATS.cell / SIZE[0], y = (r + 0.5) * STATS.cell / SIZE[1];
    if (x >= rect.x && x <= rect.x + rect.w && y >= rect.y && y <= rect.y + rect.h) picked.push(r * cols + c);
  }
  if (!picked.length) {
    const c = Math.min(cols - 1, Math.floor((rect.x + rect.w / 2) * SIZE[0] / STATS.cell)), r = Math.min(rows - 1, Math.floor((rect.y + rect.h / 2) * SIZE[1] / STATS.cell));
    picked.push(r * cols + c);
  }
  reference = rect;
  referenceLevels = imageSet.cells.map((cells) => {
    const values = picked.map((k) => cells[k]).filter((value) => value !== null);
    return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
  });
  referenceLevel = median(referenceLevels);
}
function offsetDb(i) {   // dB subtracted from date i
  if (brightness === 'calibrated') return STATS.calibration[i] - calibrationMedian;
  if (brightness === 'equalized') return imageSet.median[i] - stackMedian;
  if (brightness === 'reference' && referenceLevels && referenceLevels[i] !== null) return referenceLevels[i] - referenceLevel;
  return 0;
}
function setFilter(id, slope, intercept) {
  document.querySelectorAll('#' + id + ' feComponentTransfer > *').forEach((f) => { f.setAttribute('slope', slope); f.setAttribute('intercept', intercept); });
}
function render() {
  // gray is linear in dB, so subtracting dB is a shift in gray; a change image is the frame averaged with
  // the inverted comparison image (mid gray = no change), stretched so +-CHANGE_DB fills the gray scale
  const offset = offsetDb(index), change = display !== 'backscatter';
  setFilter('adjust', 1, -offset / RANGE);
  images.style.filter = change ? 'contrast(' + (RANGE / CHANGE_DB) + ')' : 'none';
  base.style.display = change ? 'block' : 'none';
  if (display === 'mean') { base.src = imageSet.dir + 'mean.jpg'; setFilter('adjustBase', -1, 1); }
  if (display === 'previous') { const previous = Math.max(index - 1, 0); base.src = load(previous).src; setFilter('adjustBase', -1, 1 + offsetDb(previous) / RANGE); }
  const parts = [];
  if (referenceArmed) parts.push('drag a rectangle on a stable area');
  else if (brightness !== 'measured') parts.push((offset > 0 ? '\\u2212' : '+') + Math.abs(offset).toFixed(1) + ' dB applied');
  if (change) parts.push('gray: no change, white: +' + CHANGE_DB + ' dB, black: \\u2212' + CHANGE_DB + ' dB');
  note.textContent = parts.join(' \\u00b7 ');
}
function load(i) {
  if (!cache.has(i)) { const image = new Image(); image.src = imageSet.dir + DATES[i] + '.jpg'; cache.set(i, image); }
  return cache.get(i);
}
function show(i) {
  index = (i + DATES.length) % DATES.length;
  const date = DATES[index];
  frame.src = load(index).src;
  render();
  dateLabel.textContent = date.slice(0, 4) + '-' + date.slice(4, 6) + '-' + date.slice(6);
  counter.textContent = (index + 1) + ' / ' + DATES.length;
  slider.value = index;
  history.replaceState(null, '', '#' + date);
  for (let k = 1; k <= PRELOAD; k++) load((index + k) % DATES.length);
  if (cache.size > KEEP) for (const key of cache.keys()) { if (Math.abs(key - index) > KEEP / 2) cache.delete(key); }
}
function setPlaying(on) {
  playing = on; playToken++;
  playButton.textContent = on ? 'Pause' : 'Play';
  if (on) advance(playToken);
}
function advance(token) {
  // wait for the next frame to be loaded, so a slow connection slows the movie instead of skipping dates
  const next = (index + 1) % DATES.length, image = load(next);
  const go = () => { if (token !== playToken) return; show(next); setTimeout(() => { if (token === playToken) advance(token); }, 1000 / Number(fps.value)); };
  if (image.complete) go(); else { image.onload = go; image.onerror = go; }
}
function step(delta) { setPlaying(false); show(index + delta); }

function layout() {
  // the displayed part fills the space under the header; the images are scaled and shifted behind the stage
  const availableW = stage.parentElement.clientWidth - 32;
  const availableH = Math.max(window.innerHeight - document.querySelector('header').offsetHeight - document.querySelector('.keys').offsetHeight - 40, 200);
  const aspect = (view.w * SIZE[0]) / (view.h * SIZE[1]);
  const stageW = Math.min(availableW, availableH * aspect), stageH = stageW / aspect;
  const imageW = stageW / view.w, imageH = imageW * SIZE[1] / SIZE[0];
  stage.style.width = stageW + 'px'; stage.style.height = stageH + 'px';
  for (const image of [frame, base]) {
    image.style.width = imageW + 'px'; image.style.height = imageH + 'px';
    image.style.left = (-view.x * imageW) + 'px'; image.style.top = (-view.y * imageH) + 'px';
    image.style.imageRendering = imageW / SIZE[0] >= 2 ? 'pixelated' : 'auto';
  }
  const showReference = brightness === 'reference' && reference;
  refbox.style.display = showReference ? 'block' : 'none';
  if (showReference) {
    refbox.style.left = ((reference.x - view.x) * imageW) + 'px'; refbox.style.top = ((reference.y - view.y) * imageH) + 'px';
    refbox.style.width = (reference.w * imageW) + 'px'; refbox.style.height = (reference.h * imageH) + 'px';
  }
  resetButton.hidden = view.w === 1 && view.h === 1;
}
function setView(next) { view = next; layout(); }
function fullImage() { setView({x: 0, y: 0, w: 1, h: 1}); }
function pointerPosition(event) {
  const box = stage.getBoundingClientRect();
  return {x: Math.min(Math.max(event.clientX - box.left, 0), box.width), y: Math.min(Math.max(event.clientY - box.top, 0), box.height)};
}
stage.addEventListener('pointerdown', (event) => {
  if (event.button !== 0) return;
  drag = {start: pointerPosition(event), rect: null};
  stage.setPointerCapture(event.pointerId);
});
stage.addEventListener('pointermove', (event) => {
  if (!drag) return;
  const now = pointerPosition(event), start = drag.start;
  drag.rect = {x: Math.min(now.x, start.x), y: Math.min(now.y, start.y), w: Math.abs(now.x - start.x), h: Math.abs(now.y - start.y)};
  selection.style.left = drag.rect.x + 'px'; selection.style.top = drag.rect.y + 'px';
  selection.style.width = drag.rect.w + 'px'; selection.style.height = drag.rect.h + 'px';
  selection.style.display = 'block';
});
stage.addEventListener('pointerup', () => {
  const rect = drag && drag.rect, box = stage.getBoundingClientRect();
  drag = null; selection.style.display = 'none';
  if (!rect || rect.w < 8 || rect.h < 8) return;   // a click, not a rectangle
  const part = {x: view.x + rect.x / box.width * view.w, y: view.y + rect.y / box.height * view.h, w: rect.w / box.width * view.w, h: rect.h / box.height * view.h};
  if (referenceArmed) { referenceArmed = false; setReference(part); layout(); render(); }
  else setView(part);
});
stage.addEventListener('pointercancel', () => { drag = null; selection.style.display = 'none'; });
stage.addEventListener('dblclick', fullImage);
resetButton.onclick = fullImage;
window.addEventListener('resize', layout);

function pressOnly(group, button) { group.querySelectorAll('button').forEach((other) => other.setAttribute('aria-pressed', other === button ? 'true' : 'false')); }
document.getElementById('brightness').addEventListener('click', (event) => {
  if (event.target.tagName !== 'BUTTON') return;
  brightness = event.target.dataset.value;
  referenceArmed = brightness === 'reference';   // each click on Reference area asks for a new rectangle
  pressOnly(event.currentTarget, event.target); layout(); render();
});
document.getElementById('imageset').addEventListener('click', (event) => {
  if (event.target.tagName !== 'BUTTON') return;
  useSet(event.target.dataset.value);
  pressOnly(event.currentTarget, event.target); show(index);
});
document.getElementById('display').addEventListener('click', (event) => {
  if (event.target.tagName !== 'BUTTON') return;
  display = event.target.dataset.value;
  pressOnly(event.currentTarget, event.target); render();
});
document.getElementById('prev').onclick = () => step(-1);
document.getElementById('next').onclick = () => step(1);
playButton.onclick = () => setPlaying(!playing);
slider.oninput = () => { setPlaying(false); show(Number(slider.value)); };
document.addEventListener('keydown', (event) => {
  if (event.target.tagName === 'SELECT' || event.target.tagName === 'INPUT') return;   // these handle their own keys
  if (event.key === 'ArrowLeft') step(-1);
  else if (event.key === 'ArrowRight') step(1);
  else if (event.key === 'Home') step(-index);
  else if (event.key === 'End') step(DATES.length - 1 - index);
  else if (event.key === ' ') setPlaying(!playing);
  else if (event.key === 'Escape') fullImage();
  else return;
  event.preventDefault();
});
// a focused button would also click itself on space
document.addEventListener('keyup', (event) => { if (event.key === ' ' && event.target.tagName === 'BUTTON') event.preventDefault(); });
function fromHash() { const i = DATES.indexOf(location.hash.slice(1)); show(i < 0 ? 0 : i); }
window.addEventListener('hashchange', () => { if (DATES[index] !== location.hash.slice(1)) fromHash(); });
document.getElementById('calibrated').hidden = !STATS.calibration;
document.getElementById('imageset').hidden = !STATS.sets.flat;
useSet('intensity');
layout();
fromHash();
</script>
</body>
</html>
"""


def write_viewer(outdir: Path, dates: list[str], title: str, meta: list[str], size: tuple[int, int], stats: dict) -> Path:
    """Write index.html: a viewer that plays, steps through, zooms into and normalizes <date>.jpg in outdir.

    size is the frame (width, height); stats holds cell, grid, calibration and sets (see the script in the page).
    """
    page = VIEWER.replace("__TITLE__", html.escape(title)).replace("__META__", " &middot; ".join(html.escape(item) for item in meta))
    page = page.replace("__DATES__", json.dumps(dates)).replace("__SIZE__", json.dumps(list(size))).replace("__STATS__", json.dumps(stats, separators=(",", ":")))
    path = outdir / "index.html"
    path.write_text(page)
    return path
