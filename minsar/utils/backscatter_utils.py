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
EARTH_RADIUS = 6371000.0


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
    return Stack(merged_dir.name.removeprefix("merged").lstrip("_"), False, files, lat, lon)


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


def intensity_db(slc_file: Path, window: Window, y_looks: int, x_looks: int) -> np.ndarray:
    """Multilooked intensity of the window in dB, north up; NaN where there is no data."""
    from osgeo import gdal

    gdal.UseExceptions()
    dataset = gdal.Open(str(slc_file))   # kept: the band is invalid once its dataset is released
    band = dataset.GetRasterBand(1)
    n_cols, n_rows = window.xsize // x_looks, window.ysize // y_looks
    if not (n_cols and n_rows):
        raise ValueError(f"window of {window.xsize} x {window.ysize} pixels is smaller than {x_looks} x {y_looks} looks")
    power_sum = np.zeros((n_rows, n_cols), dtype=np.float64)
    count = np.zeros((n_rows, n_cols), dtype=np.int64)
    strip_rows = max(STRIP_SAMPLES // (n_cols * x_looks * y_looks), 1)
    for row in range(0, n_rows, strip_rows):
        rows = min(strip_rows, n_rows - row)
        slc = band.ReadAsArray(window.xoff, window.yoff + row * y_looks, n_cols * x_looks, rows * y_looks)
        power = slc.real.astype(np.float32) ** 2 + slc.imag.astype(np.float32) ** 2
        valid = np.isfinite(power) & (power > 0)
        power[~valid] = 0
        power_sum[row:row + rows] = power.reshape(rows, y_looks, n_cols, x_looks).sum(axis=(1, 3), dtype=np.float64)
        count[row:row + rows] = valid.reshape(rows, y_looks, n_cols, x_looks).sum(axis=(1, 3))
    with np.errstate(divide="ignore", invalid="ignore"):
        db = (10 * np.log10(power_sum / count)).astype(np.float32)
    db[count == 0] = np.nan
    if window.flip_ud:
        db = db[::-1]
    if window.flip_lr:
        db = db[:, ::-1]
    return db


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
    """Worker: (date, frame or None, error or None). The frame is returned without a dB range, else written as JPEG."""
    date, slc_file, window, y_looks, x_looks, limits, jpeg = task
    try:
        db = intensity_db(slc_file, window, y_looks, x_looks)
        if limits is None:
            return date, db, None
        write_jpeg(db, *limits, jpeg)
        return date, None, None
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


VIEWER = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ backscatter</title>
<style>
  * { box-sizing: border-box; }
  body { margin: 0; background: #16181b; color: #e6e8ea; font: 15px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; }
  header { position: sticky; top: 0; z-index: 1; background: #1e2125; border-bottom: 1px solid #33383e; padding: 10px 16px; }
  h1 { margin: 0; font-size: 18px; font-weight: 600; }
  .meta { margin: 2px 0 8px; color: #9aa2ab; font-size: 13px; overflow-wrap: anywhere; }
  .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
  button, select { background: #2b3036; color: inherit; border: 1px solid #454c54; border-radius: 6px; padding: 6px 12px; font: inherit; cursor: pointer; }
  button:hover, select:hover { background: #363c44; }
  button:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid #6cb0ff; outline-offset: 2px; }
  #play { min-width: 76px; }
  #slider { flex: 1 1 220px; min-width: 160px; accent-color: #6cb0ff; }
  #date { font-size: 26px; font-weight: 600; font-variant-numeric: tabular-nums; }
  #counter { color: #9aa2ab; font-variant-numeric: tabular-nums; min-width: 84px; }
  label { color: #9aa2ab; }
  main { padding: 12px 16px; text-align: center; }
  #stage { position: relative; margin: 0 auto; overflow: hidden; background: #000; cursor: crosshair; touch-action: none; user-select: none; }
  #frame { position: absolute; max-width: none; }
  #selection { position: absolute; display: none; border: 1px solid #ffd54a; background: rgba(255, 213, 74, 0.15); pointer-events: none; }
  .keys { color: #6f7780; font-size: 12px; padding: 0 16px 12px; text-align: center; }
</style>
</head>
<body>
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
</header>
<main><div id="stage"><img id="frame" alt="backscatter" draggable="false"><div id="selection"></div></div></main>
<p class="keys">left / right arrow: step &middot; space: play / pause &middot; Home / End: first / last date &middot; drag a rectangle on the image: zoom &middot; double click or Esc: full image</p>
<script>
const DATES = __DATES__;
const SIZE = __SIZE__;   // frame width, height in pixels
const PRELOAD = 20, KEEP = 200;
const stage = document.getElementById('stage'), selection = document.getElementById('selection'), resetButton = document.getElementById('reset');
let view = {x: 0, y: 0, w: 1, h: 1};   // displayed part of the frame, as fractions of its width and height
let drag = null;
const frame = document.getElementById('frame'), slider = document.getElementById('slider');
const dateLabel = document.getElementById('date'), counter = document.getElementById('counter');
const playButton = document.getElementById('play'), fps = document.getElementById('fps');
const cache = new Map();
let index = 0, playing = false, playToken = 0;
slider.max = DATES.length - 1;

function load(i) {
  if (!cache.has(i)) { const image = new Image(); image.src = DATES[i] + '.jpg'; cache.set(i, image); }
  return cache.get(i);
}
function show(i) {
  index = (i + DATES.length) % DATES.length;
  const date = DATES[index];
  frame.src = load(index).src;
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

document.getElementById('prev').onclick = () => step(-1);
document.getElementById('next').onclick = () => step(1);
playButton.onclick = () => setPlaying(!playing);
slider.oninput = () => { setPlaying(false); show(Number(slider.value)); };

function layout() {
  // the displayed part fills the space under the header; the frame is scaled and shifted behind the stage
  const main = stage.parentElement;
  const availableW = main.clientWidth - 32;
  const availableH = Math.max(window.innerHeight - document.querySelector('header').offsetHeight - document.querySelector('.keys').offsetHeight - 40, 200);
  const aspect = (view.w * SIZE[0]) / (view.h * SIZE[1]);
  const stageW = Math.min(availableW, availableH * aspect), stageH = stageW / aspect;
  const imageW = stageW / view.w, imageH = imageW * SIZE[1] / SIZE[0];
  stage.style.width = stageW + 'px'; stage.style.height = stageH + 'px';
  frame.style.width = imageW + 'px'; frame.style.height = imageH + 'px';
  frame.style.left = (-view.x * imageW) + 'px'; frame.style.top = (-view.y * imageH) + 'px';
  frame.style.imageRendering = imageW / SIZE[0] >= 2 ? 'pixelated' : 'auto';
  resetButton.hidden = view.w === 1 && view.h === 1;
}
function setView(next) { view = next; layout(); }
function fullImage() { setView({x: 0, y: 0, w: 1, h: 1}); }
function pointerPosition(event) {
  const box = stage.getBoundingClientRect();
  return {x: Math.min(Math.max(event.clientX - box.left, 0), box.width), y: Math.min(Math.max(event.clientY - box.top, 0), box.height), box: box};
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
  setView({x: view.x + rect.x / box.width * view.w, y: view.y + rect.y / box.height * view.h, w: rect.w / box.width * view.w, h: rect.h / box.height * view.h});
});
stage.addEventListener('pointercancel', () => { drag = null; selection.style.display = 'none'; });
stage.addEventListener('dblclick', fullImage);
resetButton.onclick = fullImage;
window.addEventListener('resize', layout);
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
layout();
fromHash();
</script>
</body>
</html>
"""


def write_viewer(outdir: Path, dates: list[str], title: str, meta: list[str]) -> Path:
    """Write index.html: a viewer that plays, steps through and zooms into <date>.jpg in outdir."""
    from PIL import Image

    with Image.open(outdir / f"{dates[0]}.jpg") as image:
        size = list(image.size)
    page = VIEWER.replace("__TITLE__", html.escape(title)).replace("__META__", " &middot; ".join(html.escape(item) for item in meta)).replace("__DATES__", json.dumps(dates)).replace("__SIZE__", json.dumps(size))
    path = outdir / "index.html"
    path.write_text(page)
    return path
