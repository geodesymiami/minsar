# Insarmaps overlay pages

The overlay, the viewer that shows one insarmaps map per dataset of a product (Descending, Ascending, Horizontal,
Vertical) and keeps them in sync, is a page of insarmaps:

```
<insarmaps host>/overlay/<folder>                  overlay layout
<insarmaps host>/overlay/<folder>?layout=matrix    matrix layout
```

`<folder>` is the product folder's path under the data server's `/data/HDF5EOS/` (e.g.
`Tambora/miaplpy_201412_202610_DS`), and the insarmaps host is the one the folder's `insarmaps.log` names. insarmaps
reads that `insarmaps.log` (and looks for `download_commands.txt`) in the folder on the data server. The page writes
its state into the hash (`#/start/<lat>/<lon>/<zoom>?...`), as the copies here did.

## Templates

- **overlay.html** - Redirect page: reads `insarmaps.log` next to it and sends the visitor to
  `<log host>/overlay/<folder>`, keeping the link's query and hash. Also copied as `index.html`.
- **matrix.html** - The same with `layout=matrix`.

Both are constant, so a copy never goes stale, and old links (`http://149.165.154.65/data/HDF5EOS/<folder>/overlay.html#...`)
keep working. `horzvert_timeseries.bash` copies them into the product folder (`hv_write_overlay_and_urls`), and
`upload_data_products.py` always uploads them from this directory, next to every `insarmaps.log`.
`write_insarmaps_framepage_urls.py` writes the overlay's insarmaps URLs to the folder's `urls.log`.

## File Format

`insarmaps.log` supports two line types (processed in file order):

1. **Full URL** — `http://` or `https://` with `startDataset=` in the query. The first such line is the template for map options (lat/lon/zoom, scales, dates, etc.), and its host serves the overlay.
2. **Dataset name only** — a line with no `startDataset=` and not a full URL is treated as a `startDataset` value; overlay expands it using the first URL line.

Full URL per line (legacy):

```
http://insarmaps.miami.edu/start/-0.81/-91.19/12?startDataset=FernandinaSenDT128
http://insarmaps.miami.edu/start/-0.81/-91.19/12?startDataset=FernandinaSenAT106
```

Mixed format (first line full URL, rest dataset names):

```
http://149.165.153.50/start/0.8251/-77.8998/12.4513?flyToDatasetCenter=false&startDataset=S1_desc_142_mintpy_...&pointLat=0.71389&pointLon=-77.88148&minScale=-6&maxScale=6&startDate=20150507&endDate=20260304&colorscale=velocity&pixelSize=7.5&contours=true
S1_asc_120_mintpy_20141013_XXXXXXXX_N0161W07905_N0161W07724_N0021W07724_N0021W07905
S1_vert_120_142_mintpy_20141013_XXXXXXXX_N0099W07826_N0099W07768_N0051W07768_N0051W07826
S1_horz_120_142_mintpy_20141013_XXXXXXXX_N0099W07826_N0099W07768_N0051W07768_N0051W07826
```

Iframe list URLs are automatically sorted by dataset type: desc, asc, horz, vert.

## Architecture and debugging

The overlay's code and its documentation (dataset switching, custom reference points, narrowed time periods, the
postMessage protocol, Time Controls) are in the insarmaps repository: `public/js/overlay.js`,
`resources/views/overlay.blade.php`, `docs/overlay.md`. A change to the overlay goes there.
