#!/usr/bin/env python3
"""
NISAR time-series density heatmap (interactive).

Queries the ASF catalog (via asf_search) for NISAR L-band GSLC, RSLC and GUNW
products, counts GSLC and RSLC acquisition dates and GUNW date pairs per
track/frame/direction, and writes:

  <out>.html     interactive map (OpenStreetMap): frames color-coded by number
                 of GSLC dates (Color by: GSLC, RSLC dates or GUNW pairs),
                 starting at the color threshold (below: grey);
                 hovering over a frame shows track, frame, direction,
                 mode (bandwidth), number of GSLC dates, VALIDATED GSLC
                 dates, RSLC dates, GUNW pairs, first and last date. Buttons
                 switch between both / ascending / descending and the
                 product colored; sliders set frame opacity
                 and the number of dates coloring starts at;
                 "Draw/plot a box" opens the AOI field: two clicks draw a
                 box (S:N,W:E), an AOI pasted into the field (Enter) is
                 plotted; the lower left corner shows the lat/lon under the
                 mouse; clicking a frame opens its info (selectable) with
                 Select and "Create minsar command" (minsarIsce3App.bash
                 command for the selected frames and the box); background
                 maps: Streets, Satellite, Hillshade, Topographic, ...
  <out>.geojson  the same frames with their counts (QGIS / Google Earth)
  <out>.png      static version of the map (skip with --no-png)

Install:
    pip install asf_search geopandas shapely matplotlib
    (optional, OpenStreetMap background in the PNG: pip install contextily)

Color threshold: frames are colored from 20 dates on 2026-12-19, one date more
every 12 days (NISAR repeat cycle) after that; frames with fewer dates are grey.
--color-from overrides it. OpenStreetMap may refuse tiles to pages opened
straight from disk (file://); served from a web site (GitHub Pages) they load.

Regions (--region): conus (default), europe, seasia (= southeastasia),
                    hawaii, galapagos, northernandes, centralamerica, alaska,
                    global; all = one page per region except global, plus
                    README.md linking them, in --outdir, one ASF search per region

Examples:
    nisar_heatmap.py                               # continental US, all frames
    nisar_heatmap.py --min-dates 30                # only frames with 30+ dates
    nisar_heatmap.py --region europe --min-dates 20
    nisar_heatmap.py --region galapagos --direction DESCENDING
    nisar_heatmap.py --region hawaii --color-by GUNW
    nisar_heatmap.py --bbox -120 32 -114 36        # custom box (W S E N)
    nisar_heatmap.py --aoi my_polygon.geojson      # custom polygon
    nisar_heatmap.py --region all --outdir $MINSAR_HOME/tools/processing_reports/famelung/NISAR_GSLC_COVERAGE
"""
import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

REGIONS = {
    #                  W        S       E       N
    "conus":         (-125.0,  24.0,  -66.0,   50.0),
    "europe":        ( -25.0,  34.0,   45.0,   72.0),
    "seasia":        (  94.5, -12.0,  156.5,   21.5),
    "hawaii":        (-161.0,  18.5, -154.0,   22.5),
    "galapagos":     ( -92.2,  -1.6,  -89.0,    0.8),
    "northernandes": ( -82.0,  -5.0,  -75.0,   13.0),
    "centralamerica":( -92.5,   7.0,  -77.0,   18.5),
    "alaska":        (-180.0,  51.0, -129.0,   64.0),
    "global":        (-180.0, -55.0,  180.0,   66.0),
}
REGIONS["southeastasia"] = REGIONS["seasia"]
NOT_IN_ALL = {"southeastasia", "global"}

DEFAULT_START = "2025-09-01"
PRODUCTS = ("GSLC", "RSLC", "GUNW")   # GSLC and RSLC counted in dates, GUNW in date pairs
COUNT_FIELD = {"GSLC": "n_gslc", "RSLC": "n_rslc", "GUNW": "n_gunw"}
COUNT_LABEL = {"GSLC": "GSLC dates", "RSLC": "RSLC dates", "GUNW": "GUNW pairs"}
CMAP = "viridis_r"
BELOW_THRESHOLD_COLOR = "#bdbdbd"
COLOR_FROM_DATES = 20                 # threshold on COLOR_FROM_DAY
COLOR_FROM_DAY = date(2026, 12, 19)
COLOR_STEP_DAYS = 12                  # one more date per NISAR repeat cycle


def color_threshold(today=None):
    """Number of dates from which frames are colored: COLOR_FROM_DATES on COLOR_FROM_DAY, +1 every COLOR_STEP_DAYS."""
    days = ((today or date.today()) - COLOR_FROM_DAY).days
    return COLOR_FROM_DATES + max(days, 0) // COLOR_STEP_DAYS


def first(props, *keys):
    """Return the first property that exists (NISAR metadata key names vary)."""
    for k in keys:
        v = props.get(k)
        if v not in (None, "", "NA"):
            return v
    return None


def is_validated(r):
    """True if the product belongs to a VALIDATED collection (checks metadata, then UMM)."""
    pr = r.properties
    for k in ("dataMaturity", "productVersionMaturity", "maturity", "collectionName"):
        v = pr.get(k)
        if v and "VALIDATED" in str(v).upper():
            return True
    umm = getattr(r, "umm", None) or {}
    ref = umm.get("CollectionReference", {}) if isinstance(umm, dict) else {}
    for v in ref.values():
        if "VALIDATED" in str(v).upper():
            return True
    for v in pr.values():
        if isinstance(v, str) and v.upper() == "VALIDATED":
            return True
    return False


def get_mode(r):
    """Radar mode / bandwidth, e.g. '40+5 MHz'. Uses metadata if present, else the
    MODE field of the NISAR file name (NISAR_IL_PT_PROD_CYC_REL_P_FRM_MODE_...),
    whose 4 digits are frequency-A and frequency-B bandwidth in MHz."""
    pr = r.properties
    for k in ("bandwidth", "rangeBandwidth", "radarMode", "beamModeType", "beamMode"):
        v = pr.get(k)
        if v not in (None, "", "NA"):
            return str(v)
    name = first(pr, "sceneName", "fileID", "fileName") or ""
    tok = str(name).split("_")
    if len(tok) > 8 and tok[0].upper() == "NISAR" and len(tok[8]) == 4 and tok[8].isdigit():
        a, b = int(tok[8][:2]), int(tok[8][2:])
        return f"{a}+{b} MHz" if b else f"{a} MHz"
    return "unknown"


def search_asf(args, aoi, product):
    import asf_search as asf
    from shapely.geometry import box

    opts = dict(dataset=asf.DATASET.NISAR, processingLevel=product)
    if aoi is not None:
        # ASF limits WKT size: search with a simplified outline, clip exactly afterwards
        opts["intersectsWith"] = aoi.wkt if len(aoi.wkt) <= 5000 else aoi.simplify(0.1).convex_hull.wkt
    elif args.bbox:
        opts["intersectsWith"] = box(*args.bbox).wkt
    if args.start:
        opts["start"] = args.start
    if args.end:
        opts["end"] = args.end
    if args.direction:
        opts["flightDirection"] = args.direction
    if args.max_results:
        opts["maxResults"] = args.max_results

    print("Searching ASF:", {k: v for k, v in opts.items() if k != "intersectsWith"},
          "region:", args.region, file=sys.stderr)
    results = asf.search(**opts)
    print(f"{len(results)} products returned", file=sys.stderr)
    return results


def search_all(args, aoi):
    """ASF results per product in PRODUCTS."""
    return {product: search_asf(args, aoi, product) for product in PRODUCTS}


def gunw_pair(r):
    """(reference, secondary) date YYYY-MM-DD of a GUNW: first and third time in its file name."""
    import re
    name = str(first(r.properties, "fileName", "sceneName", "fileID") or "")
    times = re.findall(r"_(\d{4})(\d{2})(\d{2})T\d{6}", name)
    return ("-".join(times[0]), "-".join(times[2])) if len(times) >= 4 else None


def aggregate(results_by_product):
    """Group products by (track, frame, direction) -> GSLC/RSLC dates, GUNW pairs, footprint (GSLC first)."""
    import geopandas as gpd
    from shapely.geometry import shape
    from shapely.ops import unary_union

    dates = {product: defaultdict(set) for product in PRODUCTS}   # GUNW: date pairs
    all_dates = defaultdict(set)
    vdates = defaultdict(set)
    mdates = defaultdict(lambda: defaultdict(set))   # key -> mode -> dates
    geoms = {product: defaultdict(list) for product in PRODUCTS}
    skipped = 0
    for product in PRODUCTS:
        for r in results_by_product[product]:
            pr = r.properties
            track = first(pr, "pathNumber", "relativeOrbit", "track", "trackNumber")
            frame = first(pr, "frameNumber", "frame")
            direc = first(pr, "flightDirection") or "UNKNOWN"
            t = first(pr, "startTime", "processingDate")
            pair = gunw_pair(r) if product == "GUNW" else None
            if track is None or frame is None or t is None or not r.geometry or (product == "GUNW" and pair is None):
                skipped += 1
                continue
            key = (int(track), int(frame), str(direc).upper())
            d = str(t)[:10]
            if product == "GUNW":
                dates[product][key].add(pair)
                all_dates[key].update(pair)
            else:
                dates[product][key].add(d)
                all_dates[key].add(d)
            if product == "GSLC":
                if is_validated(r):
                    vdates[key].add(d)
                mdates[key][get_mode(r)].add(d)
            geoms[product][key].append(shape(r.geometry))
    if skipped:
        print(f"Skipped {skipped} products with missing track/frame/time/footprint/date pair", file=sys.stderr)
    if dates["GSLC"] and not vdates:
        print("Note: no product was recognised as VALIDATED (or none exist in this search); "
              "the 'Validated dates' row will show 0.", file=sys.stderr)

    def mode_summary(k):
        items = sorted(mdates[k].items(), key=lambda kv: -len(kv[1]))
        if not items:
            return "no GSLC"
        if len(items) == 1:
            return items[0][0]
        return ", ".join(f"{m} ({len(ds)})" for m, ds in items)

    def footprint(k):
        return unary_union(next(geoms[p][k] for p in PRODUCTS if geoms[p][k])).buffer(0)

    rows = [dict(track=k[0], frame=k[1], direction=k[2], mode=mode_summary(k),
                 **{COUNT_FIELD[p]: len(dates[p][k]) for p in PRODUCTS}, n_validated=len(vdates[k]),
                 first=min(all_dates[k]), last=max(all_dates[k]), geometry=footprint(k))
            for k in all_dates]
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


def colors_for(values, vmin, vmax):
    """Colormap colors for values from vmin to vmax; grey below vmin."""
    import matplotlib
    import matplotlib.colors as mcolors
    cmap = matplotlib.colormaps[CMAP]
    norm = mcolors.Normalize(vmin=vmin, vmax=max(vmax, vmin + 1))
    return [mcolors.to_hex(cmap(norm(v))) if v >= vmin else BELOW_THRESHOLD_COLOR for v in values]


def write_html(gdf, path, title, bbox, vmin, color_by):
    """Standalone Leaflet page on OpenStreetMap (loads Leaflet from a CDN). Frames are colored by the color_by count
    (switchable in the page), from vmin on; a slider in the page moves that lower limit."""
    import matplotlib
    import matplotlib.colors as mcolors
    ranges = {}   # product -> [min, max, color-from] of its count over the frames that have it
    for product in PRODUCTS:
        n = gdf[COUNT_FIELD[product]]
        n = n[n > 0]
        lo, hi = (int(n.min()), int(n.max())) if len(n) else (0, 0)
        ranges[product] = [lo, hi, min(max(vmin, lo), hi)]
    geojson = json.loads(gdf.to_json())

    cmap = matplotlib.colormaps[CMAP]
    cmap_stops = [mcolors.to_hex(cmap(i / 20)) for i in range(21)]
    gradient = ", ".join(cmap_stops)

    osm = "&copy; OpenStreetMap contributors"
    esri = "https://server.arcgisonline.com/ArcGIS/rest/services/{}/MapServer/tile/{{z}}/{{y}}/{{x}}"
    esri_attrib = "Tiles &copy; Esri"
    carto = "https://{{s}}.basemaps.cartocdn.com/{}/{{z}}/{{x}}/{{y}}{{r}}.png"
    carto_attrib = osm + " &copy; CARTO"
    basemaps = {  # name: [(url, attribution, max native zoom), ...] drawn bottom to top
        "Streets": [("https://tile.openstreetmap.org/{z}/{x}/{y}.png", osm, 19)],
        "Satellite": [(esri.format("World_Imagery"), esri_attrib, 19)],
        "Satellite + labels": [(esri.format("World_Imagery"), esri_attrib, 19),
                               (esri.format("Reference/World_Boundaries_and_Places"), esri_attrib, 19)],
        "Hillshade": [(esri.format("Elevation/World_Hillshade"), esri_attrib, 16)],
        "Topographic": [("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
                         osm + ", SRTM | &copy; OpenTopoMap (CC-BY-SA)", 17)],
        "Esri Topo": [(esri.format("World_Topo_Map"), esri_attrib, 19)],
        "Light": [(carto.format("light_all"), carto_attrib, 19)],
        "Dark": [(carto.format("dark_all"), carto_attrib, 19)],
    }

    if bbox:
        fit = f"map.fitBounds([[{bbox[1]}, {bbox[0]}], [{bbox[3]}, {bbox[2]}]]);"
    else:
        fit = "map.fitBounds(layer.getBounds());"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>
  html, body {{ height: 100%; margin: 0; font-family: -apple-system, Helvetica, Arial, sans-serif; }}
  #map {{ position: absolute; top: 44px; bottom: 0; left: 0; right: 0; }}
  #hdr {{ height: 44px; display: flex; align-items: center; padding: 0 14px; font-size: 15px;
          font-weight: 600; border-bottom: 1px solid #ddd; box-sizing: border-box; }}
  .legend {{ background: white; padding: 8px 10px; border-radius: 6px; font-size: 12px;
             box-shadow: 0 1px 4px rgba(0,0,0,.3); }}
  .legend .bar {{ width: 180px; height: 12px; background: linear-gradient(to right, {gradient});
                  margin: 4px 0 2px; }}
  .legend .ticks {{ display: flex; justify-content: space-between; }}
  .ctl {{ background: white; padding: 8px 10px; border-radius: 6px; font-size: 12px;
          box-shadow: 0 1px 4px rgba(0,0,0,.3); }}
  .ctl .btns {{ display: flex; gap: 0; margin-bottom: 8px; }}
  .ctl button {{ border: 1px solid #999; background: #fff; padding: 4px 9px; font-size: 12px;
                 cursor: pointer; margin-left: -1px; }}
  .ctl button:first-child {{ border-radius: 4px 0 0 4px; margin-left: 0; }}
  .ctl button:last-child {{ border-radius: 0 4px 4px 0; }}
  .ctl button.on {{ background: #333; color: #fff; border-color: #333; }}
  .ctl input[type=range] {{ width: 150px; vertical-align: middle; }}
  .leaflet-tooltip table td {{ padding: 0 4px; }}
  .leaflet-tooltip table td:first-child {{ color: #666; }}
  .boxbtn {{ background: white; border: 2px solid rgba(0,0,0,.25); border-radius: 4px; padding: 5px 9px;
             font-size: 12px; cursor: pointer; }}
  .boxbtn.on {{ background: #333; color: #fff; }}
  .aoi {{ background: white; padding: 8px 10px; border-radius: 6px; font-size: 12px;
          box-shadow: 0 1px 4px rgba(0,0,0,.3); display: none; }}
  .aoi input {{ font-family: Menlo, Consolas, monospace; font-size: 12px; width: 230px; }}
  .aoi input.bad {{ outline: 2px solid #d62728; }}
  .cursorpos {{ background: rgba(255,255,255,.85); padding: 2px 6px; border-radius: 4px;
                font-family: Menlo, Consolas, monospace; font-size: 12px; min-width: 150px; }}
  .cursorpos:empty {{ display: none; }}
  .aoi button {{ font-size: 12px; margin-left: 4px; cursor: pointer; }}
  .drawing, .drawing .leaflet-interactive {{ cursor: crosshair !important; }}
  .drawing .leaflet-tooltip-pane, .popupopen .leaflet-tooltip-pane {{ display: none; }}
  .leaflet-popup-content table td {{ padding: 0 4px; }}
  .leaflet-popup-content table td:first-child {{ color: #666; }}
  .leaflet-popup-content button {{ font-size: 12px; margin: 6px 4px 0 0; cursor: pointer; }}
  #cmdwin {{ position: fixed; top: 80px; left: 50%; transform: translateX(-50%); z-index: 2000; width: min(760px, 92vw);
             background: white; padding: 12px 14px; border-radius: 8px; box-shadow: 0 2px 12px rgba(0,0,0,.4);
             font-size: 13px; display: none; }}
  #cmdwin textarea {{ width: 100%; box-sizing: border-box; font-family: Menlo, Consolas, monospace; font-size: 12px;
                      height: 3.2em; margin: 2px 0 4px; }}
  #cmdwin .cmdlabel {{ margin-top: 8px; font-weight: 600; }}
  #cmdwin input {{ font-family: Menlo, Consolas, monospace; font-size: 12px; width: 200px; }}
  #cmdwin button {{ font-size: 12px; margin-right: 4px; cursor: pointer; }}
  #cmdwin .note {{ color: #666; }}
  #cmdwin .err {{ color: #d62728; }}
</style>
</head>
<body>
<div id="hdr">{title}</div>
<div id="map"></div>
<div id="cmdwin">
  <b>minsarIsce3App.bash command</b>
  <div style="margin-top:6px">Name <input id="cmdname" value="AreaName"></div>
  <div id="cmdinfo" class="note" style="margin-top:6px"></div>
  <div id="cmdaoiblock"><div class="cmdlabel">AOI:</div><textarea id="cmdaoi" readonly></textarea>
    <button class="cmdcopy" data-src="cmdaoi">Copy</button></div>
  <div id="cmdframeblock"><div class="cmdlabel">Whole frame:</div><textarea id="cmdframe" readonly></textarea>
    <button class="cmdcopy" data-src="cmdframe">Copy</button></div>
  <div style="margin-top:10px"><button id="cmdclearsel">Clear selection</button><button id="cmdclose">Close</button></div>
</div>
<script>
const data = {json.dumps(geojson)};
const map = L.map('map', {{ worldCopyJump: true }});
const basemaps = {{}};
for (const [name, layers] of Object.entries({json.dumps(basemaps)})) {{
  basemaps[name] = L.layerGroup(layers.map(([url, attribution, maxNativeZoom]) =>
    L.tileLayer(url, {{ attribution, maxNativeZoom, maxZoom: 19, subdomains: 'abc' }})));
}}
basemaps['Streets'].addTo(map);
L.control.layers(basemaps, null, {{ position: 'topright' }}).addTo(map);

let fillOpacity = 0.3;
let dirFilter = 'ALL';
const countField = {json.dumps(COUNT_FIELD)};
const countLabel = {json.dumps(COUNT_LABEL)};
const ranges = {json.dumps(ranges)};
let colorBy = '{color_by}';
let colorFrom = ranges[colorBy][2];
let maxDates = ranges[colorBy][1];
const count = p => p[countField[colorBy]];
const cmapStops = {json.dumps(cmap_stops)};
const hexRgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
function colorFor(n) {{
  if (n < colorFrom) return '{BELOW_THRESHOLD_COLOR}';
  const t = Math.min(1, (n - colorFrom) / Math.max(maxDates - colorFrom, 1)) * (cmapStops.length - 1);
  const i = Math.min(Math.floor(t), cmapStops.length - 2), w = t - i;
  const a = hexRgb(cmapStops[i]), b = hexRgb(cmapStops[i + 1]);
  return 'rgb(' + a.map((v, k) => Math.round(v + (b[k] - v) * w)).join(',') + ')';
}}

const selected = new Map();  // frames for the minsar command
const frameKey = p => `${{p.track}}-${{p.frame}}-${{p.direction}}`;
function style(f) {{
  const s = {{ color: '#222', weight: 0.6, opacity: 0.8, fillColor: colorFor(count(f.properties)), fillOpacity: fillOpacity }};
  return selected.has(frameKey(f.properties)) ? {{ ...s, color: '#d62728', weight: 3, opacity: 1 }} : s;
}}
function tip(p) {{
  return `<table>
     <tr><td>Track</td><td><b>${{p.track}}</b></td></tr>
     <tr><td>Frame</td><td><b>${{p.frame}}</b></td></tr>
     <tr><td>Direction</td><td>${{p.direction}}</td></tr>
     <tr><td>Mode</td><td>${{p.mode}}</td></tr>
     <tr><td>GSLC dates</td><td><b>${{p.n_gslc}}</b></td></tr>
     <tr><td>Validated GSLC dates</td><td>${{p.n_validated}}</td></tr>
     <tr><td>RSLC dates</td><td><b>${{p.n_rslc}}</b></td></tr>
     <tr><td>GUNW pairs</td><td><b>${{p.n_gunw}}</b></td></tr>
     <tr><td>Span</td><td>${{p.first}} &ndash; ${{p.last}}</td></tr>
   </table>`;
}}
let layer = null;
function draw() {{
  if (layer) map.removeLayer(layer);
  data.features.sort((a, b) => count(a.properties) - count(b.properties));  // dense frames drawn last = on top
  layer = L.geoJSON(data, {{
    filter: f => count(f.properties) > 0 && (dirFilter === 'ALL' || f.properties.direction === dirFilter),
    style: style,
    onEachFeature: (f, l) => {{
      l.bindTooltip(tip(f.properties), {{ sticky: true }});
      l.on('mouseover', () => {{ if (!drawing) {{ l.setStyle({{ weight: 2.5, color: '#000', opacity: 1 }}); l.bringToFront(); }} }});
      l.on('mouseout',  () => layer.resetStyle(l));
      l.on('click', ev => {{ if (!drawing) L.popup({{ maxWidth: 400 }}).setLatLng(ev.latlng).setContent(framePopup(f.properties)).openOn(map); }});
    }}
  }}).addTo(map);
  const n = layer.getLayers().length;
  const el = document.getElementById('nframes');
  if (el) el.textContent = n + ' frames';
}}
draw();
{fit}
map.on('popupopen', () => map.getContainer().classList.add('popupopen'));
map.on('popupclose', () => map.getContainer().classList.remove('popupopen'));

function framePopup(p) {{
  const d = document.createElement('div');
  d.innerHTML = tip(p) + '<button class="sel"></button><button class="cmd">Create minsar command</button>';
  const sel = d.querySelector('.sel');
  const label = () => {{ sel.textContent = selected.has(frameKey(p)) ? 'Deselect' : 'Select'; }};
  label();
  sel.addEventListener('click', () => {{ toggleFrame(p); label(); }});
  d.querySelector('.cmd').addEventListener('click', () => {{
    if (!selected.has(frameKey(p))) toggleFrame(p);
    map.closePopup();
    openCommand();
  }});
  return d;
}}
function toggleFrame(p) {{
  const k = frameKey(p);
  selected.has(k) ? selected.delete(k) : selected.set(k, p);
  layer.setStyle(style);
  updateCommand();
}}

// minsarIsce3App.bash commands for the selected frames: whole frames downloaded, the AOI (box) or the whole frames processed
function updateCommand() {{
  const info = document.getElementById('cmdinfo');
  const aoiBlock = document.getElementById('cmdaoiblock'), frameBlock = document.getElementById('cmdframeblock');
  const frames = [...selected.values()];
  const name = document.getElementById('cmdname').value.trim() || 'AreaName';
  info.className = 'note';
  aoiBlock.style.display = frameBlock.style.display = 'none';
  if (!frames.length) {{
    info.textContent = 'No frame selected: click a frame, then Select.';
    return;
  }}
  const tracks = new Set(frames.map(p => `${{p.track}} ${{p.direction}}`));
  if (tracks.size > 1) {{
    info.className = 'err';
    info.textContent = 'Selected frames must share track and direction: ' + [...tracks].join(', ');
    return;
  }}
  const p0 = frames[0];
  const frameNumbers = frames.map(p => Number(p.frame)).sort((a, b) => a - b);
  const frameList = frameNumbers.join(',');
  const frameToken = frameNumbers.map(n => 'F' + n).join('');  // minsarIsce3App.bash appends it to NAME in whole-frame mode
  const dir = p0.direction === 'ASCENDING' ? 'asc' : 'desc';
  const opts = `--platform NISAR --asf.relativeOrbit ${{p0.track}} --asf.frame ${{frameList}} --whole-frame`;
  info.textContent = `Track ${{p0.track}} ${{p0.direction}}, frames ${{frameList}}` + (rect ? '' : '; draw/plot a box for an AOI command');
  if (rect) {{
    const aoi = document.getElementById('aoitxt').value.trim();
    document.getElementById('cmdaoi').value = `minsarIsce3App.bash ${{aoi}} ${{name}} --flight-dir ${{dir}} ${{opts}}`;
    aoiBlock.style.display = 'block';
  }}
  const frameName = name.endsWith(frameToken) ? name : name + frameToken;
  document.getElementById('cmdframe').value = `minsarIsce3App.bash ${{frameName}} ${{opts}}`;
  frameBlock.style.display = 'block';
}}
function openCommand() {{
  updateCommand();
  document.getElementById('cmdwin').style.display = 'block';
}}
document.getElementById('cmdname').addEventListener('input', updateCommand);
document.getElementById('cmdclose').addEventListener('click', () => {{ document.getElementById('cmdwin').style.display = 'none'; }});
document.getElementById('cmdclearsel').addEventListener('click', () => {{ selected.clear(); layer.setStyle(style); updateCommand(); }});
document.querySelectorAll('#cmdwin .cmdcopy').forEach(b => b.addEventListener('click', () => {{
  const t = document.getElementById(b.dataset.src);
  t.select();
  (navigator.clipboard ? navigator.clipboard.writeText(t.value) : Promise.reject()).catch(() => document.execCommand('copy'));
}}));

const ctl = L.control({{ position: 'topright' }});
ctl.onAdd = () => {{
  const d = L.DomUtil.create('div', 'ctl');
  d.innerHTML = `<div class="btns dirbtns">
      <button data-dir="ALL" class="on">Both</button>
      <button data-dir="ASCENDING">Ascending</button>
      <button data-dir="DESCENDING">Descending</button>
    </div>
    <div class="btns prodbtns">Color by&nbsp;
      ${{Object.keys(countField).map(k => `<button data-prod="${{k}}"${{k === colorBy ? ' class="on"' : ''}}>${{k}}</button>`).join('')}}
    </div>
    <label>Opacity <input id="op" type="range" min="0" max="100" value="${{fillOpacity * 100}}"></label><br>
    <label>Color from <input id="cfrom" type="range" step="1"> <b id="cfromval"></b> <span id="cfromunit"></span></label>`;
  L.DomEvent.disableClickPropagation(d);
  L.DomEvent.disableScrollPropagation(d);
  d.querySelectorAll('.dirbtns button').forEach(b => b.addEventListener('click', () => {{
    d.querySelectorAll('.dirbtns button').forEach(x => x.classList.remove('on'));
    b.classList.add('on');
    dirFilter = b.dataset.dir;
    draw();
  }}));
  d.querySelectorAll('.prodbtns button').forEach(b => b.addEventListener('click', () => {{
    d.querySelectorAll('.prodbtns button').forEach(x => x.classList.remove('on'));
    b.classList.add('on');
    colorBy = b.dataset.prod;
    [, maxDates, colorFrom] = ranges[colorBy];
    setColorSlider();
    draw();
    updateLegend();
  }}));
  d.querySelector('#cfrom').addEventListener('input', e => {{
    colorFrom = Number(e.target.value);
    document.getElementById('cfromval').textContent = colorFrom;
    layer.setStyle(style);
    updateLegend();
  }});
  d.querySelector('#op').addEventListener('input', e => {{
    fillOpacity = e.target.value / 100;
    layer.setStyle(style);
  }});
  return d;
}};
ctl.addTo(map);
function setColorSlider() {{
  const s = document.getElementById('cfrom');
  s.min = ranges[colorBy][0];
  s.max = ranges[colorBy][1];
  s.value = colorFrom;
  document.getElementById('cfromval').textContent = colorFrom;
  document.getElementById('cfromunit').textContent = countLabel[colorBy].split(' ')[1];
}}
setColorSlider();

const legend = L.control({{ position: 'bottomright' }});
legend.onAdd = () => {{
  const d = L.DomUtil.create('div', 'legend');
  d.innerHTML = `<b id="ltitle"></b><div class="bar"></div>
    <div class="ticks"><span id="tlo"></span><span id="tmid"></span><span id="thi"></span></div>
    <div style="margin-top:4px"><span style="display:inline-block;width:12px;height:10px;background:{BELOW_THRESHOLD_COLOR};border:1px solid #888"></span> fewer than <span id="tbelow"></span></div>
    <div id="nframes" style="margin-top:4px;color:#666">${{layer.getLayers().length}} frames</div>`;
  return d;
}};
legend.addTo(map);
function updateLegend() {{
  document.getElementById('ltitle').textContent = countLabel[colorBy] + ' per frame';
  document.getElementById('thi').textContent = maxDates;
  document.getElementById('tlo').textContent = colorFrom;
  document.getElementById('tmid').textContent = Math.round((colorFrom + maxDates) / 2);
  document.getElementById('tbelow').textContent = colorFrom;
}}
updateLegend();

// Draw/plot a box: the button shows the AOI field (S:N,W:E, for subset processing) and arms drawing: click a corner,
// move the mouse, click the opposite corner; a pasted AOI is plotted. Turning the button off removes the box.
let boxOn = false, drawing = false, corner = null, rect = null;
const boxBtn = L.control({{ position: 'topleft' }});
boxBtn.onAdd = () => {{
  const b = L.DomUtil.create('button', 'boxbtn');
  b.id = 'boxbtn';
  b.textContent = 'Draw/plot a box';
  L.DomEvent.disableClickPropagation(b);
  b.addEventListener('click', toggleBox);
  return b;
}};
boxBtn.addTo(map);
const aoiBox = L.control({{ position: 'topleft' }});
aoiBox.onAdd = () => {{
  const d = L.DomUtil.create('div', 'aoi');
  d.id = 'aoi';
  d.innerHTML = `<div style="margin-bottom:4px"><b>AOI</b> (S:N,W:E)</div>
    <input id="aoitxt" placeholder="paste S:N,W:E, Enter"><button id="aoicopy">Copy</button><button id="aoiclear">&times;</button>`;
  L.DomEvent.disableClickPropagation(d);
  d.querySelector('#aoicopy').addEventListener('click', () => {{
    const t = document.getElementById('aoitxt');
    t.select();
    (navigator.clipboard ? navigator.clipboard.writeText(t.value) : Promise.reject()).catch(() => document.execCommand('copy'));
  }});
  d.querySelector('#aoiclear').addEventListener('click', () => {{ clearBox(); startDrawing(); }});
  const t = d.querySelector('#aoitxt');
  t.addEventListener('keydown', ev => {{ if (ev.key === 'Enter') drawTypedAoi(); }});
  t.addEventListener('paste', () => setTimeout(drawTypedAoi, 0));
  t.addEventListener('input', () => t.classList.remove('bad'));
  return d;
}};
aoiBox.addTo(map);
const cursorPos = L.control({{ position: 'bottomleft' }});
cursorPos.onAdd = () => {{
  const d = L.DomUtil.create('div', 'cursorpos');
  d.id = 'cursorpos';
  return d;
}};
cursorPos.addTo(map);

const wrapLon = x => ((x + 180) % 360 + 360) % 360 - 180;
function toggleBox() {{
  boxOn = !boxOn;
  document.getElementById('boxbtn').classList.toggle('on', boxOn);
  document.getElementById('aoi').style.display = boxOn ? 'block' : 'none';
  if (boxOn) startDrawing();
  else {{ stopDrawing(); clearBox(); }}
}}
function startDrawing() {{
  drawing = true;
  map.getContainer().classList.add('drawing');
  map.doubleClickZoom.disable();
}}
function stopDrawing() {{
  drawing = false;
  corner = null;
  map.getContainer().classList.remove('drawing');
  map.doubleClickZoom.enable();
}}
function clearBox() {{
  if (rect) map.removeLayer(rect);
  rect = null;
  const t = document.getElementById('aoitxt');
  t.value = '';
  t.classList.remove('bad');
  updateCommand();
}}
// S:N,W:E; a box across the dateline has W > E
function drawTypedAoi() {{
  const t = document.getElementById('aoitxt');
  const m = t.value.trim().match(/^(-?\\d+(?:\\.\\d*)?)\\s*:\\s*(-?\\d+(?:\\.\\d*)?)\\s*,\\s*(-?\\d+(?:\\.\\d*)?)\\s*:\\s*(-?\\d+(?:\\.\\d*)?)$/);
  const [s, n, w, e0] = m ? m.slice(1).map(Number) : [];
  if (!m || s >= n || Math.abs(s) > 90 || Math.abs(n) > 90 || Math.abs(w) > 180 || Math.abs(e0) > 180 || w === e0) {{
    t.classList.add('bad');
    return;
  }}
  t.classList.remove('bad');
  if (drawing) stopDrawing();
  if (rect) map.removeLayer(rect);
  const e = e0 < w ? e0 + 360 : e0;
  rect = L.rectangle([[s, w], [n, e]], {{ color: '#d62728', weight: 2, fill: false, interactive: false }}).addTo(map);
  map.fitBounds(rect.getBounds(), {{ padding: [40, 40] }});
  updateCommand();
}}
function showAoi(b) {{
  const f = v => v.toFixed(3);
  const s = b.getSouth(), n = b.getNorth(), w = wrapLon(b.getWest()), e = wrapLon(b.getEast());
  document.getElementById('aoitxt').value = `${{f(s)}}:${{f(n)}},${{f(w)}}:${{f(e)}}`;
  document.getElementById('aoitxt').classList.remove('bad');
  updateCommand();
}}
map.on('click', ev => {{
  if (!drawing) return;
  if (!corner) {{
    corner = ev.latlng;
    rect = L.rectangle(L.latLngBounds(corner, corner), {{ color: '#d62728', weight: 2, fill: false, interactive: false }}).addTo(map);
    return;
  }}
  rect.setBounds(L.latLngBounds(corner, ev.latlng));
  showAoi(rect.getBounds());
  stopDrawing();
}});
map.on('mousemove', ev => {{
  document.getElementById('cursorpos').textContent = `${{ev.latlng.lat.toFixed(4)}}, ${{wrapLon(ev.latlng.lng).toFixed(4)}}`;
  if (drawing && corner) {{
    rect.setBounds(L.latLngBounds(corner, ev.latlng));
    showAoi(rect.getBounds());
  }}
}});
map.on('mouseout', () => {{ document.getElementById('cursorpos').textContent = ''; }});
document.addEventListener('keydown', ev => {{
  if (ev.key === 'Escape' && drawing) {{ if (corner) clearBox(); stopDrawing(); }}
  else if (ev.key === 'Escape') document.getElementById('cmdwin').style.display = 'none';
}});
</script>
</body>
</html>
"""
    with open(path, "w") as fh:
        fh.write(html)


def plot_frames(ax, gdf, vmin, color_by, **kw):
    """Frames with color_by products colored by their count from vmin on (grey below), with a colorbar."""
    import matplotlib
    import matplotlib.colors as mcolors
    import matplotlib.pyplot as plt
    field = COUNT_FIELD[color_by]
    g = gdf[gdf[field] > 0].sort_values(field)
    vmax = max(int(g[field].max()), vmin + 1)
    g.plot(ax=ax, color=colors_for(g[field], vmin, vmax), edgecolor="#222", linewidth=0.3, alpha=0.35, **kw)
    sm = plt.cm.ScalarMappable(norm=mcolors.Normalize(vmin=vmin, vmax=vmax), cmap=matplotlib.colormaps[CMAP])
    plt.colorbar(sm, ax=ax, shrink=0.6, label=f"{COUNT_LABEL[color_by]} per frame (grey: fewer than {vmin})")


def write_png(gdf, path, title, bbox, vmin, color_by):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    try:
        import contextily as ctx
        fig, ax = plt.subplots(figsize=(14, 8))
        plot_frames(ax, gdf.to_crs(epsg=3857), vmin, color_by)
        if bbox:
            import geopandas as gpd
            from shapely.geometry import box
            b = gpd.GeoSeries([box(*bbox)], crs="EPSG:4326").to_crs(epsg=3857).total_bounds
            ax.set_xlim(b[0], b[2]); ax.set_ylim(b[1], b[3])
        ctx.add_basemap(ax, source=ctx.providers.OpenStreetMap.Mapnik)
        ax.set_axis_off()
        ax.set_title(title)
        plt.tight_layout()
        plt.savefig(path, dpi=200)
        plt.close(fig)
        return
    except ImportError:
        pass
    try:
        import cartopy.crs as ccrs
        import cartopy.feature as cfeature
        fig = plt.figure(figsize=(14, 8))
        ax = plt.axes(projection=ccrs.PlateCarree())
        ax.add_feature(cfeature.LAND, facecolor="#f2f2f2")
        ax.add_feature(cfeature.COASTLINE, linewidth=0.4)
        ax.add_feature(cfeature.BORDERS, linewidth=0.2)
        kw = dict(transform=ccrs.PlateCarree())
    except ImportError:
        fig, ax = plt.subplots(figsize=(14, 8))
        kw = {}
    plot_frames(ax, gdf, vmin, color_by, **kw)
    if bbox:
        if kw:
            ax.set_extent([bbox[0], bbox[2], bbox[1], bbox[3]], crs=ccrs.PlateCarree())
        else:
            ax.set_xlim(bbox[0], bbox[2])
            ax.set_ylim(bbox[1], bbox[3])
    ax.set_title(title)
    plt.tight_layout()
    plt.savefig(path, dpi=200)
    plt.close(fig)


def make_title(args, region, gdf, vmin):
    """Page and PNG title."""
    dir_txt = args.direction.lower() if args.direction else "asc + desc"
    cut = f", ≥{args.min_dates} {COUNT_LABEL[args.color_by]}" if args.min_dates else ""
    return (f"NISAR {args.color_by} time series — {region} ({dir_txt}{cut}), {gdf['first'].min()} to {gdf['last'].max()}, "
            f"colored from {vmin} dates (as of {date.today().isoformat()})")


def frames_in(gdf, area, min_dates, color_by):
    """Frames intersecting area (a shapely geometry, or None for all) with at least min_dates color_by dates (pairs)."""
    if area is not None:
        gdf = gdf[gdf.intersects(area)]
    return gdf[gdf[COUNT_FIELD[color_by]] >= min_dates] if min_dates else gdf


def print_longest(gdf):
    print("\nLongest time series:")
    print(gdf.sort_values("n_gslc", ascending=False)
             [["track", "frame", "direction", "mode", "n_gslc", "n_validated", "n_rslc", "n_gunw", "first", "last"]]
             .head(25).to_string(index=False))


def pages_base_url(outdir):
    """GitHub Pages URL of outdir when it is in a clone of a GitHub repository, else '' (links stay relative)."""
    import re
    import subprocess
    outdir = Path(outdir).resolve()
    try:
        top = subprocess.check_output(["git", "-C", str(outdir), "rev-parse", "--show-toplevel"], text=True,
                                      stderr=subprocess.DEVNULL).strip()
        remote = subprocess.check_output(["git", "-C", str(outdir), "remote", "get-url", "origin"], text=True,
                                         stderr=subprocess.DEVNULL).strip()
    except (subprocess.CalledProcessError, OSError):
        return ""
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(\.git)?$", remote)
    if not m:
        return ""
    rel = outdir.relative_to(Path(top).resolve()).as_posix()
    return f"https://{m.group(1).lower()}.github.io/{m.group(2)}/" + (f"{rel}/" if rel != "." else "")


def write_readme(outdir, pages, args, vmin):
    """README.md in outdir: what the maps show, a table linking each region page, and the update command."""
    base = pages_base_url(outdir)
    regions = ", ".join(region for region, *_ in pages)
    rows = "\n".join(f"| [{region}]({base}{Path(page).name}) | {n} | {n_col} |" for region, page, n, n_col in pages)
    readme = f"""# NISAR GSLC, RSLC and GUNW coverage

Interactive maps of NISAR frames per region, colored by the number of {COUNT_LABEL[args.color_by]} since {args.start} \
("Color by" switches between GSLC dates, RSLC dates and GUNW pairs). Updated {date.today().isoformat()}. \
Hover a frame for track, frame, direction, mode, GSLC, RSLC dates, GUNW pairs and span; "Draw/plot a box" gives an AOI as S:N,W:E or plots a pasted one; the lower left corner shows the lat/lon under the mouse; click a frame to copy its info, select it and "Create minsar command"; the layer button switches the background map.

| Region | Frames | Frames with {vmin}+ {COUNT_LABEL[args.color_by]} |
|---|---|---|
{rows}

Frames are colored from {COLOR_FROM_DATES} dates on {COLOR_FROM_DAY}; the threshold rises by one date every {COLOR_STEP_DAYS} days \
(NISAR repeat cycle), {vmin} today. Frames with fewer dates are grey. A slider in each map moves the threshold.

Regions: {regions}. Each update overwrites the maps.

Update:

```
nisar_heatmap.py --region all --outdir $MINSAR_HOME/tools/processing_reports/famelung/NISAR_GSLC_COVERAGE
```
"""
    (Path(outdir) / "README.md").write_text(readme)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--region", default="conus", choices=sorted(REGIONS) + ["all"],
                   help="Preset area, or all (one page per region). Default conus (continental US).")
    p.add_argument("--bbox", nargs=4, type=float, metavar=("W", "S", "E", "N"),
                   help="Custom lon/lat box; overrides --region.")
    p.add_argument("--aoi", help="Polygon file (GeoJSON/shapefile/GPKG); overrides --region and --bbox.")
    p.add_argument("--color-by", default="GSLC", choices=PRODUCTS, help="Product whose count colors the frames (GSLC, RSLC: dates; GUNW: pairs). Default GSLC.")
    p.add_argument("--start", default=DEFAULT_START, help=f"Start date YYYY-MM-DD. Default {DEFAULT_START}.")
    p.add_argument("--end", help="End date YYYY-MM-DD. Default: now.")
    p.add_argument("--direction", choices=["ASCENDING", "DESCENDING"],
                   help="One flight direction only. Default: both.")
    p.add_argument("--min-dates", type=int, default=0, help="Only show frames with at least this many --color-by dates (GUNW: pairs).")
    p.add_argument("--color-from", type=int, help="Color frames from this many dates. Default: the dated threshold "
                   f"({COLOR_FROM_DATES} on {COLOR_FROM_DAY}, +1 every {COLOR_STEP_DAYS} days; today {color_threshold()}).")
    p.add_argument("--max-results", type=int, help="Cap number of products (quick test runs).")
    p.add_argument("--out", help="Output file stem. Default nisar_gslc_<region>.")
    p.add_argument("--outdir", default=".", help="Output folder for --region all. Default: current folder.")
    p.add_argument("--no-png", action="store_true", help="Skip the static PNG.")
    args = p.parse_args()

    import geopandas as gpd
    from shapely.geometry import box
    from shapely.ops import unary_union

    vmin = args.color_from if args.color_from is not None else color_threshold()
    print(f"Coloring frames from {vmin} dates", file=sys.stderr)

    if args.region == "all":
        outdir = Path(args.outdir)
        outdir.mkdir(parents=True, exist_ok=True)
        pages = []
        for region in sorted(set(REGIONS) - NOT_IN_ALL):
            bbox = REGIONS[region]
            args.region, args.bbox = region, bbox
            results = search_all(args, None)
            gdf = aggregate(results) if any(results.values()) else None
            if gdf is not None:
                gdf = gdf[gdf.geometry.bounds.eval("maxx - minx") < 180]   # drop antimeridian-wrapped footprints
                gdf = frames_in(gdf, box(*bbox), args.min_dates, args.color_by)
            if gdf is None or gdf.empty:
                print(f"{region}: no frames", file=sys.stderr)
                continue
            page = outdir / f"nisar_gslc_{region}.html"
            write_html(gdf, page, make_title(args, region, gdf, vmin), bbox, vmin, args.color_by)
            pages.append((region, page, len(gdf), int((gdf[COUNT_FIELD[args.color_by]] >= vmin).sum())))
            print(f"Wrote {page} ({len(gdf)} frames)", file=sys.stderr)
        write_readme(outdir, pages, args, vmin)
        print(f"Wrote {outdir / 'README.md'}", file=sys.stderr)
        return

    aoi = None
    if args.aoi:
        aoi = unary_union(gpd.read_file(args.aoi).to_crs("EPSG:4326").geometry)
        args.bbox = list(aoi.bounds)
        args.region = "aoi"
    elif args.bbox:
        args.region = "bbox"
    else:
        args.bbox = REGIONS[args.region]

    out = args.out or f"nisar_gslc_{args.region}"

    results = search_all(args, aoi)
    if not any(results.values()):
        sys.exit("No products found. Loosen the filters.")

    gdf = aggregate(results)
    gdf = gdf[gdf.geometry.bounds.eval("maxx - minx") < 180]   # drop antimeridian-wrapped footprints
    n_all = len(gdf if aoi is None else gdf[gdf.intersects(aoi)])
    gdf = frames_in(gdf, aoi, args.min_dates, args.color_by)
    if gdf.empty:
        sys.exit(f"No frames with >= {args.min_dates} dates ({n_all} frames before the cut). "
                 "Try a lower --min-dates.")

    title = make_title(args, args.region, gdf, vmin)
    gdf.to_file(f"{out}.geojson", driver="GeoJSON")
    write_html(gdf, f"{out}.html", title, args.bbox, vmin, args.color_by)
    print(f"Wrote {out}.html and {out}.geojson ({len(gdf)} of {n_all} frames)", file=sys.stderr)
    if not args.no_png:
        write_png(gdf, f"{out}.png", title, args.bbox, vmin, args.color_by)
        print(f"Wrote {out}.png", file=sys.stderr)
    print_longest(gdf)


if __name__ == "__main__":
    main()
